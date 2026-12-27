import numpy as np
import pytest
from sklearn import metrics as skm

from modelpulse.engines import metrics

RNG = np.random.default_rng(0)


def test_binary_metrics_by_hand():
    # TP=2 FP=1 FN=1 TN=1
    a = np.array(["y", "y", "y", "n", "n"], object)
    p = np.array(["y", "y", "n", "y", "n"], object)
    r = metrics.classification(a, p, scores=np.array([0.9, 0.8, 0.4, 0.7, 0.1]), positive_class="y")
    m = r["metrics"]
    assert m["accuracy"] == pytest.approx(3 / 5)
    assert m["precision"] == m["recall"] == m["f1"] == pytest.approx(2 / 3)
    assert m["roc_auc"] == pytest.approx(5 / 6)  # 5 of 6 positive/negative pairs ordered
    assert r["confusion_matrix"] == {"labels": ["n", "y"], "matrix": [[1, 1], [1, 2]]}


def test_auc_is_absent_with_a_reason():
    one_class = np.array(["y", "y"], object)
    r = metrics.classification(
        one_class, one_class, scores=np.array([0.9, 0.8]), positive_class="y"
    )
    assert r["metrics"]["roc_auc"] is None and "one class" in r["notes"]["roc_auc"]
    r = metrics.classification(np.array(["y", "n"], object), one_class)
    assert r["metrics"]["roc_auc"] is None and r["notes"]["roc_auc"]


def test_multiclass_macro_and_ovr_auc():
    a = RNG.choice(["a", "b", "c"], 300).astype(object)
    s = RNG.dirichlet([1, 1, 1], 300)
    p = np.array(["a", "b", "c"], object)[s.argmax(1)]
    r = metrics.classification(a, p, scores=s, score_classes=["a", "b", "c"])
    assert r["metrics"]["f1"] == pytest.approx(skm.f1_score(a, p, average="macro"))
    assert r["metrics"]["roc_auc"] == pytest.approx(skm.roc_auc_score(a, s, multi_class="ovr"))


def test_regression_by_hand():
    r = metrics.regression(np.array([1.0, 2, 3]), np.array([2.0, 2, 5]))
    assert r["metrics"]["mae"] == pytest.approx(1)
    assert r["metrics"]["mse"] == pytest.approx(5 / 3)
    assert r["metrics"]["r2"] == pytest.approx(1 - 5 / 2)
    assert r["residuals"]["bias"] == pytest.approx(-1)


def test_r2_undefined_without_variance():
    r = metrics.regression(np.array([2.0, 2]), np.array([1.0, 3]))
    assert r["metrics"]["r2"] is None and r["notes"]["r2"]


@pytest.mark.parametrize("name", metrics.CLASSIFICATION_METRICS)
def test_fast_scores_match_sklearn(name):
    a = np.where(RNG.random(500) < 0.4, "y", "n").astype(object)
    s = RNG.random(500).round(2)  # rounding creates ties
    p = np.where(s > 0.5, "y", "n").astype(object)
    full = metrics.classification(a, p, scores=s, positive_class="y")["metrics"][name]
    assert metrics.score(name, a, p, s, "y") == pytest.approx(full)


@pytest.mark.parametrize("name", metrics.REGRESSION_METRICS)
def test_fast_regression_scores_match(name):
    a, p = RNG.normal(size=200), RNG.normal(size=200)
    assert metrics.score(name, a, p, None, None) == pytest.approx(
        metrics.regression(a, p)["metrics"][name]
    )


def test_bootstrap_interval_covers_the_estimate_and_is_reproducible():
    a = RNG.normal(size=300)
    p = a + RNG.normal(size=300)
    ci = metrics.bootstrap_ci("rmse", a, p)
    assert ci == metrics.bootstrap_ci("rmse", a, p)
    assert ci[0] < metrics.score("rmse", a, p, None, None) < ci[1]


def test_degradation_direction():
    assert metrics.degradation("rmse", 12, 10) == pytest.approx(0.2)
    assert metrics.degradation("f1", 0.4, 0.5) == pytest.approx(0.2)
    assert metrics.degradation("f1", 0.6, 0.5) < 0
