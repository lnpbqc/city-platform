import io
import json
import os
import tempfile
import threading
import zipfile
from pathlib import Path

import httpx
import numpy as np
import rasterio
from sqlalchemy import select
from app.cruds.transactions import reserve_writer

from app.database import SessionLocal, STORAGE_DIR
from app.models import OemBatch, OemResult
from .assets import MODEL_VERSION, file_for, register_file


def service_config():
    url = os.environ.get('OEM_SERVICE_URL', '').rstrip('/')
    token = os.environ.get('OEM_SERVICE_TOKEN', '')
    return url, {'Authorization': 'Bearer ' + token} if token else {}


def attach_result(session, batch, data, *, result=None):
    from .results import active, mirror
    result = result or active(session, batch.id)
    if result is None:
        raise ValueError('没有对应的识别记录')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo('classes.tif')
        if info.file_size > 128_000_000:
            raise ValueError('结果文件超过单批限制')
        with tempfile.TemporaryDirectory(prefix='oem-result-', dir=STORAGE_DIR / 'tmp') as temporary:
            path = Path(temporary) / 'classes.tif'
            path.write_bytes(archive.read(info))
            manifest = json.loads(archive.read('manifest.json'))
            if manifest.get('model_id', 'fasterseg') != result.model_id or manifest.get('model_version') != result.model_version:
                raise ValueError('推理产物的模型或版本与提交记录不一致')
            with rasterio.open(file_for(session, result.input_asset_id)) as original, rasterio.open(path) as raster:
                if raster.shape != original.shape or raster.crs != original.crs or raster.transform != original.transform or raster.count != 1:
                    raise ValueError('分类结果与输入地理配准不一致')
                classes = raster.read(1)
                if raster.dtypes[0] != 'uint8' or not np.isin(classes, range(9)).all():
                    raise ValueError('分类结果包含无效标签')
                valid = original.dataset_mask() > 0
                if np.any(classes[~valid] != 0) or np.any(classes[valid] == 0):
                    raise ValueError('结果有效范围与输入掩膜不一致')
            model_name = {'fasterseg': 'FasterSeg', 'sparsemask': 'SparseMask'}[result.model_id]
            asset = register_file(session, path, 'classes.tif', model_name + '·分类栅格', profile_bounds=batch.document['bounds'],
                                  description='OEM ' + model_name + ' 算法识别')
    from .assets import provenance
    from app.models import OemTask
    provenance(asset, session.get(OemTask, batch.task_id), 'result', batch.id, result.id)
    result.result_asset_id, result.status, result.stage, result.progress = asset.id, 'succeeded', '识别完成', 1.
    from .publication import contribution, vectorize
    from .assets import CLASSES
    from app.services.spatial import area_m2
    features, _ = vectorize(session, contribution(session, batch, result))
    statistics = [{**item, 'area_m2': sum(area_m2(feature['geometry']) or 0 for feature in features[item['id']]),
                   'count': len(features[item['id']])} for item in CLASSES]
    total = sum(item['area_m2'] for item in statistics)
    for item in statistics:
        item['ratio'] = item['area_m2'] / total if total else 0
    result.document = {**result.document, 'stats': statistics}
    if batch.current_result_id is None or batch.current_result_id == result.id:
        batch.current_result_id, batch.result_asset_id = result.id, asset.id
        batch.document = {**batch.document, 'stats': statistics, 'model_id': result.model_id, 'model_version': result.model_version}
    else:
        batch.pending_result_id = result.id
    mirror(batch, result)


class OemQueue:
    def __init__(self):
        self.closed = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.closed.clear()
        self.thread = threading.Thread(target=self.loop, name='city-oem-queue', daemon=True)
        self.thread.start()

    def close(self):
        self.closed.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=70)

    def loop(self):
        while not self.closed.is_set():
            self.wake.wait(2)
            self.wake.clear()
            url, headers = service_config()
            if not url:
                continue
            try:
                self.tick(url, headers)
            except Exception:
                # Keep the durable job for the next poll if the local DB is
                # temporarily busy; per-job remote and artifact errors are below.
                import logging
                logging.getLogger('city.oem').exception('OEM 队列轮询失败')

    def tick(self, url, headers):
        with SessionLocal() as session:
            result = session.scalar(select(OemResult).join(OemBatch, OemResult.batch_id == OemBatch.id)
                .where(OemBatch.deleted_at.is_(None), OemResult.deleted_at.is_(None), OemResult.status.in_(('queued', 'running')))
                .order_by(OemResult.created_at, OemResult.id).limit(1))
            if result is None:
                return
            batch = session.get(OemBatch, result.batch_id)
            identity, batch_id, attempt, remote_id, task_id = result.id, batch.id, result.attempt, result.remote_id, batch.task_id
            model_id, model_version, submission_key = result.model_id, result.model_version, result.submission_key
            path = file_for(session, result.input_asset_id)
        try:
            from .results import mirror
            if remote_id is None:
                from .results import model_catalog
                selected = next(row for row in model_catalog() if row['id'] == model_id)
                if selected['available'] is False:
                    raise ValueError(selected['error'])
                if selected['model_version'] != model_version:
                    raise ValueError('模型版本已变化，请新建识别记录')
            with httpx.Client(timeout=60, headers=headers) as client:
                if remote_id is None:
                    with path.open('rb') as image:
                        response = client.post(url + '/v1/jobs', files={'image': ('input.tif', image, 'image/tiff')},
                            data={'model_id': model_id, 'model_version': model_version}, headers={'Idempotency-Key': submission_key})
                    if response.status_code in (429, 503):
                        if response.status_code == 503:
                            from .results import model_catalog
                            selected = next(row for row in model_catalog() if row['id'] == model_id)
                            if selected['available'] is False:
                                raise ValueError(selected['error'])
                        return
                    response.raise_for_status()
                    remote = response.json()
                    remote_id = remote['id']
                    # Persist the attempt before validation or cancellation can
                    # discard its current association. Cleanup also needs late IDs.
                    with SessionLocal() as session:
                        reserve_writer(session)
                        result = session.get(OemResult, identity)
                        if result:
                            from .results import remember_remote
                            remember_remote(result, remote_id)
                            session.commit()
                    if remote.get('model_id', 'fasterseg') != model_id or remote.get('model_version', MODEL_VERSION) != model_version:
                        client.delete(url + '/v1/jobs/' + remote_id, params={'purge': True})
                        raise ValueError('推理服务不支持所选模型或版本，请更新服务')
                    with SessionLocal() as session:
                        reserve_writer(session)
                        result = session.get(OemResult, identity)
                        batch = session.get(OemBatch, batch_id)
                        if result is None or result.deleted_at or batch is None or batch.deleted_at or result.status not in ('queued', 'running') or result.attempt != attempt:
                            from .management import remember_late_remote
                            session.rollback()
                            if not remember_late_remote(task_id, batch_id, remote_id):
                                client.delete(url + '/v1/jobs/' + remote_id, params={'purge': True})
                            return
                        result.remote_id, result.status, result.stage = remote_id, 'running', '等待推理服务'
                        mirror(batch, result)
                        session.commit()
                response = client.get(url + '/v1/jobs/' + remote_id)
                response.raise_for_status()
                remote = response.json()
                data = None
                if remote['status'] == 'succeeded':
                    response = client.get(url + '/v1/jobs/' + remote_id + '/artifacts')
                    response.raise_for_status()
                    data = response.content
            with SessionLocal() as session:
                reserve_writer(session)
                result = session.get(OemResult, identity)
                batch = session.get(OemBatch, batch_id)
                if result is None or result.deleted_at or batch is None or batch.deleted_at or result.status not in ('queued', 'running') or result.attempt != attempt:
                    return
                result.stage, result.progress = remote['stage'], remote.get('progress', 0)
                if data is not None:
                    attach_result(session, batch, data, result=result)
                elif remote['status'] in ('failed', 'cancelled'):
                    result.status, result.error = remote['status'], remote.get('error', '')
                mirror(batch, result)
                session.commit()
        except (httpx.TransportError, httpx.TimeoutException):
            # The existing remote ID is retained for reconnect/restart recovery.
            return
        except Exception as error:
            with SessionLocal() as session:
                reserve_writer(session)
                result = session.get(OemResult, identity)
                batch = session.get(OemBatch, batch_id)
                if result and batch and result.status in ('queued', 'running') and result.attempt == attempt:
                    result.status, result.stage, result.error = 'failed', '处理失败', str(error)[:2000]
                    mirror(batch, result)
                    session.commit()


oem_queue = OemQueue()
