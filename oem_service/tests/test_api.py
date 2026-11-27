import io
import time
import zipfile

import numpy as np
import rasterio
from fastapi.testclient import TestClient
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from app.main import create_app


class Predictor:
    def logits(self, tile):
        scores = np.zeros((8, 1024, 1024), np.float32)
        scores[7] = 1
        return scores


def image():
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', height=17, width=23, count=3, dtype='uint8',
                         crs='EPSG:3857', transform=from_origin(100, 200, 0.5, 0.5)) as source:
            source.write(np.full((3, 17, 23), 150, np.uint8))
        return memory.read()


def test_auth_idempotency_and_georeferenced_artifacts(tmp_path):
    with TestClient(create_app(tmp_path, Predictor(), token='secret')) as client:
        assert client.get('/health').json()['ready'] is True
        assert client.post('/v1/jobs', files={'image': ('input.tif', image())}).status_code == 401
        headers = {'Authorization': 'Bearer secret', 'Idempotency-Key': 'batch-1'}
        response = client.post('/v1/jobs', headers=headers, files={'image': ('input.tif', image())})
        assert response.status_code == 202
        identity = response.json()['id']
        repeat = client.post('/v1/jobs', headers=headers, files={'image': ('input.tif', image())})
        assert repeat.json()['id'] == identity
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = client.get(f'/v1/jobs/{identity}', headers=headers).json()
            if record['status'] in ('succeeded', 'failed'):
                break
            time.sleep(.02)
        assert record['status'] == 'succeeded', record
        result = client.get(f'/v1/jobs/{identity}/artifacts', headers=headers)
        with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
            with MemoryFile(archive.read('classes.tif')) as memory, memory.open() as source:
                assert source.crs.to_epsg() == 3857
                assert source.transform == from_origin(100, 200, .5, .5)
                assert source.shape == (17, 23)
                assert np.all(source.read(1) == 8)


def test_restart_marks_inflight_failed_and_preserves_queued(tmp_path):
    import json
    job = tmp_path / 'old'
    job.mkdir()
    (job / 'job.json').write_text(json.dumps({'id': 'old', 'status': 'running', 'key': 'k'}))
    with TestClient(create_app(tmp_path, Predictor(), token='')) as client:
        record = client.get('/v1/jobs/old').json()
        assert record['status'] == 'failed'
        assert '中断' in record['error']


def test_rejects_missing_georeference(tmp_path):
    with TestClient(create_app(tmp_path, Predictor(), token='')) as client:
        result = client.post('/v1/jobs', files={'image': ('input.tif', b'not a raster')})
        assert result.status_code == 422


def test_purge_removes_artifacts_and_keeps_default_cancel_semantics(tmp_path):
    with TestClient(create_app(tmp_path, Predictor(), token='')) as client:
        identity = client.post('/v1/jobs', files={'image': ('input.tif', image())}).json()['id']
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = client.get(f'/v1/jobs/{identity}').json()
            if record['status'] == 'succeeded':
                break
            time.sleep(.02)
        assert client.delete(f'/v1/jobs/{identity}').status_code == 200
        assert (tmp_path / identity / 'input.tif').exists()
        result = client.delete(f'/v1/jobs/{identity}?purge=true')
        assert result.status_code == 200
        assert result.json()['purged'] is True
        assert not (tmp_path / identity).exists()
        assert client.get(f'/v1/jobs/{identity}').status_code == 404


def test_running_purge_waits_for_inference_to_release_files(tmp_path):
    import threading
    started, release = threading.Event(), threading.Event()
    class SlowPredictor(Predictor):
        def logits(self, tile):
            started.set()
            assert release.wait(5)
            return super().logits(tile)
    with TestClient(create_app(tmp_path, SlowPredictor(), token='')) as client:
        identity = client.post('/v1/jobs', files={'image': ('input.tif', image())}).json()['id']
        assert started.wait(3)
        try:
            result = client.delete(f'/v1/jobs/{identity}?purge=true').json()
            assert result['purge_pending'] is True
            assert (tmp_path / identity).exists()
        finally:
            release.set()
        deadline = time.monotonic() + 5
        while (tmp_path / identity).exists() and time.monotonic() < deadline:
            time.sleep(.02)
        assert not (tmp_path / identity).exists()
        assert client.get(f'/v1/jobs/{identity}').status_code == 404
