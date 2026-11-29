import hashlib
import json
import logging
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio

from .inference import sliding_predict
from .models import Models

MODEL_VERSION = 'oem-fasterseg-8b301688'


class Jobs:
    def __init__(self, root, predictor):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.models = predictor if isinstance(predictor, Models) else Models(predictors={'fasterseg': predictor} if predictor is not None else {})
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.records = {}
        self.active_id = None
        self.storage_error = ''
        for path in self.root.glob('*/job.json'):
            record = json.loads(path.read_text(encoding='utf-8'))
            record.setdefault('model_id', 'fasterseg')
            record.setdefault('model_version', MODEL_VERSION)
            if record.get('purge_requested'):
                shutil.rmtree(path.parent)
                continue
            self.records[record['id']] = record
            if record['status'] == 'running':
                self.update(record['id'], status='failed', error='服务重启，推理已中断，请重试')
        self.thread = threading.Thread(target=self.loop, daemon=True, name='oem-inference')
        self.thread.start()

    def update(self, identity, **changes):
        with self.lock:
            record = {**self.records[identity], **changes}
            path = self.root / identity / 'job.json'
            temporary = path.with_suffix('.tmp')
            try:
                temporary.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
                temporary.replace(path)
            except OSError as error:
                self.storage_error = str(error)
                raise
            self.records[identity] = record
            self.storage_error = ''
            return dict(record)

    def health(self):
        with self.lock:
            return {'worker_alive': self.thread.is_alive() and not self.closed.is_set(),
                    'storage_ready': not self.storage_error, 'error': self.storage_error}

    def finish(self, identity, **changes):
        # Retry only persistence, never the inference that already finished.
        while not self.closed.is_set():
            try:
                with self.lock:
                    if identity not in self.records:
                        return
                    if self.records[identity]['status'] == 'cancelled':
                        changes = {'status': 'cancelled'}
                    return self.update(identity, **changes)
            except OSError:
                self.closed.wait(1)

    def get(self, identity):
        with self.lock:
            return dict(self.records[identity])

    def add(self, data, key, model_id='fasterseg'):
        digest = hashlib.sha256(data).hexdigest()
        with self.lock:
            existing = next((item for item in self.records.values() if key and item['key'] == key), None)
            if existing:
                if existing['input_sha256'] != digest or existing.get('model_id', 'fasterseg') != model_id:
                    raise ValueError('幂等键已用于不同影像或模型')
                return dict(existing)
            identity = str(uuid.uuid4())
            directory = self.root / identity
            record = {'id': identity, 'key': key, 'input_sha256': digest,
                'status': 'queued', 'stage': '等待推理', 'progress': 0, 'error': '',
                'model_id': model_id, 'model_version': self.models.info(model_id)['model_version'],
                'created_at': datetime.now(timezone.utc).isoformat()}
            try:
                directory.mkdir()
                (directory / 'input.tif').write_bytes(data)
                self.records[identity] = record
                record = self.update(identity)
            except OSError as error:
                self.storage_error = str(error)
                self.records.pop(identity, None)
                shutil.rmtree(directory, ignore_errors=True)
                raise
        self.wake.set()
        return record

    def cancel(self, identity):
        with self.lock:
            if self.records[identity]['status'] in ('queued', 'running'):
                return self.update(identity, status='cancelled', stage='已取消')
            return self.get(identity)

    def purge(self, identity):
        with self.lock:
            if identity == self.active_id:
                self.update(identity, status='cancelled', stage='停止后清理数据', purge_requested=True)
                return {'id': identity, 'purged': False, 'purge_pending': True}
            self._purge(identity)
            return {'id': identity, 'purged': True}

    def _purge(self, identity):
        directory = (self.root / identity).resolve()
        if directory.parent != self.root.resolve():
            raise ValueError('任务路径无效')
        if directory.exists():
            shutil.rmtree(directory)
        self.records.pop(identity, None)

    def loop(self):
        while not self.closed.is_set():
            try:
                with self.lock:
                    record = next((dict(item) for item in self.records.values() if item['status'] == 'queued'), None)
                    if record:
                        self.update(record['id'], status='running', stage='加载模型')
                        self.active_id = record['id']
                    else:
                        self.wake.clear()
                        if self.storage_error:
                            probe = self.root / '.storage-check'
                            probe.write_bytes(b'')
                            probe.unlink()
                            self.storage_error = ''
            except OSError as error:
                self.storage_error = str(error)
                self.closed.wait(1)
                continue
            if record is None:
                self.wake.wait(1)
                continue
            identity = record['id']
            directory = self.root / identity
            cancelled = lambda: self.closed.is_set() or self.get(identity)['status'] == 'cancelled'
            try:
                predictor = self.models.load(record['model_id'])
                if cancelled():
                    raise InterruptedError()
                self.update(identity, stage='分块识别')
                with rasterio.open(directory / 'input.tif') as source:
                    rgb = source.read([1, 2, 3]).transpose(1, 2, 0)
                    valid = source.dataset_mask() > 0
                    profile = source.profile.copy()
                    result = sliding_predict(rgb, valid, predictor.logits, cancelled=cancelled,
                        progress=lambda done, total: self.update(identity, progress=done / total))
                if cancelled():
                    raise InterruptedError()
                profile.update(count=1, dtype='uint8', nodata=0, compress='deflate')
                profile.pop('photometric', None)
                with rasterio.open(directory / 'classes.tif', 'w', **profile) as target:
                    target.write(result, 1)
                manifest = {'model_id': record['model_id'], 'model_version': record['model_version'], 'class_ids': list(range(1, 9)), 'nodata': 0,
                    'shape': list(result.shape), 'crs': str(profile['crs']), 'transform': list(profile['transform'])}
                (directory / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                with zipfile.ZipFile(directory / 'artifacts.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
                    for name in ('classes.tif', 'manifest.json'):
                        archive.write(directory / name, name)
                self.finish(identity, status='succeeded', stage='识别完成', progress=1)
            except InterruptedError:
                self.finish(identity, status='cancelled' if not self.closed.is_set() else 'failed',
                            stage='已中止', error='识别中断' if self.closed.is_set() else '')
            except Exception as error:
                logging.getLogger('oem.jobs').exception('OEM job failed: %s', identity)
                self.finish(identity, status='failed', stage='识别失败', error=str(error))
            finally:
                predictor = None
                with self.lock:
                    purge_requested = self.records.get(identity, {}).get('purge_requested')
                if purge_requested:
                    try:
                        with self.lock:
                            self._purge(identity)
                    except OSError as error:
                        self.finish(identity, status='failed', stage='数据清理失败，可重试', error=str(error))
                with self.lock:
                    self.active_id = None

    def close(self):
        self.closed.set()
        self.wake.set()
        self.thread.join(timeout=10)
