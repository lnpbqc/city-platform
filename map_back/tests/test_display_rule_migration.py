import os
from pathlib import Path
import subprocess
import sys


def test_display_rule_upgrade_keeps_old_indexes_unversioned(tmp_path):
    storage = tmp_path / 'display-rule-migration'
    environment = {**os.environ, 'MAP_STORAGE_DIR': str(storage),
                   'MAP_DATABASE_URL': 'sqlite:///' + (storage / 'catalog.db').as_posix(), 'PYTHONIOENCODING': 'utf-8'}
    script = r'''
import json
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from app.database import SessionLocal, engine
from app.main import app

config = Config('alembic.ini')
command.upgrade(config, 'head')
try:
    response = TestClient(app).post('/api/layers/upload', data={'name': 'old', 'type': 'geojson'},
        files={'file': ('old.geojson', json.dumps({'type': 'FeatureCollection', 'features': [
            {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [121.5, 25]},
             'properties': {'amenity': 'cafe'}}]}))})
    assert response.status_code == 201, response.text
    command.downgrade(config, '0023_content_display')
    with SessionLocal() as session:
        original = session.execute(text('SELECT id,asset_id,asset_version,geometry,properties FROM spatial_objects')).all()
        summaries = session.execute(text('SELECT asset_id,asset_version,display_summary FROM object_indexes')).all()
    command.upgrade(config, 'head')
    with SessionLocal() as session:
        assert session.execute(text('SELECT id,asset_id,asset_version,geometry,properties FROM spatial_objects')).all() == original
        assert session.execute(text('SELECT asset_id,asset_version,display_summary FROM object_indexes')).all() == summaries
        assert session.execute(text('SELECT display_rule_version FROM object_indexes')).all() == [(None,)]
        assert session.execute(text('PRAGMA foreign_key_check')).all() == []
finally:
    engine.dispose()
'''
    result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[1], env=environment,
                            capture_output=True, timeout=60,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    assert result.returncode == 0, result.stdout.decode('utf-8', errors='replace') + result.stderr.decode('utf-8', errors='replace')
