"""Management API for standardized urban-representation model and dataset packages."""

from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse

from app.routers.dependencies import SessionDep
from app.schemas.representation import RunCreateInput
from app.services import representation_packages as packages
from app.services import representation_runs as runs


router = APIRouter(prefix="/api/urban-representation", tags=["urban-representation-registry"])


@router.get("/package-policy")
def get_package_policy():
    return packages.package_policy()


@router.get("/model-packages")
def list_model_packages(session: SessionDep):
    return packages.list_models(session)


@router.post("/model-packages", status_code=201)
def upload_model_package(
    response: Response,
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=80)],
    description: Annotated[str, Form(max_length=500)] = "",
):
    record, deduplicated = packages.store_package(
        session,
        expected_type="model",
        stream=file.file,
        filename=file.filename,
        display_name=name,
        description=description,
    )
    if deduplicated:
        response.status_code = 200
    return {"item": packages.model_upload_payload(session, record), "deduplicated": deduplicated}


@router.get("/model-packages/{package_id}")
def get_model_package(package_id: str, session: SessionDep):
    return packages.get_model(session, package_id)


@router.delete("/model-packages/{package_id}")
def delete_model_package(package_id: str, session: SessionDep):
    return packages.delete_package(session, "model", package_id)


@router.get("/data-packages")
def list_data_packages(session: SessionDep):
    return packages.list_data_packages(session)


@router.post("/data-packages", status_code=201)
def upload_data_package(
    response: Response,
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=80)],
    description: Annotated[str, Form(max_length=500)] = "",
):
    record, deduplicated = packages.store_package(
        session,
        expected_type="dataset",
        stream=file.file,
        filename=file.filename,
        display_name=name,
        description=description,
    )
    if deduplicated:
        response.status_code = 200
    return {"item": packages.data_upload_payload(session, record), "deduplicated": deduplicated}


@router.get("/data-packages/{package_id}")
def get_data_package(package_id: str, session: SessionDep):
    return packages.get_data_package(session, package_id)


@router.delete("/data-packages/{package_id}")
def delete_data_package(package_id: str, session: SessionDep):
    return packages.delete_package(session, "dataset", package_id)


@router.get("/compatibility")
def get_compatibility(
    session: SessionDep,
    model_package_id: str = Query(min_length=1, max_length=64),
    data_package_id: str = Query(min_length=1, max_length=64),
):
    return packages.get_compatibility(session, model_package_id, data_package_id)


@router.post("/runs", status_code=202)
def create_run(payload: RunCreateInput, response: Response, session: SessionDep):
    run_id = runs.create_run(session, payload.model_package_id, payload.data_package_id, payload.mode)
    response.headers["Location"] = f"/api/urban-representation/runs/{run_id}"
    return runs.run_document(runs.get_run(session, run_id), detail=True)


@router.get("/runs")
def list_runs(session: SessionDep, limit: int = Query(default=30, ge=1, le=100)):
    return runs.list_runs(session, limit)


@router.get("/runs/{run_id}")
def get_run(run_id: str, session: SessionDep):
    return runs.run_document(runs.get_run(session, run_id), detail=True)


@router.get("/runs/{run_id}/predictions")
def get_run_predictions(
    run_id: str,
    session: SessionDep,
    format: Literal["csv", "json"] = Query(default="csv"),
):
    run = runs.get_run(session, run_id)
    if format == "json":
        return runs.read_prediction_rows(run)
    path = runs.predictions_file(run)
    return FileResponse(
        path,
        media_type="text/csv; charset=utf-8",
        filename=f"urban-representation-{run_id}.csv",
    )


@router.get("/runs/{run_id}/map")
def get_run_map(
    run_id: str,
    session: SessionDep,
    task: str = Query(min_length=1, max_length=80),
    display: Literal["prediction", "error", "reference"] = Query(default="prediction"),
):
    return runs.read_map_geojson(session, runs.get_run(session, run_id), task, display)
