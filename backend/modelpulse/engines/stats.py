"""Statistical primitives shared by the drift and evaluation engines.

Pure functions over numpy arrays: no database, no I/O.
"""

from collections.abc import Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import stats

FloatArray = NDArray[np.float64]


def _smooth(counts: FloatArray, pseudo: float = 0.5) -> FloatArray:
    """Counts to proportions with a pseudo-count, so an empty bin cannot make PSI infinite."""
    c = counts + pseudo
    return c / c.sum()


def psi(ref_counts: FloatArray, cur_counts: FloatArray) -> float:
    """Population Stability Index, sum((q - p) * ln(q / p))."""
    p, q = _smooth(ref_counts), _smooth(cur_counts)
    return float(np.sum((q - p) * np.log(q / p)))


def js_distance(ref_counts: FloatArray, cur_counts: FloatArray) -> float:
    """Jensen-Shannon distance, base 2, bounded in [0, 1]. Needs no smoothing."""
    p, q = ref_counts / ref_counts.sum(), cur_counts / cur_counts.sum()
    m = (p + q) / 2

    def kl(a: FloatArray) -> float:
        mask = a > 0
        return float(np.sum(a[mask] * np.log2(a[mask] / m[mask])))

    return float(np.sqrt(max(0.0, (kl(p) + kl(q)) / 2)))


def quantile_edges(ref: FloatArray, bins: int = 10) -> FloatArray:
    """Interior edges from reference quantiles, so each reference bin is about equally full."""
    return np.unique(np.quantile(ref, np.linspace(0, 1, bins + 1))[1:-1])


def bin_counts(x: FloatArray, edges: FloatArray) -> FloatArray:
    idx = np.searchsorted(edges, x, side="right")
    return np.bincount(idx, minlength=len(edges) + 1).astype(float)


def chi_square(ref_counts: FloatArray, cur_counts: FloatArray) -> dict[str, Any]:
    """Homogeneity test. Pools categories whose expected count is under 5, the usual validity rule.

    With only two categories left, Fisher's exact test is used and there is no statistic.
    """
    table = np.vstack([ref_counts, cur_counts])
    table = table[:, table.sum(axis=0) > 0]
    expected = np.outer(table.sum(axis=1), table.sum(axis=0)) / table.sum()
    rare = expected.min(axis=0) < 5
    pooled = int(rare.sum())
    if pooled > 1:
        table = np.column_stack([table[:, ~rare], table[:, rare].sum(axis=1)])
    if table.shape[1] < 2:
        return {"test": "chi_square", "statistic": 0.0, "p_value": 1.0, "pooled_categories": pooled}
    if table.shape == (2, 2):
        # Exact, so it stays valid when the pooled cell is still sparse.
        p = float(stats.fisher_exact(table.astype(int)).pvalue)
        return {
            "test": "fisher_exact",
            "statistic": None,
            "p_value": p,
            "pooled_categories": pooled,
        }
    res = stats.chi2_contingency(table, correction=False)
    return {
        "test": "chi_square",
        "statistic": float(res.statistic),
        "p_value": float(res.pvalue),
        "pooled_categories": pooled,
    }


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    """Adjusted p-values controlling the false discovery rate across features."""
    if not len(p_values):
        return []
    return [float(p) for p in stats.false_discovery_control(np.asarray(p_values), method="bh")]


def summary(x: FloatArray) -> dict[str, float] | None:
    if len(x) == 0:
        return None
    q = np.quantile(x, [0.05, 0.25, 0.5, 0.75, 0.95])
    return {
        "count": len(x),
        "mean": float(x.mean()),
        "std": float(x.std()),
        "min": float(x.min()),
        "p5": float(q[0]),
        "p25": float(q[1]),
        "p50": float(q[2]),
        "p75": float(q[3]),
        "p95": float(q[4]),
        "max": float(x.max()),
    }


def shared_histogram(ref: FloatArray, cur: FloatArray, bins: int = 20) -> dict[str, Any]:
    """Equal-width histogram on common edges, for display only (tests use the raw values)."""
    pool = np.concatenate([ref, cur])
    lo, hi = float(pool.min()), float(pool.max())
    if lo == hi:
        lo, hi = lo - 0.5, hi + 0.5
    edges = np.linspace(lo, hi, bins + 1)
    r, c = np.histogram(ref, edges)[0], np.histogram(cur, edges)[0]
    return {
        "edges": edges.tolist(),
        "reference": (r / max(1, int(r.sum()))).tolist(),
        "current": (c / max(1, int(c.sum()))).tolist(),
    }
