import hashlib
import json
from contextlib import ExitStack, contextmanager
from datetime import timezone
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from sqlalchemy import select

from app.cruds.transactions import reserve_writer
from app.database import FILES_DIR, STORAGE_DIR
from app.errors import ApiProblem
from app.models import Asset, BuildingJob, Layer, SpatialObject
from app.schemas.layers import LayerInput, LayerOutput
from app.services import layers
from app.services.assets import lock_catalog
from app.services.building_height import BUILDING_LAYER_CATEGORY, model_building_height
from app.services.geojson_snapshot import encode, feature_value
from app.services.geojson_stream import features
from app.services.spatial import parse_geometry
from app.services.uploads import validate_geojson


SHANGHAI = ZoneInfo('Asia/Shanghai')
ACTIVE = ('queued', 'running')
MAX_BYTES = 256_000_000
MAX_VALID_IMAGE_SIDE = 4096
_job_operation_lock = Lock()
_using_job = {}
_deleting = {}


@contextmanager
def job_operation(identity, own, conflicting):
    with _job_operation_lock:
        if any(identity in pending for pending in conflicting):
            raise ApiProblem(409, 'BUILDING_JOB_BUSY', '任务正在处理，请稍后重试')
        own[identity] = own.get(identity, 0) + 1
    try:
        yield
    finally:
        with _job_operation_lock:
            own[identity] -= 1
            if not own[identity]:
                del own[identity]


def directory(job):
    return STORAGE_DIR / 'building-jobs' / job.id


def get_job(session, identity):
    job = session.get(BuildingJob, identity)
    if job is None:
        raise ApiProblem(404, 'BUILDING_JOB_NOT_FOUND', '建筑识别任务不存在')
    return job


def recent_jobs(session):
    return session.scalars(select(BuildingJob).order_by(BuildingJob.created_at.desc(), BuildingJob.id).limit(30))


def remote_request(method, path, **kwargs):
    url = os.environ.get('BUILDING_SERVICE_URL', 'http://127.0.0.1:18746').rstrip('/')
    token = os.environ.get('BUILDING_SERVICE_TOKEN', '')
    headers = kwargs.pop('headers', {})
    if token:
        headers = {**headers, 'Authorization': 'Bearer ' + token}
    try:
        response = httpx.request(method, url + path, headers=headers, timeout=25, trust_env=False, **kwargs)
        if response.status_code in (401, 403):
            raise ApiProblem(503, 'BUILDING_SERVICE_AUTH_FAILED', '建筑推理服务鉴权失败，请核对两端令牌')
        purging = kwargs.get('params', {}).get('purge') == 'true'
        if purging and response.status_code == 409:
            raise ApiProblem(409, 'BUILDING_JOB_BUSY', '建筑推理尚未退出，暂不能删除文件；请稍后重试，若持续不结束请重启建筑推理服务')
        if (not purging and response.status_code == 404 and method in ('GET', 'DELETE') and not path.endswith('/artifacts')
                and response.json() == {'detail': '任务不存在'}):
            return {'status': 'failed', 'error': '推理服务中没有该任务，请重试识别'}
        response.raise_for_status()
        return response.content if path.endswith('/artifacts') else response.json()
    except (httpx.HTTPError, ValueError) as failure:
        raise ApiProblem(503, 'BUILDING_SERVICE_UNAVAILABLE', '建筑推理服务暂不可用') from failure


def task_time(job):
    value = job.created_at
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def document(job, *, progress=None):
    prefix = f'/api/buildings/jobs/{job.id}'
    return {'id': job.id, 'status': job.status, 'error': job.error, 'bounds': job.bounds,
            'mode': 'provided' if (directory(job) / 'footprints.geojson').is_file() else 'auto',
            'created_at': task_time(job).isoformat(),
            'image_url': prefix + '/image',
            'progress': progress if job.status == 'running' else None,
            'artifact_url': prefix + '/artifacts' if job.status == 'succeeded' else None}


def start(session, job):
    identity = job.id
    if job.status != 'prepared':
        return job
    with job_operation(identity, _using_job, (_deleting,)):
        active = session.get(BuildingJob, identity, populate_existing=True)
        if active is None:
            raise ApiProblem(404, 'BUILDING_JOB_NOT_FOUND', '建筑识别任务不存在')
        return submit_prepared(session, active)


def submit_prepared(session, job):
    if job.status != 'prepared':
        return job
    # The local ID is a durable remote idempotency key across timeouts and restarts.
    session.commit()
    with ExitStack() as stack:
        files = {'image': ('input.tif', stack.enter_context((directory(job) / 'input.tif').open('rb')), 'image/tiff')}
        source = directory(job) / 'footprints.geojson'
        if source.is_file():
            files['footprints'] = (source.name, stack.enter_context(source.open('rb')), 'application/geo+json')
        remote = remote_request('POST', '/v1/jobs', files=files, headers={'Idempotency-Key': job.id})
    reserve_writer(session)
    session.refresh(job)
    if job.status == 'prepared':
        job.remote_id, job.status, job.error = remote['id'], remote['status'], remote.get('error', '')
    cancel_remote = job.status == 'cancelled' and not job.remote_id
    if cancel_remote:
        job.remote_id = remote['id']
    session.commit()
    if cancel_remote:
        remote_request('DELETE', f"/v1/jobs/{remote['id']}")
    return job


def prepare_footprints(session, path, bounds, upload, asset_id, version):
    if upload is not None and (asset_id or version):
        raise ApiProblem(422, 'BUILDING_INPUT_CONFLICT', '请选择图层或上传轮廓文件，不能同时使用')
    west, south, east, north = bounds
    if upload is not None:
        if upload.size is not None and upload.size > MAX_BYTES:
            raise ApiProblem(413, 'BUILDING_UPLOAD_TOO_LARGE', '建筑轮廓文件超过 256 MB')
        original = path.with_name('source.geojson')
        with original.open('wb') as target:
            shutil.copyfileobj(upload.file, target)
        items = features(original)
    else:
        asset = session.get(Asset, asset_id) if asset_id else None
        if not asset or asset.status != 'active' or asset.type != 'geojson' or not version:
            raise ApiProblem(422, 'BUILDING_LAYER_INVALID', '请选择可用的 GeoJSON 图层')
        rows = session.scalars(select(SpatialObject).where(
            SpatialObject.asset_id == asset_id, SpatialObject.asset_version == version,
            SpatialObject.east > west, SpatialObject.west < east,
            SpatialObject.north > south, SpatialObject.south < north,
        ).order_by(SpatialObject.feature_index))
        items = (feature_value(row) for row in rows)

    selected = []
    try:
        for feature in items:
            geometry = feature.get('geometry') or {}
            if not isinstance(geometry, dict) or geometry.get('type') not in ('Polygon', 'MultiPolygon'):
                continue
            if feature.get('properties') is not None and not isinstance(feature['properties'], dict):
                raise ValueError('轮廓属性必须为对象或 null')
            left, bottom, right, top = parse_geometry(geometry).bounds
            if right > west and left < east and top > south and bottom < north:
                selected.append(feature)
        if not selected:
            raise ValueError('影像范围内没有建筑面，请核对图层、选区和 WGS84 坐标')
        data = encode({'type': 'FeatureCollection', 'features': selected}).encode()
    except (ValueError, TypeError) as failure:
        raise ApiProblem(422, 'BUILDING_FOOTPRINTS_INVALID', f'轮廓无效，{failure}') from failure
    if len(data) > MAX_BYTES:
        raise ApiProblem(413, 'BUILDING_UPLOAD_TOO_LARGE', '轮廓超过 256 MB，请缩小选区')
    path.write_bytes(data)


def submit(session, path, key, footprints=None, footprint_asset_id=None, footprint_version=None):
    with rasterio.open(path) as image:
        if max(image.width, image.height) > MAX_VALID_IMAGE_SIDE:
            valid = image.dataset_mask() != 0
            rows = np.flatnonzero(valid.any(axis=1))
            columns = np.flatnonzero(valid.any(axis=0))
            if rows.size and columns.size and max(rows[-1] - rows[0], columns[-1] - columns[0]) >= MAX_VALID_IMAGE_SIDE:
                raise ApiProblem(422, 'BUILDING_IMAGE_TOO_LARGE', '有效影像超过 4096 × 4096 像素，请缩小选区或裁剪影像')
        bounds = list(transform_bounds(image.crs, 'EPSG:4326', *image.bounds))
    with path.open('rb') as data:
        digest = hashlib.file_digest(data, 'sha256').hexdigest()
    vector = path.with_name('footprints.geojson')
    if footprints is not None or footprint_asset_id is not None or footprint_version is not None:
        prepare_footprints(session, vector, bounds, footprints, footprint_asset_id, footprint_version)
    if vector.is_file():
        with vector.open('rb') as data:
            combined = hashlib.sha256(digest.encode())
            for chunk in iter(lambda: data.read(1024 * 1024), b''):
                combined.update(chunk)
            digest = combined.hexdigest()
    identity = str(uuid5(NAMESPACE_URL, 'city:building-job:' + key) if key else uuid4())
    reserve_writer(session)
    job = session.get(BuildingJob, identity)
    if job is not None and job.input_sha256 != digest:
        raise ApiProblem(409, 'BUILDING_REQUEST_CONFLICT', '幂等键已用于其他影像或轮廓')
    if job is None:
        if session.get(Asset, identity) is not None:
            raise ApiProblem(409, 'BUILDING_REQUEST_CONFLICT', '该任务已发布，请重新提交识别')
        job = BuildingJob(id=identity, input_sha256=digest, bounds=bounds)
        folder = directory(job)
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, folder / 'input.tif')
        if vector.is_file():
            shutil.copyfile(vector, folder / vector.name)
        else:
            (folder / vector.name).unlink(missing_ok=True)
        session.add(job)
    session.commit()
    return start(session, job)


def sync_active(session, job, method):
    if job.status not in ACTIVE:
        return job, None
    remote = remote_request(method, f'/v1/jobs/{job.remote_id}')
    reserve_writer(session)
    session.refresh(job)
    progress = None
    if job.status in ACTIVE and not (job.status == 'running' and remote['status'] == 'queued'):
        job.status, job.error = remote['status'], remote.get('error', '')
        progress = remote.get('progress')
    session.commit()
    return job, progress


def refresh(session, job):
    job, _ = sync_active(session, job, 'GET')
    return job


def cancel(session, job):
    if job.status == 'prepared':
        # A concurrent submission may have saved its remote ID since the initial read.
        reserve_writer(session)
        session.refresh(job)
        if job.status == 'prepared':
            job.status = 'cancelled'
        session.commit()
    job, _ = sync_active(session, job, 'DELETE')
    return job


def delete(session, identity):
    with job_operation(identity, _deleting, (_using_job, _deleting)):
        job = get_job(session, identity)
        if job.status in ACTIVE:
            raise ApiProblem(409, 'BUILDING_JOB_BUSY', '请先取消识别或等待任务完成')
        params = {'purge': 'true'}
        if not job.remote_id:
            params['idempotency_key'] = job.id
        result = remote_request('DELETE', f'/v1/jobs/{job.remote_id or job.id}', params=params)
        if not result.get('purged'):
            raise ApiProblem(503, 'BUILDING_PURGE_UNAVAILABLE', '推理服务尚未清理任务，请更新推理服务或重试')
        folder = directory(job)
        if folder.resolve().parent != folder.parent.resolve():
            raise ApiProblem(409, 'BUILDING_JOB_DIRECTORY', '任务目录无效')
        try:
            if folder.exists():
                shutil.rmtree(folder)
        except OSError as failure:
            raise ApiProblem(503, 'BUILDING_PURGE_UNAVAILABLE', '暂时无法清理任务文件，请重试删除') from failure
        session.delete(job)
        session.commit()


def artifact(session, job):
    if refresh(session, job).status != 'succeeded':
        raise ApiProblem(409, 'BUILDING_RESULT_NOT_READY', '建筑成果尚未生成')
    path = directory(job) / 'buildings.geojson'
    if not path.is_file():
        data = remote_request('GET', f'/v1/jobs/{job.remote_id}/artifacts')
        with TemporaryDirectory(dir=path.parent) as work:
            candidate = Path(work) / path.name
            candidate.write_bytes(data)
            validate_geojson(candidate)
            candidate.replace(path)
    return path


def publish(session, job, display='model'):
    with job_operation(job.id, _using_job, (_deleting,)):
        if display == 'heatmap':
            from app.services.building_heatmap import job_grid
            if not job_grid(session, job)['building_count']:
                raise ApiProblem(422, 'BUILDING_HEIGHT_EMPTY', '没有有效估高，无法发布高度热图')
        return publish_result(session, job, display)


def publish_result(session, job, display='model'):
    path = artifact(session, job)
    lock_catalog(session)
    existing = session.scalar(select(Layer).where(Layer.asset_id == job.id, Layer.building_display == display))
    if existing is not None:
        return LayerOutput.model_validate(existing)
    sibling = session.scalar(select(Layer).where(Layer.asset_id == job.id))
    if sibling is not None:
        from app.cruds.layers import next_layer_order
        result = Layer(id=str(uuid4()), name=('高度热图 ' if display == 'heatmap' else '建筑轮廓 ') + task_time(job).astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M'),
                       type=sibling.type, url=sibling.url, category=sibling.category, source=sibling.source,
                       asset_id=sibling.asset_id, asset_version=sibling.asset_version, map_attached=True,
                       building_display=display, map_opacity=.6 if display == 'heatmap' else 1,
                       orderable=display == 'heatmap', map_order=next_layer_order(session))
        session.add(result)
        session.commit()
        return LayerOutput.model_validate(result)
    document = json.loads(path.read_bytes())
    source = '已有轮廓' if (directory(job) / 'footprints.geojson').is_file() else 'SAMPolyBuild WHU-Mix'
    if source != '已有轮廓' and any((feature.get('properties') or {}).get('footprint_model') == 'Pix2Poly WHU'
                                for feature in document['features']):
        source = 'Pix2Poly WHU'
    body = LayerInput(name=('高度热图 ' if display == 'heatmap' else '建筑轮廓 ') + task_time(job).astimezone(SHANGHAI).strftime('%Y-%m-%d %H:%M'),
                      type='geojson', url=f'/data-files/{job.id}/data.geojson',
                      category=BUILDING_LAYER_CATEGORY, source=f'{source} · RS3DAda')
    temporary = STORAGE_DIR / 'tmp'
    temporary.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=temporary) as work:
        content = Path(work)
        for feature in document['features']:
            geometry = feature.get('geometry') or {}
            properties = feature.get('properties') or {}
            height = model_building_height(geometry.get('type'), properties)
            if height is not None:
                properties['map_extrude_height_m'] = height
                feature['properties'] = properties
        (content / 'data.geojson').write_text(encode(document), encoding='utf-8')
        session.info['upload'] = True
        result = layers._publish_asset(session, body, job.id, content, FILES_DIR / job.id,
                                      path.name, 'geojson', 'WGS84；候选建筑估高单位为米', None, lambda: None,
                                      map_attached=True, building_display=display)
        return LayerOutput.model_validate(result)
