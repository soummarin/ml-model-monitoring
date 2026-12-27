import numpy as np
import pandas as pd
import pytest
import xgboost as xgb
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import GaussianNB
from sklearn.pipeline import make_pipeline

from modelpulse.engines import anomaly, explain
from tests.conftest import churn_like

KINDS = {"x1": "numeric", "x2": "numeric", "plan": "categorical"}


def detect(cur, **kw):
    ref = churn_like(1000, 3)
    cfg = anomaly.AnomalyConfig(**kw)
    return anomaly.detect(
        ref,
        cur,
        KINDS,
        cfg,
        predicted=pd.Series(["yes"] * len(cur)),
        ref_predicted=pd.Series(["yes", "no"]),
        confidence=pd.Series([0.9] * len(cur)),
        task="classification",
    )


def test_each_rule_gives_a_traceable_reason():
    cur = churn_like(4, 4)
    cur.loc[0, "x1"] = 40.0
    cur.loc[1, "plan"] = "enterprise"
    cur.loc[2, "x2"] = np.nan
    reasons, _ = detect(cur, isolation_forest=False)
    assert {i: r[0]["rule"] for i, r in reasons.items()} == {
        0: "out_of_range",
        1: "unseen_category",
        2: "unexpected_missing",
    }
    assert reasons[0][0]["feature"] == "x1" and reasons[0][0]["value"] == 40.0
    assert "enterprise" in reasons[1][0]["message"]


def test_isolation_forest_names_the_feature_that_drives_the_score():
    cur = churn_like(50, 5)
    cur.loc[7, "x1"] = 6.0
    reasons, meta = detect(cur, isolation_quantile=0.97)
    forest = next(r for r in reasons[7] if r["rule"] == "isolation_forest")
    assert forest["contributors"][0]["feature"] == "x1"
    assert forest["value"] > forest["limit"] == meta["isolation_forest"]["cutoff"]


def test_normal_traffic_is_mostly_clean():
    reasons, _ = detect(churn_like(1000, 6))
    assert len(reasons) / 1000 < 0.02


def test_low_confidence_only_when_configured():
    assert not detect(churn_like(5, 7), isolation_forest=False)[0]
    reasons, _ = detect(churn_like(5, 7), isolation_forest=False, low_confidence=0.95)
    assert all(r[0]["rule"] == "low_confidence" for r in reasons.values()) and len(reasons) == 5


@pytest.mark.parametrize("name", ["linear", "forest"])
def test_grouped_shap_values_reproduce_the_model_output(pipelines, name):
    model = pipelines[name][0]
    x = churn_like(60, 8)[["x1", "x2", "plan"]]
    ex = explain.explain(model, x, x)
    total = ex.values.sum(axis=1) + ex.base
    truth = model.decision_function(x)[:, None] if name == "linear" else model.predict_proba(x)
    assert np.allclose(total, truth)
    assert ex.features == ["x1", "x2", "plan"]


def test_importance_finds_the_signal_and_ignores_noise(pipelines):
    g = explain.global_importance(pipelines["linear"][0], churn_like(500, 9)[["x1", "x2", "plan"]])
    ranked = [f["feature"] for f in g["features"]]
    assert ranked[0] == "x1" and ranked[-1] == "x2"  # x2 is unrelated to the label
    assert sum(f["share"] for f in g["features"]) == pytest.approx(1)


def test_xgboost_multiclass_shapes():
    rng = np.random.default_rng(0)
    x = pd.DataFrame(rng.normal(size=(300, 3)), columns=list("abc"))
    y = np.digitize(x["a"], [-0.5, 0.5])
    m = xgb.XGBClassifier(n_estimators=10, max_depth=2).fit(x.to_numpy(), y)
    ex = explain.explain(m, x.head(20), x)
    assert ex.values.shape == (20, 3, 3)
    local = explain.local_explanation(m, x.head(1), x, ["lo", "mid", "hi"], "mid")
    assert local["explained_class"] == "mid" and local["contributions"][0]["feature"] == "a"


def test_unsupported_models_are_refused_with_a_reason():
    x = churn_like(100, 1)[["x1", "x2"]]
    y = (x["x1"] > 0).astype(int)
    with pytest.raises(explain.UnsupportedModel, match="GaussianNB"):
        explain.explain(GaussianNB().fit(x, y), x, x)
    with pytest.raises(explain.UnsupportedModel, match="PCA"):
        explain.explain(make_pipeline(PCA(2), LogisticRegression()).fit(x, y), x, x)
    with pytest.raises(explain.UnsupportedModel):
        explain.explain(KMeans(2, n_init=1).fit(x), x, x)
