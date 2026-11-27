import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def migrate(storage, revision):
    env = {**os.environ, 'MAP_STORAGE_DIR': str(storage), 'PYTHONIOENCODING': 'utf-8'}
    env.pop('MAP_DATABASE_URL', None)
    return subprocess.run([sys.executable, '-X', 'utf8', '-m', 'alembic', 'upgrade', revision],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, encoding='utf-8')


def legacy(storage, shared=False):
    result = migrate(storage, '0027_retire_routing')
    assert result.returncode == 0, result.stderr
    database = sqlite3.connect(storage / 'catalog.db')
    database.execute('PRAGMA foreign_keys=ON')
    def insert(table, values):
        required = {}
        for _, name, type_, not_null, default, _ in database.execute(f'PRAGMA table_info({table})'):
            if not_null and default is None:
                required[name] = 0 if 'INT' in type_ or 'FLOAT' in type_ else '2026-11-26 00:00:00' if 'DATETIME' in type_ else '{}' if 'JSON' in type_ else ''
        required.update(values)
        database.execute(f"INSERT INTO {table} ({','.join(required)}) VALUES ({','.join('?' for _ in required)})", list(required.values()))
    for identity in ('input', 'result', 'class'):
        insert('assets', {'id': identity, 'type': 'raster' if identity != 'class' else 'geojson', 'source_kind': 'generated', 'current_version': '1.0.0'})
        insert('asset_versions', {'asset_id': identity, 'version': '1.0.0'})
    insert('thematic_groups', {'id': 'group', 'name': '旧区域名', 'version': 1, 'document': '{}'})
    insert('oem_tasks', {'id': 'task', 'name': '任务名', 'group_id': 'group'})
    insert('oem_batches', {'id': 'batch', 'task_id': 'task', 'input_asset_id': 'input', 'result_asset_id': 'result', 'status': 'succeeded'})
    insert('oem_publications', {'id': 'publication', 'group_id': 'group', 'batch_id': 'batch', 'version': 1,
        'document': json.dumps({'batches': ['batch'], 'layers': [{'asset_id': 'class'}]})})
    insert('layers', {'id': 'layer', 'name': '水体', 'category': '专题', 'type': 'geojson', 'url': '/data-files/class/data.geojson',
        'asset_id': 'class', 'asset_version': '1.0.0', 'group_id': 'group', 'class_id': 6})
    if shared:
        insert('oem_tasks', {'id': 'other', 'name': '另一个任务', 'group_id': 'group'})
        insert('oem_batches', {'id': 'other-batch', 'task_id': 'other', 'input_asset_id': 'input', 'status': 'succeeded'})
        insert('oem_publications', {'id': 'other-pub', 'group_id': 'group', 'batch_id': 'other-batch', 'version': 2})
    database.commit(); database.close()


def test_migration_preserves_existing_publications_layers_and_provenance(tmp_path):
    legacy(tmp_path)
    result = migrate(tmp_path, 'head')
    assert result.returncode == 0, result.stderr
    with sqlite3.connect(tmp_path / 'catalog.db') as database:
        assert database.execute('SELECT task_id,name FROM thematic_groups').fetchone() == ('task', '任务名')
        assert database.execute('SELECT count(*) FROM oem_publications').fetchone()[0] == 1
        assert database.execute('SELECT count(*) FROM layers').fetchone()[0] == 1
        assert database.execute("SELECT origin,oem_role FROM assets WHERE id='input'").fetchone() == ('simulation', 'input')
        assert database.execute("SELECT origin,oem_role FROM assets WHERE id='class'").fetchone() == ('simulation', 'classification')
        assert database.execute('PRAGMA foreign_key_check').fetchall() == []


def test_migration_rejects_shared_group_before_changing_schema(tmp_path):
    legacy(tmp_path, shared=True)
    result = migrate(tmp_path, 'head')
    assert result.returncode != 0 and '共享' in result.stderr
    with sqlite3.connect(tmp_path / 'catalog.db') as database:
        assert 'task_id' not in {row[1] for row in database.execute('PRAGMA table_info(thematic_groups)')}
        assert database.execute('SELECT count(*) FROM oem_publications').fetchone()[0] == 2
        assert database.execute('SELECT version_num FROM alembic_version').fetchone()[0] == '0027_retire_routing'
