"""Retire built-in routing and computed runs; preserve uploaded source assets."""
import os
import shutil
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
    networks = [row[0] for row in connection.execute(sa.text(
        "SELECT id FROM assets WHERE type='network' AND source_kind IN ('default','generated')"))]
    run_count = connection.scalar(sa.text('SELECT count(*) FROM runs'))
    network_count = connection.scalar(sa.text('SELECT count(*) FROM network_versions'))
    if not (retired or networks or run_count or network_count):
        return
    storage = Path(os.environ.get('MAP_STORAGE_DIR', Path(__file__).resolve().parents[2] / 'storage')).resolve()
    paths = [storage / 'runs'] + [storage / 'files' / identity for identity in networks]
    checked = []
    for path in paths:
        if not path.exists():
            continue
        resolved = path.resolve()
        if path.is_symlink() or not resolved.is_relative_to(storage) or any(child.is_symlink() for child in path.rglob('*')):
            raise RuntimeError('旧路网目录包含链接或越界路径，迁移未执行')
        checked.append(path)
    connection.execute(sa.text("DELETE FROM bookmarks WHERE json_extract(state,'$.page')='simulation' OR json_extract(state,'$.run_id') IS NOT NULL OR json_extract(state,'$.scene_id') IN (SELECT id FROM scenes WHERE network_id IS NOT NULL OR json_extract(document,'$.run_id') IS NOT NULL)"))
    connection.execute(sa.text('DELETE FROM run_asset_references'))
    connection.execute(sa.text('DELETE FROM runs'))
    connection.execute(sa.text("DELETE FROM scenes WHERE network_id IS NOT NULL OR json_extract(document,'$.run_id') IS NOT NULL"))
    connection.execute(sa.text('DELETE FROM network_versions'))
    for identity in networks:
        connection.execute(sa.text('DELETE FROM layers WHERE asset_id=:id'), {'id': identity})
        connection.execute(sa.text('DELETE FROM scene_asset_references WHERE asset_id=:id'), {'id': identity})
        connection.execute(sa.text('DELETE FROM assets WHERE id=:id'), {'id': identity})
    # Only fixed, verified built-in/computed paths are removed. User uploads
    # retain their asset versions and normal download/deletion lifecycle.
    for path in checked:
        shutil.rmtree(path)


def downgrade():
    # Retirement is permanent; schema downgrades do not restore routing data.
    pass
