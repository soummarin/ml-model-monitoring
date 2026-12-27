"""SHAP explanations computed from the stored model artifact.

One-hot columns are summed back into the feature they came from. SHAP values are additive, so
the grouped value is exactly that feature's contribution.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import shap
import xgboost as xgb
from sklearn.base import OneToOneFeatureMixin
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import (
    ExtraTreesClassifier,
    ExtraTreesRegressor,
    GradientBoostingClassifier,
    GradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet, Lasso, LinearRegression, LogisticRegression, Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor


class UnsupportedModel(Exception):
    """The model cannot be explained exactly; the message says why."""


_LINEAR = (LinearRegression, Ridge, Lasso, ElasticNet, LogisticRegression)
_PROBABILITY_TREES = (RandomForestClassifier, ExtraTreesClassifier, DecisionTreeClassifier)
_TREES = (
    *_PROBABILITY_TREES,
    RandomForestRegressor,
    ExtraTreesRegressor,
    DecisionTreeRegressor,
    GradientBoostingClassifier,
    GradientBoostingRegressor,
    xgb.XGBClassifier,
    xgb.XGBRegressor,
)
GLOBAL_SAMPLE = 500
BACKGROUND_SAMPLE = 200


@dataclass
class Explanation:
    features: list[str]
    values: np.ndarray  # (rows, features, outputs)
    base: np.ndarray  # (outputs,)
    output: str  # unit of the contributions
    explainer: str
    max_additivity_error: float


def _groups(step: Any, n_in: int) -> list[int]:
    """For each output column of a fitted transformer, the index of the input it came from."""
    if isinstance(step, Pipeline):
        mapping = list(range(n_in))
        for _, s in step.steps:
            if s is None or s == "passthrough":
                continue
            inner = _groups(s, len(mapping))
            mapping = [mapping[i] for i in inner]
        return mapping
    if isinstance(step, ColumnTransformer):
        out: list[int] = []
        columns = list(step.feature_names_in_)
        for name, trans, cols in step.transformers_:
            span = step.output_indices_[name]
            width = span.stop - span.start
            if width == 0:
                continue
            if isinstance(cols, str | int):
                cols = [cols]
            idx = [columns.index(c) if isinstance(c, str) else int(c) for c in cols]
            local = list(range(len(idx))) if isinstance(trans, str) else _groups(trans, len(idx))
            if len(local) != width:
                raise UnsupportedModel(f"Cannot trace the outputs of transformer '{name}'.")
            out.extend(idx[i] for i in local)
        return out
    if isinstance(step, OneHotEncoder):
        if getattr(step, "_infrequent_enabled", False):
            raise UnsupportedModel("One-hot encoding with grouped rare categories is unsupported.")
        dropped = step.drop_idx_
        return [
            i
            for i, cats in enumerate(step.categories_)
            for _ in range(len(cats) - int(dropped is not None and dropped[i] is not None))
        ]
    # Matching the column count is not enough: PCA can keep the width while mixing every input.
    one_to_one = isinstance(step, OneToOneFeatureMixin) or (
        isinstance(step, SimpleImputer) and len(step.get_feature_names_out()) == n_in
    )
    if not one_to_one:
        raise UnsupportedModel(
            f"{type(step).__name__} mixes or drops input columns, so contributions cannot be "
            "assigned to the original features."
        )
    return list(range(n_in))


def _dense(x: Any) -> np.ndarray:
    return np.asarray(x.todense() if hasattr(x, "todense") else x, dtype=float)


def _raw_output(est: Any, x: np.ndarray, probability: bool) -> np.ndarray:
    if isinstance(est, xgb.XGBModel):
        raw = est.predict(x, output_margin=True)
    elif probability:
        raw = est.predict_proba(x)
    elif hasattr(est, "decision_function"):
        raw = est.decision_function(x)
    else:
        raw = est.predict(x)
    raw = np.asarray(raw, dtype=float)
    return raw.reshape(len(x), -1)


def explain(model: Any, rows: pd.DataFrame, background: pd.DataFrame) -> Explanation:
    """Explain ``rows``. Raises UnsupportedModel for models SHAP cannot explain exactly."""
    features = list(rows.columns)
    if isinstance(model, Pipeline):
        est, pre = model.steps[-1][1], model[:-1]
        x, bg = _dense(pre.transform(rows)), _dense(pre.transform(background))
        groups = _groups(pre, len(features))
        if len(groups) != x.shape[1]:
            raise UnsupportedModel("Cannot trace the preprocessing outputs to input features.")
    else:
        est = model
        x, bg = rows.to_numpy(float), background.to_numpy(float)
        groups = list(range(len(features)))

    probability = isinstance(est, _PROBABILITY_TREES)
    if isinstance(est, _TREES):
        explainer, name = shap.TreeExplainer(est), "TreeExplainer"
        sv = explainer.shap_values(x, check_additivity=False)
    elif isinstance(est, _LINEAR):
        explainer, name = shap.LinearExplainer(est, bg), "LinearExplainer"
        sv = explainer.shap_values(x)
    else:
        raise UnsupportedModel(
            f"{type(est).__name__} has no exact SHAP explainer here. Supported: scikit-learn "
            "linear models, trees, forests and GradientBoosting, and XGBoost."
        )
    values = np.asarray(sv, dtype=float)
    if values.ndim == 2:
        values = values[:, :, None]
    base = np.atleast_1d(np.asarray(explainer.expected_value, dtype=float)).ravel()

    raw = _raw_output(est, x, probability)
    if raw.shape[1] != values.shape[2] or len(base) != values.shape[2]:
        raise UnsupportedModel("The explainer output does not line up with the model output.")
    # Contributions must reconstruct what the model actually returned.
    error = float(np.max(np.abs(values.sum(axis=1) + base - raw)))
    if error > 1e-2 * max(1.0, float(np.abs(raw).max())):
        raise UnsupportedModel(
            f"SHAP values do not reproduce the model output (error {error:.3g})."
        )

    grouped = np.zeros((len(x), len(features), values.shape[2]))
    for j, g in enumerate(groups):
        grouped[:, g, :] += values[:, j, :]
    if isinstance(est, LogisticRegression) or (hasattr(est, "classes_") and not probability):
        output = "log-odds"
    else:
        output = "probability" if probability else "predicted value"
    return Explanation(features, grouped, base, output, name, error)


def global_importance(model: Any, reference: pd.DataFrame) -> dict[str, Any]:
    rows = reference.sample(min(GLOBAL_SAMPLE, len(reference)), random_state=0)
    bg = reference.sample(min(BACKGROUND_SAMPLE, len(reference)), random_state=1)
    ex = explain(model, rows, bg)
    importance = np.abs(ex.values).mean(axis=(0, 2))
    signed = ex.values.mean(axis=0)
    total = float(importance.sum()) or 1.0
    return {
        "explainer": ex.explainer,
        "output": ex.output,
        "rows": len(rows),
        "max_additivity_error": ex.max_additivity_error,
        "features": [
            {
                "feature": ex.features[i],
                "importance": float(importance[i]),
                "share": float(importance[i] / total),
                "mean_contribution": float(signed[i, 0]) if signed.shape[1] == 1 else None,
            }
            for i in np.argsort(-importance)
        ],
    }


def local_explanation(
    model: Any,
    row: pd.DataFrame,
    background: pd.DataFrame,
    classes: list[str] | None,
    predicted: str | None,
) -> dict[str, Any]:
    ex = explain(model, row, background)
    n_out = ex.values.shape[2]
    out_idx, explained = 0, None
    if classes:
        # A single output always describes the second class of a binary model.
        explained = classes[1] if n_out == 1 else predicted
        if n_out > 1:
            out_idx = classes.index(predicted) if predicted in classes else n_out - 1
            explained = classes[out_idx]
    values = ex.values[0, :, out_idx]
    base = float(ex.base[out_idx])
    return {
        "explainer": ex.explainer,
        "output": ex.output,
        "explained_class": explained,
        "base_value": base,
        "model_output": base + float(values.sum()),
        "max_additivity_error": ex.max_additivity_error,
        "contributions": [
            {"feature": ex.features[i], "contribution": float(values[i])}
            for i in np.argsort(-np.abs(values))
        ],
    }
