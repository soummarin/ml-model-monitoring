"""Rule evaluation and the alert lifecycle."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from modelpulse.engines.metrics import METRIC_NAMES
from modelpulse.errors import Conflict
from modelpulse.logs import get_logger
from modelpulse.models import (
    Alert,
    AlertEvent,
    AlertKind,
    AlertRule,
    AlertStatus,
    IngestionFailure,
    Model,
    ModelVersion,
    MonitoringRun,
    Prediction,
)

log = get_logger(__name__)
SYSTEM = "system"


def rules_for(db: Session, model_id: str) -> dict[AlertKind, AlertRule]:
    rules = db.scalars(select(AlertRule).where(AlertRule.model_id == model_id))
    return {r.kind: r for r in rules}


def _finding(rule: AlertRule, message: str, evidence: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": rule.kind.value,
        "severity": rule.severity.value,
        "message": message,
        "evidence": evidence | {"threshold": rule.threshold},
    }


def evaluate_run(run: MonitoringRun, rules: dict[AlertKind, AlertRule]) -> list[dict[str, Any]]:
    """Check a finished run's stored results against the enabled rules."""
    out = []

    def active(kind: AlertKind) -> AlertRule | None:
        rule = rules.get(kind)
        return rule if rule and rule.enabled else None

    change = (run.performance or {}).get("primary")
    if (rule := active(AlertKind.performance_degradation)) and change:
        # Must be both large enough to matter and outside sampling noise.
        if change["degradation"] >= rule.threshold and change["outside_noise"]:
            out.append(
                _finding(
                    rule,
                    f"{METRIC_NAMES[change['metric']]} is {change['value']:.3f} against a "
                    f"baseline of {change['baseline']:.3f}, {change['degradation']:.0%} worse.",
                    change,
                )
            )
    drift = run.data_drift or {}
    if (rule := active(AlertKind.data_drift)) and drift.get("share") is not None:
        if drift["share"] >= rule.threshold and drift["drifted"] > 0:
            top = ", ".join(drift["top_features"][:3])
            out.append(
                _finding(
                    rule,
                    f"{drift['drifted']} of {drift['evaluated']} features drifted. Largest: {top}.",
                    {k: drift[k] for k in ("share", "drifted", "evaluated", "top_features")},
                )
            )
    pred = (run.prediction_drift or {}).get("prediction")
    if (rule := active(AlertKind.prediction_drift)) and pred and pred["effect"] is not None:
        if pred["significant"] and pred["effect"] >= rule.threshold:
            metric = "PSI" if pred["effect_metric"] == "psi" else "Jensen-Shannon distance"
            out.append(
                _finding(
                    rule,
                    f"The prediction distribution moved: {metric} {pred['effect']:.3f}.",
                    {k: pred[k] for k in ("effect", "effect_metric", "p_adjusted", "test")},
                )
            )
    anomalies = run.anomaly_summary or {}
    if (rule := active(AlertKind.anomaly_frequency)) and anomalies.get("rate") is not None:
        if anomalies["rate"] >= rule.threshold and anomalies["count"] > 0:
            out.append(
                _finding(
                    rule,
                    f"{anomalies['count']} of {anomalies['evaluated']} predictions are anomalous "
                    f"({anomalies['rate']:.1%}).",
                    {k: anomalies[k] for k in ("rate", "count", "by_rule")},
                )
            )
    return out


def raise_alert(
    db: Session, version: ModelVersion, finding: dict[str, Any], run_id: str | None = None
) -> str:
    """Open an alert, or count a repeat on the live one. Safe under concurrent workers."""
    now = datetime.now(UTC)
    values = {
        "model_id": version.model_id,
        "version_id": version.id,
        "run_id": run_id,
        "kind": AlertKind(finding["kind"]),
        "severity": finding["severity"],
        "status": AlertStatus.open,
        "message": finding["message"],
        "evidence": finding["evidence"],
        "last_seen_at": now,
        "occurrences": 1,
    }
    stmt = insert(Alert).values(values)
    alert_id, occurrences = db.execute(
        stmt.on_conflict_do_update(
            index_elements=["version_id", "kind"],
            index_where=text("status <> 'resolved'"),
            set_={
                "occurrences": Alert.occurrences + 1,
                "last_seen_at": now,
                "run_id": run_id,
                "message": stmt.excluded.message,
                "evidence": stmt.excluded.evidence,
                "severity": stmt.excluded.severity,
            },
        ).returning(Alert.id, Alert.occurrences)
    ).one()
    db.add(
        AlertEvent(
            alert_id=alert_id,
            event="created" if occurrences == 1 else "repeated",
            actor=SYSTEM,
            note=finding["message"],
        )
    )
    db.flush()
    log.info("alert_raised", kind=finding["kind"], version_id=version.id, occurrences=occurrences)
    return alert_id


def acknowledge(db: Session, alert: Alert, actor: str, note: str) -> None:
    if alert.status != AlertStatus.open:
        raise Conflict(f"Only an open alert can be acknowledged; this one is {alert.status.value}.")
    alert.status = AlertStatus.acknowledged
    alert.events.append(AlertEvent(event="acknowledged", actor=actor, note=note))
    db.flush()


def resolve(db: Session, alert: Alert, actor: str, note: str) -> None:
    if alert.status == AlertStatus.resolved:
        raise Conflict("This alert is already resolved.")
    alert.status = AlertStatus.resolved
    alert.events.append(AlertEvent(event="resolved", actor=actor, note=note))
    db.flush()


def _live(db: Session, version_id: str, kind: AlertKind) -> Alert | None:
    return db.scalar(
        select(Alert).where(
            Alert.version_id == version_id, Alert.kind == kind, Alert.status != AlertStatus.resolved
        )
    )


def sweep(db: Session, now: datetime | None = None) -> list[str]:
    """Check the conditions no monitoring run can see: silence and rejected input.

    A sweep runs every minute, so it opens an alert once and does not count repeats.
    """
    now = now or datetime.now(UTC)
    raised = []
    versions = db.scalars(
        select(ModelVersion).join(Model).where(ModelVersion.is_active, Model.is_active)
    ).all()
    for v in versions:
        rules = rules_for(db, v.model_id)
        rule = rules.get(AlertKind.missing_data)
        if rule and rule.enabled:
            last = db.scalar(
                select(func.max(Prediction.occurred_at)).where(Prediction.version_id == v.id)
            )
            # A version that never received data counts from its registration.
            hours = (now - (last or v.created_at)).total_seconds() / 3600
            live = _live(db, v.id, rule.kind)
            if live and hours < rule.threshold:
                resolve(db, live, SYSTEM, "Predictions are arriving again.")
            elif not live and hours >= rule.threshold:
                raised.append(
                    raise_alert(
                        db,
                        v,
                        _finding(
                            rule,
                            f"No production predictions for {hours:.0f} hours.",
                            {
                                "hours": hours,
                                "last_prediction_at": last.isoformat() if last else None,
                            },
                        ),
                    )
                )
        rule = rules.get(AlertKind.ingestion_failures)
        if rule and rule.enabled and not _live(db, v.id, rule.kind):
            since = now - timedelta(hours=24)
            # Failures already covered by a resolved alert do not reopen it.
            handled = db.scalar(
                select(func.max(AlertEvent.created_at))
                .join(Alert)
                .where(
                    Alert.version_id == v.id,
                    Alert.kind == rule.kind,
                    AlertEvent.event == "resolved",
                )
            )
            count = (
                db.scalar(
                    select(func.count())
                    .select_from(IngestionFailure)
                    .where(
                        IngestionFailure.version_id == v.id,
                        IngestionFailure.created_at > max(since, handled or since),
                    )
                )
                or 0
            )
            if count > 0 and count >= rule.threshold:
                raised.append(
                    raise_alert(
                        db,
                        v,
                        _finding(
                            rule,
                            f"{count} rejected ingestion requests or events in the last 24 hours.",
                            {"failures": count},
                        ),
                    )
                )
    return raised
