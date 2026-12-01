from uuid import uuid4
import hashlib

from fastapi import APIRouter, Form, Header, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select

from app.cruds.transactions import reserve_writer
from app.errors import ApiProblem
from app.models import OemBatch, OemResult, OemPublication, OemTask, ThematicGroup, OemOperation
from app.routers.dependencies import SessionDep
from app.schemas.oem import NameInput, PublishInput, ImagePlacement, ResultInput, ResultChoiceInput
from app.services.oem.assets import CLASSES, provenance
from app.services.oem.capture import prepare_image
from app.services.oem.comparison import describe, render_tile
from app.services.oem.publication import group_output, publish, ensure_task_idle
from app.services.oem.worker import service_config

router = APIRouter(prefix='/api/oem', tags=['oem'])


def task_deletion_set(session, body):
    ids = body.get('ids', [])
    if not isinstance(ids, list) or not all(isinstance(value, str) for value in ids):
        raise ApiProblem(422, 'OEM_TASK_SELECTION', '请选择要删除的任务')
    ids = list(dict.fromkeys(ids))
    if body.get('all'):
        ids = list(session.scalars(select(OemTask.id).order_by(OemTask.id)))
    if not ids or not all(isinstance(value, str) for value in ids):
        raise ApiProblem(422, 'OEM_TASK_SELECTION', '请选择要删除的任务')
    return sorted(ids)


def bulk_preview(session, body):
    import json
    from app.services.oem.management import preview
    ids = task_deletion_set(session, body)
    previews = [preview(session, 'tasks', identity) for identity in ids]
    token = hashlib.sha256(json.dumps([row['preview_token'] for row in previews]).encode()).hexdigest()
    return {'ids': ids, 'tasks': previews, 'preview_token': token,
        'task_count': len(ids), 'batch_count': sum(row['batch_count'] for row in previews),
        'layer_count': sum(row['layer_count'] for row in previews)}


@router.post('/task-deletion-preview')
def preview_tasks(body: dict, session: SessionDep):
    return bulk_preview(session, body)


@router.delete('/tasks', status_code=202)
def delete_tasks(body: dict, session: SessionDep,
                 idempotency_key: str = Header(min_length=1, max_length=120)):
    from app.services.oem.management import output, schedule, management_queue
    reserve_writer(session)
    ids = body.get('ids', [])
    if not isinstance(ids, list) or not all(isinstance(value, str) for value in ids):
        raise ApiProblem(422, 'OEM_TASK_SELECTION', '请选择要删除的任务')
    ids = sorted(set(ids))
    previous = [session.scalar(select(OemOperation).where(OemOperation.key == f'{idempotency_key}:{identity}')) for identity in ids]
    if previous and all(previous):
        return [output(record) for record in previous]
    current = bulk_preview(session, body)
    if current['preview_token'] != body.get('preview_token'):
        raise ApiProblem(409, 'OEM_DELETE_CHANGED', '任务内容或引用已变化，请重新确认')
    results = [schedule(session, 'tasks', row['id'], row['preview_token'], f"{idempotency_key}:{row['id']}", commit=False) for row in current['tasks']]
    session.commit()
    management_queue.wake.set()
    return results


@router.get('/operations')
def operations(session: SessionDep):
    from app.services.oem.management import output
    return [output(row) for row in session.scalars(select(OemOperation).where(OemOperation.status != 'succeeded')
        .order_by(OemOperation.created_at.desc()).limit(100))]


@router.get('/operations/{identity}')
def operation(identity: str, session: SessionDep):
    from app.services.oem.management import output
    return output(require(session, OemOperation, identity))


@router.post('/operations/{identity}/retry', status_code=202)
def retry_operation(identity: str, session: SessionDep):
    from app.services.oem.management import retry
    return retry(session, require(session, OemOperation, identity))


@router.get('/{kind}/{identity}/deletion-preview')
def deletion_preview(kind: str, identity: str, session: SessionDep):
    if kind not in ('tasks', 'batches'):
        raise ApiProblem(404, 'NOT_FOUND', '不支持此删除对象')
    from app.services.oem.management import preview
    return preview(session, kind, identity)


@router.delete('/{kind}/{identity}', status_code=202)
def delete_oem(kind: str, identity: str, body: dict, session: SessionDep,
               idempotency_key: str | None = Header(default=None, min_length=1, max_length=200)):
    if kind not in ('tasks', 'batches'):
        raise ApiProblem(404, 'NOT_FOUND', '不支持此删除对象')
    from app.services.oem.management import schedule
    return schedule(session, kind, identity, body.get('preview_token'), idempotency_key)


def require(session, model, identity):
    record = session.get(model, identity)
    if record is None or (model in (OemBatch, OemResult) and record.deleted_at is not None):
        raise ApiProblem(404, 'OEM_NOT_FOUND', '任务、批次或区域组不存在')
    return record


def task_output(record):
    return {'id': record.id, 'name': record.name, 'group_id': record.group_id, 'created_at': record.created_at}


def batch_output(session, record):
    from app.services.oem.results import active, output
    running = active(session, record.id)
    results = session.scalars(select(OemResult).where(OemResult.batch_id == record.id, OemResult.deleted_at.is_(None))
        .order_by(OemResult.created_at.desc(), OemResult.id.desc()))
    publications = session.scalars(select(OemPublication).where(OemPublication.batch_id == record.id))
    return {'id': record.id, 'task_id': record.task_id, 'status': record.status, 'stage': record.stage,
        'progress': record.progress, 'error': record.error, 'input_asset_id': record.input_asset_id,
        'result_asset_id': record.result_asset_id, 'original_asset_id': record.original_asset_id, 'created_at': record.created_at,
        'published_groups': [row.group_id for row in publications], **record.document,
        'current_result_id': record.current_result_id, 'pending_result_id': record.pending_result_id,
        'active_result_id': running.id if running else None, 'results': [output(row) for row in results]}


@router.get('/models')
def models():
    from app.services.oem.results import model_catalog
    return model_catalog()


@router.get('/batches/{identity}/results')
def batch_results(identity: str, session: SessionDep):
    from app.services.oem.results import output
    require(session, OemBatch, identity)
    return [output(row) for row in session.scalars(select(OemResult).where(OemResult.batch_id == identity,
        OemResult.deleted_at.is_(None)).order_by(OemResult.created_at.desc(), OemResult.id.desc()))]


@router.post('/batches/{identity}/results', status_code=201)
def create_result(identity: str, body: ResultInput, session: SessionDep,
                  idempotency_key: str | None = Header(default=None, min_length=1, max_length=200)):
    from app.services.oem.results import create, output
    return output(create(session, require(session, OemBatch, identity), body.model_id, idempotency_key))


@router.get('/results/{identity}')
def get_result(identity: str, session: SessionDep):
    from app.services.oem.results import output
    record = require(session, OemResult, identity)
    require(session, OemBatch, record.batch_id)
    return output(record)


@router.post('/results/{identity}/{verb}')
def result_action(identity: str, verb: str, session: SessionDep):
    from app.services.oem.results import action, output
    if verb not in ('cancel', 'retry'):
        raise ApiProblem(404, 'NOT_FOUND', '不支持此识别操作')
    record = require(session, OemResult, identity)
    require(session, OemBatch, record.batch_id)
    return output(action(session, record, verb))


@router.post('/batches/{identity}/result-choice-preview')
def result_choice_preview(identity: str, body: ResultChoiceInput, session: SessionDep):
    from app.services.oem.results import choice_preview
    return choice_preview(session, require(session, OemBatch, identity), body.keep_result_id)


@router.post('/batches/{identity}/result-choice', status_code=202)
def result_choice(identity: str, body: ResultChoiceInput, session: SessionDep,
                  idempotency_key: str | None = Header(default=None, min_length=1, max_length=200)):
    from app.services.oem.results import choose
    return choose(session, require(session, OemBatch, identity), body.keep_result_id, body.preview_token, idempotency_key)


@router.get('/status')
def status():
    url, _ = service_config()
    return {'configured': bool(url), 'classes': CLASSES, 'warning_pixels': 16_000_000, 'max_pixels': 64_000_000,
            'image_upload_max_bytes': 1024 ** 3}


@router.get('/tasks')
def tasks(session: SessionDep, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    from sqlalchemy import func
    total = session.scalar(select(func.count()).select_from(OemTask))
    records = session.scalars(select(OemTask).order_by(OemTask.created_at.desc()).offset((page-1)*page_size).limit(page_size))
    return {'items': [task_output(row) for row in records], 'total': total, 'page': page, 'page_size': page_size}


@router.post('/tasks', status_code=201)
def create_task(body: NameInput, session: SessionDep):
    record = OemTask(id=str(uuid4()), name=body.name)
    session.add(record)
    session.commit()
    return task_output(record)


@router.get('/tasks/{identity}')
def get_task(identity: str, session: SessionDep):
    return task_output(require(session, OemTask, identity))


@router.patch('/tasks/{identity}')
def rename_task(identity: str, body: NameInput, session: SessionDep):
    reserve_writer(session)
    record = require(session, OemTask, identity)
    ensure_task_idle(session, identity)
    from app.services.oem.publication import rename_task as rename
    rename(session, record, body.name)
    session.commit()
    return task_output(record)


@router.get('/tasks/{identity}/batches')
def batches(identity: str, session: SessionDep):
    require(session, OemTask, identity)
    return [batch_output(session, row) for row in session.scalars(select(OemBatch).where(OemBatch.task_id == identity, OemBatch.deleted_at.is_(None))
        .order_by(OemBatch.created_at.desc(), OemBatch.id))]


@router.post('/tasks/{identity}/batches', status_code=201)
def create_batch(identity: str, session: SessionDep, files: list[UploadFile], manifest: str = Form(),
                 idempotency_key: str | None = Header(default=None, min_length=1, max_length=200)):
    task = require(session, OemTask, identity)
    reserve_writer(session)
    ensure_task_idle(session, identity)
    digest = hashlib.sha256(manifest.encode('utf-8'))
    for file in files:
        while chunk := file.file.read(1024 * 1024):
            digest.update(chunk)
        file.file.seek(0)
    if idempotency_key:
        previous = session.scalar(select(OemBatch).where(OemBatch.task_id == identity,
            OemBatch.document['capture_key'].as_string() == idempotency_key))
        if previous:
            if previous.document.get('capture_sha256') != digest.hexdigest():
                raise ApiProblem(409, 'IDEMPOTENCY_CONFLICT', '幂等键已用于不同选区或影像')
            return batch_output(session, previous)
    asset, document = prepare_image(session, manifest, files, task.name)
    document.update(capture_key=idempotency_key, capture_sha256=digest.hexdigest())
    record = OemBatch(id=str(uuid4()), task_id=identity, input_asset_id=asset.id, document=document)
    provenance(asset, task, 'input', record.id)
    session.add(record)
    session.commit()
    return batch_output(session, record)


@router.post('/tasks/{identity}/images', status_code=201)
def upload_image(identity: str, session: SessionDep, file: UploadFile,
                 idempotency_key: str | None = Header(default=None, min_length=1, max_length=200)):
    from app.services.oem.images import upload_image as upload
    task = require(session, OemTask, identity)
    reserve_writer(session)
    ensure_task_idle(session, identity)
    return batch_output(session, upload(session, task, file, idempotency_key))


def image_batch(session, identity):
    record = require(session, OemBatch, identity)
    if not record.original_asset_id or record.status not in ('positioning', 'prepared'):
        raise ApiProblem(409, 'OEM_PLACEMENT_STATE', '仅未提交识别的上传影像可以调整位置')
    ensure_task_idle(session, record.task_id)
    if session.scalar(select(OemResult.id).where(OemResult.batch_id == record.id).limit(1)):
        raise ApiProblem(409, 'OEM_INPUT_FROZEN', '此影像已有识别记录，重新定位请添加新范围')
    return record


@router.get('/batches/{identity}/image-preview')
def image_preview(identity: str, session: SessionDep):
    from app.services.oem.images import thumbnail
    record = require(session, OemBatch, identity)
    if not record.original_asset_id:
        raise ApiProblem(404, 'OEM_IMAGE_NOT_FOUND', '此批次没有原始上传文件')
    return Response(thumbnail(session, record), media_type='image/png', headers={'Cache-Control': 'private, max-age=3600'})


@router.post('/batches/{identity}/placement-preview')
def placement_preview(identity: str, body: ImagePlacement, session: SessionDep):
    from app.services.oem.images import preview
    try:
        return preview(session, image_batch(session, identity), body)
    except ValueError as error:
        raise ApiProblem(422, 'OEM_PLACEMENT_INVALID', str(error)) from error


@router.post('/batches/{identity}/prepare-image')
def prepare_image_upload(identity: str, body: ImagePlacement, session: SessionDep):
    from app.services.oem.images import prepare
    reserve_writer(session)
    record = image_batch(session, identity)
    try:
        return batch_output(session, prepare(session, require(session, OemTask, record.task_id), record, body))
    except ValueError as error:
        raise ApiProblem(422, 'OEM_PLACEMENT_INVALID', str(error)) from error


@router.get('/batches/{identity}')
def batch(identity: str, session: SessionDep):
    return batch_output(session, require(session, OemBatch, identity))


def action(identity: str, action: str, session: SessionDep):
    if action not in ('submit', 'cancel', 'retry'):
        raise ApiProblem(404, 'NOT_FOUND', '操作不存在')
    reserve_writer(session)
    record = require(session, OemBatch, identity)
    ensure_task_idle(session, record.task_id)
    from app.services.oem import results
    running = results.active(session, identity)
    if action == 'cancel':
        if running:
            results.action(session, running, 'cancel')
        elif record.status == 'prepared':
            record.status, record.stage = 'cancelled', '已取消'
            session.commit()
    elif action == 'submit' and record.status in ('queued', 'running', 'succeeded'):
        pass
    elif (action == 'submit' and record.status == 'prepared') or (action == 'retry' and record.status in ('failed', 'cancelled')):
        failed = session.scalar(select(OemResult).where(OemResult.batch_id == identity, OemResult.deleted_at.is_(None),
            OemResult.status.in_(('failed', 'cancelled'))).order_by(OemResult.created_at.desc(), OemResult.id.desc()).limit(1))
        if action == 'retry' and failed:
            results.action(session, failed, 'retry')
        else:
            results.create(session, record)
    else:
        raise ApiProblem(409, 'OEM_STATE_CONFLICT', '当前批次状态不允许此操作')
    return batch_output(session, record)


@router.post('/batches/{identity}/submit')
def submit_batch(identity: str, session: SessionDep):
    return action(identity, 'submit', session)


@router.post('/batches/{identity}/cancel')
def cancel_batch(identity: str, session: SessionDep):
    return action(identity, 'cancel', session)


@router.post('/batches/{identity}/retry')
def retry_batch(identity: str, session: SessionDep):
    return action(identity, 'retry', session)


@router.post('/batches/{identity}/publish')
def publish_batch(identity: str, body: PublishInput, session: SessionDep, idempotency_key: str | None = Header(default=None, min_length=1, max_length=200)):
    return publish(session, require(session, OemBatch, identity), body, idempotency_key)


@router.get('/groups')
def groups(session: SessionDep):
    return [group_output(session, row) for row in session.scalars(select(ThematicGroup).order_by(ThematicGroup.name))]


@router.get('/groups/{identity}')
def group(identity: str, session: SessionDep):
    return group_output(session, require(session, ThematicGroup, identity))


@router.patch('/groups/{identity}')
def rename_group(identity: str, body: NameInput, session: SessionDep):
    record = require(session, ThematicGroup, identity)
    ensure_task_idle(session, record.task_id)
    from app.services.oem.publication import rename_task as rename
    rename(session, require(session, OemTask, record.task_id), body.name)
    session.commit()
    return group_output(session, record)


@router.get('/comparison')
def comparison(session: SessionDep, batch_id: str | None = None, group_id: str | None = None, version: int | None = None, result_id: str | None = None):
    return describe(session, batch_id, group_id, version, result_id)


@router.get('/tiles/{kind}/{z}/{x}/{y}.png')
def tile(kind: str, z: int, x: int, y: int, session: SessionDep, batch_id: str | None = None,
         group_id: str | None = None, version: int | None = None, result_id: str | None = None):
    return Response(render_tile(session, kind, z, x, y, batch_id, group_id, version, result_id), media_type='image/png',
                    headers={'Cache-Control': 'private, max-age=3600' if version else 'no-cache'})
