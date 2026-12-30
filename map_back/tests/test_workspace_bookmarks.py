import pytest

from test_scenes import draft


def test_legacy_bookmark_shapes_defaults_and_existing_crud_remain_compatible(client):
    saved = []
    for body in ({"name": "地区", "kind": "region", "region_id": "440100"},
                 {"name": "点位", "kind": "point", "longitude": 0, "latitude": 0, "state": None}):
        response = client.post("/api/bookmarks", json=body)
        assert response.status_code == 201, response.text
        item = response.json()
        assert set(item) == {"id", "name", "kind", "region_id", "longitude", "latitude", "created_at", "state"}
        assert item["state"] is None and item["created_at"].endswith("Z")
        assert client.patch(f"/api/bookmarks/{item['id']}", json={"name": "改名"}).json() == {**item, "name": "改名"}
        saved.append(item["id"])

    assert {item["id"] for item in client.get("/api/bookmarks").json()} == set(saved)
    for identity in saved:
        assert client.delete(f"/api/bookmarks/{identity}").status_code == 204
    assert client.get("/api/bookmarks").json() == []


@pytest.mark.parametrize("body", [
    {"name": "完整画面", "kind": "scene"},
    {"name": "点位", "kind": "point", "longitude": 0, "latitude": 0, "state": {"page": "map"}},
])
def test_bookmarks_reject_workspace_state(client, body):
    response = client.post("/api/bookmarks", json=body)
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert client.get("/api/bookmarks").json() == []


def test_saved_scene_links_still_check_the_scene_version(client):
    scene = client.post("/api/scenes", json=draft()).json()
    endpoint = f"/api/scenes/{scene['id']}"
    valid = client.get(endpoint, params={"version": 1})
    assert valid.status_code == 200 and valid.json() == scene and valid.headers["etag"] == '"1"'
    updated = client.put(endpoint, json={**draft(), "name": "已变更"}, headers={"If-Match": '"1"'}).json()
    stale = client.get(endpoint, params={"version": 1})
    assert stale.status_code == 409 and stale.json()["code"] == "SCENE_VERSION_CONFLICT"
    assert stale.json()["detail"]["current_version"] == 2
    assert client.get(endpoint).json() == updated
    assert client.get(endpoint, params={"version": 2}).headers["etag"] == '"2"'
    assert client.delete(endpoint, headers={"If-Match": '"2"'}).status_code == 204
    assert client.get(endpoint, params={"version": 1}).json()["code"] == "SCENE_NOT_FOUND"


@pytest.mark.parametrize("version", [0, -1, "not-a-version", 1.5])
def test_scene_version_query_is_a_positive_integer(client, version):
    scene = client.post("/api/scenes", json=draft()).json()
    response = client.get(f"/api/scenes/{scene['id']}", params={"version": version})
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_upgrade_cleans_workspace_bookmarks_and_preserves_location_bookmarks_and_scenes(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys

    backend = Path(__file__).resolve().parents[1]
    environment = {**os.environ, "MAP_STORAGE_DIR": str(tmp_path),
                   "MAP_DATABASE_URL": "sqlite:///" + (tmp_path / "catalog.db").as_posix(),
                   "PYTHONIOENCODING": "utf-8"}
    script = r'''
from datetime import datetime, timezone

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, inspect, select

from app.database import engine
from app.main import app

config = Config("alembic.ini")
command.upgrade(config, "0031_building_heatmap")
metadata = MetaData()
assets = Table("assets", metadata, autoload_with=engine)
asset_versions = Table("asset_versions", metadata, autoload_with=engine)
scenes = Table("scenes", metadata, autoload_with=engine)
references = Table("scene_asset_references", metadata, autoload_with=engine)
bookmarks = Table("bookmarks", metadata, autoload_with=engine)
location_columns = ("id", "name", "kind", "region_id", "longitude", "latitude", "created_at")
locations = (
    {"id": "point", "name": "点位", "kind": "point", "region_id": None, "longitude": 113.3, "latitude": 23.1},
    {"id": "region", "name": "地区", "kind": "region", "region_id": "440100", "longitude": None, "latitude": None},
)
now = datetime.now(timezone.utc)
scene = {"name": "旧场景", "camera": {"longitude": 113.3, "latitude": 23.1, "height": 800,
         "heading": 0, "pitch": -1.2, "roll": 0, "scene_mode": "3d"},
         "layers": [{"layer_id": "road-layer", "asset": {"asset_id": "road", "version": "1"},
                     "map_attached": True, "map_visible": True, "map_opacity": 1, "order": 0}]}
with engine.begin() as connection:
    connection.execute(assets.insert().values(id="road", name="道路", type="geojson", source_kind="upload",
        byte_size=0, file_count=0, discovered_at=now, status="active", error=""))
    connection.execute(asset_versions.insert().values(asset_id="road", version="1", entry_url="/data-files/road.json",
        byte_size=0, file_count=0, created_at=now))
    connection.execute(scenes.insert().values(id="scene", version=2, document=scene, created_at=now, updated_at=now))
    connection.execute(references.insert().values(scene_id="scene", asset_id="road", asset_version="1"))
    connection.execute(bookmarks.insert(), [{**item, "created_at": now, "state": None} for item in locations])
    connection.execute(bookmarks.insert().values(id="workspace", name="旧画面收藏", kind="scene",
        created_at=now, state={"page": "map", "scene_id": "scene", "scene_version": 2}))
    before = connection.execute(select(*[bookmarks.c[key] for key in location_columns])
        .where(bookmarks.c.kind != "scene").order_by(bookmarks.c.id)).all()
    scene_data = connection.execute(select(scenes)).all()
    reference_data = connection.execute(select(references)).all()

command.upgrade(config, "head")
assert "state" not in {column["name"] for column in inspect(engine).get_columns("bookmarks")}
remaining = Table("bookmarks", MetaData(), autoload_with=engine)
with engine.connect() as connection:
    assert connection.execute(select(remaining).order_by(remaining.c.id)).all() == before
    assert connection.execute(select(scenes)).all() == scene_data
    assert connection.execute(select(references)).all() == reference_data

client = TestClient(app)
result = client.get("/api/scenes/scene?version=2")
assert result.status_code == 200, result.text
assert result.json()["layers"][0]["asset"] == {"asset_id": "road", "version": "1"}
assert result.headers["etag"] == '"2"'

engine.dispose()
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=backend, env=environment,
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
