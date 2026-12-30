"""Group building recognition runs into named tasks."""

from datetime import timezone
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa

revision = '0033_building_tasks'
down_revision = '0032_retire_scene_bookmarks'
branch_labels = None
depends_on = None


def upgrade():
    tasks = op.create_table(
        'building_tasks',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('asset_id', sa.String(36), sa.ForeignKey('assets.id', ondelete='SET NULL'), unique=True),
        sa.Column('published_job_ids', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    with op.batch_alter_table('building_jobs') as batch:
        batch.add_column(sa.Column('task_id', sa.String(36), nullable=True))
        batch.create_foreign_key('fk_building_jobs_task', 'building_tasks', ['task_id'], ['id'])
        batch.create_index('ix_building_jobs_task_id', ['task_id'])

    connection = op.get_bind()
    jobs = sa.table('building_jobs', sa.column('id', sa.String()), sa.column('created_at', sa.DateTime()),
                    sa.column('task_id', sa.String()))
    assets = sa.table('assets', sa.column('id', sa.String()), sa.column('type', sa.String()),
                      sa.column('original_name', sa.String()))
    rows = connection.execute(sa.select(jobs.c.id, jobs.c.created_at, assets.c.id.label('asset_id'))
        .outerjoin(assets, sa.and_(assets.c.id == jobs.c.id, assets.c.type == 'geojson',
                                  assets.c.original_name == 'buildings.geojson'))).all()
    for job in rows:
        when = job.created_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Asia/Shanghai'))
        connection.execute(tasks.insert().values(id=job.id, name=f'建筑任务 {when:%Y-%m-%d %H:%M}',
            created_at=job.created_at, asset_id=job.asset_id, published_job_ids=[job.id] if job.asset_id else []))
    connection.execute(jobs.update().values(task_id=jobs.c.id))


def downgrade():
    with op.batch_alter_table('building_jobs') as batch:
        batch.drop_index('ix_building_jobs_task_id')
        batch.drop_constraint('fk_building_jobs_task', type_='foreignkey')
        batch.drop_column('task_id')
    op.drop_table('building_tasks')
