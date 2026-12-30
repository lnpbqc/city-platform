import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Header, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from rasterio.errors import RasterioError

from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.routers.dependencies import SessionDep
from app.schemas.oem import ImagePlacement
from app.services import building_jobs as jobs
from app.services.oem.capture import write_capture
from app.services.oem.images import inspect, pixels, place_image, png, preview_image, write_registered_image

router = APIRouter(prefix='/api/buildings/jobs')
task_router = APIRouter(prefix='/api/buildings/tasks')
RequestKey = Annotated[str | None, Header(alias='Idempotency-Key', max_length=200)]


def staging():
    root = STORAGE_DIR / 'tmp'
    root.mkdir(exist_ok=True)
    return TemporaryDirectory(prefix='building-input-', dir=root)


class BuildingTaskInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    name: str = Field(min_length=1, max_length=120)


@task_router.get('')
def tasks(session: SessionDep):
    return [jobs.task_document(task) for task in jobs.list_tasks(session)]


@task_router.post('', status_code=201)
def create_task(body: BuildingTaskInput, session: SessionDep):
    return jobs.task_document(jobs.create_task(session, body.name))


@task_router.patch('/{identity}')
def rename_task(identity: str, body: BuildingTaskInput, session: SessionDep):
    task = jobs.get_task(session, identity, for_update=True)
    task.name = body.name
    session.commit()
    return jobs.task_document(task)


@task_router.delete('/{identity}', status_code=204)
def delete_task(identity: str, session: SessionDep):
    jobs.delete_task(session, identity)
    return Response(status_code=204)


@router.get('')
def recent(session: SessionDep, task_id: str | None = None):
    return [jobs.document(job) for job in jobs.recent_jobs(session, task_id)]


def stage_upload(work, image):
    extension = Path(image.filename or '').suffix.lower()
    if extension not in ('.tif', '.tiff', '.jpg', '.jpeg', '.png'):
        raise ApiProblem(422, 'BUILDING_IMAGE_INVALID', '请选择 GeoTIFF、JPG 或 PNG')
    path = Path(work) / ('original' + extension)
    total = 0
    with path.open('wb') as target:
        while chunk := image.file.read(1024 * 1024):
            total += len(chunk)
            if total > jobs.MAX_BYTES:
                raise ApiProblem(413, 'BUILDING_UPLOAD_TOO_LARGE', '影像文件超过 256 MB')
            target.write(chunk)
    return path, inspect(path, extension)


@router.post('/inspect')
def inspect_upload(image: Annotated[UploadFile, File()]):
    with staging() as work:
        try:
            path, info = stage_upload(work, image)
            thumbnail = base64.b64encode(png(pixels(path, info, thumbnail=True))).decode()
            return {'image_info': info, 'image_url': 'data:image/png;base64,' + thumbnail}
        except (ValueError, OSError, RasterioError) as failure:
            raise ApiProblem(422, 'BUILDING_IMAGE_INVALID', str(failure)) from failure


@router.post('/placement-preview')
def placement_preview(image: Annotated[UploadFile, File()], placement: Annotated[str, Form()]):
    with staging() as work:
        try:
            path, info = stage_upload(work, image)
            return preview_image(path, info, ImagePlacement.model_validate_json(placement))
        except (ValueError, OSError, RasterioError) as failure:
            raise ApiProblem(422, 'BUILDING_IMAGE_INVALID', str(failure)) from failure


@router.post('/capture', status_code=201)
def capture(session: SessionDep, manifest: Annotated[str, Form()],
            tiles: Annotated[list[UploadFile], File(alias='files')], task_id: Annotated[str, Form()],
            idempotency_key: RequestKey = None,
            footprints: UploadFile | None = None, footprint_asset_id: Annotated[str | None, Form()] = None,
            footprint_version: Annotated[str | None, Form()] = None):
    jobs.get_task(session, task_id)
    with staging() as work:
        path = Path(work) / 'input.tif'
        try:
            write_capture(path, manifest, tiles)
        except (ValueError, TypeError, KeyError, OSError, RasterioError) as failure:
            raise ApiProblem(422, 'BUILDING_CAPTURE_INVALID', str(failure)) from failure
        return jobs.document(jobs.submit(session, path, idempotency_key, footprints, footprint_asset_id, footprint_version, task_id=task_id))


@router.post('/upload', status_code=201)
def upload(session: SessionDep, image: Annotated[UploadFile, File()],
           task_id: Annotated[str, Form()],
           placement: Annotated[str, Form()] = '{}', idempotency_key: RequestKey = None,
           footprints: UploadFile | None = None, footprint_asset_id: Annotated[str | None, Form()] = None,
           footprint_version: Annotated[str | None, Form()] = None):
    jobs.get_task(session, task_id)
    with staging() as work:
        path = Path(work) / 'input.tif'
        try:
            original, info = stage_upload(work, image)
            geo = place_image(info, ImagePlacement.model_validate_json(placement))
            write_registered_image(path, original, info, geo)
        except (ValueError, OSError, RasterioError) as failure:
            raise ApiProblem(422, 'BUILDING_IMAGE_INVALID', str(failure)) from failure
        return jobs.document(jobs.submit(session, path, idempotency_key, footprints, footprint_asset_id, footprint_version, task_id=task_id))


@router.get('/{identity}')
def status(identity: str, session: SessionDep):
    job, progress = jobs.sync_active(session, jobs.get_job(session, identity), 'GET')
    return jobs.document(job, progress=progress)


@router.delete('/{identity}')
def cancel(identity: str, session: SessionDep, purge: bool = False):
    if purge:
        jobs.delete(session, identity)
        return Response(status_code=204)
    return jobs.document(jobs.cancel(session, jobs.get_job(session, identity)))


@router.post('/{identity}/retry', status_code=201)
def retry(identity: str, session: SessionDep, idempotency_key: RequestKey = None):
    job = jobs.get_job(session, identity)
    if job.status == 'prepared':
        return jobs.document(jobs.start(session, job))
    if job.status not in ('failed', 'cancelled'):
        raise ApiProblem(409, 'BUILDING_RETRY_CONFLICT', '只有失败或已取消的识别任务可以重试')
    return jobs.document(jobs.submit(session, jobs.directory(job) / 'input.tif', idempotency_key, task_id=job.task_id))


@router.get('/{identity}/image')
def image(identity: str, session: SessionDep):
    job = jobs.get_job(session, identity)
    return FileResponse(jobs.directory(job) / 'input.tif', media_type='image/tiff')


@router.get('/{identity}/overlay')
def overlay(identity: str, session: SessionDep):
    job = jobs.get_job(session, identity)
    path = jobs.directory(job) / 'input.tif'
    data = preview_image(path, inspect(path, '.tif'), ImagePlacement())
    return {'overlay_url': data['overlay_url'], 'overlay_bounds': data['overlay_bounds']}


@router.get('/{identity}/artifacts')
def artifact(identity: str, session: SessionDep):
    path = jobs.artifact(session, jobs.get_job(session, identity))
    return FileResponse(path, media_type='application/geo+json', filename='buildings.geojson')


@router.post('/{identity}/publish')
def publish(identity: str, session: SessionDep, display: Literal['model', 'heatmap'] = 'model'):
    return jobs.publish(session, jobs.get_job(session, identity), display)


@router.get('/{identity}/heatmap')
def heatmap(identity: str, session: SessionDep):
    from app.services.building_heatmap import job_grid
    return job_grid(session, jobs.get_job(session, identity))
