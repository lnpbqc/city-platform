import os
import shutil
import tempfile
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

import app  # Load local configuration before replacing it with test settings.

_storage = tempfile.TemporaryDirectory(prefix="city-map-tests-")
os.environ["MAP_STORAGE_DIR"] = _storage.name
os.environ.pop("MAP_DATABASE_URL", None)
os.environ['OEM_SERVICE_URL'] = ''
os.environ.update({
    'MAP_UPLOAD_GEOJSON_MAX_MIB': '1024',
    'MAP_UPLOAD_ZIP_MAX_MIB': '10240',
    'MAP_UPLOAD_ZIP_EXPANDED_MAX_MIB': '20480',
    'MAP_UPLOAD_ZIP_MAX_ENTRIES': '10000000',
})

from app.database import FILES_DIR, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Asset, Bookmark, BuildingJob, BuildingTask, BuiltinLayerState, Layer, Run, Scene  # noqa: E402
from app.models import OemTask, OemBatch, OemPublication, ThematicGroup, OemOperation
from fastapi.testclient import TestClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    _storage.cleanup()


@pytest.fixture
def client():
    assert FILES_DIR.resolve().is_relative_to(Path(_storage.name).resolve())
    shutil.rmtree(FILES_DIR)
    FILES_DIR.mkdir()
    runs_dir = Path(_storage.name) / "runs"
    if runs_dir.exists():
        shutil.rmtree(runs_dir)
    with TestClient(app) as test_client:
        with SessionLocal() as session:
            session.query(OemOperation).delete()
            session.query(OemPublication).delete()
            session.query(OemBatch).delete()
            session.query(Layer).filter(Layer.group_id.is_not(None)).delete()
            session.query(ThematicGroup).delete()
            session.query(OemTask).delete()
            session.query(Run).delete()
            session.query(Scene).delete()
            session.query(BuiltinLayerState).delete()
            session.query(BuildingJob).delete()
            session.query(BuildingTask).delete()
            session.query(Asset).delete()
            session.commit()
        yield test_client
    with SessionLocal() as session:
        session.query(OemOperation).delete()
        session.query(OemPublication).delete()
        session.query(OemBatch).delete()
        session.query(Layer).filter(Layer.group_id.is_not(None)).delete()
        session.query(ThematicGroup).delete()
        session.query(OemTask).delete()
        session.query(Run).delete()
        session.query(Scene).delete()
        session.query(Bookmark).delete()
        session.query(Layer).delete()
        session.query(BuiltinLayerState).delete()
        session.query(BuildingJob).delete()
        session.query(BuildingTask).delete()
        session.query(Asset).delete()
        session.commit()
