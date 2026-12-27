import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

from modelpulse.engines import drift, stats

CFG = drift.DriftConfig()


def one(ref, cur, kind="numeric", cfg=CFG):
    r = {"f": drift.compare(pd.Series(ref), pd.Series(cur), kind, cfg)}
    drift.finalize(r, cfg)
    return r["f"]


def test_psi_matches_hand_calculation():
    # Proportions .5/.5 to .8/.2: .3*ln(1.6) + (-.3)*ln(.4) = 0.4159
    got = stats.psi(np.array([50_000.0, 50_000]), np.array([80_000.0, 20_000]))
    assert got == pytest.approx(0.3 * np.log(1.6) - 0.3 * np.log(0.4), abs=1e-3)


def test_js_distance_matches_scipy_and_is_bounded():
    from scipy.spatial.distance import jensenshannon

    p, q = np.array([10.0, 20, 70]), np.array([40.0, 40, 20])
    assert stats.js_distance(p, q) == pytest.approx(jensenshannon(p, q, base=2))
    assert stats.js_distance(np.array([1.0, 0]), np.array([0, 1.0])) == pytest.approx(1.0)
    assert stats.js_distance(p, p) == 0


def test_benjamini_hochberg_known_values():
    assert stats.benjamini_hochberg([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.04, 0.04])


def test_shifted_numeric_feature_drifts_with_ks():
    rng = np.random.default_rng(0)
    a, b = rng.normal(0, 1, 1000), rng.normal(1, 1, 500)
    r = one(a, b)
    assert r["verdict"] == "drift" and r["test"] == "kolmogorov_smirnov"
    assert r["statistic"] == pytest.approx(sps.ks_2samp(a, b).statistic)


def test_significant_but_tiny_shift_is_not_drift():
    rng = np.random.default_rng(0)
    r = one(rng.normal(0, 1, 60_000), rng.normal(0.04, 1, 60_000))
    assert r["significant"] and not r["practical"]
    assert r["verdict"] == "significant_but_small" and not r["drifted"]


def test_no_false_alarms_on_identical_distributions():
    """200 null comparisons at realistic sizes. Requiring both criteria keeps this near zero."""
    rng = np.random.default_rng(1)
    hits = sum(one(rng.normal(size=1000), rng.normal(size=200))["drifted"] for _ in range(200))
    assert hits <= 2


def test_low_cardinality_numeric_uses_chi_square():
    rng = np.random.default_rng(0)
    r = one(rng.integers(0, 4, 800).astype(float), np.zeros(200))
    assert r["test"] == "chi_square" and r["verdict"] == "drift"


def test_categorical_drift_reports_unseen_categories():
    r = one(["a"] * 500 + ["b"] * 500, ["a"] * 100 + ["new"] * 100, "categorical")
    assert r["verdict"] == "drift" and r["unseen_categories"] == ["new"]


def test_binary_category_uses_fisher_exact():
    r = one(["a"] * 500 + ["b"] * 500, ["a"] * 90 + ["b"] * 10, "categorical")
    assert r["test"] == "fisher_exact" and r["statistic"] is None and r["drifted"]


def test_missingness_shift_is_reported_even_when_values_are_stable():
    rng = np.random.default_rng(0)
    cur = rng.normal(size=400)
    cur[:100] = np.nan
    r = one(rng.normal(size=1000), cur)
    assert r["verdict"] == "missingness_drift" and r["drifted"]
    assert r["missing_current"] == pytest.approx(0.25)


def test_fully_missing_feature_is_drift_not_a_crash():
    r = one(np.random.default_rng(0).normal(size=500), np.full(200, np.nan))
    assert r["verdict"] == "missingness_drift"


def test_small_samples_are_not_tested():
    r = one(np.arange(500.0), np.arange(10.0))
    assert r["verdict"] == "insufficient_data" and r["p_value"] is None


def test_constant_feature():
    assert one(np.ones(500), np.ones(200))["verdict"] == "stable"


def test_dataset_share_and_ordering():
    rng = np.random.default_rng(0)
    ref = pd.DataFrame({f: rng.normal(size=1000) for f in "abcd"})
    cur = pd.DataFrame({f: rng.normal(size=300) for f in "abcd"})
    cur["b"] += 1
    cur["d"] += 3
    _, s = drift.dataset_drift(ref, cur, dict.fromkeys("abcd", "numeric"), CFG)
    assert s["share"] == 0.5 and s["top_features"] == ["d", "b"]


def test_empty_window():
    ref = pd.DataFrame({"a": np.arange(100.0)})
    _, s = drift.dataset_drift(ref, ref.head(0), {"a": "numeric"}, CFG)
    assert s["status"] == "insufficient_data" and s["share"] is None


def test_agrees_with_evidently():
    """An independent library finds the same categorical distance and the same drift calls."""
    from modelpulse.services.evidently_report import effect_sizes

    rng = np.random.default_rng(0)
    ref = pd.DataFrame(
        {
            "same": rng.normal(size=1000),
            "moved": rng.normal(size=1000),
            "cat": pd.Series(rng.choice(["a", "b", "c"], 1000), dtype=object),
        }
    )
    cur = pd.DataFrame(
        {
            "same": rng.normal(size=500),
            "moved": rng.normal(1, 1, 500),
            "cat": pd.Series(rng.choice(["a", "b", "c"], 500, p=[0.7, 0.2, 0.1]), dtype=object),
        }
    )
    kinds = {"same": "numeric", "moved": "numeric", "cat": "categorical"}
    ours, _ = drift.dataset_drift(ref, cur, kinds, CFG)
    theirs = effect_sizes(ref, cur, kinds)
    assert ours["cat"]["effect"] == pytest.approx(theirs["cat"], abs=1e-6)
    # PSI depends on binning, which differs, so compare the decision and not the number.
    for f in ("same", "moved"):
        assert (ours[f]["effect"] >= 0.2) == (theirs[f] >= 0.2)
