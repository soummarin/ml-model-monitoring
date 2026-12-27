"""Deterministic monitoring reports, assembled only from a run's stored results."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelpulse.engines.metrics import CLASSIFICATION_METRICS, METRIC_NAMES, REGRESSION_METRICS
from modelpulse.errors import Conflict
from modelpulse.models import (
    Anomaly,
    FeatureDrift,
    MonitoringRun,
    Report,
    RunStatus,
)

VERDICTS = {
    "drift": "Drift",
    "missingness_drift": "Missing-value drift",
    "significant_but_small": "Significant but small",
    "large_but_uncertain": "Large but uncertain",
    "stable": "Stable",
    "insufficient_data": "Not enough data",
}


def _suggestions(run: MonitoringRun, features: list[dict[str, Any]]) -> list[str]:
    """Each step is triggered by a stored result. These are checks to run, not root causes."""
    out = []
    kinds = {f["kind"] for f in run.findings or []}
    perf = run.performance or {}
    drifted = [f for f in features if f["drifted"]]
    missing = [f["feature"] for f in drifted if f["verdict"] == "missingness_drift"]
    unseen = [f["feature"] for f in features if f.get("unseen_categories")]
    if missing:
        out.append(
            f"Check the upstream source of {', '.join(missing[:3])}: the share of missing values "
            "changed."
        )
    if unseen:
        out.append(
            f"Check whether new categories in {', '.join(unseen[:3])} are valid. The model never "
            "saw them in the reference data."
        )
    if drifted:
        names = ", ".join(f["feature"] for f in drifted[:3])
        out.append(
            f"Compare units, encoding and collection of {names} with the reference data, then "
            "decide whether the change is a data fault or a real shift."
        )
    if "performance_degradation" in kinds and drifted:
        out.append(
            "Performance fell in the same window as feature drift. Measure performance on rows "
            "with and without the drifted values to see whether they are related."
        )
    elif "performance_degradation" in kinds:
        out.append(
            "Performance fell without feature drift passing its thresholds. Check label quality "
            "and whether the relation between inputs and outcome has changed."
        )
    if "prediction_drift" in kinds and perf.get("status") != "evaluated":
        out.append("Predictions moved but labels are missing. Prioritise collecting ground truth.")
    if "anomaly_frequency" in kinds:
        rules = list((run.anomaly_summary or {}).get("by_rule", {}))
        out.append(f"Review the anomalous predictions, starting with: {', '.join(rules[:2])}.")
    if perf.get("status") == "labels_unavailable":
        out.append("Send ground-truth labels for this window to measure performance.")
    if not out:
        out.append("No action needed. All enabled checks passed.")
    return out


def build(db: Session, run: MonitoringRun) -> dict[str, Any]:
    version, model = run.version, run.version.model
    rows = db.scalars(select(FeatureDrift).where(FeatureDrift.run_id == run.id)).all()
    features: list[dict[str, Any]] = [
        {
            "feature": r.feature,
            "verdict": r.verdict,
            "drifted": r.drifted,
            **{
                k: r.result.get(k)
                for k in (
                    "test",
                    "p_adjusted",
                    "effect_metric",
                    "effect",
                    "missing_reference",
                    "missing_current",
                    "unseen_categories",
                )
            },
        }
        for r in rows
    ]
    features.sort(key=lambda f: (not f["drifted"], -(f["effect"] or 0)))
    anomalies = db.scalars(
        select(Anomaly)
        .where(Anomaly.run_id == run.id)
        .order_by(Anomaly.score.desc(), Anomaly.id)
        .limit(5)
    ).all()

    others = []
    for v in model.versions:
        if v.id == version.id:
            continue
        # Only runs over the same window are comparable.
        other = db.scalar(
            select(MonitoringRun)
            .where(
                MonitoringRun.version_id == v.id,
                MonitoringRun.status == RunStatus.succeeded,
                MonitoringRun.window_start == run.window_start,
                MonitoringRun.window_end == run.window_end,
            )
            .order_by(MonitoringRun.created_at.desc())
            .limit(1)
        )
        if other:
            others.append({"version": v.version, "run_id": other.id, **_headline(other)})
    return {
        "model": {"id": model.id, "name": model.name, "task_type": model.task_type.value},
        "version": {"id": version.id, "version": version.version, "algorithm": version.algorithm},
        "window": {"start": run.window_start.isoformat(), "end": run.window_end.isoformat()},
        "health": run.health.value if run.health else None,
        "findings": run.findings or [],
        "predictions": run.n_predictions,
        "labeled": run.n_labeled,
        "performance": {
            k: (run.performance or {}).get(k)
            for k in ("status", "reason", "primary", "baseline", "latency")
        }
        | {"metrics": ((run.performance or {}).get("result") or {}).get("metrics")},
        "data_drift": run.data_drift,
        "features": features,
        "prediction_drift": _headline(run)["prediction_drift"],
        "anomalies": {
            **(run.anomaly_summary or {}),
            "examples": [
                {
                    "prediction_id": a.prediction.prediction_id,
                    "reasons": [r["message"] for r in a.reasons],
                }
                for a in anomalies
            ],
        },
        "version_comparison": [
            {"version": version.version, "run_id": run.id, **_headline(run)},
            *others,
        ]
        if others
        else [],
        "suggestions": _suggestions(run, features),
        "thresholds": run.config,
    }


def _headline(run: MonitoringRun) -> dict[str, Any]:
    pred = (run.prediction_drift or {}).get("prediction") or {}
    return {
        "health": run.health.value if run.health else None,
        "metrics": ((run.performance or {}).get("result") or {}).get("metrics"),
        "drift_share": (run.data_drift or {}).get("share"),
        "anomaly_rate": (run.anomaly_summary or {}).get("rate"),
        "latency_p95": ((run.performance or {}).get("latency") or {}).get("p95"),
        "prediction_drift": {
            k: pred.get(k) for k in ("verdict", "effect_metric", "effect", "p_adjusted")
        }
        if pred
        else None,
    }


def _fmt(v: Any, digits: int = 3) -> str:
    if v is None:
        return "n/a"
    return f"{v:.{digits}f}" if isinstance(v, float) else str(v)


def _ordered(values: dict[str, Any]) -> list[str]:
    """Conventional metric order; JSONB storage does not keep insertion order."""
    return [m for m in (*CLASSIFICATION_METRICS, *REGRESSION_METRICS) if m in values]


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.1%}"


def to_markdown(c: dict[str, Any]) -> str:
    perf, drift, anomalies = c["performance"], c["data_drift"], c["anomalies"]
    lines = [
        f"# Monitoring report: {c['model']['name']} {c['version']['version']}",
        "",
        f"- Window: {c['window']['start']} to {c['window']['end']}",
        f"- Status: **{(c['health'] or 'unknown').replace('_', ' ')}**",
        f"- Predictions: {c['predictions']} ({c['labeled']} with ground truth)",
        "",
        "## Findings",
        "",
    ]
    lines += [f"- **{f['severity']}**: {f['message']}" for f in c["findings"]] or [
        "No enabled check was violated."
    ]
    lines += ["", "## Performance", ""]
    if perf["metrics"]:
        base = (perf["baseline"] or {}).get("metrics", {})
        lines += ["| Metric | Window | Reference |", "| --- | --- | --- |"]
        lines += [
            f"| {METRIC_NAMES[k]} | {_fmt(perf['metrics'][k])} | {_fmt(base.get(k))} |"
            for k in _ordered(perf["metrics"])
        ]
        if (p := perf["primary"]) and p["ci95"]:
            lines += [
                "",
                f"95% interval for {METRIC_NAMES[p['metric']]}: "
                f"{_fmt(p['ci95'][0])} to {_fmt(p['ci95'][1])}.",
            ]
    else:
        lines.append(perf["reason"] or "Not evaluated.")
    lines += [
        "",
        "## Data drift",
        "",
        f"{drift['drifted']} of {drift['evaluated']} evaluated features drifted.",
        "",
        "| Feature | Verdict | Test | Adjusted p | Effect | Missing (ref / now) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for f in c["features"][:15]:
        effect = f"{f['effect_metric']} {_fmt(f['effect'])}" if f["effect"] is not None else "n/a"
        p = "n/a" if f["p_adjusted"] is None else f"{f['p_adjusted']:.2g}"
        name = f["feature"].replace("|", "\\|")
        lines.append(
            f"| {name} | {VERDICTS[f['verdict']]} | {f['test'] or 'n/a'} | {p} | {effect} | "
            f"{_pct(f['missing_reference'])} / {_pct(f['missing_current'])} |"
        )
    lines += ["", "## Prediction drift", ""]
    pd_ = c["prediction_drift"]
    if pd_ and pd_["effect"] is not None:
        lines.append(
            f"{VERDICTS[pd_['verdict']]}: {pd_['effect_metric']} {_fmt(pd_['effect'])}, "
            f"adjusted p {pd_['p_adjusted']:.2g}."
        )
    else:
        lines.append("Not evaluated.")
    lines += [
        "",
        "## Anomalies",
        "",
        f"{anomalies.get('count', 0)} anomalous predictions ({_pct(anomalies.get('rate'))}).",
    ]
    for a in anomalies["examples"]:
        lines.append(f"- `{a['prediction_id']}`: {' '.join(a['reasons'])}")
    if c["version_comparison"]:
        measured = [v["metrics"] for v in c["version_comparison"] if v["metrics"]]
        names = _ordered(measured[0]) if measured else []
        lines += [
            "",
            "## Versions over the same window",
            "",
            "| Version | Status | "
            + " | ".join([*(METRIC_NAMES[n] for n in names), "Drift share", "p95 ms"])
            + " |",
            "| --- | --- |" + " --- |" * (len(names) + 2),
        ]
        for v in c["version_comparison"]:
            cells = [_fmt((v["metrics"] or {}).get(n)) for n in names]
            lines.append(
                f"| {v['version']} | {v['health']} | "
                + " | ".join([*cells, _pct(v["drift_share"]), _fmt(v["latency_p95"], 1)])
                + " |"
            )
    lines += ["", "## Suggested investigation", ""]
    lines += [f"{i}. {s}" for i, s in enumerate(c["suggestions"], 1)]
    return "\n".join(lines) + "\n"


def generate(db: Session, run: MonitoringRun, actor: str) -> Report:
    if run.status != RunStatus.succeeded:
        raise Conflict(f"A report needs a finished run; this one is {run.status.value}.")
    content = build(db, run)
    report = Report(run_id=run.id, created_by=actor, content=content, markdown=to_markdown(content))
    db.add(report)
    db.flush()
    db.refresh(report)
    return report
