import io
import json
import os
from datetime import UTC, datetime

import pandas as pd
import pytest

from tests.conftest import churn_like, csv_file

API = "/api/v1"
NOW = datetime.now(UTC).isoformat()


def event(**kw):
    base = {
        "prediction_id": "e1",
        "timestamp": NOW,
        "prediction": "yes",
        "features": {"x1": 0.1, "x2": 5, "plan": "pro"},
    }
    return base | kw


def test_single_event_and_retry_are_idempotent(setup):
    url = f"{API}/versions/{setup.versions['linear']}/predictions"
    assert setup.client.post(url, json=event()).json() == {"accepted": 1, "duplicates": 0}
    assert setup.client.post(url, json=event()).json() == {"accepted": 0, "duplicates": 1}
    page = setup.client.get(url).json()
    assert page["total"] == 1
    p = page["items"][0]
    assert p["predicted"] == "yes" and p["actual"] is None and p["source"] == "api"


@pytest.mark.parametrize(("change", "message"), [
    ({"features": {"x1": 1, "x2": 2}}, "missing features: plan"),
    ({"features": {"x1": 1, "x2": 2, "plan": "a", "z": 1}}, "not in the schema: z"),
    ({"features": {"x1": "high", "x2": 2, "plan": "a"}}, "must be a finite number"),
    ({"features": {"x1": True, "x2": 2, "plan": "a"}}, "must be a finite number"),
    ({"confidence": 1.2}, "less than or equal to 1"),
    ({"timestamp": "2026-01-01T00:00:00"}, "timezone"),
    ({"actual": "perhaps"}, "not one of"),
    ({"probabilities": {"yes": 0.9, "no": 0.9}}, "sum to 1"),
    ({"latency_ms": -1}, "greater than or equal to 0"),
])  # fmt: skip
def test_invalid_events_are_rejected_and_recorded(setup, change, message):
    vid = setup.versions["linear"]
    r = setup.client.post(f"{API}/versions/{vid}/predictions", json=event(**change))
    assert r.status_code == 422
    assert message in r.text
    failures = setup.client.get(f"{API}/ingestion-failures", params={"version_id": vid}).json()
    assert failures["total"] == 1


def test_one_bad_event_rejects_the_whole_batch(setup):
    r = setup.send([event(), event(prediction_id="e2", features={"x1": 1})])
    assert r.status_code == 422 and r.json()["error"]["details"][0]["index"] == 1
    url = f"{API}/versions/{setup.versions['linear']}/predictions"
    assert setup.client.get(url).json()["total"] == 0


def test_deactivated_version_refuses_events(setup):
    vid = setup.versions["linear"]
    setup.client.patch(f"{API}/versions/{vid}", json={"is_active": False})
    assert setup.send([event()]).status_code == 409


def test_labels_arrive_later_and_stay_separate_from_predictions(setup):
    vid = setup.versions["linear"]
    setup.send([event()])
    r = setup.client.post(
        f"{API}/versions/{vid}/labels",
        json={
            "labels": [
                {"prediction_id": "e1", "actual": "no"},
                {"prediction_id": "ghost", "actual": "no"},
            ]
        },
    )
    assert r.json() == {"updated": 1, "unknown_prediction_ids": ["ghost"]}
    p = setup.client.get(f"{API}/versions/{vid}/predictions").json()["items"][0]
    assert (p["predicted"], p["actual"]) == ("yes", "no")
    body = b"prediction_id,actual\ne1,yes\n"
    r = setup.client.post(f"{API}/versions/{vid}/labels/csv", files={"file": ("l.csv", body)})
    assert r.json()["updated"] == 1


def production(setup, n=60):
    rows = [
        {
            "prediction_id": e["prediction_id"],
            "timestamp": e["timestamp"],
            "prediction": e["prediction"],
            "confidence": e["confidence"],
            **e["features"],
        }
        for e in setup.events(churn_like(n, 11))
    ]
    return pd.DataFrame(rows)


def post_csv(setup, df):
    return setup.client.post(
        f"{API}/versions/{setup.versions['linear']}/production-data",
        files=csv_file(df),
        data={"name": "prod"},
    )


def test_csv_ingestion_ignores_extra_columns_but_says_so(setup):
    df = production(setup)
    r = post_csv(setup, df.assign(note="hello"))
    assert r.status_code == 201 and r.json()["accepted"] == 60
    assert any("note" in w for w in r.json()["warnings"])


@pytest.mark.parametrize(("mutate", "message"), [
    (lambda d: d.drop(columns="x2"), "Missing required columns: x2"),
    (lambda d: d.assign(x1=["abc", *d["x1"][1:]]), "'x1' must be a number"),
    (lambda d: d.assign(timestamp="2026-01-01T10:00:00"), "UTC offset"),
    (lambda d: d.assign(prediction_id="same"), "duplicates"),
    (lambda d: d.assign(confidence=3), "less than or equal to 1"),
])  # fmt: skip
def test_bad_csv_imports_nothing(setup, mutate, message):
    r = post_csv(setup, mutate(production(setup)))
    assert r.status_code == 422 and message in r.text
    url = f"{API}/versions/{setup.versions['linear']}/predictions"
    assert setup.client.get(url).json()["total"] == 0


def test_csv_and_json_store_the_same_values(setup):
    df = production(setup, 5)
    post_csv(setup, df)
    setup.send(setup.events(churn_like(5, 11), prefix="j"))
    items = setup.client.get(f"{API}/versions/{setup.versions['linear']}/predictions").json()[
        "items"
    ]
    by_id = {p["prediction_id"]: p for p in items}
    for i in range(5):
        assert by_id[f"p{i}"]["features"] == pytest.approx(by_id[f"j{i}"]["features"])


# --- Kafka ----------------------------------------------------------------------------------


@pytest.fixture
def kafka(monkeypatch):
    """A real broker when MODELPULSE_TEST_KAFKA is set, otherwise librdkafka's mock broker.

    The mock speaks the Kafka protocol over TCP, so the producer, consumer group and offset
    commits all run for real; it is not a replacement for testing against Kafka itself.
    """
    import uuid

    from confluent_kafka import Producer

    from modelpulse.config import get_settings

    servers = os.environ.get("MODELPULSE_TEST_KAFKA")
    owner = None
    if not servers:
        owner = Producer({"bootstrap.servers": "mock", "test.mock.num.brokers": 1})
        b = next(iter(owner.list_topics(timeout=10).brokers.values()))
        servers = f"{b.host}:{b.port}"
    s, suffix = get_settings(), uuid.uuid4().hex[:8]
    monkeypatch.setattr(s, "kafka_bootstrap_servers", servers)
    monkeypatch.setattr(s, "kafka_topic", f"events-{suffix}")
    monkeypatch.setattr(s, "kafka_dlq_topic", f"dlq-{suffix}")
    monkeypatch.setattr(s, "kafka_group_id", f"group-{suffix}")
    yield s
    del owner


def test_kafka_round_trip_with_dead_letters_and_redelivery(setup, kafka):
    from confluent_kafka import Consumer, Producer

    from modelpulse import stream

    vid = setup.versions["linear"]
    r = setup.client.post(
        f"{API}/versions/{vid}/predictions/stream",
        json={
            "events": setup.events(churn_like(20, 12), prefix="k"),
        },
    )
    assert r.status_code == 202 and r.json() == {"queued": 20}

    # An external producer sends a redelivery, bad JSON and an unknown version.
    good = setup.events(churn_like(20, 12), prefix="k")[0]
    raw = Producer({"bootstrap.servers": kafka.kafka_bootstrap_servers})
    for value in (
        json.dumps({**good, "model": "churn-test", "version": "linear"}),
        "{not json",
        json.dumps({**good, "model": "churn-test", "version": "9.9"}),
    ):
        raw.produce(kafka.kafka_topic, value.encode())
    assert raw.flush(10) == 0

    assert stream.consume(max_batches=8) == 20
    page = setup.client.get(f"{API}/versions/{vid}/predictions").json()
    assert page["total"] == 20 and page["items"][0]["source"] == "kafka"
    failures = setup.client.get(f"{API}/ingestion-failures").json()["items"]
    assert len(failures) == 2 and any("9.9" in f["reason"] for f in failures)

    dlq = Consumer(
        {
            "bootstrap.servers": kafka.kafka_bootstrap_servers,
            "group.id": "t",
            "auto.offset.reset": "earliest",
        }
    )
    dlq.subscribe([kafka.kafka_dlq_topic])
    dead = [m for _ in range(8) for m in dlq.consume(10, 1.0) if not m.error()]
    dlq.close()
    assert len(dead) == 2
    # Offsets were committed, so a second consumer finds nothing new.
    assert stream.consume(max_batches=5) == 0


def test_streaming_without_kafka_is_a_clear_503(setup):
    r = setup.client.post(
        f"{API}/versions/{setup.versions['linear']}/predictions/stream", json={"events": [event()]}
    )
    assert r.status_code == 503 and "not configured" in r.text


def test_labels_csv_needs_columns(setup):
    r = setup.client.post(
        f"{API}/versions/{setup.versions['linear']}/labels/csv",
        files={"file": ("l.csv", io.BytesIO(b"id,label\n1,yes\n"))},
    )
    assert r.status_code == 422
