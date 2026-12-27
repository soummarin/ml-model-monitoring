from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from modelpulse.api.deps import Db, Engineer, Viewer
from modelpulse.models import Dataset, DatasetKind, Model, ModelVersion
from modelpulse.schemas import (
    DatasetDetail,
    DatasetOut,
    ModelCreate,
    ModelOut,
    ModelUpdate,
    VersionCreate,
    VersionOut,
    VersionUpdate,
)
from modelpulse.services import explainability, registry

router = APIRouter(tags=["registry"])


def _csv_list(value: str) -> list[str]:
    return [x.strip() for x in value.split(",") if x.strip()]


@router.get("/models", response_model=list[ModelOut])
def list_models(_: Viewer, db: Db) -> list[Model]:
    return list(
        db.scalars(select(Model).options(selectinload(Model.versions)).order_by(Model.created_at))
    )


@router.post("/models", response_model=ModelOut, status_code=201)
def create_model(p: Engineer, data: ModelCreate, db: Db) -> Model:
    return registry.create_model(db, data, p.user_id)


@router.get("/models/{model_id}", response_model=ModelOut)
def get_model(_: Viewer, model_id: str, db: Db) -> Model:
    return registry.get_model(db, model_id)


@router.patch("/models/{model_id}", response_model=ModelOut)
def update_model(_: Engineer, model_id: str, data: ModelUpdate, db: Db) -> Model:
    return registry.update_model(db, registry.get_model(db, model_id), data)


@router.post("/models/{model_id}/versions", response_model=VersionOut, status_code=201)
def create_version(_: Engineer, model_id: str, data: VersionCreate, db: Db) -> ModelVersion:
    return registry.create_version(db, registry.get_model(db, model_id), data)


@router.get("/versions/{version_id}", response_model=VersionOut)
def get_version(_: Viewer, version_id: str, db: Db) -> ModelVersion:
    return registry.get_version(db, version_id)


@router.patch("/versions/{version_id}", response_model=VersionOut)
def update_version(_: Engineer, version_id: str, data: VersionUpdate, db: Db) -> ModelVersion:
    version = registry.get_version(db, version_id)
    version.is_active = data.is_active
    return version


@router.put("/versions/{version_id}/artifact", response_model=VersionOut)
def upload_artifact(
    _: Engineer, version_id: str, file: Annotated[UploadFile, File()], db: Db
) -> ModelVersion:
    version = registry.get_version(db, version_id)
    return registry.attach_artifact(db, version, file.file, file.filename)


@router.get("/versions/{version_id}/importance")
def importance(_: Viewer, version_id: str, db: Db) -> dict[str, object]:
    return explainability.global_importance(db, registry.get_version(db, version_id))


@router.get("/datasets", response_model=list[DatasetOut])
def list_datasets(
    _: Viewer, db: Db, model_id: str | None = None, kind: DatasetKind | None = None
) -> list[Dataset]:
    q = select(Dataset).order_by(Dataset.created_at.desc()).limit(500)
    if model_id:
        q = q.where(Dataset.model_id == model_id)
    if kind:
        q = q.where(Dataset.kind == kind)
    return list(db.scalars(q))


@router.get("/datasets/{dataset_id}", response_model=DatasetDetail)
def get_dataset(_: Viewer, dataset_id: str, db: Db) -> Dataset:
    return registry.get_dataset(db, dataset_id)


@router.post("/models/{model_id}/reference-datasets", response_model=DatasetDetail, status_code=201)
def upload_reference(
    _: Engineer,
    model_id: str,
    db: Db,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=200)],
    target: Annotated[str | None, Form()] = None,
    categorical: Annotated[str, Form(description="Comma-separated columns")] = "",
    ignore: Annotated[str, Form(description="Comma-separated columns")] = "",
) -> Dataset:
    return registry.add_reference_dataset(
        db,
        registry.get_model(db, model_id),
        file.file,
        file.filename,
        name.strip(),
        (target or "").strip() or None,
        _csv_list(categorical),
        _csv_list(ignore),
    )
