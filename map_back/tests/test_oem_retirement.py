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


def test_retirement_migration_has_no_backup_and_preserves_user_files(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    backend = Path(__file__).resolve().parents[1]
    environment = {**os.environ, 'MAP_STORAGE_DIR': str(tmp_path),
        'MAP_DATABASE_URL': 'sqlite:///' + (tmp_path / 'catalog.db').as_posix(), 'PYTHONIOENCODING': 'utf-8'}
    script = r'''
import json
from datetime import datetime
from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, select
from app.database import STORAGE_DIR, SessionLocal, engine
from app.models import NetworkVersion, Scene
config = Config('alembic.ini')
command.upgrade(config, '0026_oem')
with SessionLocal() as session:
    session.add(NetworkVersion(asset_id='legacy', version='1', document={}))
    session.flush()
    now = datetime.now()
    session.add_all([Scene(id='map', version=1, created_at=now, updated_at=now, document={'name': 'keep', 'network': None, 'run_id': None}),
        Scene(id='old', version=1, created_at=now, updated_at=now, network_id='legacy', network_version='1', document={'name': 'remove', 'run_id': None})])
    bookmarks = Table('bookmarks', MetaData(), autoload_with=engine)
    session.execute(bookmarks.insert(), [
        {'id': 'keep', 'name': 'map', 'kind': 'scene', 'state': {'page': 'map', 'scene_id': 'map'}, 'created_at': now},
        {'id': 'remove', 'name': 'old', 'kind': 'scene', 'state': {'page': 'simulation', 'scene_id': 'old'}, 'created_at': now},
    ])
    assets = Table('assets', MetaData(), autoload_with=engine)
    session.execute(assets.insert().values(id='road', type='geojson', name='ordinary road', source_kind='upload',
        byte_size=0, file_count=0, discovered_at=now, status='active', error=''))
    versions = Table('asset_versions', MetaData(), autoload_with=engine)
    for identity, kind in [('builtin', 'default'), ('computed', 'generated'), ('user-network', 'upload')]:
        folder = STORAGE_DIR/'files'/identity
        folder.mkdir(parents=True)
        (folder/'network.json').write_text('{"nodes":[],"edges":[]}', encoding='utf-8')
        url = f'/data-files/{identity}/network.json'
        session.execute(assets.insert().values(id=identity, type='network', name=identity, source_kind=kind,
            entry_url=url, byte_size=23, file_count=1, discovered_at=now, status='active', error=''))
        session.execute(versions.insert().values(asset_id=identity, version='1.0.0', entry_url=url,
            byte_size=23, file_count=1, created_at=now))
    session.commit()
(STORAGE_DIR/'runs').mkdir()
(STORAGE_DIR/'runs'/'old.json').write_text('{}')
command.upgrade(config, '0027_retire_routing')
with SessionLocal() as session:
    assert session.get(Scene, 'map') is not None
    assert session.get(Scene, 'old') is None
    assert session.scalars(select(bookmarks.c.id)).all() == ['keep']
    assert session.query(NetworkVersion).count() == 0
    candidate_ids = ('road', 'user-network', 'builtin', 'computed')
    assert session.scalars(select(assets.c.id).where(assets.c.id.in_(candidate_ids))
        .order_by(assets.c.id)).all() == ['road', 'user-network']
    assert session.scalar(select(versions.c.version).where(versions.c.asset_id == 'user-network')) == '1.0.0'
assert not list((STORAGE_DIR/'backups').glob('retire-routing-*'))
assert not (STORAGE_DIR/'runs').exists()
assert not (STORAGE_DIR/'files'/'builtin').exists()
assert not (STORAGE_DIR/'files'/'computed').exists()
assert (STORAGE_DIR/'files'/'user-network'/'network.json').is_file()
engine.dispose()
'''
    result = subprocess.run([sys.executable, '-c', script], cwd=backend, env=environment,
                            capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
