"""Distribution drift between a reference sample and a production window.

Two questions are answered separately and both are reported:

* Is the change *statistically significant*? KS test for continuous values, chi-square (or
  Fisher's exact test for two categories) for discrete ones, with Benjamini-Hochberg
  adjustment across features.
* Is it *practically important*? PSI for numeric values, Jensen-Shannon distance for
  categories. These effect sizes do not grow with sample size the way p-values shrink.

A feature is only called drifted when both hold.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats as sps

from modelpulse.engines import stats

DISCRETE_MAX_UNIQUE = 10
MISSING = "(missing)"


@dataclass(frozen=True)
class DriftConfig:
    alpha: float = 0.05
    psi_threshold: float = 0.2
    js_threshold: float = 0.15
    missing_delta: float = 0.05
    min_samples: int = 50


def _numeric(ref: np.ndarray, cur: np.ndarray) -> dict[str, Any]:
    uniques = np.unique(np.concatenate([ref, cur]))
    discrete = len(uniques) <= DISCRETE_MAX_UNIQUE
    if discrete:
        rc = np.array([(ref == u).sum() for u in uniques], float)
        cc = np.array([(cur == u).sum() for u in uniques], float)
        tested = stats.chi_square(rc, cc)
        why = (
            f"Numeric with only {len(uniques)} distinct values. The KS test assumes continuous "
            "data and is conservative with this many ties, so the values are compared as "
            "categories."
        )
    else:
        edges = stats.quantile_edges(ref)
        rc, cc = stats.bin_counts(ref, edges), stats.bin_counts(cur, edges)
        ks = sps.ks_2samp(ref, cur)
        tested = {
            "test": "kolmogorov_smirnov",
            "statistic": float(ks.statistic),
            "p_value": float(ks.pvalue),
        }
        why = (
            "Continuous numeric feature. The two-sample KS test compares the full distributions "
            "without assuming a shape."
        )
    return {
        **tested,
        "test_reason": why,
        "effect_metric": "psi",
        "effect": stats.psi(rc, cc),
        "psi": stats.psi(rc, cc),
        "js_distance": stats.js_distance(rc, cc),
        "reference_summary": stats.summary(ref),
        "current_summary": stats.summary(cur),
        "histogram": stats.shared_histogram(ref, cur),
    }


def _categorical(ref: pd.Series, cur: pd.Series) -> dict[str, Any]:
    r, c = ref.value_counts(), cur.value_counts()
    cats = list(r.index) + [x for x in c.index if x not in r.index]
    rc = r.reindex(cats, fill_value=0).to_numpy(float)
    cc = c.reindex(cats, fill_value=0).to_numpy(float)
    order = np.argsort(-(rc / rc.sum() + cc / cc.sum()))[:20]
    return {
        **stats.chi_square(rc, cc),
        "test_reason": (
            "Categorical feature. The test compares category frequencies; categories with an "
            "expected count below 5 are pooled first, and Fisher's exact test is used when "
            "only two remain."
        ),
        "effect_metric": "js_distance",
        "effect": stats.js_distance(rc, cc),
        "psi": stats.psi(rc, cc),
        "js_distance": stats.js_distance(rc, cc),
        "unseen_categories": [str(x) for x in c.index if x not in r.index][:20],
        "categories": [
            {
                "name": str(cats[i]),
                "reference": float(rc[i] / rc.sum()),
                "current": float(cc[i] / cc.sum()),
            }
            for i in order
        ],
    }


def compare(ref: pd.Series, cur: pd.Series, kind: str, config: DriftConfig) -> dict[str, Any]:
    """Compare one column. The verdict is provisional until p-values are adjusted."""
    out: dict[str, Any] = {
        "kind": kind,
        "missing_reference": float(ref.isna().mean()) if len(ref) else 0.0,
        "missing_current": float(cur.isna().mean()) if len(cur) else 0.0,
    }
    n_ref_missing, n_cur_missing = int(ref.isna().sum()), int(cur.isna().sum())
    if n_ref_missing + n_cur_missing and len(ref) and len(cur):
        table = [
            [n_ref_missing, len(ref) - n_ref_missing],
            [n_cur_missing, len(cur) - n_cur_missing],
        ]
        out["missing_p_value"] = float(sps.fisher_exact(table).pvalue)
    else:
        out["missing_p_value"] = 1.0

    r, c = ref.dropna(), cur.dropna()
    out["n_reference"], out["n_current"] = len(r), len(c)
    if min(len(r), len(c)) < config.min_samples:
        return out | {
            "test": None,
            "p_value": None,
            "effect": None,
            "effect_metric": None,
            "test_reason": (
                f"Not tested: {min(len(r), len(c))} non-missing values, "
                f"{config.min_samples} required."
            ),
        }
    if kind == "numeric":
        return out | _numeric(r.to_numpy(float), c.to_numpy(float))
    return out | _categorical(r.astype(str), c.astype(str))


def finalize(results: dict[str, dict[str, Any]], config: DriftConfig) -> None:
    """Adjust p-values across features and set each verdict, in place."""
    tested = [f for f, r in results.items() if r["p_value"] is not None]
    adjusted = stats.benjamini_hochberg([results[f]["p_value"] for f in tested])
    for f, p in zip(tested, adjusted, strict=True):
        results[f]["p_adjusted"] = p
    missing_adj = stats.benjamini_hochberg([r["missing_p_value"] for r in results.values()])

    for r, miss_p in zip(results.values(), missing_adj, strict=True):
        delta = r["missing_current"] - r["missing_reference"]
        r["missing_p_adjusted"] = miss_p
        r["missing_drift"] = bool(miss_p < config.alpha and abs(delta) >= config.missing_delta)
        if r["p_value"] is None:
            r["significant"] = r["practical"] = None
            r["verdict"] = "missingness_drift" if r["missing_drift"] else "insufficient_data"
        else:
            limit = config.psi_threshold if r["effect_metric"] == "psi" else config.js_threshold
            r["effect_threshold"] = limit
            r["significant"] = r["p_adjusted"] < config.alpha
            r["practical"] = r["effect"] >= limit
            if r["significant"] and r["practical"]:
                r["verdict"] = "drift"
            elif r["missing_drift"]:
                r["verdict"] = "missingness_drift"
            elif r["significant"]:
                r["verdict"] = "significant_but_small"
            elif r["practical"]:
                r["verdict"] = "large_but_uncertain"
            else:
                r["verdict"] = "stable"
        r["drifted"] = r["verdict"] in ("drift", "missingness_drift")


def dataset_drift(
    ref: pd.DataFrame, cur: pd.DataFrame, kinds: dict[str, str], config: DriftConfig
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Per-feature results plus the dataset-level summary."""
    results = {f: compare(ref[f], cur[f], kind, config) for f, kind in kinds.items()}
    finalize(results, config)
    evaluated = [f for f, r in results.items() if r["verdict"] != "insufficient_data"]
    drifted = sorted(
        (f for f, r in results.items() if r["drifted"]),
        key=lambda f: -(results[f]["effect"] or 0.0),
    )
    summary = {
        "features": len(results),
        "evaluated": len(evaluated),
        "drifted": len(drifted),
        "share": len(drifted) / len(evaluated) if evaluated else None,
        "top_features": drifted[:10],
        "status": "evaluated" if evaluated else "insufficient_data",
        "correction": "benjamini_hochberg",
    }
    return results, summary
