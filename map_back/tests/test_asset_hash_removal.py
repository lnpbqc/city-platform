import json
import os
import subprocess
import sys
from pathlib import Path

from app.models import AssetVersion
from app.services.asset_metadata import build_metadata


def test_metadata_keeps_paths_and_sizes_without_reading_model_payload(tmp_path, monkeypatch):
    (tmp_path / 'tileset.json').write_text(json.dumps({'asset': {'version': '1.1'}, 'root': {
        'boundingVolume': {'region': [0, 0, 0.01, 0.01, 0, 10]}}}), encoding='utf8')
    (tmp_path / 'large.glb').write_bytes(b'model')
    files = [{'path': p.name, 'size': p.stat().st_size} for p in tmp_path.iterdir()]
    original = Path.open
    def opened(path, *args, **kwargs):
        assert path.name != 'large.glb', 'metadata must not read model bytes'
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', opened)
    result = build_metadata(tmp_path, files, 'tileset.json', '3dtiles')
    assert 'sha256' not in result
    assert result['files'] == sorted(files, key=lambda item: item['path'])
    assert result['bounds'] is not None


def test_asset_version_has_no_hash_column():
    assert 'sha256' not in AssetVersion.__table__.columns


def test_migration_removes_digests_without_reading_files_or_losing_references(tmp_path):
    script = r'''
import json
from datetime import datetime
from unittest.mock import patch
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text, MetaData, Table
from app.database import SessionLocal, engine, FILES_DIR
from app.models import Asset, AssetVersion, Layer

config = Config('alembic.ini')
command.upgrade(config, '0024_display_rule_version')
identity = '11111111-1111-4111-8111-111111111111'
payload = b'{"type":"FeatureCollection","features":[]}'
folder = FILES_DIR / identity
folder.mkdir()
(folder / 'data.geojson').write_bytes(payload)
legacy = MetaData()
assets = Table('assets', legacy, autoload_with=engine)
versions = Table('asset_versions', legacy, autoload_with=engine)
layers = Table('layers', legacy, autoload_with=engine)
with SessionLocal() as session:
    entry = f'/data-files/{identity}/data.geojson'
    session.execute(assets.insert().values(id=identity, name='old asset', type='geojson', source_kind='upload',
        entry_url=entry, byte_size=len(payload), file_count=1, discovered_at=datetime.now(), status='active', error=''))
    session.execute(versions.insert().values(asset_id=identity, version='1.0.0', entry_url=entry,
        byte_size=len(payload), file_count=1, created_at=datetime.now(), sha256='b'*64,
        file_manifest=[{'path':'data.geojson','size':len(payload),'sha256':'a'*64}]))
    session.execute(layers.insert().values(id='legacy-layer', name='legacy layer', type='geojson', category='custom', source='',
        url=entry, asset_id=identity, asset_version='1.0.0', created_at=datetime.now()))
    session.execute(text("INSERT INTO geojson_snapshots VALUES (:id,'1.0.0',0,:hash,1)"), {'id':identity,'hash':'c'*64})
    session.execute(text("INSERT INTO geojson_members VALUES (:id,'1.0.0',0,'title',:value)"), {'id':identity,'value':json.dumps('legacy metadata')})
    session.commit()

with patch('pathlib.Path.read_bytes', side_effect=AssertionError('migration must not read asset contents')):
    command.upgrade(config, 'head')
for table in ['asset_versions','geojson_snapshots']:
    assert 'sha256' not in {column['name'] for column in inspect(engine).get_columns(table)}
with SessionLocal() as session:
    version = session.get(AssetVersion, (identity,'1.0.0'))
    assert version.file_manifest == [{'path':'data.geojson','size':len(payload)}]
    assert session.get(Layer,'legacy-layer').asset_id == identity
    assert session.execute(text('SELECT value FROM geojson_members')).scalar_one() == json.dumps('legacy metadata')
    assert session.execute(text('SELECT feature_count,validated FROM geojson_snapshots')).one() == (0,1)
    assert session.execute(text('PRAGMA foreign_key_check')).all() == []
assert (folder / 'data.geojson').read_bytes() == payload
engine.dispose()
'''
    environment = {**os.environ, 'MAP_STORAGE_DIR': str(tmp_path),
                   'MAP_DATABASE_URL': 'sqlite:///' + (tmp_path / 'catalog.db').as_posix()}
    result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[1],
                            env=environment, capture_output=True, text=True, encoding='utf8')
    assert result.returncode == 0, result.stdout + result.stderr
