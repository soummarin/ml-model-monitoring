"""Turns stored predictions and reference data into metric inputs, and evaluates them."""

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from modelpulse.engines import metrics
from modelpulse.models import ModelVersion, Prediction, TaskType
from modelpulse.services import artifacts, registry, tabular


@dataclass
class Window:
    """Predictions of one version over one period, as aligned arrays."""

    ids: np.ndarray
    prediction_ids: np.ndarray
    times: pd.Series
    features: pd.DataFrame
    predicted: np.ndarray
    actual: np.ndarray  # None / NaN where the label has not arrived
    confidence: np.ndarray
    probabilities: list[dict[str, float] | None]
    latency: np.ndarray
    total: int  # rows in the window before the row cap

    @property
    def labeled(self) -> np.ndarray:
        return ~pd.isna(self.actual)


@dataclass(frozen=True)
class ReferenceScores:
    predicted: np.ndarray
    confidence: np.ndarray | None
    positive: np.ndarray | None
    actual: np.ndarray | None
    source: str  # "artifact" or "column"


def load_window(
    db: Session, version: ModelVersion, start: datetime, end: datetime, limit: int
) -> Window:
    where = (
        Prediction.version_id == version.id,
        Prediction.occurred_at >= start,
        Prediction.occurred_at < end,
    )
    total = db.scalar(select(func.count()).select_from(Prediction).where(*where)) or 0
    cls = version.model.task_type == TaskType.classification
    rows = db.execute(
        select(
            Prediction.id,
            Prediction.prediction_id,
            Prediction.occurred_at,
            Prediction.features,
            Prediction.predicted_label if cls else Prediction.predicted_value,
            Prediction.actual_label if cls else Prediction.actual_value,
            Prediction.confidence,
            Prediction.probabilities,
            Prediction.latency_ms,
        )
        .where(*where)
        .order_by(Prediction.occurred_at.desc(), Prediction.id.desc())
        .limit(limit)
    ).all()[::-1]
    schema = version.reference_dataset.schema
    raw = pd.DataFrame([r[3] for r in rows], columns=list(tabular.kinds(schema)))
    dtype: Any = object if cls else float
    return Window(
        ids=np.array([r[0] for r in rows], dtype=np.int64),
        prediction_ids=np.array([r[1] for r in rows], dtype=object),
        times=pd.Series([r[2] for r in rows], dtype="datetime64[ns, UTC]"),
        features=tabular.typed_features(raw, schema),
        predicted=np.array([r[4] for r in rows], dtype=dtype),
        actual=np.array([r[5] for r in rows], dtype=dtype),
        confidence=np.array([r[6] for r in rows], dtype=float),
        probabilities=[r[7] for r in rows],
        latency=np.array([r[8] for r in rows], dtype=float),
        total=total,
    )


def positive_scores(
    predicted: np.ndarray,
    confidence: np.ndarray,
    probabilities: list[dict[str, float] | None],
    classes: list[str] | None,
    positive: str | None,
) -> tuple[np.ndarray | None, list[str] | None]:
    """Scores for ranking metrics, or None when some row has no usable score."""
    if len(predicted) and all(p is not None for p in probabilities):
        dicts = [p for p in probabilities if p is not None]
        if positive is not None:
            return np.array([p.get(positive, 0.0) for p in dicts]), None
        names = classes or sorted({k for p in dicts for k in p})
        return np.array([[p.get(c, 0.0) for c in names] for p in dicts]), names
    if positive is not None and classes and len(classes) == 2 and not np.isnan(confidence).any():
        # Confidence is the probability of the predicted class, so for two classes the
        # positive-class probability follows from it.
        return np.where(predicted == positive, confidence, 1 - confidence), None
    return None, None


def evaluate_window(
    version: ModelVersion, w: Window, mask: np.ndarray | None = None
) -> dict[str, Any] | None:
    """Metrics over the labeled rows, or None when there are none."""
    m = w.labeled if mask is None else (w.labeled & mask)
    if not m.any():
        return None
    if version.model.task_type == TaskType.regression:
        return metrics.regression(w.actual[m].astype(float), w.predicted[m])
    positive = version.model.config.get("positive_class")
    probs = [p for p, keep in zip(w.probabilities, m, strict=True) if keep]
    s, names = positive_scores(
        w.predicted[m],
        w.confidence[m],
        probs,
        version.reference_dataset.schema["classes"],
        positive,
    )
    return metrics.classification(
        w.actual[m], w.predicted[m], scores=s, score_classes=names, positive_class=positive
    )


@lru_cache(maxsize=32)
def _reference_scores(
    version_id: str, artifact_key: str | None, positive: str | None, _ref: "_VersionRef"
) -> ReferenceScores | None:
    version = _ref.version
    dataset, task = version.reference_dataset, version.model.task_type
    schema, raw = dataset.schema, registry.reference_raw(dataset)
    is_cls = task == TaskType.classification

    def labels(column: str) -> np.ndarray:
        if is_cls:
            return raw[column].map(tabular.label_text).to_numpy(object)
        return tabular.to_number(raw[column])[0].to_numpy(float)

    actual = labels(schema["target"]) if schema["target"] else None
    model = artifacts.model_for(version)
    if model is not None:
        s = artifacts.score(model, registry.reference_features(dataset), task, version.class_labels)
        pos = None
        if s.probabilities is not None and positive in (s.classes or []):
            pos = s.probabilities[:, (s.classes or []).index(str(positive))]
        return ReferenceScores(s.predicted, s.confidence, pos, actual, "artifact")
    if not schema["prediction"]:
        return None
    predicted = labels(schema["prediction"])
    confidence = None
    if schema["confidence"]:
        confidence = tabular.to_number(raw["confidence"])[0].to_numpy()
    pos = None
    if confidence is not None:
        pos, _ = positive_scores(
            predicted, confidence, [None] * len(raw), schema["classes"], positive
        )
    return ReferenceScores(predicted, confidence, pos, actual, "column")


class _VersionRef:
    """Carries the ORM object through the cache without being part of the key."""

    def __init__(self, version: ModelVersion) -> None:
        self.version = version

    def __hash__(self) -> int:
        return 0

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _VersionRef)


def reference_scores(version: ModelVersion) -> ReferenceScores | None:
    """Predictions on the reference data: from the artifact, else the file's own column."""
    key = version.artifact["key"] if version.artifact else None
    return _reference_scores(
        version.id, key, version.model.config.get("positive_class"), _VersionRef(version)
    )


def baseline(version: ModelVersion) -> dict[str, Any] | None:
    """Performance on the reference dataset, which production is compared against."""
    ref = reference_scores(version)
    if ref is None or ref.actual is None:
        return None
    if version.model.task_type == TaskType.regression:
        result = metrics.regression(ref.actual, ref.predicted)
    else:
        result = metrics.classification(
            ref.actual,
            ref.predicted,
            scores=ref.positive,
            positive_class=version.model.config.get("positive_class"),
        )
    return {"metrics": result["metrics"], "rows": len(ref.actual), "source": ref.source}


def primary_change(version: ModelVersion, w: Window) -> dict[str, Any] | None:
    """The primary metric against its baseline, with a bootstrap interval."""
    base = baseline(version)
    m = w.labeled
    name = version.model.config["primary_metric"]
    if base is None or not m.any() or base["metrics"].get(name) is None:
        return None
    positive = version.model.config.get("positive_class")
    s = None
    if version.model.task_type == TaskType.classification:
        probs = [p for p, keep in zip(w.probabilities, m, strict=True) if keep]
        s, _ = positive_scores(
            w.predicted[m],
            w.confidence[m],
            probs,
            version.reference_dataset.schema["classes"],
            positive,
        )
    actual = w.actual[m] if s is not None or w.actual.dtype == object else w.actual[m].astype(float)
    value = metrics.score(name, actual, w.predicted[m], s, positive)
    if value is None:
        return None
    ci = metrics.bootstrap_ci(name, actual, w.predicted[m], s, positive)
    reference = float(base["metrics"][name])
    worse = None
    if ci is not None:
        worse = ci[0] > reference if name in metrics.LOWER_IS_BETTER else ci[1] < reference
    return {
        "metric": name,
        "value": value,
        "baseline": reference,
        "degradation": metrics.degradation(name, value, reference),
        "ci95": list(ci) if ci else None,
        "outside_noise": worse,
    }


def latency_summary(w: Window) -> dict[str, Any] | None:
    x = w.latency[~np.isnan(w.latency)]
    if not len(x):
        return None
    q = np.quantile(x, [0.5, 0.95, 0.99])
    return {
        "count": len(x),
        "mean": float(x.mean()),
        "p50": float(q[0]),
        "p95": float(q[1]),
        "p99": float(q[2]),
    }


def trend(version: ModelVersion, w: Window, bucket: str, min_labels: int) -> list[dict[str, Any]]:
    """Metrics per calendar bucket (UTC). Buckets with too few labels carry counts only."""
    if not len(w.ids):
        return []
    freq = {"hour": "h", "day": "D", "week": "W-SUN"}[bucket]
    naive = w.times.dt.tz_localize(None)
    starts = naive.dt.to_period(freq).dt.start_time
    out = []
    for start in sorted(starts.unique()):
        mask = (starts == start).to_numpy()
        n_labeled = int((mask & w.labeled).sum())
        result = evaluate_window(version, w, mask) if n_labeled >= min_labels else None
        out.append(
            {
                "start": pd.Timestamp(start).tz_localize("UTC").isoformat(),
                "predictions": int(mask.sum()),
                "labeled": n_labeled,
                "metrics": result["metrics"] if result else None,
            }
        )
    return out
