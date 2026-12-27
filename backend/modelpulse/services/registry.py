"""Models, versions, datasets and artifacts."""

from functools import lru_cache
from typing import BinaryIO

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from modelpulse.config import get_settings
from modelpulse.engines.metrics import CLASSIFICATION_METRICS, REGRESSION_METRICS
from modelpulse.errors import Conflict, Invalid, NotFound
from modelpulse.models import (
    AlertKind,
    AlertRule,
    Dataset,
    DatasetKind,
    Model,
    ModelVersion,
    Severity,
    TaskType,
)
from modelpulse.schemas import ModelCreate, ModelUpdate, MonitoringConfig, VersionCreate
from modelpulse.services import artifacts, storage, tabular

# threshold meaning is documented in docs/MONITORING.md
DEFAULT_RULES: dict[AlertKind, tuple[Severity, float]] = {
    AlertKind.performance_degradation: (Severity.critical, 0.10),
    AlertKind.data_drift: (Severity.warning, 0.30),
    AlertKind.prediction_drift: (Severity.warning, 0.20),
    AlertKind.anomaly_frequency: (Severity.warning, 0.05),
    AlertKind.missing_data: (Severity.critical, 48.0),
    AlertKind.ingestion_failures: (Severity.warning, 5.0),
}


def get_model(db: Session, model_id: str) -> Model:
    model = db.scalar(
        select(Model).where(Model.id == model_id).options(selectinload(Model.versions))
    )
    if model is None:
        raise NotFound("Model not found.")
    return model


def get_version(db: Session, version_id: str) -> ModelVersion:
    version = db.get(ModelVersion, version_id)
    if version is None:
        raise NotFound("Model version not found.")
    return version


def get_dataset(db: Session, dataset_id: str) -> Dataset:
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise NotFound("Dataset not found.")
    return dataset


def _check_config(task: TaskType, config: MonitoringConfig, classes: list[str] | None) -> None:
    allowed = CLASSIFICATION_METRICS if task == TaskType.classification else REGRESSION_METRICS
    if config.primary_metric is None:
        config.primary_metric = "f1" if task == TaskType.classification else "rmse"
    if config.primary_metric not in allowed:
        raise Invalid(f"primary_metric must be one of: {', '.join(allowed)}.")
    if config.positive_class is not None:
        if task == TaskType.regression:
            raise Invalid("positive_class only applies to classification.")
        if classes and config.positive_class not in classes:
            raise Invalid(f"positive_class must be one of: {', '.join(classes)}.")


def create_model(db: Session, data: ModelCreate, user_id: str | None) -> Model:
    if db.scalar(select(Model.id).where(Model.name == data.name)):
        raise Conflict(f"A model named '{data.name}' already exists.")
    _check_config(data.task_type, data.config, None)
    model = Model(
        name=data.name,
        description=data.description,
        task_type=data.task_type,
        config=data.config.model_dump(),
        created_by=user_id,
        versions=[],
    )
    db.add(model)
    db.flush()
    for kind, (severity, threshold) in DEFAULT_RULES.items():
        db.add(AlertRule(model_id=model.id, kind=kind, severity=severity, threshold=threshold))
    db.flush()
    db.refresh(model)
    return model


def update_model(db: Session, model: Model, data: ModelUpdate) -> Model:
    if data.description is not None:
        model.description = data.description
    if data.is_active is not None:
        model.is_active = data.is_active
    if data.config is not None:
        classes = model.versions[-1].reference_dataset.schema["classes"] if model.versions else None
        _check_config(model.task_type, data.config, classes)
        model.config = data.config.model_dump()
    db.flush()
    return model


def add_reference_dataset(
    db: Session,
    model: Model,
    stream: BinaryIO,
    filename: str | None,
    name: str,
    target: str | None,
    categorical: list[str],
    ignore: list[str],
) -> Dataset:
    key, sha, size = storage.save(stream, "datasets", "csv", get_settings().max_upload_mb)
    try:
        df = tabular.read_csv(storage.open_path(key))
        schema = tabular.infer_schema(
            df, target=target, categorical=categorical, ignore=ignore, task=model.task_type.value
        )
        dataset = Dataset(
            model_id=model.id,
            name=name,
            kind=DatasetKind.reference,
            filename=storage.safe_display_name(filename),
            storage_key=key,
            sha256=sha,
            size_bytes=size,
            row_count=len(df),
            column_count=len(df.columns),
            schema=schema,
            profile=tabular.profile(df, schema),
        )
        db.add(dataset)
        db.flush()
    except BaseException:
        storage.delete(key)
        raise
    return dataset


def create_version(db: Session, model: Model, data: VersionCreate) -> ModelVersion:
    dataset = get_dataset(db, data.reference_dataset_id)
    if dataset.model_id != model.id or dataset.kind != DatasetKind.reference:
        raise Invalid("reference_dataset_id must be a reference dataset of this model.")
    if any(v.version == data.version for v in model.versions):
        raise Conflict(f"Version '{data.version}' already exists for this model.")
    if data.class_labels and model.task_type == TaskType.regression:
        raise Invalid("class_labels only applies to classification.")
    _check_config(model.task_type, MonitoringConfig(**model.config), dataset.schema["classes"])
    version = ModelVersion(**data.model_dump(), model_id=model.id)
    model.versions.append(version)
    db.flush()
    db.refresh(version)
    return version


def attach_artifact(
    db: Session, version: ModelVersion, stream: BinaryIO, filename: str | None
) -> ModelVersion:
    if version.artifact:
        raise Conflict(
            "This version already has an artifact. Artifacts are immutable; register a new version."
        )
    suffix = (filename or "").rsplit(".", 1)[-1].lower()
    if suffix not in artifacts.FORMATS:
        raise Invalid(
            "Unsupported artifact format. Upload a .skops file or a native XGBoost .json/.ubj "
            "file. Pickle and joblib are refused because loading them can execute code."
        )
    key, sha, size = storage.save(stream, "artifacts", suffix, get_settings().max_artifact_mb)
    fmt = artifacts.FORMATS[suffix]
    try:
        estimator = artifacts.validate(
            storage.open_path(key), fmt, version, reference_features(version.reference_dataset)
        )
        version.artifact = {
            "key": key,
            "format": fmt,
            "sha256": sha,
            "size_bytes": size,
            "estimator": estimator,
            "filename": storage.safe_display_name(filename),
        }
        db.flush()
    except BaseException:
        storage.delete(key)
        raise
    return version


@lru_cache(maxsize=8)
def _reference_raw(key: str) -> pd.DataFrame:
    return tabular.read_csv(storage.open_path(key))


def reference_raw(dataset: Dataset) -> pd.DataFrame:
    """The reference file as text columns. Cached because stored datasets never change."""
    return _reference_raw(dataset.storage_key)


def reference_features(dataset: Dataset) -> pd.DataFrame:
    return tabular.typed_features(reference_raw(dataset), dataset.schema)
