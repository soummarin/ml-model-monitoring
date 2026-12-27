"""Performance metrics for classification and regression, with bootstrap uncertainty."""

from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn import metrics as skm
from sklearn.preprocessing import label_binarize

from modelpulse.engines import stats

LOWER_IS_BETTER = {"mae", "mse", "rmse"}
CLASSIFICATION_METRICS = ("accuracy", "precision", "recall", "f1", "roc_auc")
REGRESSION_METRICS = ("mae", "mse", "rmse", "r2")
METRIC_NAMES = {
    "accuracy": "Accuracy",
    "precision": "Precision",
    "recall": "Recall",
    "f1": "F1",
    "roc_auc": "ROC AUC",
    "mae": "MAE",
    "mse": "MSE",
    "rmse": "RMSE",
    "r2": "R²",
}


def _thin(*arrays: NDArray[Any], points: int = 101) -> list[list[float]]:
    n = len(arrays[0])
    idx = np.unique(np.linspace(0, n - 1, min(n, points)).astype(int))
    return [[float(a[i]) for a in arrays] for i in idx]


def classification(
    actual: NDArray[Any],
    predicted: NDArray[Any],
    *,
    scores: NDArray[Any] | None = None,
    score_classes: list[str] | None = None,
    positive_class: str | None = None,
) -> dict[str, Any]:
    """``scores`` is (n,) for the positive class, or (n, k) aligned with ``score_classes``.

    With a positive class, precision, recall and F1 describe that class. Otherwise they are
    macro averages, so rare classes count as much as common ones.
    """
    labels = sorted({*actual.tolist(), *predicted.tolist()})
    if positive_class is not None:
        average, kw = "binary", {"labels": [positive_class], "average": "macro"}
    else:
        average, kw = "macro", {"labels": labels, "average": "macro"}
    p, r, f, _ = skm.precision_recall_fscore_support(actual, predicted, zero_division=0, **kw)
    cp, cr, cf, cs = skm.precision_recall_fscore_support(
        actual, predicted, labels=labels, average=None, zero_division=0
    )
    out: dict[str, Any] = {
        "average": average,
        "positive_class": positive_class,
        "metrics": {
            "accuracy": float(skm.accuracy_score(actual, predicted)),
            "precision": float(p),
            "recall": float(r),
            "f1": float(f),
            "roc_auc": None,
        },
        "notes": {},
        "confusion_matrix": {
            "labels": labels,
            "matrix": skm.confusion_matrix(actual, predicted, labels=labels).tolist(),
        },
        "per_class": [
            {
                "label": lab,
                "precision": float(cp[i]),
                "recall": float(cr[i]),
                "f1": float(cf[i]),
                "support": int(cs[i]),
            }
            for i, lab in enumerate(labels)
        ],
    }
    if scores is None:
        out["notes"]["roc_auc"] = "Needs a confidence or class probabilities on every labeled row."
    elif len(set(actual.tolist())) < 2:
        out["notes"]["roc_auc"] = "Undefined: only one class is present in the labels."
    elif scores.ndim == 1:
        y = (actual == positive_class).astype(int)
        out["metrics"]["roc_auc"] = float(skm.roc_auc_score(y, scores))
        fpr, tpr, _ = skm.roc_curve(y, scores)
        prec, rec, _ = skm.precision_recall_curve(y, scores)
        out["roc_curve"] = _thin(fpr, tpr)
        out["pr_curve"] = _thin(rec[::-1], prec[::-1])
        out["average_precision"] = float(skm.average_precision_score(y, scores))
        out["positive_rate"] = float(y.mean())
    else:
        classes = score_classes or []
        y_bin = label_binarize(actual, classes=classes)
        present = [i for i in range(len(classes)) if 0 < y_bin[:, i].sum() < len(y_bin)]
        if set(actual.tolist()) <= set(classes) and present:
            out["metrics"]["roc_auc"] = float(
                np.mean([skm.roc_auc_score(y_bin[:, i], scores[:, i]) for i in present])
            )
            out["notes"]["roc_auc"] = "One-vs-rest, averaged over the classes present."
        else:
            out["notes"]["roc_auc"] = "Undefined: a label has no matching probability column."
    return out


def regression(actual: NDArray[Any], predicted: NDArray[Any]) -> dict[str, Any]:
    residual = actual - predicted
    mse = float(np.mean(residual**2))
    r2_ok = len(actual) >= 2 and float(np.var(actual)) > 0
    out: dict[str, Any] = {
        "metrics": {
            "mae": float(np.mean(np.abs(residual))),
            "mse": mse,
            "rmse": float(np.sqrt(mse)),
            "r2": float(skm.r2_score(actual, predicted)) if r2_ok else None,
        },
        "notes": {} if r2_ok else {"r2": "Undefined: the labels have no variance."},
        "residuals": {
            "definition": "actual - predicted",
            "summary": stats.summary(residual),
            "bias": float(residual.mean()),
        },
    }
    counts, edges = np.histogram(residual, bins=20)
    out["residuals"]["histogram"] = {"edges": edges.tolist(), "counts": counts.tolist()}
    idx = np.linspace(0, len(actual) - 1, min(400, len(actual))).astype(int)
    out["residuals"]["sample"] = [[float(predicted[i]), float(residual[i])] for i in idx]
    return out


def score(
    name: str,
    actual: NDArray[Any],
    predicted: NDArray[Any],
    scores: NDArray[Any] | None,
    positive_class: str | None,
) -> float | None:
    """One metric, written with array operations so bootstrapping stays fast."""
    if name in REGRESSION_METRICS:
        e = actual - predicted
        if name == "mae":
            return float(np.abs(e).mean())
        mse = float((e**2).mean())
        if name == "r2":
            var = float(actual.var())
            return 1 - mse / var if var > 0 else None
        return mse if name == "mse" else float(np.sqrt(mse))
    if name == "accuracy":
        return float((actual == predicted).mean())
    if name == "roc_auc":
        if scores is None or scores.ndim != 1:
            return None
        y = actual == positive_class
        n1, n0 = int(y.sum()), int((~y).sum())
        if not n1 or not n0:
            return None
        from scipy.stats import rankdata

        return float((rankdata(scores)[y].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))
    classes = [positive_class] if positive_class is not None else np.unique([*actual, *predicted])
    values = []
    for c in classes:
        a, p = actual == c, predicted == c
        tp = float((a & p).sum())
        prec, rec = tp / max(1, p.sum()), tp / max(1, a.sum())
        values.append(
            {
                "precision": prec,
                "recall": rec,
                "f1": 2 * prec * rec / (prec + rec) if prec + rec else 0.0,
            }[name]
        )
    return float(np.mean(values))


def bootstrap_ci(
    name: str,
    actual: NDArray[Any],
    predicted: NDArray[Any],
    scores: NDArray[Any] | None = None,
    positive_class: str | None = None,
    *,
    resamples: int = 300,
    seed: int = 0,
) -> tuple[float, float] | None:
    """95% percentile interval. The fixed seed makes a run reproducible."""
    rng = np.random.default_rng(seed)
    n = len(actual)
    values = []
    for _ in range(resamples):
        i = rng.integers(0, n, n)
        s = score(
            name, actual[i], predicted[i], None if scores is None else scores[i], positive_class
        )
        if s is not None:
            values.append(s)
    if len(values) < resamples / 2:
        return None
    lo, hi = np.quantile(values, [0.025, 0.975])
    return float(lo), float(hi)


def degradation(name: str, value: float, baseline: float) -> float:
    """Relative worsening against the baseline; positive always means worse."""
    change = (value - baseline) / max(abs(baseline), 1e-12)
    return change if name in LOWER_IS_BETTER else -change
