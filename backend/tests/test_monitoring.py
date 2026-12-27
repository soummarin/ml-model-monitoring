"""End-to-end monitoring through the API, with the real worker code and real fitted models."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from tests.conftest import churn_like, csv_file, login

API = "/api/v1"


def test_full_workflow(setup):
    """Register, upload, monitor, detect drift, inspect, label, report, alert and compare."""
    c, vid = setup.client, setup.versions["linear"]

    # Normal traffic without labels: healthy, and no invented performance.
    assert setup.send(setup.events(churn_like(400, 20), labels=False)).status_code == 201
    run = setup.run()
    assert run["health"] == "healthy", run["findings"]
    assert run["performance"]["status"] == "labels_unavailable"
    assert run["performance"]["result"] is None and run["performance"]["primary"] is None

    # Labels arrive and the same window can now be measured.
    labels = [
        {"prediction_id": f"p{i}", "actual": y} for i, y in enumerate(churn_like(400, 20)["y"])
    ]
    assert c.post(f"{API}/versions/{vid}/labels", json={"labels": labels}).json()["updated"] == 400
    run = setup.run()
    assert run["performance"]["status"] == "evaluated" and run["health"] == "healthy"
    assert 0.7 < run["performance"]["result"]["metrics"]["f1"] <= 1

    # Deliberately shifted traffic in a separate window: x1 moves by two deviations.
    start = datetime.now(UTC) - timedelta(days=5)
    window = {
        "window_start": start.isoformat(),
        "window_end": (start + timedelta(hours=2)).isoformat(),
    }
    shifted = churn_like(400, 21, shift=2.0)
    for name in setup.versions:
        setup.send(setup.events(shifted, name, start=start, prefix="s"), name)
        run = setup.run(name, **window)
    run = c.get(f"{API}/versions/{vid}/runs").json()["items"][-1]
    assert run["health"] == "critical"
    kinds = {f["kind"] for f in run["findings"]}
    assert {"data_drift", "performance_degradation", "prediction_drift"} <= kinds

    features = c.get(f"{API}/runs/{run['id']}/features").json()
    assert [f["feature"] for f in features if f["drifted"]] == ["x1"]
    assert features[0]["result"]["test"] == "kolmogorov_smirnov"

    # The report repeats stored numbers and compares both versions on the same window.
    report = c.post(f"{API}/runs/{run['id']}/reports").json()
    content = report["content"]
    assert content["performance"]["metrics"] == run["performance"]["result"]["metrics"]
    assert content["findings"] == run["findings"]
    assert {v["version"] for v in content["version_comparison"]} == {"linear", "forest"}
    assert "x1" in report["markdown"]

    alert = c.get(f"{API}/alerts", params={"kind": "data_drift"}).json()["items"][0]
    acked = c.post(f"{API}/alerts/{alert['id']}/acknowledge", json={"note": "looking"}).json()
    assert acked["status"] == "acknowledged"
    assert [e["event"] for e in acked["events"]] == ["created", "acknowledged"]
    assert acked["events"][1]["actor"] == "admin@example.com"
    assert c.post(f"{API}/alerts/{alert['id']}/acknowledge", json={}).status_code == 409
    assert c.post(f"{API}/alerts/{alert['id']}/resolve", json={}).json()["status"] == "resolved"

    r = c.get(
        f"{API}/compare",
        params={
            "a": vid,
            "b": setup.versions["forest"],
            "start": window["window_start"],
            "end": window["window_end"],
        },
    ).json()
    assert r["paired"]["rows"] == 400
    assert r["a"]["importance"]["status"] == r["b"]["importance"]["status"] == "available"
    assert r["paired"]["difference"] == pytest.approx(r["paired"]["b"] - r["paired"]["a"])
    assert r["a"]["latency"]["p50"] == 4.0


def test_repeated_violations_update_one_alert(setup):
    setup.send(setup.events(churn_like(300, 22, shift=3)))
    setup.run()
    setup.run()
    items = setup.client.get(f"{API}/alerts", params={"kind": "data_drift"}).json()["items"]
    assert len(items) == 1 and items[0]["occurrences"] == 2


def test_disabled_rule_raises_nothing(setup):
    c = setup.client
    for rule in c.get(f"{API}/models/{setup.model['id']}/alert-rules").json():
        c.patch(f"{API}/alert-rules/{rule['id']}", json={"enabled": False})
    setup.send(setup.events(churn_like(300, 22, shift=3)))
    run = setup.run()
    assert run["findings"] == [] and c.get(f"{API}/alerts").json()["total"] == 0
    assert run["data_drift"]["drifted"] == 1  # still measured


def test_empty_window_is_insufficient_data(setup):
    run = setup.run()
    assert run["health"] == "insufficient_data" and run["n_predictions"] == 0
    assert run["data_drift"]["share"] is None and run["anomaly_summary"]["rate"] is None


def test_too_few_labels_gives_no_metrics(setup):
    events = setup.events(churn_like(200, 23))
    for e in events[10:]:
        del e["actual"]
    setup.send(events)
    p = setup.run()["performance"]
    assert p["status"] == "insufficient_labels" and p["result"] is None and p["labeled"] == 10


def test_anomalies_are_stored_with_reasons(setup):
    events = setup.events(churn_like(200, 24))
    events[3]["features"]["plan"] = "mystery"
    setup.send(events)
    run = setup.run()
    page = setup.client.get(
        f"{API}/runs/{run['id']}/anomalies", params={"rule": "unseen_category"}
    ).json()
    assert page["total"] == 1
    a = page["items"][0]
    assert a["prediction"]["prediction_id"] == "p3"
    assert "mystery" in a["reasons"][0]["message"]


def test_local_and_global_explanations(setup):
    vid = setup.versions["forest"]
    setup.send(setup.events(churn_like(5, 25), "forest"), "forest")
    p = setup.client.get(f"{API}/versions/{vid}/predictions").json()["items"][0]
    e = setup.client.get(f"{API}/predictions/{p['id']}/explanation").json()
    assert e["matches_recorded_prediction"] is True and e["explained_class"] == p["predicted"]
    total = e["base_value"] + sum(x["contribution"] for x in e["contributions"])
    assert total == pytest.approx(p["confidence"])  # forest contributions are probabilities
    g = setup.client.get(f"{API}/versions/{vid}/importance").json()
    assert g["features"][0]["feature"] == "x1"


def test_mismatching_artifact_is_flagged(setup):
    events = setup.events(churn_like(1, 26))
    events[0]["prediction"] = "no" if events[0]["prediction"] == "yes" else "yes"
    setup.send(events)
    p = setup.client.get(f"{API}/versions/{setup.versions['linear']}/predictions").json()["items"][
        0
    ]
    e = setup.client.get(f"{API}/predictions/{p['id']}/explanation").json()
    assert e["matches_recorded_prediction"] is False


def test_performance_trend_buckets(setup):
    day = datetime(2026, 3, 2, tzinfo=UTC)
    for d in range(3):
        setup.send(
            setup.events(churn_like(100, 30 + d), start=day + timedelta(days=d), prefix=f"d{d}-")
        )
    r = setup.client.get(
        f"{API}/versions/{setup.versions['linear']}/performance",
        params={
            "start": day.isoformat(),
            "end": (day + timedelta(days=3)).isoformat(),
            "bucket": "day",
        },
    ).json()
    assert [t["predictions"] for t in r["trend"]] == [100, 100, 100]
    assert r["trend"][0]["start"].startswith("2026-03-02")
    assert r["result"]["per_class"] and r["result"]["pr_curve"]


def test_regression_monitoring_with_native_xgboost(admin, tmp_path):
    """Regression without preprocessing, using a prediction column free workflow."""
    import numpy as np
    import pandas as pd
    import xgboost as xgb

    from modelpulse.services.monitoring import process_next

    def data(n, seed):  # SYNTHETIC
        x = np.random.default_rng(seed).normal(size=(n, 2))
        return pd.DataFrame({"a": x[:, 0], "b": x[:, 1], "y": 3 * x[:, 0] + x[:, 1]})

    train = data(800, 0)
    m = xgb.XGBRegressor(n_estimators=60, max_depth=3).fit(train[["a", "b"]].to_numpy(), train["y"])
    m.save_model(tmp_path / "m.json")
    mid = admin.post(f"{API}/models", json={"name": "r", "task_type": "regression"}).json()["id"]
    ds = admin.post(
        f"{API}/models/{mid}/reference-datasets",
        files=csv_file(data(500, 1)),
        data={"name": "ref", "target": "y"},
    ).json()
    vid = admin.post(
        f"{API}/models/{mid}/versions",
        json={
            "version": "1",
            "model_type": "tree",
            "algorithm": "xgb",
            "framework": "xgboost",
            "reference_dataset_id": ds["id"],
        },
    ).json()["id"]
    r = admin.put(
        f"{API}/versions/{vid}/artifact",
        files={"file": ("m.json", (tmp_path / "m.json").read_bytes())},
    )
    assert r.status_code == 200, r.text
    prod = data(200, 2)
    prod["prediction"] = m.predict(prod[["a", "b"]].to_numpy())
    # Concept drift: the world changes, the inputs do not.
    prod["actual"] = prod.pop("y") + 5
    prod["prediction_id"] = [f"r{i}" for i in range(200)]
    prod["timestamp"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    r = admin.post(
        f"{API}/versions/{vid}/production-data", files=csv_file(prod), data={"name": "p"}
    )
    assert r.status_code == 201, r.text
    run_id = admin.post(f"{API}/versions/{vid}/runs", json={}).json()["id"]
    process_next()
    run = admin.get(f"{API}/runs/{run_id}").json()
    assert run["data_drift"]["drifted"] == 0
    assert [f["kind"] for f in run["findings"]] == ["performance_degradation"]
    assert run["performance"]["result"]["residuals"]["bias"] == pytest.approx(5, abs=0.3)
    e = admin.get(f"{API}/versions/{vid}/importance").json()
    assert e["features"][0]["feature"] == "a"


# --- queue and sweep ------------------------------------------------------------------------


def test_failed_run_records_the_error_and_leaves_no_partial_results(setup, db, monkeypatch):
    from modelpulse.models import FeatureDrift
    from modelpulse.services import monitoring

    def boom(*_, **__):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(monitoring, "_anomalies", boom)
    c = setup.client
    run_id = c.post(f"{API}/versions/{setup.versions['linear']}/runs", json={}).json()["id"]
    monitoring.process_next()
    run = c.get(f"{API}/runs/{run_id}").json()
    assert run["status"] == "failed" and "disk on fire" in run["error"]
    assert db.scalars(select(FeatureDrift)).all() == []


def test_two_workers_never_claim_the_same_run(setup):
    from modelpulse.db import session_factory
    from modelpulse.models import MonitoringRun

    setup.client.post(f"{API}/versions/{setup.versions['linear']}/runs", json={})
    q = select(MonitoringRun).with_for_update(skip_locked=True)
    with session_factory()() as a, session_factory()() as b:
        assert len(a.scalars(q).all()) == 1
        from modelpulse.services.monitoring import claim

        assert claim(b) is None


def test_runs_of_a_dead_worker_are_retried_then_failed(setup, db):
    from modelpulse.services.monitoring import claim

    c = setup.client
    run_id = c.post(f"{API}/versions/{setup.versions['linear']}/runs", json={}).json()["id"]
    for attempt in range(1, 4):
        run = claim(db)
        assert run.id == run_id and run.attempts == attempt
        db.execute(text("UPDATE monitoring_runs SET started_at = now() - interval '1 hour'"))
        db.commit()
        db.expire_all()
    assert claim(db) is None
    assert c.get(f"{API}/runs/{run_id}").json()["status"] == "failed"


def test_sweep_raises_and_clears_missing_data(setup, db):
    from modelpulse.services import alerts

    later = datetime.now(UTC) + timedelta(hours=60)
    assert len(alerts.sweep(db, later)) == 2  # both versions are silent
    assert alerts.sweep(db, later) == []  # no duplicates
    db.commit()
    setup.send(setup.events(churn_like(3, 1)))
    alerts.sweep(db)
    db.commit()
    c = setup.client
    items = c.get(f"{API}/alerts", params={"kind": "missing_data"}).json()["items"]
    assert {a["version"]: a["status"] for a in items} == {
        "linear": "resolved",
        "forest": "resolved",
    }


def test_sweep_alerts_on_ingestion_failures(setup):
    c, vid = setup.client, setup.versions["linear"]
    for _ in range(5):
        c.post(f"{API}/versions/{vid}/predictions", json={"prediction_id": "x"})
    assert len(c.post(f"{API}/monitoring/sweep").json()["raised"]) == 1
    alert = c.get(f"{API}/alerts").json()["items"][0]
    assert alert["kind"] == "ingestion_failures" and alert["evidence"]["failures"] == 5
    c.post(f"{API}/alerts/{alert['id']}/resolve", json={})
    assert c.post(f"{API}/monitoring/sweep").json()["raised"] == []  # already handled


def test_evidently_report_is_sandboxed(setup):
    setup.send(setup.events(churn_like(200, 40)))
    run = setup.run()
    link = setup.client.post(f"{API}/runs/{run['id']}/evidently-link").json()["url"]
    session = setup.client.headers.pop("Authorization")
    r = setup.client.get(link)
    assert r.status_code == 200 and "sandbox" in r.headers["content-security-policy"]
    assert "x1" in r.text
    # Neither token works in the other's place.
    assert setup.client.get(f"{API}/evidently/{session.split()[1]}").status_code == 401
    bearer = {"Authorization": f"Bearer {link.rsplit('/', 1)[1]}"}
    assert setup.client.get(f"{API}/models", headers=bearer).status_code == 401


def test_viewer_cannot_change_alerts_or_run(setup):
    c = setup.client
    c.post(
        f"{API}/users",
        json={"email": "v@example.com", "password": "correct-horse-battery", "role": "viewer"},
    )
    h = login(c, "v@example.com")
    vid = setup.versions["linear"]
    assert c.post(f"{API}/versions/{vid}/runs", json={}, headers=h).status_code == 403
    assert c.post(f"{API}/alerts/x/acknowledge", json={}, headers=h).status_code == 403


def test_overview_and_health(setup):
    setup.send(setup.events(churn_like(100, 41)))
    setup.run()
    o = setup.client.get(f"{API}/overview").json()
    item = next(v for v in o["versions"] if v["version"] == "linear")
    assert len(item["history"]) == 1 and o["predictions_24h"] == 100
    ready = setup.client.get("/health/ready").json()
    assert ready["status"] == "ok" and ready["schema_revision"]


def test_models_match_migrations(database):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from modelpulse.db import get_engine
    from modelpulse.models import Base

    with get_engine().connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []
