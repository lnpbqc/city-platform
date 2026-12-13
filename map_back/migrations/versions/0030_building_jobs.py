"""Record building inference jobs and their georeferenced inputs."""

from alembic import op
import sqlalchemy as sa

revision = '0030_building_jobs'
down_revision = '0029_oem_results'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'building_jobs',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('input_sha256', sa.String(64), nullable=False),
        sa.Column('remote_id', sa.String(36)),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error', sa.Text, nullable=False),
        sa.Column('bounds', sa.JSON, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text('SELECT COUNT(*) FROM building_jobs')).scalar():
        raise RuntimeError('存在建筑识别记录，请恢复升级前的备份')
    op.drop_table('building_jobs')
