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

from app.database import SessionLocal, STORAGE_DIR
from app.models import OemBatch
from .assets import file_for, register_file


def service_config():
    url = os.environ.get('OEM_SERVICE_URL', '').rstrip('/')
    token = os.environ.get('OEM_SERVICE_TOKEN', '')
    return url, {'Authorization': 'Bearer ' + token} if token else {}


def attach_result(session, batch, data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo('classes.tif')
        if info.file_size > 128_000_000:
            raise ValueError('结果文件超过单批限制')
        with tempfile.TemporaryDirectory(prefix='oem-result-', dir=STORAGE_DIR / 'tmp') as temporary:
            path = Path(temporary) / 'classes.tif'
            path.write_bytes(archive.read(info))
            manifest = json.loads(archive.read('manifest.json'))
            with rasterio.open(file_for(session, batch.input_asset_id)) as original, rasterio.open(path) as result:
                if result.shape != original.shape or result.crs != original.crs or result.transform != original.transform or result.count != 1:
                    raise ValueError('分类结果与输入地理配准不一致')
                classes = result.read(1)
                if result.dtypes[0] != 'uint8' or not np.isin(classes, range(9)).all():
                    raise ValueError('分类结果包含无效标签')
                valid = original.dataset_mask() > 0
                if np.any(classes[~valid] != 0) or np.any(classes[valid] == 0):
                    raise ValueError('结果有效范围与输入掩膜不一致')
            asset = register_file(session, path, 'classes.tif', 'OEM 分类栅格', profile_bounds=batch.document['bounds'])
    from .assets import provenance
    from app.models import OemTask
    provenance(asset, session.get(OemTask, batch.task_id), 'result', batch.id)
    batch.result_asset_id, batch.status, batch.stage, batch.progress = asset.id, 'succeeded', '识别完成', 1.
    batch.document = {**batch.document, 'model_version': manifest['model_version']}
    from .publication import vectorize
    from .assets import CLASSES
    from app.services.spatial import area_m2
    features, _ = vectorize(session, batch)
    statistics = [{**item, 'area_m2': sum(area_m2(feature['geometry']) or 0 for feature in features[item['id']]),
                   'count': len(features[item['id']])} for item in CLASSES]
    total = sum(item['area_m2'] for item in statistics)
    for item in statistics:
        item['ratio'] = item['area_m2'] / total if total else 0
    batch.document = {**batch.document, 'stats': statistics}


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
            batch = session.scalar(select(OemBatch).where(OemBatch.status.in_(('queued', 'running')))
                .order_by(OemBatch.created_at, OemBatch.id).limit(1))
            if batch is None:
                return
            identity, attempt, remote_id, task_id = batch.id, batch.attempt, batch.remote_id, batch.task_id
            path = file_for(session, batch.input_asset_id)
        try:
            with httpx.Client(timeout=60, headers=headers) as client:
                if remote_id is None:
                    with path.open('rb') as image:
                        response = client.post(url + '/v1/jobs', files={'image': ('input.tif', image, 'image/tiff')},
                            headers={'Idempotency-Key': f'{identity}:{attempt}'})
                    if response.status_code in (429, 503):
                        return
                    response.raise_for_status()
                    remote_id = response.json()['id']
                    with SessionLocal() as session:
                        batch = session.get(OemBatch, identity)
                        if batch is None or batch.deleted_at or batch.status not in ('queued', 'running') or batch.attempt != attempt:
                            from .management import remember_late_remote
                            session.rollback()
                            if not remember_late_remote(task_id, identity, remote_id):
                                client.delete(url + '/v1/jobs/' + remote_id)
                            return
                        batch.remote_id, batch.status, batch.stage = remote_id, 'running', '等待推理服务'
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
                batch = session.get(OemBatch, identity)
                if batch is None or batch.deleted_at or batch.status not in ('queued', 'running') or batch.attempt != attempt:
                    return
                batch.stage, batch.progress = remote['stage'], remote.get('progress', 0)
                if data is not None:
                    attach_result(session, batch, data)
                elif remote['status'] in ('failed', 'cancelled'):
                    batch.status, batch.error = remote['status'], remote.get('error', '')
                session.commit()
        except (httpx.TransportError, httpx.TimeoutException):
            # The existing remote ID is retained for reconnect/restart recovery.
            return
        except Exception as error:
            with SessionLocal() as session:
                batch = session.get(OemBatch, identity)
                if batch and batch.status in ('queued', 'running') and batch.attempt == attempt:
                    batch.status, batch.stage, batch.error = 'failed', '处理失败', str(error)[:2000]
                    session.commit()


oem_queue = OemQueue()
