"""Row-level anomaly detection. Every flagged row carries the reasons it was flagged."""

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

MAX_CATEGORIES = 30


@dataclass(frozen=True)
class AnomalyConfig:
    iqr_multiplier: float = 3.0
    isolation_forest: bool = True
    isolation_quantile: float = 0.995
    low_confidence: float | None = None


def fences(ref: np.ndarray, k: float) -> tuple[float, float]:
    """Tukey fences, widened to the observed reference range.

    A skewed feature legitimately exceeds its fences, so a value already seen in the reference
    data is never an outlier.
    """
    q1, q3 = np.quantile(ref, [0.25, 0.75])
    iqr = q3 - q1
    return float(min(q1 - k * iqr, ref.min())), float(max(q3 + k * iqr, ref.max()))


class _Encoder:
    """Numeric matrix for the forest: medians for gaps, one column per known category."""

    def __init__(self, ref: pd.DataFrame, kinds: dict[str, str]) -> None:
        self.kinds = kinds
        self.fill: dict[str, Any] = {}
        self.cats: dict[str, list[str]] = {}
        for f, kind in kinds.items():
            col = ref[f].dropna()
            if kind == "numeric":
                self.fill[f] = float(col.median()) if len(col) else 0.0
            else:
                counts = col.astype(str).value_counts()
                self.cats[f] = list(counts.index[:MAX_CATEGORIES])
                self.fill[f] = self.cats[f][0] if self.cats[f] else ""

    def __call__(self, df: pd.DataFrame) -> np.ndarray:
        cols = []
        for f, kind in self.kinds.items():
            if kind == "numeric":
                cols.append(df[f].astype(float).fillna(self.fill[f]).to_numpy())
            else:
                values = df[f].astype(object).where(df[f].notna(), self.fill[f]).astype(str)
                cols.extend((values == c).to_numpy(float) for c in self.cats[f])
        return np.column_stack(cols)


def _isolation(
    ref: pd.DataFrame, cur: pd.DataFrame, kinds: dict[str, str], config: AnomalyConfig
) -> tuple[dict[int, dict[str, Any]], float]:
    enc = _Encoder(ref, kinds)
    x_ref = enc(ref)
    forest = IsolationForest(n_estimators=100, random_state=0).fit(x_ref)
    cutoff = float(np.quantile(-forest.score_samples(x_ref), config.isolation_quantile))
    scores = -forest.score_samples(enc(cur))
    flagged = np.flatnonzero(scores > cutoff)
    if not len(flagged):
        return {}, cutoff

    # Attribution by ablation: reset one feature to its typical value and see how far the
    # score falls. This explains the actual forest rather than guessing from raw values.
    rows = cur.iloc[flagged]
    drops = {}
    for f in kinds:
        reset = rows.copy()
        reset[f] = enc.fill[f]
        drops[f] = scores[flagged] + forest.score_samples(enc(reset))
    names = list(kinds)
    matrix = np.column_stack([drops[f] for f in names])
    out = {}
    for j, i in enumerate(flagged.tolist()):
        top = [k for k in np.argsort(-matrix[j])[:3] if matrix[j, k] > 0]
        contributors = [
            {
                "feature": names[k],
                "value": _plain(rows.iloc[j][names[k]]),
                "score_drop": float(matrix[j, k]),
            }
            for k in top
        ]
        listed = ", ".join(c["feature"] for c in contributors) or "no single feature"
        out[i] = {
            "rule": "isolation_forest",
            "feature": None,
            "value": float(scores[i]),
            "limit": cutoff,
            "contributors": contributors,
            "message": f"Unusual combination of values, driven mostly by {listed}.",
        }
    return out, cutoff


def _plain(v: Any) -> Any:
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA:
        return None
    return v.item() if isinstance(v, np.generic) else v


def detect(
    ref: pd.DataFrame,
    cur: pd.DataFrame,
    kinds: dict[str, str],
    config: AnomalyConfig,
    *,
    predicted: pd.Series,
    ref_predicted: pd.Series | None,
    confidence: pd.Series | None,
    task: str,
) -> tuple[dict[int, list[dict[str, Any]]], dict[str, Any]]:
    """Return {row position: reasons} and summary metadata."""
    reasons: dict[int, list[dict[str, Any]]] = {}

    def flag(i: Any, reason: dict[str, Any]) -> None:
        reasons.setdefault(int(i), []).append(reason)

    def outside(values: pd.Series, base: pd.Series, rule: str, feature: str | None) -> None:
        clean = base.dropna().to_numpy(float)
        if len(clean) < 20:
            return
        lo, hi = fences(clean, config.iqr_multiplier)
        x = values.to_numpy(float)
        for i in np.flatnonzero((x < lo) | (x > hi)).tolist():
            side, limit = ("below", lo) if x[i] < lo else ("above", hi)
            flag(
                i,
                {
                    "rule": rule,
                    "feature": feature,
                    "value": float(x[i]),
                    "limit": limit,
                    "message": f"{feature or 'Prediction'} is {x[i]:.4g}, {side} the reference "
                    f"limit of {limit:.4g}.",
                },
            )

    for f, kind in kinds.items():
        if len(ref) and not ref[f].isna().any():
            for i in np.flatnonzero(cur[f].isna().to_numpy()).tolist():
                flag(
                    i,
                    {
                        "rule": "unexpected_missing",
                        "feature": f,
                        "value": None,
                        "limit": None,
                        "message": f"{f} is missing but is never missing in the reference data.",
                    },
                )
        if kind == "numeric":
            outside(cur[f], ref[f], "out_of_range", f)
        else:
            known = set(ref[f].dropna().astype(str))
            values = cur[f]
            unseen = values.notna() & ~values.astype(str).isin(known)
            for i in np.flatnonzero(unseen.to_numpy()).tolist():
                v = str(values.iloc[i])
                flag(
                    i,
                    {
                        "rule": "unseen_category",
                        "feature": f,
                        "value": v,
                        "limit": None,
                        "message": f"{f} has the value '{v}', which is not in the reference data.",
                    },
                )

    if ref_predicted is not None:
        if task == "regression":
            outside(predicted, ref_predicted, "unusual_prediction", None)
        else:
            known = set(ref_predicted.dropna().astype(str))
            for i in np.flatnonzero(~predicted.astype(str).isin(known).to_numpy()).tolist():
                v = str(predicted.iloc[i])
                flag(
                    i,
                    {
                        "rule": "unusual_prediction",
                        "feature": None,
                        "value": v,
                        "limit": None,
                        "message": f"Predicted class '{v}' never occurs in the reference data.",
                    },
                )
    if config.low_confidence is not None and confidence is not None:
        x = confidence.to_numpy(float)
        for i in np.flatnonzero(x < config.low_confidence).tolist():
            flag(
                i,
                {
                    "rule": "low_confidence",
                    "feature": None,
                    "value": float(x[i]),
                    "limit": config.low_confidence,
                    "message": f"Confidence is {x[i]:.3f}, below {config.low_confidence:.3f}.",
                },
            )

    meta: dict[str, Any] = {"isolation_forest": None}
    if config.isolation_forest and len(ref) >= 100:
        found, cutoff = _isolation(ref, cur, kinds, config)
        for i, reason in found.items():
            flag(i, reason)
        meta["isolation_forest"] = {"cutoff": cutoff, "flagged": len(found)}
    elif config.isolation_forest:
        meta["isolation_forest"] = {"skipped": "Fewer than 100 reference rows."}
    return reasons, meta


def severity_score(reasons: list[dict[str, Any]]) -> float:
    """Orders anomalies for triage by how many reasons fired. Not a probability."""
    return float(len(reasons))
