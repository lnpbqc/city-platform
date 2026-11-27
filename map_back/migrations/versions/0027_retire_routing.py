"""Back up and retire routing data; keep ordinary map snapshots and assets."""
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = '0027_retire_routing'
down_revision = '0026_oem'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    retired = [row[0] for row in connection.execute(sa.text("SELECT id FROM scenes WHERE network_id IS NOT NULL OR json_extract(document,'$.run_id') IS NOT NULL"))]
    networks = [row[0] for row in connection.execute(sa.text("SELECT id FROM assets WHERE type='network'"))]
    run_count = connection.scalar(sa.text('SELECT count(*) FROM runs'))
    network_count = connection.scalar(sa.text('SELECT count(*) FROM network_versions'))
    if not (retired or networks or run_count or network_count):
        return
    storage = Path(os.environ.get('MAP_STORAGE_DIR', Path(__file__).resolve().parents[2] / 'storage')).resolve()
    backup = storage / 'backups' / ('retire-routing-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(parents=True)
    database = connection.engine.url.database
    if connection.dialect.name == 'sqlite' and database and database != ':memory:':
        # A separate read-only connection sees the committed pre-migration DB.
        with sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True) as source:
            with sqlite3.connect(backup / 'catalog.db') as target:
                source.backup(target)
    paths = [storage / 'runs'] + [storage / 'files' / identity for identity in networks]
    checked = []
    for path in paths:
        if not path.exists():
            continue
        resolved = path.resolve()
        if path.is_symlink() or not resolved.is_relative_to(storage) or any(child.is_symlink() for child in path.rglob('*')):
            raise RuntimeError('旧路网目录包含链接或越界路径，迁移未执行')
        relative = path.relative_to(storage)
        shutil.copytree(path, backup / relative)
        checked.append(path)
    (backup / 'retired.json').write_text(json.dumps({'scenes': retired, 'network_assets': networks,
        'runs': run_count, 'network_versions': network_count}, ensure_ascii=False), encoding='utf-8')
    connection.execute(sa.text("DELETE FROM bookmarks WHERE json_extract(state,'$.page')='simulation' OR json_extract(state,'$.run_id') IS NOT NULL OR json_extract(state,'$.scene_id') IN (SELECT id FROM scenes WHERE network_id IS NOT NULL OR json_extract(document,'$.run_id') IS NOT NULL)"))
    connection.execute(sa.text('DELETE FROM run_asset_references'))
    connection.execute(sa.text('DELETE FROM runs'))
    connection.execute(sa.text("DELETE FROM scenes WHERE network_id IS NOT NULL OR json_extract(document,'$.run_id') IS NOT NULL"))
    connection.execute(sa.text('DELETE FROM network_versions'))
    for identity in networks:
        connection.execute(sa.text('DELETE FROM layers WHERE asset_id=:id'), {'id': identity})
        connection.execute(sa.text('DELETE FROM scene_asset_references WHERE asset_id=:id'), {'id': identity})
        connection.execute(sa.text('DELETE FROM assets WHERE id=:id'), {'id': identity})
    # Backups are retained. Only the fixed, verified source directories above
    # are removed; ordinary roads and GeoJSON assets are never selected.
    for path in checked:
        shutil.rmtree(path)


def downgrade():
    storage = Path(os.environ.get('MAP_STORAGE_DIR', Path(__file__).resolve().parents[2] / 'storage')).resolve()
    if any((storage / 'backups').glob('retire-routing-*/retired.json')):
        raise RuntimeError('旧路网数据已归档，请从 backups/retire-routing-* 恢复数据库和目录')
    # An empty/new installation has no retired data to restore.
