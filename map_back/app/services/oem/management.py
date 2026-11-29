"""Durable withdrawal/deletion, with publication commit before file cleanup."""
import hashlib
import json
import logging
import threading
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.cruds.transactions import reserve_writer
from app.database import SessionLocal
from app.errors import ApiProblem
from app.models import Asset, Layer, OemBatch, OemResult, OemOperation, OemPublication, OemTask, ThematicGroup
from app.services.assets import delete_asset, references
from .publication import ensure_task_idle, write_publication


def target(session, kind, identity):
    record = session.get(OemTask if kind == 'tasks' else OemBatch, identity)
    if record is None or (kind == 'batches' and record.deleted_at):
        raise ApiProblem(404, 'OEM_NOT_FOUND', '任务或批次已不存在')
    task = record if kind == 'tasks' else session.get(OemTask, record.task_id)
    group = session.scalar(select(ThematicGroup).where(ThematicGroup.task_id == task.id))
    batches = list(session.scalars(select(OemBatch).where(OemBatch.task_id == task.id))) if kind == 'tasks' else [record]
    return task, group, batches


def preview(session, kind, identity):
    task, group, batches = target(session, kind, identity)
    batch_ids = {batch.id for batch in batches}
    results = list(session.scalars(select(OemResult).where(OemResult.batch_id.in_(batch_ids))))
    result_ids = {result.id for result in results}
    layers = list(session.scalars(select(Layer).where(Layer.group_id == group.id))) if group else []
    assets = {identity for batch in batches for identity in (batch.input_asset_id, batch.result_asset_id, batch.original_asset_id) if identity}
    assets.update(identity for result in results for identity in (result.input_asset_id, result.result_asset_id) if identity)
    if kind == 'tasks':
        assets.update(session.scalars(select(Asset.id).where(Asset.oem_task_id == task.id)))
    own_layers = {layer.id for layer in layers} if kind == 'tasks' else set()
    cleanup, retained = [], []
    for asset_id in sorted(assets):
        asset = session.get(Asset, asset_id)
        if asset is None:
            continue
        links = []
        for link in references(session, asset_id):
            if link.get('type', 'layer') == 'layer' and link['id'] in own_layers:
                continue
            if kind == 'tasks' and link.get('type') in ('oem_batch', 'oem_publication') and link.get('task_id') == task.id:
                continue
            if kind == 'batches' and link.get('type') == 'oem_batch' and link['id'] in batch_ids:
                continue
            if link.get('type') == 'oem_result' and link['id'] in result_ids:
                continue
            links.append(link)
        row = {'id': asset.id, 'name': asset.name, 'references': links}
        (retained if links or asset.protected else cleanup).append(row)
    result = {'kind': kind, 'id': identity, 'task_id': task.id, 'name': task.name,
        'batch_count': len([batch for batch in batches if not batch.deleted_at]), 'result_count': len(results),
        'layer_count': len(layers) if kind == 'tasks' else 0,
        'group_version': group.version if group else 0, 'cleanup_assets': cleanup, 'retained_assets': retained,
        'published': bool(group and any(batch.id in group.document.get('batches', []) for batch in batches)),
        'batch_ids': sorted(batch_ids)}
    result['preview_token'] = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return result


def output(record):
    return {'id': record.id, 'task_id': record.task_id, 'target_id': record.target_id, 'kind': record.kind,
        'status': record.status, 'stage': record.stage, 'error': record.error, 'detail': record.document,
        'created_at': record.created_at}


def schedule(session, kind, identity, token, key, *, commit=True):
    reserve_writer(session)
    if key:
        previous = session.scalar(select(OemOperation).where(OemOperation.key == key))
        if previous:
            if previous.kind != kind or previous.target_id != identity:
                raise ApiProblem(409, 'IDEMPOTENCY_CONFLICT', '幂等键已用于其他删除操作')
            return output(previous)
    current = preview(session, kind, identity)
    if token != current['preview_token']:
        raise ApiProblem(409, 'OEM_DELETE_CHANGED', '任务内容或引用已变化，请重新查看删除影响')
    ensure_task_idle(session, current['task_id'])
    record = OemOperation(id=str(uuid4()), task_id=current['task_id'], target_id=identity, kind=kind,
        key=key, document={'preview': current, 'committed': False, 'remote_jobs': [], 'cleanup_pending': []})
    session.add(record)
    if commit:
        session.commit()
        management_queue.wake.set()
    else:
        session.flush()
    return output(record)


def retry(session, record):
    reserve_writer(session)
    if record.status != 'failed':
        raise ApiProblem(409, 'OEM_OPERATION_STATE', '仅失败或清理未完成的操作可以重试')
    ensure_task_idle(session, record.task_id)
    if not record.document.get('committed'):
        if record.kind == 'result_choice':
            from .results import choice_preview
            batch = session.get(OemBatch, record.target_id)
            if batch is None or batch.deleted_at:
                raise ApiProblem(404, 'OEM_NOT_FOUND', '批次已不存在')
            current = choice_preview(session, batch, record.document['keep_result_id'])
        else:
            current = preview(session, record.kind, record.target_id)
        if current['preview_token'] != record.document['preview']['preview_token']:
            raise ApiProblem(409, 'OEM_DELETE_CHANGED', '操作失败后任务内容已变化，请重新确认删除范围')
    record.status, record.stage, record.error = 'queued', '等待重试', ''
    session.commit()
    management_queue.wake.set()
    return output(record)


def remember_late_remote(task_id, batch_id, remote_id):
    """An in-flight submit can finish after a local deletion has committed."""
    with SessionLocal() as session:
        reserve_writer(session)
        record = session.scalar(select(OemOperation).where(OemOperation.task_id == task_id,
            ((OemOperation.kind == 'tasks') | (OemOperation.target_id == batch_id)))
            .order_by(OemOperation.created_at.desc()).limit(1))
        if record is None:
            return False
        document = dict(record.document)
        document['remote_jobs'] = list(dict.fromkeys([*document.get('remote_jobs', []), remote_id]))
        record.document = document
        if record.status in ('failed', 'succeeded'):
            record.status, record.stage = 'queued', '清理晚到的远端任务'
        session.commit()
    management_queue.wake.set()
    return True


def perform(identity):
    with SessionLocal() as session:
        if session.get(OemOperation, identity).kind == 'result_choice':
            from .results import perform_choice
            session.close()
            return perform_choice(identity)
    with SessionLocal() as session:
        record = session.get(OemOperation, identity)
        if not record.document.get('committed'):
            reserve_writer(session)
            task, group, batches = target(session, record.kind, record.target_id)
            remote_ids = [batch.remote_id for batch in batches if batch.remote_id]
            results = list(session.scalars(select(OemResult).where(OemResult.batch_id.in_([batch.id for batch in batches]))))
            from .results import remote_jobs
            remote_ids.extend(remote_id for result in results for remote_id in remote_jobs(result))
            for result in results:
                if result.status in ('queued', 'running'):
                    result.status, result.stage = 'cancelled', '删除操作已取消识别'
                    result.attempt += 1
            for batch in batches:
                if batch.status in ('queued', 'running'):
                    batch.status, batch.stage = 'cancelled', '删除操作已取消识别'
                    batch.attempt += 1
            document = {**record.document, 'remote_jobs': list(dict.fromkeys([*record.document.get('remote_jobs', []), *remote_ids]))}
            record.document, record.stage = document, '撤回成果并准备新版本'
            session.commit()
    with SessionLocal() as session:
        reserve_writer(session)
        record = session.get(OemOperation, identity)
        if not record.document.get('committed'):
            task, group, batches = target(session, record.kind, record.target_id)
            results = list(session.scalars(select(OemResult).where(OemResult.batch_id.in_([batch.id for batch in batches]))))
            for result in results:
                result.deleted_at = datetime.now(timezone.utc)
            asset_ids = {row['id'] for key in ('cleanup_assets', 'retained_assets') for row in record.document['preview'][key]}
            if record.kind == 'tasks':
                if group:
                    for layer in session.scalars(select(Layer).where(Layer.group_id == group.id)):
                        session.delete(layer)
                    for publication in session.scalars(select(OemPublication).where(OemPublication.group_id == group.id)):
                        session.delete(publication)
                    session.flush()
                    session.delete(group)
                session.flush()
                for batch in batches:
                    session.delete(batch)
                session.flush()
                session.delete(task)
            else:
                batch = batches[0]
                if group and batch.id in group.document.get('batches', []):
                    # The stored list is publication order, not batch creation order.
                    remaining = [entry for entry in group.document['contributions'] if entry['batch_id'] != batch.id]
                    write_publication(session, group, remaining, request={'withdraw_batch': batch.id})
                if session.scalar(select(OemPublication.id).where(OemPublication.batch_id == batch.id).limit(1)):
                    batch.deleted_at = datetime.now(timezone.utc)
                else:
                    session.delete(batch)
            record.document = {**record.document, 'committed': True, 'discard_result_ids': [result.id for result in results],
                               'cleanup_pending': sorted(asset_ids)}
            record.stage = '成果已更新，清理无引用数据'
            session.commit()
    cleanup(identity)


def cleanup(identity):
    errors = []
    with SessionLocal() as session:
        record = session.get(OemOperation, identity)
        pending = list(record.document.get('cleanup_pending', []))
    failed_assets = []
    for asset_id in pending:
        with SessionLocal() as session:
            asset = session.get(Asset, asset_id)
            operation = session.get(OemOperation, identity)
            discarded = operation.document.get('discard_result_ids', [])
            links = references(session, asset_id) if asset else []
            links = [link for link in links if not (link.get('type') == 'oem_result' and link['id'] in discarded)]
            if asset is None or links or asset.protected:
                continue
            try:
                if discarded:
                    for result in session.scalars(select(OemResult).where(OemResult.id.in_(discarded), OemResult.result_asset_id == asset_id)):
                        result.result_asset_id = None
                    session.commit()
                delete_asset(session, asset_id)
            except Exception:
                errors.append('部分本地文件清理失败，可重试')
                failed_assets.append(asset_id)
    from .worker import service_config
    url, headers = service_config()
    with SessionLocal() as session:
        remote_ids = list(session.get(OemOperation, identity).document.get('remote_jobs', []))
    failed_remote = []
    if remote_ids:
        try:
            if not url:
                raise ValueError('推理服务未配置')
            with httpx.Client(timeout=5, headers=headers) as client:
                for remote_id in remote_ids:
                    response = client.delete(url + '/v1/jobs/' + remote_id, params={'purge': 'true'})
                    if response.status_code == 404:
                        continue
                    response.raise_for_status()
                    if not response.json().get('purged'):
                        failed_remote.append(remote_id)
            if failed_remote:
                errors.append('远端任务正在停止或服务尚未更新，数据清理可重试')
        except (httpx.HTTPError, ValueError):
            failed_remote = remote_ids
            errors.append('推理服务暂不可达，远端数据清理可重试')
    with SessionLocal() as session:
        reserve_writer(session)
        record = session.get(OemOperation, identity)
        # Preserve remote IDs added concurrently by an in-flight submit.
        late = [rid for rid in record.document.get('remote_jobs', []) if rid not in remote_ids]
        remaining = list(dict.fromkeys([*failed_remote, *late]))
        if late:
            errors.append('仍有晚到任务待清理')
        record.document = {**record.document, 'cleanup_pending': failed_assets, 'remote_jobs': remaining}
        record.status = 'failed' if errors else 'succeeded'
        record.stage = '成果已更新，部分清理待重试' if errors else '删除完成'
        record.error = '；'.join(dict.fromkeys(errors))
        session.commit()


class ManagementQueue:
    def __init__(self):
        self.closed, self.wake = threading.Event(), threading.Event()
        self.thread = None

    def start(self):
        self.closed.clear()
        with SessionLocal() as session:
            for record in session.scalars(select(OemOperation).where(OemOperation.status == 'running')):
                record.status, record.stage = 'queued', '恢复中断的管理操作'
            session.commit()
        self.thread = threading.Thread(target=self.loop, daemon=True, name='city-oem-management')
        self.thread.start()

    def close(self):
        self.closed.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=70)

    def loop(self):
        while not self.closed.is_set():
            self.wake.wait(.2)
            self.wake.clear()
            identity = None
            try:
                with SessionLocal() as session:
                    reserve_writer(session)
                    record = session.scalar(select(OemOperation).where(OemOperation.status == 'queued')
                        .order_by(OemOperation.created_at, OemOperation.id).limit(1))
                    if record:
                        identity = record.id
                        record.status, record.stage = 'running', '正在处理'
                        session.commit()
                if identity:
                    perform(identity)
            except Exception as error:
                logging.getLogger('city.oem').exception('OEM management operation failed')
                if identity:
                    with SessionLocal() as session:
                        record = session.get(OemOperation, identity)
                        if record:
                            record.status, record.stage, record.error = 'failed', '操作未完成，可重试', str(error)[:1000]
                            session.commit()


management_queue = ManagementQueue()
