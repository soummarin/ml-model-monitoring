"""Side-by-side comparison of two versions of one model over the same period."""

from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from modelpulse.config import get_settings
from modelpulse.engines import metrics, stats
from modelpulse.errors import Invalid
from modelpulse.models import ModelVersion, MonitoringRun, RunStatus, TaskType
from modelpulse.services import evaluation, explainability


def latest_run(db: Session, version_id: str) -> MonitoringRun | None:
    return db.scalar(
        select(MonitoringRun)
        .where(MonitoringRun.version_id == version_id, MonitoringRun.status == RunStatus.succeeded)
        .order_by(MonitoringRun.window_end.desc(), MonitoringRun.created_at.desc())
        .limit(1)
    )


def _side(db: Session, v: ModelVersion, w: evaluation.Window) -> dict[str, Any]:
    run = latest_run(db, v.id)
    result = evaluation.evaluate_window(v, w)
    return {
        "version_id": v.id,
        "version": v.version,
        "algorithm": v.algorithm,
        "framework": v.framework,
        "predictions": w.total,
        "labeled": int(w.labeled.sum()),
        "metrics": result["metrics"] if result else None,
        "baseline": evaluation.baseline(v),
        "latency": evaluation.latency_summary(w),
        "drift": {
            "run_id": run.id,
            "window_end": run.window_end.isoformat(),
            "share": (run.data_drift or {}).get("share"),
            "drifted": (run.data_drift or {}).get("drifted"),
            "top_features": (run.data_drift or {}).get("top_features"),
            "prediction_effect": ((run.prediction_drift or {}).get("prediction") or {}).get(
                "effect"
            ),
            "anomaly_rate": (run.anomaly_summary or {}).get("rate"),
        }
        if run
        else None,
        "importance": explainability.global_importance(db, v),
    }


def _paired(a: ModelVersion, wa: evaluation.Window, wb: evaluation.Window) -> dict[str, Any] | None:
    """Difference on requests that both versions scored, which removes traffic-mix effects."""
    ia = pd.Series(np.arange(len(wa.ids)), index=wa.prediction_ids)[wa.labeled]
    ib = pd.Series(np.arange(len(wb.ids)), index=wb.prediction_ids)[wb.labeled]
    common = ia.index.intersection(ib.index)
    if len(common) < 20:
        return None
    pa, pb = ia[common].to_numpy(), ib[common].to_numpy()
    regression = a.model.task_type == TaskType.regression
    name = a.model.config["primary_metric"]
    if name == "roc_auc":
        name = "f1"
    positive = a.model.config.get("positive_class")
    actual = wa.actual[pa].astype(float) if regression else wa.actual[pa]
    ya, yb = wa.predicted[pa], wb.predicted[pb]
    rng = np.random.default_rng(0)
    diffs = []
    for _ in range(300):
        i = rng.integers(0, len(common), len(common))
        sa = metrics.score(name, actual[i], ya[i], None, positive)
        sb = metrics.score(name, actual[i], yb[i], None, positive)
        if sa is not None and sb is not None:
            diffs.append(sb - sa)
    va = metrics.score(name, actual, ya, None, positive)
    vb = metrics.score(name, actual, yb, None, positive)
    if va is None or vb is None or not diffs:
        return None
    lo, hi = np.quantile(diffs, [0.025, 0.975])
    return {
        "metric": name,
        "lower_is_better": name in metrics.LOWER_IS_BETTER,
        "rows": len(common),
        "a": va,
        "b": vb,
        "difference": vb - va,
        "ci95": [float(lo), float(hi)],
        "conclusive": bool(lo > 0 or hi < 0),
        "agreement": None if regression else float((ya == yb).mean()),
    }


def compare(
    db: Session, a: ModelVersion, b: ModelVersion, start: datetime, end: datetime
) -> dict[str, Any]:
    if a.model_id != b.model_id:
        raise Invalid("Both versions must belong to the same model.")
    if a.id == b.id:
        raise Invalid("Choose two different versions.")
    limit = get_settings().max_run_predictions
    wa = evaluation.load_window(db, a, start, end, limit)
    wb = evaluation.load_window(db, b, start, end, limit)
    distribution: dict[str, Any] | None = None
    if len(wa.ids) and len(wb.ids):
        if a.model.task_type == TaskType.regression:
            h = stats.shared_histogram(wa.predicted, wb.predicted)
            distribution = {
                "kind": "numeric",
                "edges": h["edges"],
                "a": h["reference"],
                "b": h["current"],
            }
        else:
            labels = sorted({*wa.predicted.tolist(), *wb.predicted.tolist()})
            distribution = {
                "kind": "categorical",
                "labels": labels,
                "a": [float((wa.predicted == c).mean()) for c in labels],
                "b": [float((wb.predicted == c).mean()) for c in labels],
            }
    return {
        "model_id": a.model_id,
        "task_type": a.model.task_type.value,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "a": _side(db, a, wa),
        "b": _side(db, b, wb),
        "paired": _paired(a, wa, wb),
        "prediction_distribution": distribution,
    }
