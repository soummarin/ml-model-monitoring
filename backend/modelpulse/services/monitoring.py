"""Monitoring runs: queueing, claiming and execution."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from modelpulse.config import get_settings
from modelpulse.db import session_factory
from modelpulse.engines import anomaly, drift
from modelpulse.errors import Conflict
from modelpulse.logs import get_logger
from modelpulse.models import (
    Anomaly,
    FeatureDrift,
    Health,
    ModelVersion,
    MonitoringRun,
    RunStatus,
    TaskType,
)
from modelpulse.schemas import RunCreate
from modelpulse.services import alerts, evaluation, registry, tabular

log = get_logger(__name__)
MAX_ATTEMPTS = 3


def enqueue(db: Session, version: ModelVersion, data: RunCreate) -> MonitoringRun:
    if not (version.is_active and version.model.is_active):
        raise Conflict("This model version is deactivated. Activate it to run monitoring.")
    end = data.window_end or datetime.now(UTC)
    start = data.window_start or end - timedelta(hours=version.model.config["window_hours"])
    run = MonitoringRun(
        version_id=version.id,
        window_start=start,
        window_end=end,
        trigger=data.trigger,
        config=dict(version.model.config),
    )
    db.add(run)
    db.flush()
    db.refresh(run)
    return run


def claim(db: Session) -> MonitoringRun | None:
    """Take the oldest queued run. SKIP LOCKED lets several workers share the queue."""
    cutoff = datetime.now(UTC) - timedelta(minutes=get_settings().run_timeout_minutes)
    stale = db.scalars(
        select(MonitoringRun)
        .where(MonitoringRun.status == RunStatus.running, MonitoringRun.started_at < cutoff)
        .with_for_update(skip_locked=True)
    )
    for run in stale:  # its worker died
        if run.attempts >= MAX_ATTEMPTS:
            run.status, run.error = RunStatus.failed, "The worker stopped repeatedly mid-run."
            run.finished_at = datetime.now(UTC)
        else:
            run.status = RunStatus.queued
    db.flush()
    run_ = db.scalar(
        select(MonitoringRun)
        .where(MonitoringRun.status == RunStatus.queued)
        .order_by(MonitoringRun.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if run_ is not None:
        run_.status, run_.started_at = RunStatus.running, datetime.now(UTC)
        run_.attempts += 1
    db.commit()
    return run_


def process_next() -> str | None:
    """Claim and execute one run. Returns its id, or None when the queue is empty."""
    with session_factory()() as db:
        run = claim(db)
        if run is None:
            return None
        run_id = run.id
        try:
            execute(db, run)
            db.commit()
            log.info("run_succeeded", run_id=run_id, health=run.health, n=run.n_predictions)
        except Exception as exc:
            db.rollback()
            log.exception("run_failed", run_id=run_id)
            failed = db.get(MonitoringRun, run_id)
            if failed is not None:
                failed.status = RunStatus.failed
                failed.error = f"{type(exc).__name__}: {exc}"[:2000]
                failed.finished_at = datetime.now(UTC)
                db.commit()
        return run_id


def execute(db: Session, run: MonitoringRun) -> None:
    """Evaluate one window. Everything it writes commits together or not at all."""
    version, cfg = run.version, run.config
    db.execute(delete(FeatureDrift).where(FeatureDrift.run_id == run.id))
    db.execute(delete(Anomaly).where(Anomaly.run_id == run.id))
    w = evaluation.load_window(
        db, version, run.window_start, run.window_end, get_settings().max_run_predictions
    )
    run.n_predictions, run.n_labeled = w.total, int(w.labeled.sum())
    reference = registry.reference_features(version.reference_dataset)

    run.performance = _performance(version, w, cfg)
    drift_cfg = drift.DriftConfig(
        alpha=cfg["alpha"],
        psi_threshold=cfg["psi_threshold"],
        js_threshold=cfg["js_threshold"],
        missing_delta=cfg["missing_delta"],
        min_samples=cfg["min_samples"],
    )
    results, summary = drift.dataset_drift(
        reference, w.features, tabular.kinds(version.reference_dataset.schema), drift_cfg
    )
    summary["rows_evaluated"] = len(w.ids)
    run.data_drift = summary
    db.add_all(
        FeatureDrift(run_id=run.id, feature=f, verdict=r["verdict"], drifted=r["drifted"], result=r)
        for f, r in results.items()
    )
    run.prediction_drift = _prediction_drift(version, w, drift_cfg)
    run.anomaly_summary = _anomalies(db, run, version, w, reference, cfg)

    findings = alerts.evaluate_run(run, alerts.rules_for(db, version.model_id))
    run.findings = findings
    if any(f["severity"] == "critical" for f in findings):
        run.health = Health.critical
    elif findings:
        run.health = Health.warning
    elif w.total < cfg["min_samples"]:
        run.health = Health.insufficient_data
    else:
        run.health = Health.healthy
    for f in findings:
        alerts.raise_alert(db, version, f, run.id)
    run.status, run.finished_at = RunStatus.succeeded, datetime.now(UTC)
    db.flush()


def _performance(
    version: ModelVersion, w: evaluation.Window, cfg: dict[str, Any]
) -> dict[str, Any]:
    n = int(w.labeled.sum())
    out: dict[str, Any] = {
        "labeled": n,
        "predictions": w.total,
        "baseline": evaluation.baseline(version),
        "latency": evaluation.latency_summary(w),
        "primary": None,
        "result": None,
    }
    if n == 0:
        out |= {
            "status": "labels_unavailable",
            "reason": "No ground-truth labels have arrived for this window.",
        }
    elif n < cfg["min_labels"]:
        out |= {
            "status": "insufficient_labels",
            "reason": f"{n} labels in this window; {cfg['min_labels']} required.",
        }
    else:
        out |= {
            "status": "evaluated",
            "reason": None,
            "result": evaluation.evaluate_window(version, w),
            "primary": evaluation.primary_change(version, w),
        }
        if out["primary"] is None:
            out["reason"] = (
                "No baseline comparison: the primary metric needs a target column and predictions "
                "for the reference data."
            )
    return out


def _prediction_drift(
    version: ModelVersion, w: evaluation.Window, cfg: drift.DriftConfig
) -> dict[str, Any]:
    ref = evaluation.reference_scores(version)
    if ref is None:
        return {
            "status": "unavailable",
            "prediction": None,
            "confidence": None,
            "reason": "The reference dataset has no predictions and no artifact can make them.",
        }
    kind = "numeric" if version.model.task_type == TaskType.regression else "categorical"
    results = {
        "prediction": drift.compare(pd.Series(ref.predicted), pd.Series(w.predicted), kind, cfg)
    }
    if ref.confidence is not None and not np.isnan(w.confidence).all():
        results["confidence"] = drift.compare(
            pd.Series(ref.confidence), pd.Series(w.confidence), "numeric", cfg
        )
    drift.finalize(results, cfg)
    ready = results["prediction"]["test"] is not None
    return {
        "status": "evaluated" if ready else "insufficient_data",
        "reason": None if ready else results["prediction"]["test_reason"],
        "reference_source": ref.source,
        "prediction": results["prediction"],
        "confidence": results.get("confidence"),
    }


def _anomalies(
    db: Session,
    run: MonitoringRun,
    version: ModelVersion,
    w: evaluation.Window,
    reference: pd.DataFrame,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    if not len(w.ids):
        return {
            "status": "insufficient_data",
            "count": 0,
            "evaluated": 0,
            "rate": None,
            "by_rule": {},
            "by_feature": {},
            "stored": 0,
        }
    ref = evaluation.reference_scores(version)
    reasons, meta = anomaly.detect(
        reference,
        w.features,
        tabular.kinds(version.reference_dataset.schema),
        anomaly.AnomalyConfig(
            iqr_multiplier=cfg["iqr_multiplier"],
            isolation_forest=cfg["isolation_forest"],
            isolation_quantile=cfg["isolation_quantile"],
            low_confidence=cfg["low_confidence"],
        ),
        predicted=pd.Series(w.predicted),
        ref_predicted=pd.Series(ref.predicted) if ref else None,
        confidence=pd.Series(w.confidence),
        task=version.model.task_type.value,
    )
    by_rule = Counter(rule for r in reasons.values() for rule in {x["rule"] for x in r})
    by_feature = Counter(
        f for r in reasons.values() for f in {x["feature"] for x in r if x["feature"]}
    )
    ranked = sorted(reasons, key=lambda i: (-anomaly.severity_score(reasons[i]), i))
    kept = ranked[: get_settings().max_stored_anomalies]
    db.add_all(
        Anomaly(
            run_id=run.id,
            prediction_pk=int(w.ids[i]),
            reasons=reasons[i],
            score=anomaly.severity_score(reasons[i]),
        )
        for i in kept
    )
    return {
        "status": "evaluated",
        "count": len(reasons),
        "evaluated": len(w.ids),
        "rate": len(reasons) / len(w.ids),
        "by_rule": dict(by_rule.most_common()),
        "by_feature": dict(by_feature.most_common(20)),
        "stored": len(kept),
        **meta,
    }
