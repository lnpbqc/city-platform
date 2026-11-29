import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from test_api import Predictor, image


def wait_for(predicate):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.02)
    assert predicate()


def test_failed_persist_does_not_change_memory(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path, Predictor(), token='')) as client:
        jobs = client.app.state.jobs
        with jobs.lock:
            row = jobs.add(image(), 'atomic')
            before = jobs.get(row['id'])
            saved = (tmp_path / row['id'] / 'job.json').read_text()
            original = Path.write_text
            def broken(path, *args, **kwargs):
                if path.name == 'job.tmp':
                    raise OSError('disk unavailable')
                return original(path, *args, **kwargs)
            with monkeypatch.context() as patch:
                patch.setattr(Path, 'write_text', broken)
                with pytest.raises(OSError):
                    jobs.update(row['id'], stage='must not appear')
            assert jobs.get(row['id']) == before
            assert (tmp_path / row['id'] / 'job.json').read_text() == saved


@pytest.mark.parametrize('phase', ['claim', 'progress', 'terminal'])
def test_metadata_fault_keeps_worker_alive_and_queue_recovers(tmp_path, monkeypatch, phase):
    faulted, restored = threading.Event(), threading.Event()
    calls = []
    class Counted(Predictor):
        def logits(self, tile):
            calls.append(1)
            return super().logits(tile)
    original = Path.write_text
    def write(path, text, *args, **kwargs):
        if path.name == 'job.tmp':
            row = json.loads(text)
            target = (row['status'] == 'running' if phase == 'claim' else
                      row.get('progress', 0) > 0 if phase == 'progress' else row['status'] == 'succeeded')
            if (faulted.is_set() or target) and not restored.is_set():
                faulted.set()
                raise OSError('transient metadata fault')
        return original(path, text, *args, **kwargs)
    with TestClient(create_app(tmp_path, Counted(), token='')) as client:
        monkeypatch.setattr(Path, 'write_text', write)
        row = client.post('/v1/jobs', files={'image': ('input.tif', image())}).json()
        try:
            assert faulted.wait(3)
            health = client.get('/health').json()
            assert health['worker_alive'] is True
            assert health['storage_ready'] is False
            assert health['ready'] is False
            assert client.post('/v1/jobs', files={'image': ('input.tif', image())}).status_code == 503
        finally:
            restored.set()
        wait_for(lambda: client.get('/v1/jobs/' + row['id']).json()['status'] in ('succeeded', 'failed'))
        wait_for(lambda: client.get('/health').json()['ready'])
        second = client.post('/v1/jobs', files={'image': ('input.tif', image())}).json()
        wait_for(lambda: client.get('/v1/jobs/' + second['id']).json()['status'] == 'succeeded')
        assert len(calls) == 2


def test_dead_worker_is_not_ready_and_rejects_submission(tmp_path):
    with TestClient(create_app(tmp_path, Predictor(), token='')) as client:
        client.app.state.jobs.close()
        health = client.get('/health').json()
        assert health['ready'] is False
        assert health['worker_alive'] is False
        assert client.post('/v1/jobs', files={'image': ('input.tif', image())}).status_code == 503


def test_failed_input_write_does_not_leave_a_runnable_job(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path, Predictor(), token='')) as client:
        original = Path.write_bytes
        def broken(path, *args, **kwargs):
            if path.name == 'input.tif':
                raise OSError('input storage unavailable')
            return original(path, *args, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(Path, 'write_bytes', broken)
            response = client.post('/v1/jobs', files={'image': ('input.tif', image())})
            assert response.status_code == 503
            assert not client.app.state.jobs.records
            assert not list(tmp_path.glob('*/input.tif'))
        wait_for(lambda: client.get('/health').json()['ready'])
