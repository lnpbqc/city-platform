def test_old_routing_endpoints_are_removed_and_map_scenes_remain(client):
    assert client.get('/api/networks').status_code == 404
    assert client.get('/api/runs').status_code == 404
    camera = {'longitude': 113.3, 'latitude': 23, 'height': 1000, 'heading': 0,
              'pitch': -1.57, 'roll': 0, 'scene_mode': '3d'}
    body = {'name': '普通地图画面', 'camera': camera, 'layers': [], 'network': None,
            'origin': None, 'destination': None, 'blocked_edges': []}
    scene = client.post('/api/scenes', json=body)
    assert scene.status_code == 201, scene.text
    assert client.get('/api/scenes/' + scene.json()['id']).json()['name'] == body['name']
    assert client.post('/api/scenes', json={**body, 'network': {'asset_id': 'old', 'version': '1'}}).status_code == 422


def test_retirement_migration_backs_up_and_preserves_map_data(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    backend = Path(__file__).resolve().parents[1]
    environment = {**os.environ, 'MAP_STORAGE_DIR': str(tmp_path),
        'MAP_DATABASE_URL': 'sqlite:///' + (tmp_path / 'catalog.db').as_posix(), 'PYTHONIOENCODING': 'utf-8'}
    script = r'''
import json, sqlite3
from datetime import datetime
from pathlib import Path
from alembic import command
from alembic.config import Config
from app.database import STORAGE_DIR, SessionLocal, engine
from app.models import Asset, Bookmark, NetworkVersion, Scene, Run
config = Config('alembic.ini')
command.upgrade(config, '0026_oem')
with SessionLocal() as session:
    session.add(NetworkVersion(asset_id='legacy', version='1', document={}))
    session.flush()
    now = datetime.now()
    session.add_all([Scene(id='map', version=1, created_at=now, updated_at=now, document={'name': 'keep', 'network': None, 'run_id': None}),
        Scene(id='old', version=1, created_at=now, updated_at=now, network_id='legacy', network_version='1', document={'name': 'remove', 'run_id': None}),
        Asset(id='road', type='geojson', name='ordinary road', source_kind='upload'),
        Bookmark(id='keep', name='map', kind='scene', state={'page': 'map', 'scene_id': 'map'}),
        Bookmark(id='remove', name='old', kind='scene', state={'page': 'simulation', 'scene_id': 'old'})])
    session.commit()
(STORAGE_DIR/'runs').mkdir()
(STORAGE_DIR/'runs'/'old.json').write_text('{}')
command.upgrade(config, 'head')
with SessionLocal() as session:
    assert session.get(Scene, 'map') is not None
    assert session.get(Scene, 'old') is None
    assert session.get(Asset, 'road') is not None
    assert session.get(Bookmark, 'keep') is not None
    assert session.get(Bookmark, 'remove') is None
    assert session.query(NetworkVersion).count() == 0
backup = next((STORAGE_DIR/'backups').glob('retire-routing-*'))
assert (backup/'runs'/'old.json').exists()
assert not (STORAGE_DIR/'runs').exists()
with sqlite3.connect(backup/'catalog.db') as source:
    assert source.execute('SELECT count(*) FROM network_versions').fetchone()[0] == 1
    assert source.execute('SELECT count(*) FROM scenes').fetchone()[0] == 2
engine.dispose()
'''
    result = subprocess.run([sys.executable, '-c', script], cwd=backend, env=environment,
                            capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
