"""OEM tasks, versioned publications and thematic region groups."""
from alembic import op
import sqlalchemy as sa

revision = '0026_oem'
down_revision = '0025_remove_asset_hashes'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('thematic_groups', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String(120), nullable=False), sa.Column('version', sa.Integer, nullable=False),
        sa.Column('document', sa.JSON, nullable=False))
    op.create_table('oem_tasks', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String(120), nullable=False), sa.Column('group_id', sa.String(36)),
        sa.Column('created_at', sa.DateTime, nullable=False))
    op.create_table('oem_batches', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('task_id', sa.String(36), sa.ForeignKey('oem_tasks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('input_asset_id', sa.String(36), sa.ForeignKey('assets.id'), nullable=False),
        sa.Column('result_asset_id', sa.String(36), sa.ForeignKey('assets.id')),
        sa.Column('status', sa.String(16), nullable=False), sa.Column('stage', sa.String(100), nullable=False),
        sa.Column('progress', sa.Float, nullable=False), sa.Column('error', sa.Text, nullable=False),
        sa.Column('document', sa.JSON, nullable=False), sa.Column('remote_id', sa.String(36)),
        sa.Column('attempt', sa.Integer, nullable=False), sa.Column('created_at', sa.DateTime, nullable=False))
    op.create_index('ix_oem_batches_task_id', 'oem_batches', ['task_id'])
    op.create_table('oem_publications', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('group_id', sa.String(36), sa.ForeignKey('thematic_groups.id', ondelete='CASCADE'), nullable=False),
        sa.Column('batch_id', sa.String(36), sa.ForeignKey('oem_batches.id'), nullable=False),
        sa.Column('version', sa.Integer, nullable=False), sa.Column('key', sa.String(200), unique=True),
        sa.Column('request', sa.JSON, nullable=False), sa.Column('document', sa.JSON, nullable=False))
    op.create_index('ix_oem_publications_group_id', 'oem_publications', ['group_id'])
    with op.batch_alter_table('layers') as batch:
        batch.add_column(sa.Column('group_id', sa.String(36)))
        batch.add_column(sa.Column('class_id', sa.Integer))
        batch.create_foreign_key('fk_layers_thematic_group', 'thematic_groups', ['group_id'], ['id'])


def downgrade():
    with op.batch_alter_table('layers') as batch:
        batch.drop_constraint('fk_layers_thematic_group', type_='foreignkey')
        batch.drop_column('class_id')
        batch.drop_column('group_id')
    op.drop_table('oem_publications')
    op.drop_table('oem_batches')
    op.drop_table('oem_tasks')
    op.drop_table('thematic_groups')
