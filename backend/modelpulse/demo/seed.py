"""Loads the demo through the public API, exactly as an external client would.

What is real: the datasets, the trained models, their predictions, the measured latencies, the
labels and every monitoring result. What is synthetic: event timestamps (rows are replayed so
they end now) and, in the churn case, the fault injected into the last four days.
"""

import io
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

from modelpulse.config import get_settings
from modelpulse.demo import train
from modelpulse.demo.train import SEED, Trained, UseCase

CHURN, BIKES = "customer-churn", "bike-demand"


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


class Api:
    def __init__(self, base: str) -> None:
        self.http = httpx.Client(base_url=f"{base}/api/v1", timeout=180)
        s = get_settings()
        if not s.bootstrap_admin_email or not s.bootstrap_admin_password:
            raise SystemExit("Set the MODELPULSE_BOOTSTRAP_ADMIN_* variables to sign in.")
        token = self.call("POST", "/auth/login", data={
            "username": s.bootstrap_admin_email, "password": s.bootstrap_admin_password,
        })["access_token"]  # fmt: skip
        self.http.headers["Authorization"] = f"Bearer {token}"

    def call(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self.http.request(method, path, **kw)
        except httpx.ConnectError as exc:
            raise SystemExit(f"The API is not reachable at {self.http.base_url}.") from exc
        if r.is_error:
            raise SystemExit(f"{method} {path} failed with {r.status_code}: {r.text[:500]}")
        return r.json()

    def run(self, version_id: str, windows: list[tuple[datetime, datetime]]) -> list[Any]:
        """Queue runs and wait for the worker to finish them."""
        ids = [
            self.call("POST", f"/versions/{version_id}/runs", json={
                "window_start": a.isoformat(), "window_end": b.isoformat(), "trigger": "demo",
            })["id"]
            for a, b in windows
        ]  # fmt: skip
        out, deadline = [], time.monotonic() + 300
        for run_id in ids:
            while (run := self.call("GET", f"/runs/{run_id}"))["status"] in ("queued", "running"):
                if time.monotonic() > deadline:
                    raise SystemExit("Runs are still queued after 5 minutes. Is the worker up?")
                time.sleep(0.5)
            if run["status"] == "failed":
                raise SystemExit(f"Run {run_id} failed: {run['error']}")
            out.append(run)
        return out


def _register(
    api: Api, name: str, description: str, task: str, config: dict[str, Any], case: UseCase,
    categorical: list[str],
) -> tuple[str, dict[str, str]]:  # fmt: skip
    model = api.call("POST", "/models", json={
        "name": name, "description": description, "task_type": task, "config": config,
    })  # fmt: skip
    csv = case.reference.to_csv(index=False).encode()
    dataset = api.call(
        "POST", f"/models/{model['id']}/reference-datasets",
        files={"file": (f"{name}-reference.csv", csv, "text/csv")},
        data={"name": f"{name} held-out reference", "target": case.target,
              "categorical": ",".join(categorical)},
    )  # fmt: skip
    ids = {}
    for t in case.versions:
        version = api.call("POST", f"/models/{model['id']}/versions", json={
            "version": t.version, "reference_dataset_id": dataset["id"], **t.meta,
        })  # fmt: skip
        with t.artifact.open("rb") as f:
            api.call(
                "PUT", f"/versions/{version['id']}/artifact", files={"file": (t.artifact.name, f)}
            )
        ids[t.version] = version["id"]
        _say(f"  registered {name} {t.version} ({t.meta['algorithm']})")
    return model["id"], ids


def _score(t: Trained, x: pd.DataFrame) -> tuple[list[Any], list[float | None], list[float]]:
    """Predict one row at a time so each latency is a real single-request measurement."""
    predictions: list[Any] = []
    confidence: list[float | None] = []
    latency = []
    array_input = t.artifact.suffix == ".json"
    for i in range(len(x)):
        row: Any = x.iloc[[i]]
        if array_input:
            row = row.to_numpy(float)
        start = time.perf_counter()
        if t.meta["training_metadata"]["holdout_metrics"].get("f1") is not None:
            p = float(t.model.predict_proba(row)[0, 1])
            predictions.append("Yes" if p > 0.5 else "No")
            confidence.append(max(p, 1 - p))
        else:
            predictions.append(float(t.model.predict(row)[0]))
            confidence.append(None)
        latency.append((time.perf_counter() - start) * 1000)
    return predictions, confidence, latency


def _clean(row: dict[str, Any]) -> dict[str, Any]:
    return {k: None if pd.isna(v) else v for k, v in row.items()}


def _events(
    t: Trained, rows: pd.DataFrame, target: str, prefix: str, start: datetime, end: datetime,
    origin: str, seed: int,
) -> list[dict[str, Any]]:  # fmt: skip
    x = rows.drop(columns=target)
    predictions, confidence, latency = _score(t, x)
    offsets = np.sort(np.random.default_rng(seed).random(len(x))) * (end - start).total_seconds()
    return [
        {
            "prediction_id": f"{prefix}-{i:05d}",
            "timestamp": (start + timedelta(seconds=float(offsets[i]))).isoformat(),
            "features": _clean(row), "prediction": predictions[i], "confidence": confidence[i],
            "latency_ms": latency[i], "metadata": {"origin": origin},
        }
        for i, row in enumerate(x.to_dict("records"))
    ]  # fmt: skip


def _send(api: Api, version_id: str, events: list[dict[str, Any]]) -> None:
    for i in range(0, len(events), 500):
        api.call(
            "POST",
            f"/versions/{version_id}/predictions/batch",
            json={"events": events[i : i + 500]},
        )


def _send_csv(api: Api, version_id: str, events: list[dict[str, Any]], name: str) -> None:
    frame = pd.DataFrame([
        {k: e[k] for k in ("prediction_id", "timestamp", "prediction", "confidence", "latency_ms")}
        | e["features"]
        for e in events
    ]).dropna(axis=1, how="all")  # fmt: skip
    buffer = io.BytesIO(frame.to_csv(index=False).encode())
    api.call(
        "POST", f"/versions/{version_id}/production-data", data={"name": name},
        files={"file": ("production.csv", buffer, "text/csv")},
    )  # fmt: skip


def _label(
    api: Api, version_id: str, events: list[dict[str, Any]], truth: list[Any], seen: datetime
) -> None:
    api.call("POST", f"/versions/{version_id}/labels", json={"labels": [
        {"prediction_id": e["prediction_id"], "actual": a, "observed_at": seen.isoformat()}
        for e, a in zip(events, truth, strict=True)
    ]})  # fmt: skip


def inject_fault(rows: pd.DataFrame, seed: int) -> pd.DataFrame:
    """SYNTHETIC. A billing-system migration that changes four churn inputs.

    tenure arrives in years instead of months, charges arrive in another currency, most
    electronic checks become a category the model has never seen, and TechSupport is often blank.
    """
    rng, out = np.random.default_rng(seed), rows.copy()
    out["tenure"] = (out["tenure"] / 12).round(1)
    out["MonthlyCharges"] = (out["MonthlyCharges"] * 1.35).round(2)
    checks = (out["PaymentMethod"] == "Electronic check") & (rng.random(len(out)) < 0.7)
    out.loc[checks, "PaymentMethod"] = "Digital wallet"
    out.loc[rng.random(len(out)) < 0.25, "TechSupport"] = None
    return out


def seed_churn(api: Api, case: UseCase, now: datetime) -> None:
    from modelpulse.demo.data import CHURN_NUMERIC

    features = [c for c in case.reference.columns if c != case.target]
    model_id, ids = _register(
        api, CHURN,
        "Demo. Predicts whether a telecom customer will leave. Real public data and real models. "
        "The last four days contain an injected, synthetic data fault.",
        "classification",
        {"window_hours": 24, "positive_class": "Yes", "primary_metric": "f1"},
        case, [c for c in features if c not in CHURN_NUMERIC],
    )  # fmt: skip
    # Four features are affected by the fault, so the share that raises an alert is lowered.
    for rule in api.call("GET", f"/models/{model_id}/alert-rules"):
        if rule["kind"] == "data_drift":
            api.call("PATCH", f"/alert-rules/{rule['id']}", json={"threshold": 0.15})

    days = 10
    parts = np.array_split(np.arange(len(case.pools["holdout"])), days)
    windows = [(now - timedelta(days=days - i), now - timedelta(days=days - i - 1))
               for i in range(days)]  # fmt: skip
    for t in case.versions:
        vid = ids[t.version]
        sent: dict[int, tuple[list[dict[str, Any]], list[Any]]] = {}
        # Newest first, so the worker never sees a version whose latest data is old.
        for d, (part, (start, end)) in reversed(list(enumerate(zip(parts, windows, strict=True)))):
            rows, faulty = case.pools["holdout"].iloc[part], d >= 6
            served = inject_fault(rows, SEED + d) if faulty else rows
            origin = "real rows, synthetic fault" if faulty else "real rows"
            events = _events(
                t, served, case.target, f"churn-d{d:02d}", start, end, origin, SEED + d
            )
            if d == 0:
                _send_csv(api, vid, events, f"Production day 1, {t.version} (real rows)")
            else:
                _send(api, vid, events)
            sent[d] = (events, rows[case.target].tolist())
        # First pass: day 9 is evaluated before its labels exist.
        early = api.run(vid, [windows[8]])[0]
        # Labels arrive late: everything except the final day.
        for d in range(days - 1):
            _label(api, vid, *sent[d], seen=min(now, windows[d][1] + timedelta(hours=12)))
        runs = api.run(vid, windows)
        _summary(CHURN, t.version, runs)
        _say(f"    day 9 before labels: performance {early['performance']['status']}")
        for r in (runs[2], runs[8]):
            api.call("POST", f"/runs/{r['id']}/reports")


def seed_bikes(api: Api, case: UseCase, now: datetime) -> None:
    _, ids = _register(
        api, BIKES,
        "Demo. Predicts hourly bike rentals in Washington DC. Trained on 2011 only. The last four "
        "weeks replay real 2012 rows, so the drift is natural and nothing is injected.",
        "regression", {"window_hours": 168, "primary_metric": "rmse"}, case, [],
    )  # fmt: skip
    weeks = [(case.pools[p], p, half) for p, n in (("2011", 4), ("2012", 2), ("2012-summer", 2))
             for half in range(n)]  # fmt: skip
    counts = {"2011": 4, "2012": 2, "2012-summer": 2}
    windows = [(now - timedelta(weeks=8 - i), now - timedelta(weeks=7 - i)) for i in range(8)]
    for t in case.versions:
        vid = ids[t.version]
        for w, ((pool, origin, part), (start, end)) in reversed(
            list(enumerate(zip(weeks, windows, strict=True)))
        ):
            rows = pool.iloc[np.array_split(np.arange(len(pool)), counts[origin])[part]]
            events = _events(
                t, rows, case.target, f"bikes-w{w:02d}", start, end, f"real rows, {origin}",
                SEED + w,
            )  # fmt: skip
            _send(api, vid, events)
            _label(api, vid, events, rows[case.target].tolist(), seen=end)
        runs = api.run(vid, windows)
        _summary(BIKES, t.version, runs)
        for r in (runs[1], runs[7]):
            api.call("POST", f"/runs/{r['id']}/reports")


def _summary(name: str, version: str, runs: list[Any]) -> None:
    _say(f"  {name} {version}: window, health, drifted features, primary metric")
    for r in runs:
        p = r["performance"]["primary"]
        metric = (
            f"{p['metric']} {p['value']:.3f} (baseline {p['baseline']:.3f})"
            if p
            else (r["performance"]["status"])
        )
        _say(
            f"    {r['window_start'][:10]}  {r['health']:<18} "
            f"{r['data_drift']['drifted']:>2}/{r['data_drift']['evaluated']}  {metric}"
        )


def seed(api_url: str, cache_dir: str) -> None:
    api = Api(api_url)
    existing = {m["name"] for m in api.call("GET", "/models")}
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).replace(microsecond=0)
    for name, build, load in ((CHURN, train.churn, seed_churn), (BIKES, train.bikes, seed_bikes)):
        if name in existing:
            _say(f"{name} already exists; skipped.")
            continue
        _say(f"Training {name}")
        load(api, build(cache, cache), now)
    _say("Demo ready.")
