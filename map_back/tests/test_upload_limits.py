import asyncio
import importlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi import HTTPException, UploadFile

from app.services import uploads


def test_default_limits(monkeypatch):
    try:
        with monkeypatch.context() as patch:
            for name in ('MAP_UPLOAD_GEOJSON_MAX_MIB', 'MAP_UPLOAD_ZIP_MAX_MIB',
                         'MAP_UPLOAD_ZIP_EXPANDED_MAX_MIB', 'MAP_UPLOAD_ZIP_MAX_ENTRIES'):
                patch.delenv(name, raising=False)
            importlib.reload(uploads)
            assert (uploads.GEOJSON_LIMIT, uploads.ZIP_LIMIT, uploads.EXPANDED_LIMIT, uploads.FILE_LIMIT) == (
                1024 ** 3, 10 * 1024 ** 3, 20 * 1024 ** 3, 10_000_000)
    finally:
        importlib.reload(uploads)


def test_backend_loads_env_without_overriding_system_values(tmp_path, monkeypatch):
    import app
    import dotenv
    env_file = tmp_path / '.env'
    env_file.write_text('MAP_UPLOAD_GEOJSON_MAX_MIB=7\nMAP_UPLOAD_ZIP_MAX_MIB=8\n', encoding='utf-8')
    real_load = dotenv.load_dotenv

    def load_fixture(path, **options):
        assert path == Path(app.__file__).resolve().parents[1] / '.env'
        assert options['override'] is False
        return real_load(env_file, **options)

    with monkeypatch.context() as patch:
        patch.delenv('MAP_UPLOAD_GEOJSON_MAX_MIB', raising=False)
        patch.setenv('MAP_UPLOAD_ZIP_MAX_MIB', '9')
        patch.setattr(app, 'load_dotenv', real_load)
        patch.setattr(dotenv, 'load_dotenv', load_fixture)
        importlib.reload(app)
        assert uploads.os.environ['MAP_UPLOAD_GEOJSON_MAX_MIB'] == '7'
        assert uploads.os.environ['MAP_UPLOAD_ZIP_MAX_MIB'] == '9'


def test_configurable_limits(monkeypatch):
    values = {
        'MAP_UPLOAD_GEOJSON_MAX_MIB': ('GEOJSON_LIMIT', 2, 1024 ** 2),
        'MAP_UPLOAD_ZIP_MAX_MIB': ('ZIP_LIMIT', 3, 1024 ** 2),
        'MAP_UPLOAD_ZIP_EXPANDED_MAX_MIB': ('EXPANDED_LIMIT', 4, 1024 ** 2),
        'MAP_UPLOAD_ZIP_MAX_ENTRIES': ('FILE_LIMIT', 5, 1),
    }
    try:
        with monkeypatch.context() as patch:
            for name, (_, value, _) in values.items():
                patch.setenv(name, str(value))
            importlib.reload(uploads)
            for constant, value, multiplier in values.values():
                assert getattr(uploads, constant) == value * multiplier
    finally:
        importlib.reload(uploads)


@pytest.mark.parametrize('name', [
    'MAP_UPLOAD_GEOJSON_MAX_MIB', 'MAP_UPLOAD_ZIP_MAX_MIB',
    'MAP_UPLOAD_ZIP_EXPANDED_MAX_MIB', 'MAP_UPLOAD_ZIP_MAX_ENTRIES',
])
@pytest.mark.parametrize('value', ['0', '-1', '1.5', 'bad', ''])
def test_invalid_limit_names_the_variable(monkeypatch, name, value):
    try:
        with monkeypatch.context() as patch:
            patch.setenv(name, value)
            with pytest.raises(ValueError, match=name):
                importlib.reload(uploads)
    finally:
        importlib.reload(uploads)


def test_upload_limits_endpoint(client):
    response = client.get('/api/upload-limits')
    assert response.status_code == 200
    assert response.json() == {
        'geojson_max_bytes': uploads.GEOJSON_LIMIT,
        'zip_max_bytes': uploads.ZIP_LIMIT,
        'zip_expanded_max_bytes': uploads.EXPANDED_LIMIT,
        'zip_max_entries': uploads.FILE_LIMIT,
    }


def test_receive_small_exact_limit_and_overflow(tmp_path):
    for size in (8, 9):
        incoming = UploadFile(filename='small.json', file=io.BytesIO(b'x' * size))
        target = tmp_path / 'data.json'
        if size == 8:
            asyncio.run(uploads.receive(incoming, target, 8))
            assert target.stat().st_size == 8
        else:
            with pytest.raises(HTTPException) as error:
                asyncio.run(uploads.receive(incoming, target, 8))
            assert error.value.status_code == 413


def test_extract_exact_limits_and_overflow(tmp_path, monkeypatch):
    manifest = json.dumps({'asset': {'version': '1.0'}, 'root': {'boundingVolume': {}}})
    archive = tmp_path / 'model.zip'
    with ZipFile(archive, 'w') as bundle:
        bundle.writestr('tileset.json', manifest)
        bundle.writestr('folder/', '')
    monkeypatch.setattr(uploads, 'FILE_LIMIT', 2)
    monkeypatch.setattr(uploads, 'EXPANDED_LIMIT', len(manifest.encode()))
    assert uploads.extract_tiles(archive, tmp_path / 'exact').name == 'tileset.json'
    monkeypatch.setattr(uploads, 'FILE_LIMIT', 1)
    with pytest.raises(HTTPException) as error:
        uploads.extract_tiles(archive, tmp_path / 'too-many')
    assert error.value.status_code == 422
    monkeypatch.setattr(uploads, 'FILE_LIMIT', 2)
    monkeypatch.setattr(uploads, 'EXPANDED_LIMIT', len(manifest.encode()) - 1)
    with pytest.raises(HTTPException) as error:
        uploads.extract_tiles(archive, tmp_path / 'too-big')
    assert error.value.status_code == 413
