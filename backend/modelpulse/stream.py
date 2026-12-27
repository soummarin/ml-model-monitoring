"""Kafka producer and consumer for prediction events.

Delivery is at least once: offsets are committed only after the database transaction, and the
unique (version, prediction_id) constraint turns a redelivery into a no-op. Events that can
never succeed are recorded as ingestion failures and copied to a dead-letter topic.
"""

import json
import signal
from functools import lru_cache
from typing import Any

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from modelpulse.config import get_settings
from modelpulse.db import session_factory
from modelpulse.errors import Unavailable
from modelpulse.logs import get_logger
from modelpulse.schemas import RoutedEvent
from modelpulse.services import ingestion

log = get_logger(__name__)


@lru_cache
def _producer(servers: str) -> Producer:
    return Producer(
        {
            "bootstrap.servers": servers,
            "enable.idempotence": True,
            "acks": "all",
            "message.timeout.ms": 10_000,
        }
    )


def _servers() -> str:
    servers = get_settings().kafka_bootstrap_servers
    if not servers:
        raise Unavailable("Streaming is not configured. Set MODELPULSE_KAFKA_BOOTSTRAP_SERVERS.")
    return servers


def publish(events: list[RoutedEvent]) -> None:
    """Publish and wait for broker acknowledgement, so a 202 means the events are durable."""
    producer, topic = _producer(_servers()), get_settings().kafka_topic
    errors: list[str] = []

    def done(err: KafkaError | None, _: Message) -> None:
        if err is not None:
            errors.append(str(err))

    for e in events:
        # Keyed by version, so one version's events stay ordered within a partition.
        producer.produce(
            topic, key=f"{e.model}:{e.version}", value=e.model_dump_json(), on_delivery=done
        )
        producer.poll(0)
    if producer.flush(12) or errors:
        raise Unavailable("Kafka did not confirm every event.", errors[:1])


def handle(payloads: list[bytes]) -> tuple[int, list[tuple[bytes, str]]]:
    """Validate and store one polled batch. Returns (stored, rejected payloads with reasons)."""
    rejected: list[tuple[bytes, str]] = []
    failures: list[tuple[str, str | None, dict[str, Any]]] = []
    rows = []
    with session_factory()() as db:
        versions: dict[tuple[str, str], Any] = {}
        for raw in payloads:
            version_id, detail = None, {}
            try:
                event = RoutedEvent.model_validate(json.loads(raw))
                detail = {
                    "prediction_id": event.prediction_id,
                    "model": event.model,
                    "version": event.version,
                }
                key = (event.model, event.version)
                if key not in versions:
                    versions[key] = ingestion.find_version(db, *key)
                version = versions[key]
                if version is None:
                    raise ValueError(f"unknown model version '{event.model}:{event.version}'")
                version_id = version.id
                if not (version.is_active and version.model.is_active):
                    raise ValueError("the model version is deactivated")
                rows.append(ingestion.to_row(event, version, "kafka"))
            except ValidationError as exc:
                err = exc.errors()[0]
                reason = f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
            except (ValueError, UnicodeDecodeError) as exc:
                reason = str(exc) if version_id or detail else f"not a valid JSON event: {exc}"
            else:
                continue
            rejected.append((raw, reason))
            failures.append((reason, version_id, detail))
        result = ingestion.insert_rows(db, rows)
        db.commit()
    for reason, version_id, detail in failures:
        ingestion.record_failure("kafka", reason, version_id, detail)
    return result.accepted, rejected


def consume(max_batches: int | None = None, batch_size: int = 500, timeout: float = 1.0) -> int:
    """Run the consumer loop. ``max_batches`` bounds it for tests. Returns events stored."""
    s, servers = get_settings(), _servers()
    consumer = Consumer(
        {
            "bootstrap.servers": servers,
            "group.id": s.kafka_group_id,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
        }
    )
    stop = False

    def _stop(*_: Any) -> None:
        nonlocal stop
        stop = True

    if max_batches is None:
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    consumer.subscribe([s.kafka_topic])
    log.info("consumer_started", topic=s.kafka_topic)
    stored = batches = 0
    try:
        while not stop and (max_batches is None or batches < max_batches):
            messages = consumer.consume(batch_size, timeout)
            batches += 1
            payloads = []
            for m in messages:
                if (err := m.error()) is not None:
                    # Topic creation can lag behind the first subscribe.
                    if err.code() != KafkaError.UNKNOWN_TOPIC_OR_PART and err.fatal():
                        raise KafkaException(err)
                    log.warning("kafka_error", error=str(err))
                elif (value := m.value()) is not None:
                    payloads.append(value)
            if not payloads:
                continue
            try:
                count, rejected = handle(payloads)
            except DBAPIError:
                # Nothing was committed to Kafka, so exiting makes the restart retry the batch.
                log.exception("database_unavailable")
                raise
            if rejected:
                dlq = _producer(servers)
                for raw, reason in rejected:
                    dlq.produce(
                        s.kafka_dlq_topic, value=raw, headers={"reason": reason[:500].encode()}
                    )
                if dlq.flush(12):
                    raise KafkaException(KafkaError(KafkaError._MSG_TIMED_OUT))
            consumer.commit(asynchronous=False)
            stored += count
            log.info("batch_stored", stored=count, rejected=len(rejected))
    finally:
        consumer.close()
    return stored
