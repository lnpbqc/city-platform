"""Persist building heatmap presentation."""
from alembic import op
import sqlalchemy as sa

revision = '0031_building_heatmap'
down_revision = '0030_building_jobs'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('layers', sa.Column('building_display', sa.String(16), nullable=False, server_default='model'))


def downgrade():
    op.drop_column('layers', 'building_display')
