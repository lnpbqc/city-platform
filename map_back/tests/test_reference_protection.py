import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.services import assets
from app.services import scenes
from app.services.builtin_assets import builtin_asset_files, builtin_asset_id, ensure_builtin_assets
from app.database import FILES_DIR, SessionLocal, engine
from test_scenes import draft, layer_state, upload




@pytest.fixture
def reference_client(client):
    return client


def test_catalog_lock_reserves_writer_after_an_existing_read(reference_client):
    with SessionLocal() as session:
        session.execute(text('SELECT 1'))
        assets.lock_catalog(session)
        with engine.connect() as competing:
            competing.exec_driver_sql('PRAGMA busy_timeout=1')
            try:
                with pytest.raises(OperationalError, match='locked'):
                    competing.exec_driver_sql('BEGIN IMMEDIATE')
            finally:
                competing.rollback()
                competing.exec_driver_sql('PRAGMA busy_timeout=30000')




def fingerprint(identity):
    return {path.relative_to(FILES_DIR / identity).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (FILES_DIR / identity).rglob("*") if path.is_file()}






def test_default_files_are_protected_and_external_deletion_only_removes_registration(reference_client):
    client = reference_client
    with SessionLocal() as session:
        ensure_builtin_assets(session)
        session.commit()
    identity = builtin_asset_id("university-town", "demo-points")
    root, manifest, _ = builtin_asset_files(identity, "/samples/university-town/water-points.geojson")
    before_default = {item["path"]: hashlib.sha256((root / item["path"]).read_bytes()).hexdigest() for item in manifest}
    protected = client.delete(f"/api/assets/{identity}")
    assert protected.status_code == 403 and protected.json()["code"] == "ASSET_PROTECTED"
    assert before_default == {item["path"]: hashlib.sha256((root / item["path"]).read_bytes()).hexdigest() for item in manifest}
    assert client.get(f"/api/assets/{identity}").status_code == 200
    local = upload(client).json()
    before_local = fingerprint(local["asset_id"])
    before_folders = set(FILES_DIR.iterdir())
    url = "https://example.invalid/immutable-source/data.geojson"
    registered = client.post("/api/assets/register", json={"name": "外部登记", "type": "geojson", "location": url})
    assert registered.status_code == 201, registered.text
    external = registered.json()
    assert external["source_kind"] == "external" and external["entry_url"] == url
    layer = client.post("/api/layers", json={"name": "外部图层", "category": "专题", "type": "geojson", "url": url, "source": "外部"}).json()
    assert client.delete(f"/api/assets/{external['asset_id']}").json()["detail"]["references"] == [{"id": layer["id"], "name": layer["name"]}]
    assert client.delete(f"/api/layers/{layer['id']}").status_code == 204
    assert client.delete(f"/api/assets/{external['asset_id']}").status_code == 204
    assert client.get(f"/api/assets/{external['asset_id']}").status_code == 404
    assert set(FILES_DIR.iterdir()) == before_folders
    assert fingerprint(local["asset_id"]) == before_local


@pytest.mark.parametrize("first_writer", ["create", "delete"])
def test_reference_creation_and_asset_delete_compete_with_real_write_transactions(reference_client, monkeypatch, first_writer):
    client = reference_client
    layer = upload(client).json()
    identity = layer["asset_id"]
    body = {**draft(), "layers": [layer_state(layer)]}
    assert client.delete(f"/api/layers/{layer['id']}").status_code == 204
    before = fingerprint(identity)
    holding, competing, release = Event(), Event(), Event()
    module = scenes
    create_writer, delete_writer = module.reserve_writer, assets.lock_catalog

    def write(session, action, original):
        if action == first_writer:
            original(session)
            holding.set()
            assert release.wait(5), "测试须释放已持有的真实SQLite写事务"
        else:
            competing.set()
            original(session)

    monkeypatch.setattr(module, "reserve_writer", lambda session: write(session, "create", create_writer))
    monkeypatch.setattr(assets, "lock_catalog", lambda session: write(session, "delete", delete_writer))

    def create():
        return client.post("/api/scenes", json=body)

    operations = {"create": create, "delete": lambda: client.delete(f"/api/assets/{identity}")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(operations[first_writer])
        try:
            assert holding.wait(5), "首个请求应持有写事务"
            follower = pool.submit(operations["delete" if first_writer == "create" else "create"])
            assert competing.wait(5), "另一HTTP请求应已开始争用同一写事务"
        finally:
            release.set()
        outcomes = {first_writer: leader.result(timeout=10),
                    "delete" if first_writer == "create" else "create": follower.result(timeout=10)}
    if first_writer == "delete":
        assert outcomes["delete"].status_code == 204, outcomes["delete"].text
        assert outcomes["create"].status_code == 422, outcomes["create"].text
        assert client.get(f"/api/assets/{identity}").status_code == 404
        assert not (FILES_DIR / identity).exists()
    else:
        assert outcomes["create"].status_code == 201, outcomes["create"].text
        assert outcomes["delete"].status_code == 409, outcomes["delete"].text
        assert outcomes["delete"].json()["code"] == "ASSET_IN_USE"
        assert fingerprint(identity) == before
        assert client.get(f"/api/assets/{identity}").status_code == 200
    with SessionLocal() as session:
        assert session.execute(text("PRAGMA foreign_key_check")).all() == []
