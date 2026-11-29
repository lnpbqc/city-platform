"""Model runs share a batch input; choosing a replacement is a durable operation."""
import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.cruds.transactions import reserve_writer
from app.errors import ApiProblem
from app.models import Asset, OemBatch, OemOperation, OemResult, OemTask, ThematicGroup
from app.services.assets import references
from .assets import MODEL_VERSION
from .publication import ensure_task_idle

MODELS = [
    {'id': 'fasterseg', 'name': 'FasterSeg', 'model_version': MODEL_VERSION},
    {'id': 'sparsemask', 'name': 'SparseMask', 'model_version': 'oem-sparsemask-8b301688-5dae062c'},
]


def model_catalog():
    from .worker import service_config
    url, headers = service_config()
    unknown = [{**model, 'available': None, 'error': '服务未连接，提交后排队等待'} for model in MODELS]
    if not url:
        return unknown
    try:
        response = httpx.get(url + '/v1/models', headers=headers, timeout=3)
        if response.status_code == 404:
            health = httpx.get(url + '/health', headers=headers, timeout=3)
            health.raise_for_status()
            ready = bool(health.json().get('ready'))
            return [{**MODELS[0], 'available': ready, 'error': '' if ready else 'FasterSeg 尚未就绪'},
                    {**MODELS[1], 'available': False, 'error': '请更新推理服务后使用 SparseMask'}]
        response.raise_for_status()
        remote = {row['id']: row for row in response.json()}
        return [{**model, **remote.get(model['id'], {'available': False, 'error': '推理服务未提供此模型'})} for model in MODELS]
    except httpx.HTTPStatusError as error:
        if error.response.status_code in (401, 403):
            return [{**model, 'available': False, 'error': '推理服务访问令牌无效'} for model in MODELS]
        return unknown
    except (httpx.HTTPError, ValueError, KeyError):
        return unknown


def output(result):
    value = {name: getattr(result, name) for name in ('id', 'batch_id', 'input_asset_id', 'result_asset_id',
        'model_id', 'model_version', 'status', 'stage', 'progress', 'error', 'created_at', 'deleted_at')} | result.document
    if value['created_at'].tzinfo is None:
        value['created_at'] = value['created_at'].replace(tzinfo=timezone.utc)
    return value


def active(session, batch_id):
    return session.scalar(select(OemResult).where(OemResult.batch_id == batch_id, OemResult.deleted_at.is_(None),
        OemResult.status.in_(('queued', 'running'))).order_by(OemResult.created_at, OemResult.id).limit(1))


def mirror(batch, result):
    for name in ('status', 'stage', 'progress', 'error', 'remote_id', 'attempt'):
        setattr(batch, name, getattr(result, name))


def remote_jobs(result):
    return list(dict.fromkeys([*result.document.get('remote_attempt_ids', []),
                               *([result.remote_id] if result.remote_id else [])]))


def remember_remote(result, remote_id):
    result.document = {**result.document,
                       'remote_attempt_ids': list(dict.fromkeys([*remote_jobs(result), remote_id]))}


def create(session, batch, model_id='fasterseg', key=None):
    reserve_writer(session)
    session.refresh(batch)
    ensure_task_idle(session, batch.task_id)
    if key:
        previous = session.scalar(select(OemResult).where(OemResult.request_key == key))
        if previous:
            if previous.batch_id != batch.id or previous.model_id != model_id or previous.input_asset_id != batch.input_asset_id:
                raise ApiProblem(409, 'IDEMPOTENCY_CONFLICT', '幂等键已用于不同影像或模型')
            return previous
    if batch.status == 'positioning':
        raise ApiProblem(409, 'OEM_PLACEMENT_REQUIRED', '请先完成影像定位')
    if batch.pending_result_id:
        raise ApiProblem(409, 'OEM_CHOICE_REQUIRED', '请先确认保留新结果还是旧结果')
    if active(session, batch.id):
        raise ApiProblem(409, 'OEM_RESULT_RUNNING', '此批次已有识别正在排队或运行')
    model = next((row for row in model_catalog() if row['id'] == model_id), None)
    if model is None:
        raise ApiProblem(422, 'OEM_MODEL_UNKNOWN', '未知识别模型')
    if model['available'] is False:
        raise ApiProblem(503, 'OEM_MODEL_UNAVAILABLE', model['error'])
    identity = str(uuid4())
    result = OemResult(id=identity, batch_id=batch.id, input_asset_id=batch.input_asset_id, model_id=model_id,
        model_version=model['model_version'], submission_key=identity + ':1', request_key=key,
        status='queued', stage='等待推理服务', progress=0., error='', attempt=1, document={})
    session.add(result)
    mirror(batch, result)
    session.commit()
    from .worker import oem_queue
    oem_queue.wake.set()
    return result


def action(session, result, verb):
    batch = session.get(OemBatch, result.batch_id)
    reserve_writer(session)
    session.refresh(result)
    session.refresh(batch)
    ensure_task_idle(session, batch.task_id)
    from .worker import service_config, oem_queue
    if verb == 'cancel':
        if result.status in ('queued', 'running'):
            result.status, result.stage, result.error = 'cancelled', '已取消', ''
            mirror(batch, result)
            session.commit()
            url, headers = service_config()
            if url and result.remote_id:
                try:
                    httpx.delete(url + '/v1/jobs/' + result.remote_id, headers=headers, timeout=5)
                except httpx.HTTPError:
                    pass
    elif verb == 'retry' and result.status in ('failed', 'cancelled'):
        if batch.pending_result_id or active(session, batch.id):
            raise ApiProblem(409, 'OEM_RESULT_BUSY', '请先完成当前识别或结果取舍')
        result.attempt += 1
        result.submission_key = f'{result.id}:{result.attempt}'
        if result.remote_id:
            remember_remote(result, result.remote_id)
        result.remote_id = None
        result.status, result.stage, result.progress, result.error = 'queued', '等待推理服务', 0., ''
        mirror(batch, result)
        session.commit()
        oem_queue.wake.set()
    else:
        raise ApiProblem(409, 'OEM_RESULT_STATE', '当前识别记录不允许此操作')
    return result


def choice_preview(session, batch, keep_id):
    if not batch.current_result_id or not batch.pending_result_id or keep_id not in (batch.current_result_id, batch.pending_result_id):
        raise ApiProblem(409, 'OEM_CHOICE_STATE', '当前没有可取舍的新旧结果，请刷新')
    current, pending = (session.get(OemResult, identity) for identity in (batch.current_result_id, batch.pending_result_id))
    if any(row is None or row.deleted_at or row.status != 'succeeded' for row in (current, pending)):
        raise ApiProblem(409, 'OEM_CHOICE_STATE', '新旧结果状态已变化，请刷新')
    discard = current if keep_id == pending.id else pending
    group = session.scalar(select(ThematicGroup).where(ThematicGroup.task_id == batch.task_id))
    will_publish = keep_id == pending.id and bool(group and batch.id in group.document.get('batches', []))
    cleanup, retained = [], []
    if discard.result_asset_id:
        asset = session.get(Asset, discard.result_asset_id)
        links = [link for link in references(session, asset.id)
                 if not (link.get('type') == 'oem_result' and link['id'] == discard.id)
                 and not (link.get('type') == 'oem_batch' and link['id'] == batch.id)]
        (retained if links or asset.protected else cleanup).append({'id': asset.id, 'name': asset.name, 'references': links})
    preview = {'name': session.get(OemTask, batch.task_id).name, 'batch_id': batch.id, 'keep_result_id': keep_id, 'discard_result_id': discard.id,
        'current_result_id': current.id, 'pending_result_id': pending.id, 'will_publish': will_publish,
        'group_version': group.version if group else 0, 'cleanup_assets': cleanup, 'retained_assets': retained}
    preview['preview_token'] = hashlib.sha256(json.dumps(preview, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return preview


def choose(session, batch, keep_id, token, key):
    reserve_writer(session)
    session.refresh(batch)
    if key:
        previous = session.scalar(select(OemOperation).where(OemOperation.key == key))
        if previous:
            if previous.kind != 'result_choice' or previous.target_id != batch.id or previous.document['keep_result_id'] != keep_id:
                raise ApiProblem(409, 'IDEMPOTENCY_CONFLICT', '幂等键已用于不同操作')
            from .management import output as operation_output
            return operation_output(previous)
    ensure_task_idle(session, batch.task_id)
    preview = choice_preview(session, batch, keep_id)
    if preview['preview_token'] != token:
        raise ApiProblem(409, 'OEM_CHOICE_CHANGED', '结果或引用已变化，请重新确认')
    record = OemOperation(id=str(uuid4()), task_id=batch.task_id, target_id=batch.id, kind='result_choice', key=key,
        document={'keep_result_id': keep_id, 'preview': preview, 'committed': False, 'remote_jobs': [], 'cleanup_pending': []})
    session.add(record)
    session.commit()
    from .management import management_queue, output as operation_output
    management_queue.wake.set()
    return operation_output(record)


def perform_choice(identity):
    from app.database import SessionLocal
    from .management import cleanup
    from .publication import contribution, write_publication
    with SessionLocal() as session:
        reserve_writer(session)
        operation = session.get(OemOperation, identity)
        if not operation.document.get('committed'):
            batch = session.get(OemBatch, operation.target_id)
            preview = choice_preview(session, batch, operation.document['keep_result_id'])
            if preview['preview_token'] != operation.document['preview']['preview_token']:
                raise ValueError('结果或引用已变化，请重新确认')
            keep, discard = (session.get(OemResult, preview[name]) for name in ('keep_result_id', 'discard_result_id'))
            if preview['will_publish']:
                group = session.scalar(select(ThematicGroup).where(ThematicGroup.task_id == batch.task_id))
                entries = [entry for entry in group.document['contributions'] if entry['batch_id'] != batch.id]
                entries.append(contribution(session, batch, keep))
                write_publication(session, group, entries, batch_id=batch.id, key=(operation.key or operation.id) + ':publish',
                                  request={'replace_result': keep.id})
            batch.current_result_id, batch.pending_result_id = keep.id, None
            batch.result_asset_id = keep.result_asset_id
            batch.document = {**batch.document, 'stats': keep.document.get('stats', []), 'model_id': keep.model_id, 'model_version': keep.model_version}
            mirror(batch, keep)
            discard.deleted_at = datetime.now(timezone.utc)
            operation.document = {**operation.document, 'committed': True,
                'discard_result_ids': [discard.id], 'cleanup_pending': [discard.result_asset_id] if discard.result_asset_id else [],
                'remote_jobs': remote_jobs(discard)}
            operation.stage = '结果已保留，清理不再使用的数据'
            session.commit()
    cleanup(identity)
