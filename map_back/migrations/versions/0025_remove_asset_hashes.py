"""Remove asset and semantic-source content digests without reading files."""
from alembic import op
import sqlalchemy as sa

revision = "0025_remove_asset_hashes"
down_revision = "0024_display_rule_version"
branch_labels = None
depends_on = None


def upgrade():
    op.execute('DROP TRIGGER IF EXISTS asset_fingerprint_immutable')
    connection = op.get_bind()
    versions = sa.table('asset_versions', sa.column('asset_id', sa.String), sa.column('version', sa.String),
                        sa.column('file_manifest', sa.JSON))
    for row in connection.execute(sa.select(versions)).mappings().all():
        if row['file_manifest'] is not None:
            files = [{'path': item['path'], 'size': item['size']} for item in row['file_manifest']]
            connection.execute(versions.update().where(versions.c.asset_id == row['asset_id'],
                versions.c.version == row['version']).values(file_manifest=files))
    op.drop_column('asset_versions', 'sha256')
    op.drop_column('geojson_snapshots', 'sha256')
    op.execute(f"""CREATE TRIGGER asset_manifest_immutable BEFORE UPDATE OF file_manifest,bounds ON asset_versions
        WHEN OLD.file_manifest IS NOT NULL AND NOT ({_working_model()})
        BEGIN SELECT RAISE(ABORT, '资产文件清单不可修改'); END""")


def _working_model():
    legacy = "'/api/assets/' || OLD.asset_id || '/versions/' || OLD.version || '/tiles/'"
    return f"""EXISTS(SELECT 1 FROM assets WHERE id=OLD.asset_id AND type='3dtiles'
        AND source_kind='upload' AND protected=0 AND current_version=OLD.version
        AND (OLD.entry_url LIKE '/data-files/%' OR
        substr(OLD.entry_url,1,length({legacy}))=({legacy})))"""


def downgrade():
    op.execute('DROP TRIGGER IF EXISTS asset_manifest_immutable')
    op.add_column('asset_versions', sa.Column('sha256', sa.String(64), nullable=True))
    op.add_column('geojson_snapshots', sa.Column('sha256', sa.String(64), nullable=False, server_default=''))
    op.execute(f"""CREATE TRIGGER asset_fingerprint_immutable BEFORE UPDATE OF sha256,file_manifest,bounds ON asset_versions
        WHEN OLD.sha256 IS NOT NULL AND NOT ({_working_model()})
        BEGIN SELECT RAISE(ABORT, '资产校验和不可修改'); END""")
