from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from modelpulse.engines import explain
from modelpulse.errors import Invalid
from modelpulse.models import GlobalExplanation, ModelVersion, Prediction
from modelpulse.services import artifacts, registry, tabular

NO_ARTIFACT = "Upload a model artifact to this version to compute explanations."


def global_importance(db: Session, version: ModelVersion) -> dict[str, Any]:
    """Computed once per version; artifacts and reference data are immutable."""
    stored = db.scalar(
        select(GlobalExplanation.result).where(GlobalExplanation.version_id == version.id)
    )
    if stored:
        return {"status": "available", **stored}
    model = artifacts.model_for(version)
    if model is None:
        return {"status": "no_artifact", "reason": NO_ARTIFACT}
    try:
        result = explain.global_importance(
            model, registry.reference_features(version.reference_dataset)
        )
    except explain.UnsupportedModel as exc:
        return {"status": "unsupported", "reason": str(exc)}
    db.execute(
        insert(GlobalExplanation)
        .values(version_id=version.id, result=result)
        .on_conflict_do_nothing(index_elements=["version_id"])
    )
    return {"status": "available", **result}


def local(prediction: Prediction, version: ModelVersion) -> dict[str, Any]:
    model = artifacts.model_for(version)
    if model is None:
        return {"status": "no_artifact", "reason": NO_ARTIFACT}
    import pandas as pd

    schema = version.reference_dataset.schema
    row = tabular.typed_features(pd.DataFrame([prediction.features]), schema)
    reference = registry.reference_features(version.reference_dataset)
    background = reference.sample(min(explain.BACKGROUND_SAMPLE, len(reference)), random_state=1)
    classes = artifacts.classes_of(model, version.class_labels)
    try:
        # Re-score the row: an explanation is only valid if the artifact agrees with what
        # production recorded.
        again = artifacts.score(model, row, version.model.task_type, version.class_labels)
        result = explain.local_explanation(
            model, row, background, classes, prediction.predicted_label
        )
    except explain.UnsupportedModel as exc:
        return {"status": "unsupported", "reason": str(exc)}
    except ValueError as exc:
        raise Invalid(f"The artifact could not score this row: {exc}") from exc
    if prediction.predicted_label is not None:
        rescored: str | float = str(again.predicted[0])
        matches = rescored == prediction.predicted_label
    else:
        rescored = float(again.predicted[0])
        stored = prediction.predicted_value or 0.0
        matches = abs(rescored - stored) <= 1e-3 * max(1.0, abs(stored))
    for c in result["contributions"]:
        c["value"] = prediction.features.get(c["feature"])
    return {
        "status": "available",
        "artifact_prediction": rescored,
        "matches_recorded_prediction": matches,
        **result,
    }
