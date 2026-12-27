"""Evidently drift report for a run, rendered on request.

ModelPulse's own engine sets verdicts and alerts. Evidently runs with the same tests and
thresholds as an independent cross-check and gives a familiar drill-down.
"""

import math
from typing import Any

import pandas as pd
from sqlalchemy.orm import Session

from modelpulse.config import get_settings
from modelpulse.errors import Conflict
from modelpulse.models import AlertKind, MonitoringRun, RunStatus
from modelpulse.services import evaluation, registry, tabular
from modelpulse.services.alerts import rules_for

# Evidently computes Jensen-Shannon distance with natural logs, ModelPulse with base 2.
_NATS = math.sqrt(math.log(2))


def _snapshot(
    reference: pd.DataFrame,
    current: pd.DataFrame,
    kinds: dict[str, str],
    psi_threshold: float,
    js_threshold: float,
    drift_share: float = 0.5,
) -> Any:
    from evidently import DataDefinition, Dataset, Report
    from evidently.presets import DataDriftPreset

    definition = DataDefinition(
        numerical_columns=[f for f, k in kinds.items() if k == "numeric"],
        categorical_columns=[f for f, k in kinds.items() if k != "numeric"],
    )
    report = Report(
        [
            DataDriftPreset(
                drift_share=drift_share,
                num_method="psi",
                num_threshold=psi_threshold,
                cat_method="jensenshannon",
                cat_threshold=js_threshold * _NATS,
            )
        ]
    )
    return report.run(
        Dataset.from_pandas(current, data_definition=definition),
        Dataset.from_pandas(reference, data_definition=definition),
    )


def effect_sizes(
    reference: pd.DataFrame,
    current: pd.DataFrame,
    kinds: dict[str, str],
    psi_threshold: float = 0.2,
    js_threshold: float = 0.15,
) -> dict[str, float]:
    """Evidently's PSI (numeric) and base-2 Jensen-Shannon distance (categorical)."""
    data = _snapshot(reference, current, kinds, psi_threshold, js_threshold).dict()
    return {
        m["config"]["column"]: float(m["value"])
        / (1.0 if kinds[m["config"]["column"]] == "numeric" else _NATS)
        for m in data["metrics"]
        if "column" in m.get("config", {})
    }


def html(db: Session, run: MonitoringRun) -> str:
    if run.status != RunStatus.succeeded or not run.n_predictions:
        raise Conflict("The Evidently report needs a finished run with predictions.")
    version = run.version
    rule = rules_for(db, version.model_id).get(AlertKind.data_drift)
    w = evaluation.load_window(
        db, version, run.window_start, run.window_end, get_settings().max_run_predictions
    )
    snapshot = _snapshot(
        registry.reference_features(version.reference_dataset),
        w.features,
        tabular.kinds(version.reference_dataset.schema),
        run.config["psi_threshold"],
        run.config["js_threshold"],
        rule.threshold if rule else 0.5,
    )
    return str(snapshot.get_html_str(as_iframe=False))
