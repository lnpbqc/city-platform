import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import HTTPException

from app.services import layers, uploads
from app.database import FILES_DIR, STORAGE_DIR, SessionLocal

GEO = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"名称": "小样"}, "geometry": {"type": "Point", "coordinates": [114.16, 22.29]}}]}
TILESET = {"asset": {"version": "1.1"}, "geometricError": 0, "root": {"boundingVolume": {"sphere": [0, 0, 0, 1]}, "geometricError": 0}}


def zip_data(files):
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


def upload(client, content, kind="geojson", name="sample.geojson"):
    return client.post("/api/layers/upload", data={"name": "测试图层", "type": kind, "source": "合成演示"}, files={"file": (name, content)})


def test_catalog_persists_and_delete_keeps_file(client):
    response = upload(client, json.dumps(GEO).encode())
    assert response.status_code == 201, response.text
    record = response.json()
    assert client.get(record["url"]).json() == GEO
    assert client.get("/api/layers").json()[0]["id"] == record["id"]
    # A fresh database connection sees the committed record, independently of ORM state.
    with closing(sqlite3.connect(STORAGE_DIR / "catalog.db")) as connection:
        assert connection.execute("SELECT name FROM layers WHERE id = ?", (record["id"],)).fetchone() == ("测试图层",)
    updated = {k: record[k] for k in ("name", "category", "type", "url", "source")}
    updated["name"] = "已更新"
    assert client.patch(f"/api/layers/{record['id']}", json=updated).json()["name"] == "已更新"
    assert client.delete(f"/api/layers/{record['id']}").status_code == 204
    assert client.get("/api/layers").json() == []
    assert client.get(record["url"]).status_code == 200
    assert client.delete(f"/api/layers/{record['id']}").status_code == 404


def test_external_url_registration_without_fetch(client):
    body = {"name": "远程图层", "type": "3dtiles", "url": "https://example.invalid/tileset.json"}
    assert client.post("/api/layers", json=body).status_code == 201
    for url in ("D:/data/tileset.json", "javascript:alert(1)", "file:///test", "https://user:password@example.com/test"):
        assert client.post("/api/layers", json={**body, "url": url}).status_code == 422


@pytest.mark.parametrize("prefix", ["", "city/"])
def test_tiles_zip_preserves_relative_paths(client, prefix):
    files = {f"{prefix}tileset.json": json.dumps(TILESET), f"{prefix}nested/content.glb": b"sample"}
    response = upload(client, zip_data(files), "3dtiles", "city.zip")
    assert response.status_code == 201, response.text
    url = response.json()["url"]
    assert client.get(url).json() == TILESET
    assert client.get(url.removesuffix("tileset.json") + "nested/content.glb").content == b"sample"


def test_zip_reuses_upload_file_and_inventory(client, monkeypatch):
    from app.services import assets
    from app.models import Asset, AssetVersion
    scans = []
    original_inventory = assets.inventory_directory
    original_extract = layers.extract_tiles
    streams = []

    def inventory(root):
        scans.append(root)
        return original_inventory(root)

    def no_transfer(*args, **kwargs):
        raise AssertionError('ZIP must not be copied through receive')

    def extract(source, destination, **kwargs):
        streams.append(source)
        assert not isinstance(source, (str, bytes, os.PathLike))
        assert not (destination.parent / 'upload.zip').exists()
        return original_extract(source, destination, **kwargs)

    monkeypatch.setattr(assets, 'inventory_directory', inventory)
    monkeypatch.setattr(layers, 'receive', no_transfer)
    monkeypatch.setattr(layers, 'extract_tiles', extract)
    payload = {'tileset.json': json.dumps(TILESET), 'nested/data.glb': b'model'}
    response = upload(client, zip_data(payload), '3dtiles', 'model.zip')
    assert response.status_code == 201, response.text
    assert len(scans) == 1
    assert streams[0].closed
    with SessionLocal() as session:
        asset = session.get(Asset, response.json()['asset_id'])
        version = session.get(AssetVersion, (asset.id, asset.current_version))
        assert asset.file_count == version.file_count == 2
        assert asset.byte_size == version.byte_size == sum(len(value.encode() if isinstance(value, str) else value) for value in payload.values())
        assert version.file_manifest == [{'path': 'nested/data.glb', 'size': 5}, {'path': 'tileset.json', 'size': len(payload['tileset.json'].encode())}]


@pytest.mark.parametrize("value", [b"broken", b"[]", b"{}", json.dumps({**GEO, "crs": {}}).encode(), json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [999, 99]}}]}).encode()])
def test_invalid_geojson_cleans_temporary_files(client, value):
    before = set(layers.FILES_DIR.iterdir())
    assert upload(client, value).status_code == 422
    assert client.get("/api/layers").json() == []
    assert set(layers.FILES_DIR.iterdir()) == before
    assert not list((STORAGE_DIR / "tmp").iterdir())


@pytest.mark.parametrize("bad_path", ["../escape.txt", "/absolute.txt", "D:/escape.txt", "..\\escape.txt"])
def test_zip_path_traversal(client, bad_path):
    payload = zip_data({"tileset.json": json.dumps(TILESET), bad_path: "bad"})
    assert upload(client, payload, "3dtiles", "city.zip").status_code == 422
    assert not list((STORAGE_DIR / "tmp").iterdir())


@pytest.mark.parametrize("path,message", [("nested\\model.glb", "反斜杠"), ("/model.glb", "绝对路径"), ("../model.glb", "上级目录")])
def test_zip_path_errors_explain_the_exact_reason(client, path, message):
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("tileset.json", json.dumps(TILESET))
        item = ZipInfo("placeholder")
        item.filename = path
        archive.writestr(item, "bad")
    response = upload(client, output.getvalue(), "3dtiles", "city.zip")
    assert response.status_code == 422
    assert message in response.json()["message"]
    assert response.json()["trace_id"]


@pytest.mark.parametrize("after_publish", [False, True])
@pytest.mark.parametrize("kind", ['geojson', '3dtiles'])
def test_disconnected_upload_cleans_files_and_does_not_commit(client, monkeypatch, after_publish, kind):
    from starlette.requests import Request
    checks = iter([False, True] if after_publish else [True])
    async def disconnected(self):
        return next(checks)
    monkeypatch.setattr(Request, "is_disconnected", disconnected)
    payload = json.dumps(GEO).encode() if kind == 'geojson' else zip_data({'tileset.json': json.dumps(TILESET)})
    response = upload(client, payload, kind, 'model.zip' if kind == '3dtiles' else 'data.geojson')
    assert response.status_code == 400
    assert client.get("/api/assets").json() == []
    assert client.get("/api/layers").json() == []
    assert not list(FILES_DIR.iterdir())
    assert not list((STORAGE_DIR / "tmp").iterdir())


def test_zip_symlink(client):
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        item = ZipInfo("link")
        item.create_system = 3
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(item, "../../outside")
    assert upload(client, output.getvalue(), "3dtiles", "city.zip").status_code == 422


def test_encrypted_zip_and_file_count(client, monkeypatch):
    content = bytearray(zip_data({"tileset.json": json.dumps(TILESET)}))
    # Mark the local and central directory entries as encrypted, without a password.
    content[6] |= 1
    central = content.index(b"PK\x01\x02")
    content[central + 8] |= 1
    assert upload(client, bytes(content), "3dtiles", "city.zip").status_code == 422
    monkeypatch.setattr(uploads, "FILE_LIMIT", 1)
    assert upload(client, zip_data({"tileset.json": json.dumps(TILESET), "extra.txt": "x"}), "3dtiles", "city.zip").status_code == 422


@pytest.mark.parametrize("kind", ['geojson', '3dtiles'])
def test_database_failure_removes_published_upload(client, monkeypatch, kind):
    before = set(layers.FILES_DIR.iterdir())
    def fail(*args, **kwargs):
        raise RuntimeError("simulated database failure")
    monkeypatch.setattr(layers, "create_layer", fail)
    with pytest.raises(RuntimeError, match="simulated database failure"):
        payload = json.dumps(GEO).encode() if kind == 'geojson' else zip_data({'tileset.json': json.dumps(TILESET)})
        upload(client, payload, kind, 'model.zip' if kind == '3dtiles' else 'data.geojson')
    assert set(layers.FILES_DIR.iterdir()) == before
    assert not list((STORAGE_DIR / "tmp").iterdir())


def test_extract_checks_cancel_between_chunks(tmp_path):
    archive, staging = tmp_path / "model.zip", tmp_path / "content"
    archive.write_bytes(zip_data({"tileset.json": json.dumps(TILESET), "payload.bin": b"x" * (3 * 1024**2)}))

    def cancel():
        payload = staging / "payload.bin"
        if payload.exists() and payload.stat().st_size >= 1024**2:
            raise HTTPException(400, "上传已取消")

    with pytest.raises(HTTPException, match="上传已取消"):
        uploads.extract_tiles(archive, staging, cancel=cancel)
    assert (staging / "payload.bin").stat().st_size == 1024**2


def test_upload_serializes_published_directory_with_scan(client, monkeypatch):
    from app.services import assets

    moved, release, scanning = Event(), Event(), Event()
    inventory = layers.inventory
    lock_catalog = assets.lock_catalog

    def pause_inventory(root, identity):
        assert (root / identity / "data.geojson").is_file()
        moved.set()
        assert release.wait(10)
        return inventory(root, identity)

    def scanner_lock(session):
        scanning.set()
        lock_catalog(session)

    def scan():
        with SessionLocal() as session:
            assets.reconcile(session)

    monkeypatch.setattr(layers, "inventory", pause_inventory)
    monkeypatch.setattr(assets, "lock_catalog", scanner_lock)
    with ThreadPoolExecutor(2) as pool:
        uploading = pool.submit(upload, client, json.dumps(GEO).encode())
        try:
            assert moved.wait(10)
            reconciling = pool.submit(scan)
            assert scanning.wait(10)
            with closing(sqlite3.connect(STORAGE_DIR / "catalog.db", timeout=0)) as connection:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    connection.execute("BEGIN IMMEDIATE")
        finally:
            release.set()
        response = uploading.result(timeout=10)
        reconciling.result(timeout=10)
    assert response.status_code == 201, response.text
    assert client.get(response.json()["url"]).json() == GEO


@pytest.mark.parametrize("content", [b"broken", zip_data({"nested/no-entry.json": "{}"}), zip_data({"tileset.json": "{}"})])
def test_bad_tileset(client, content):
    assert upload(client, content, "3dtiles", "city.zip").status_code == 422


def test_size_and_expansion_limits(client, monkeypatch):
    monkeypatch.setattr(layers, "GEOJSON_LIMIT", 16)
    assert upload(client, b" " * 17).status_code == 413
    monkeypatch.setattr(layers, "ZIP_LIMIT", 16)
    assert upload(client, b" " * 17, "3dtiles", "city.zip").status_code == 413
    monkeypatch.setattr(layers, "ZIP_LIMIT", 1024 * 1024)
    monkeypatch.setattr(uploads, "EXPANDED_LIMIT", 16)
    assert upload(client, zip_data({"tileset.json": " " * 100}), "3dtiles", "city.zip").status_code == 413
    assert client.get("/api/layers").json() == []


def test_zip_upload_actual_size_boundary_and_empty_file(client, monkeypatch):
    payload = zip_data({'tileset.json': json.dumps(TILESET)})
    monkeypatch.setattr(layers, 'ZIP_LIMIT', len(payload))
    assert upload(client, payload, '3dtiles', 'model.zip').status_code == 201
    monkeypatch.setattr(layers, 'ZIP_LIMIT', len(payload) - 1)
    assert upload(client, payload, '3dtiles', 'model.zip').status_code == 413
    assert upload(client, b'', '3dtiles', 'empty.zip').status_code == 422
    assert not list((STORAGE_DIR / 'tmp').iterdir())


def test_zip_crc_failure_removes_temporary_files(client):
    output = io.BytesIO()
    with ZipFile(output, 'w') as bundle:
        bundle.writestr('tileset.json', json.dumps(TILESET))
        bundle.writestr('model.glb', b'original-model')
    payload = bytearray(output.getvalue())
    payload[payload.index(b'original-model')] ^= 1
    assert upload(client, bytes(payload), '3dtiles', 'model.zip').status_code == 422
    assert not list(FILES_DIR.iterdir())
    assert not list((STORAGE_DIR / 'tmp').iterdir())


def test_multigeometry_and_polygon_validation(client):
    multi = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "MultiPolygon", "coordinates": [[[[114, 22], [115, 22], [115, 23], [114, 22]]]]}}]}
    assert upload(client, json.dumps(multi).encode()).status_code == 201
    multi["features"][0]["geometry"]["coordinates"][0][0][-1] = [114, 23]
    assert upload(client, json.dumps(multi).encode()).status_code == 422


def test_migration_round_trip(tmp_path):
    environment = {**os.environ, "MAP_STORAGE_DIR": str(tmp_path)}
    for revision in ("head", "base", "head"):
        action = "downgrade" if revision == "base" else "upgrade"
        result = subprocess.run([sys.executable, "-m", "alembic", action, revision], env=environment, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
    with closing(sqlite3.connect(tmp_path / "catalog.db")) as connection:
        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (head,)


def test_0021_retries_after_partial_migration(tmp_path):
    environment = {**os.environ, "MAP_STORAGE_DIR": str(tmp_path)}

    def upgrade(revision):
        result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision],
                                env=environment, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr

    upgrade("0020_tiles_calibration")
    with closing(sqlite3.connect(tmp_path / "catalog.db")) as connection:
        for trigger in ("asset_version_immutable", "asset_fingerprint_immutable", "asset_calibration_immutable"):
            connection.execute(f"DROP TRIGGER {trigger}")
        connection.execute("ALTER TABLE asset_versions ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
    upgrade("0021_tiles_working_asset")
    with closing(sqlite3.connect(tmp_path / "catalog.db")) as connection:
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert {"asset_version_immutable", "asset_fingerprint_immutable", "asset_calibration_immutable"} <= names
        assert "tiles_terrain_anchor" in {row[1] for row in connection.execute("PRAGMA table_info(asset_versions)")}


def test_0021_rolls_back_columns_and_triggers_on_interruption(tmp_path):
    environment = {**os.environ, "MAP_STORAGE_DIR": str(tmp_path)}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0020_tiles_calibration"], env=environment, check=True)
    interrupt = """
from alembic import command
from alembic.config import Config
from alembic.operations import Operations

original = Operations.add_column
def fail(self, table, column, *args, **kwargs):
    if column.name == 'tiles_terrain_anchor':
        raise RuntimeError('migration interrupted')
    return original(self, table, column, *args, **kwargs)
Operations.add_column = fail
command.upgrade(Config('alembic.ini'), '0021_tiles_working_asset')
"""
    result = subprocess.run([sys.executable, "-c", interrupt], env=environment, capture_output=True, text=True)
    assert result.returncode != 0 and "migration interrupted" in result.stderr
    with closing(sqlite3.connect(tmp_path / "catalog.db")) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0020_tiles_calibration",)
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert {"asset_version_immutable", "asset_fingerprint_immutable", "asset_calibration_immutable"} <= names
        assert "revision" not in {row[1] for row in connection.execute("PRAGMA table_info(asset_versions)")}
