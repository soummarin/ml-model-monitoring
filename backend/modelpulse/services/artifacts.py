"""Model artifact validation, loading and scoring.

Pickle and joblib files are refused: loading one executes arbitrary code. Accepted formats are
skops (scikit-learn, checked against a type allow-list) and native XGBoost JSON/UBJSON.
"""

import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.base import BaseEstimator
from sklearn.tree._tree import Tree
from skops import io as sio

from modelpulse.config import get_settings
from modelpulse.errors import Invalid
from modelpulse.models import ModelVersion, TaskType
from modelpulse.services import storage
from modelpulse.services.tabular import kinds, label_text

FORMATS = {"skops": "skops", "json": "xgboost", "ubj": "xgboost"}
# Types skops does not trust by default but which are inert parts of supported estimators.
TRUSTED_EXTRA = frozenset(
    {
        "numpy.dtype",
        "sklearn.compose._column_transformer._RemainderColsList",
        "sklearn.tree._tree.Tree",  # only after _check_trees
        "xgboost.core.Booster",
        "xgboost.sklearn.XGBClassifier",
        "xgboost.sklearn.XGBRegressor",
    }
)


@dataclass
class Scored:
    predicted: np.ndarray  # text labels or floats
    confidence: np.ndarray | None
    probabilities: np.ndarray | None
    classes: list[str] | None


def _check_trees(root: Any) -> None:
    """Reject trees whose node indices could send prediction out of bounds or into a loop.

    scikit-learn checks the array types when it restores a tree, but not the indices, and its
    compiled traversal trusts them. Builders always append children after their parent.
    """
    pending, seen = [root], set()
    while pending:
        obj = pending.pop()
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, Tree):
            left, right, feature = obj.children_left, obj.children_right, obj.feature
            n, inner = obj.node_count, left != -1
            order = np.arange(len(left))
            ok = (
                0 < n == len(left)
                and np.array_equal(inner, right != -1)
                and (left[inner] > order[inner]).all()
                and (right[inner] > order[inner]).all()
                and (left[inner] < n).all()
                and (right[inner] < n).all()
                and ((feature[inner] >= 0) & (feature[inner] < obj.n_features)).all()
            )
            if not ok:
                raise Invalid("The artifact contains a decision tree with invalid node indices.")
        elif isinstance(obj, dict):
            pending.extend(obj.values())
        elif isinstance(obj, list | tuple) or (isinstance(obj, np.ndarray) and obj.dtype == object):
            pending.extend(obj.ravel() if isinstance(obj, np.ndarray) else obj)
        elif isinstance(obj, BaseEstimator):
            pending.extend(vars(obj).values())


def load(path: Path, fmt: str, task: TaskType) -> Any:
    if fmt == "skops":
        limit = 10 * get_settings().max_artifact_mb << 20
        try:
            with zipfile.ZipFile(path) as z:
                if sum(i.file_size for i in z.infolist()) > limit:
                    raise Invalid("The artifact expands to an unreasonable size.")
            untrusted = set(sio.get_untrusted_types(file=path))
        except Invalid:
            raise
        except Exception as exc:
            raise Invalid("The file is not a valid skops artifact.") from exc
        blocked = sorted(untrusted - TRUSTED_EXTRA)
        if blocked:
            raise Invalid(
                f"The artifact contains types that are not trusted: {', '.join(blocked)}."
            )
        try:
            model = sio.load(path, trusted=sorted(untrusted))
        except Exception as exc:
            raise Invalid(f"The artifact could not be loaded: {exc}") from exc
        if not isinstance(model, BaseEstimator) or not hasattr(model, "predict"):
            raise Invalid("The artifact is not a scikit-learn estimator with a predict method.")
        _check_trees(model)
        return model
    model = xgb.XGBClassifier() if task == TaskType.classification else xgb.XGBRegressor()
    try:
        model.load_model(path)
    except Exception as exc:
        raise Invalid(f"The file is not a valid XGBoost {task.value} model.") from exc
    return model


@lru_cache(maxsize=16)
def _cached(key: str, fmt: str, task: TaskType) -> Any:
    return load(storage.open_path(key), fmt, task)


def model_for(version: ModelVersion) -> Any | None:
    """The version's fitted estimator, or None when no artifact was uploaded."""
    a = version.artifact
    return _cached(a["key"], a["format"], version.model.task_type) if a else None


def classes_of(model: Any, class_labels: list[str] | None) -> list[str] | None:
    if class_labels:
        return list(class_labels)
    own = getattr(model, "classes_", None)
    return [label_text(c) for c in own] if own is not None else None


def score(
    model: Any, features: pd.DataFrame, task: TaskType, class_labels: list[str] | None
) -> Scored:
    x: Any = features
    if isinstance(model, xgb.XGBModel):
        x = features.to_numpy(float)
    if task == TaskType.regression:
        return Scored(np.asarray(model.predict(x), float).ravel(), None, None, None)
    classes = classes_of(model, class_labels)
    if hasattr(model, "predict_proba"):
        proba = np.asarray(model.predict_proba(x), float)
        if classes is None or proba.shape[1] != len(classes):
            raise Invalid("class_labels does not match the number of classes in the artifact.")
        best = proba.argmax(axis=1)
        return Scored(
            np.array(classes, object)[best], proba[np.arange(len(best)), best], proba, classes
        )
    return Scored(np.array([label_text(v) for v in model.predict(x)], object), None, None, classes)


def validate(path: Path, fmt: str, version: ModelVersion, reference: pd.DataFrame) -> str:
    """Load the artifact and score real reference rows. Returns the estimator description."""
    task = version.model.task_type
    model = load(path, fmt, task)
    schema = version.reference_dataset.schema
    if isinstance(model, xgb.XGBModel) and "categorical" in kinds(schema).values():
        raise Invalid(
            "A native XGBoost file has no preprocessing, but this schema has categorical "
            "features. Upload the full scikit-learn pipeline as a skops file."
        )
    try:
        scored = score(model, reference.head(20), task, version.class_labels)
    except Invalid:
        raise
    except Exception as exc:
        raise Invalid(f"The model could not score rows from the reference dataset: {exc}") from exc
    if task == TaskType.classification and schema["classes"] and scored.classes:
        extra = sorted(set(scored.classes) - set(schema["classes"]))
        if extra:
            raise Invalid(
                f"The model's classes ({', '.join(scored.classes)}) do not match the target "
                f"classes ({', '.join(schema['classes'])}). For native XGBoost files, set "
                "class_labels on the version."
            )
    final = model.steps[-1][1] if hasattr(model, "steps") else model
    prefix = "Pipeline / " if hasattr(model, "steps") else ""
    return prefix + type(final).__name__
