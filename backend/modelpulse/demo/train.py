"""Trains the demo models. Everything is seeded, so results are reproducible."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import sklearn
import xgboost as xgb
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from skops import io as sio

from modelpulse.demo import data
from modelpulse.engines import metrics

SEED = 42


@dataclass
class Trained:
    version: str
    model: Any
    artifact: Path
    meta: dict[str, Any]  # registration fields


@dataclass
class UseCase:
    reference: pd.DataFrame  # held out from training, with the target
    pools: dict[str, pd.DataFrame]  # production rows by origin, with the target
    target: str
    versions: list[Trained]


def _object_categories(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if not pd.api.types.is_float_dtype(out[c]):
            out[c] = out[c].astype(object)
    return out


def churn(cache: Path, out: Path) -> UseCase:
    """Classification. v1 logistic regression, v2 gradient boosting, both full pipelines."""
    df = _object_categories(data.load_churn(data.fetch(data.TELCO, cache)))
    train, rest = train_test_split(df, test_size=0.5, random_state=SEED, stratify=df["Churn"])
    reference, production = train_test_split(
        rest, test_size=0.6, random_state=SEED, stratify=rest["Churn"]
    )
    x = train.drop(columns="Churn")
    categorical = [c for c in x.columns if c not in data.CHURN_NUMERIC]

    def pipeline(estimator: Any) -> Pipeline:
        return Pipeline([
            ("prepare", ColumnTransformer([
                ("num", Pipeline([("impute", SimpleImputer(strategy="median")),
                                  ("scale", StandardScaler())]), data.CHURN_NUMERIC),
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), categorical),
            ])),
            ("model", estimator),
        ])  # fmt: skip

    linear = pipeline(LogisticRegression(max_iter=2000, class_weight="balanced")).fit(
        x, train["Churn"]
    )
    # XGBoost needs integer classes. 0 = No and 1 = Yes, passed on as class_labels.
    boosted = pipeline(
        xgb.XGBClassifier(
            n_estimators=200,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            scale_pos_weight=float(
                (train["Churn"] == "No").sum() / (train["Churn"] == "Yes").sum()
            ),
            random_state=SEED,
            n_jobs=1,
        )
    ).fit(x, (train["Churn"] == "Yes").astype(int))

    y = reference["Churn"].to_numpy(object)
    versions = []
    for version, model, kind, algorithm, framework, fw_version, labels in (
        ("1.0.0", linear, "linear", "Logistic regression", "scikit-learn", sklearn.__version__,
         None),
        ("2.0.0", boosted, "tree ensemble", "Gradient boosted trees", "XGBoost", xgb.__version__,
         ["No", "Yes"]),
    ):  # fmt: skip
        path = out / f"churn-{version}.skops"
        sio.dump(model, path)
        proba = model.predict_proba(reference.drop(columns="Churn"))[:, 1]
        pred = np.where(proba > 0.5, "Yes", "No").astype(object)
        result = metrics.classification(y, pred, scores=proba, positive_class="Yes")["metrics"]
        versions.append(Trained(version, model, path, {
            "model_type": kind, "algorithm": algorithm, "framework": framework,
            "framework_version": fw_version, "class_labels": labels,
            "training_metadata": _metadata(data.TELCO, len(train), len(reference), result),
        }))  # fmt: skip
    return UseCase(reference, {"holdout": production}, "Churn", versions)


def bikes(cache: Path, out: Path) -> UseCase:
    """Regression. Trained on 2011 only; 2012 rows bring real drift because demand grew."""
    df = data.load_bikes(data.fetch(data.BIKES, cache))
    y2011, y2012 = (df[df["year"] == y].drop(columns="year") for y in (2011, 2012))
    train, rest = train_test_split(y2011, test_size=0.3, random_state=SEED)
    reference, production = train_test_split(rest, test_size=0.5, random_state=SEED)
    x, y = train.drop(columns="cnt"), train["cnt"]
    forest = RandomForestRegressor(
        n_estimators=80, max_depth=12, min_samples_leaf=3, random_state=SEED, n_jobs=1
    ).fit(x, y)
    boosted = xgb.XGBRegressor(
        n_estimators=400, max_depth=6, learning_rate=0.05, subsample=0.8, colsample_bytree=0.8,
        random_state=SEED, n_jobs=1,
    ).fit(x.to_numpy(), y)  # fmt: skip

    versions = []
    for version, model, algorithm, framework, fw_version, suffix in (
        ("1.0.0", forest, "Random forest", "scikit-learn", sklearn.__version__, "skops"),
        ("2.0.0", boosted, "Gradient boosted trees", "XGBoost", xgb.__version__, "json"),
    ):
        path = out / f"bikes-{version}.{suffix}"
        if suffix == "skops":
            sio.dump(model, path)
        else:
            model.save_model(path)
        xr: Any = reference.drop(columns="cnt")
        pred = model.predict(xr if suffix == "skops" else xr.to_numpy()).astype(float)
        result = metrics.regression(reference["cnt"].to_numpy(), pred)["metrics"]
        versions.append(Trained(version, model, path, {
            "model_type": "tree ensemble", "algorithm": algorithm, "framework": framework,
            "framework_version": fw_version, "class_labels": None,
            "training_metadata": _metadata(data.BIKES, len(train), len(reference), result),
        }))  # fmt: skip
    pools = {
        "2011": production,
        "2012": y2012.sample(700, random_state=SEED),
        "2012-summer": y2012[y2012["mnth"].isin([7, 8])].sample(700, random_state=SEED),
    }
    return UseCase(reference, pools, "cnt", versions)


def _metadata(
    source: data.Source, n_train: int, n_reference: int, result: dict[str, Any]
) -> dict[str, Any]:
    return {
        "dataset": source.credit, "source_url": source.url, "sha256": source.sha256,
        "training_rows": n_train, "holdout_rows": n_reference, "seed": SEED,
        "holdout_metrics": result,
    }  # fmt: skip
