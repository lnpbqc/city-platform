import io
import json
import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from time import sleep
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from app.database import FILES_DIR, STORAGE_DIR, SessionLocal
from app.services import assets, layers, uploads


def model_zip(count=1):
    output = io.BytesIO()
    with ZipFile(output, 'w') as bundle:
        bundle.writestr('model/tileset.json', json.dumps({'asset': {'version': '1.1'}, 'root': {'boundingVolume': {}}}))
        for number in range(count):
            bundle.writestr(f'model/tile-{number}.glb', b'model')
    output.seek(0)
    return output


def upload(client):
    return client.post('/api/layers/upload', data={'name': 'NAS model', 'type': '3dtiles'},
                       files={'file': ('model.zip', model_zip().getvalue())})


def test_directory_calls_follow_directories_and_manifest_follows_closed_files(tmp_path, monkeypatch):
    original_open = Path.open
    outputs = {}

    def track_open(path, mode='r', *args, **kwargs):
        stream = original_open(path, mode, *args, **kwargs)
        if mode == 'wb':
            outputs[path] = stream
        return stream

    monkeypatch.setattr(Path, 'open', track_open)
    counts = []
    for count in (1, 100):
        destination = tmp_path / str(count)
        manifest = []

        def on_file(path, size):
            assert outputs[destination / path].closed
            manifest.append({'path': path, 'size': size})

        with patch('os.mkdir', wraps=os.mkdir) as mkdir_calls, patch('os.stat', wraps=os.stat) as stat_calls:
            entry = uploads.extract_tiles(model_zip(count), destination, on_file=on_file)
        counts.append((mkdir_calls.call_count, stat_calls.call_count))
        assert entry == destination / 'model/tileset.json'
        assert len(manifest) == count + 1
        assert all((destination / item['path']).stat().st_size == item['size'] for item in manifest)
        assert sum(item['size'] for item in manifest) == sum(path.stat().st_size for path in outputs if path.is_relative_to(destination))
    assert counts[0] == counts[1]
    assert max(counts[1]) <= 4


def test_zip_prepares_metadata_without_database_lock(client, monkeypatch):
    preparing, release = Event(), Event()
    original = layers.build_metadata

    def prepare(root, *args, **kwargs):
        assert root.parent.parent == STORAGE_DIR / 'tmp'
        preparing.set()
        assert release.wait(5)
        return original(root, *args, **kwargs)

    def no_inventory(*args, **kwargs):
        raise AssertionError('ZIP inventory must come from extraction')

    monkeypatch.setattr(layers, 'build_metadata', prepare)
    monkeypatch.setattr(assets, 'inventory_directory', no_inventory)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(upload, client)
        try:
            assert preparing.wait(5)
            with closing(sqlite3.connect(STORAGE_DIR / 'catalog.db', timeout=0)) as connection:
                connection.execute('BEGIN IMMEDIATE')
                connection.rollback()
            with SessionLocal() as session:
                assert assets.reconcile(session)['discovered'] == 0
            assert not list(FILES_DIR.iterdir())
        finally:
            release.set()
        response = pending.result(timeout=5)
    assert response.status_code == 201, response.text


def test_zip_publish_remains_serialized_with_scan(client, monkeypatch):
    from app.models import Asset
    published, release, scanning = Event(), Event(), Event()
    original_create, original_lock = layers.create_layer, assets.lock_catalog

    def pause_create(body, session, **kwargs):
        assert (FILES_DIR / kwargs['asset'].id / 'model/tileset.json').is_file()
        published.set()
        assert release.wait(5)
        return original_create(body, session, **kwargs)

    def scanner_lock(session):
        scanning.set()
        return original_lock(session)

    def scan():
        with SessionLocal() as session:
            return assets.reconcile(session)

    monkeypatch.setattr(layers, 'create_layer', pause_create)
    monkeypatch.setattr(assets, 'lock_catalog', scanner_lock)
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(upload, client)
        try:
            assert published.wait(5)
            scanner = pool.submit(scan)
            assert scanning.wait(5)
            with closing(sqlite3.connect(STORAGE_DIR / 'catalog.db', timeout=0)) as connection:
                with pytest.raises(sqlite3.OperationalError, match='locked'):
                    connection.execute('BEGIN IMMEDIATE')
        finally:
            release.set()
        response = pending.result(timeout=5)
        scanner.result(timeout=5)
    assert response.status_code == 201, response.text
    with SessionLocal() as session:
        assert len(session.query(Asset).all()) == 1


@pytest.mark.parametrize('outcome', ['success', 'failure', 'cancel'])
def test_progress_reports_blocked_write_and_stops_after_upload(client, monkeypatch, caplog, outcome):
    from starlette.requests import Request
    blocked, release, reported, disconnected = Event(), Event(), Event(), Event()
    clock = [0.0]
    monkeypatch.setattr(layers, 'perf_counter', lambda: clock[0])
    original_open = Path.open
    original_disconnect = Request.is_disconnected

    class BlockedOutput:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def write(self, data):
            blocked.set()
            assert release.wait(5)
            if outcome == 'failure':
                raise OSError('simulated NAS write failure')
            return self.stream.write(data)

    def block_open(path, mode='r', *args, **kwargs):
        stream = original_open(path, mode, *args, **kwargs)
        if mode == 'wb' and path.name == 'tile-0.glb':
            return BlockedOutput(stream)
        return stream

    async def is_disconnected(request):
        return disconnected.is_set() or await original_disconnect(request)

    class ProgressSignal(logging.Handler):
        def emit(self, record):
            if 'stage=progress' in record.getMessage():
                reported.set()

    handler = ProgressSignal()
    layers.logger.addHandler(handler)
    monkeypatch.setattr(Path, 'open', block_open)
    monkeypatch.setattr(Request, 'is_disconnected', is_disconnected)
    try:
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(upload, client)
            try:
                assert blocked.wait(5)
                clock[0] = 9.0
                sleep(0.15)
                assert not [record for record in caplog.records if 'stage=progress' in record.getMessage()]
                clock[0] = 11.0
                assert reported.wait(5)
                records = [record.getMessage() for record in caplog.records if 'stage=progress' in record.getMessage()]
                assert len(records) == 1
                assert 'phase=extract operation=write' in records[0]
                assert "current_file='model/tile-0.glb'" in records[0]
                assert 'files_done=1 files_total=2' in records[0]
                assert 'bytes_done=' in records[0] and 'bytes_total=' in records[0]
                assert 'phase_ms=11000.00 operation_ms=11000.00' in records[0]
                if outcome == 'cancel':
                    disconnected.set()
                    sleep(0.15)
            finally:
                release.set()
            response = pending.result(timeout=5)
        assert response.status_code == {'success': 201, 'failure': 422, 'cancel': 400}[outcome], response.text
        clock[0] = 22.0
        sleep(0.15)
        assert len([record for record in caplog.records if 'stage=progress' in record.getMessage()]) == 1
        assert not list((STORAGE_DIR / 'tmp').iterdir())
        if outcome != 'success':
            assert not list(FILES_DIR.iterdir())
    finally:
        layers.logger.removeHandler(handler)
