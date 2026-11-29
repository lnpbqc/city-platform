"""Task-owned OEM groups, asset provenance and durable management operations."""
from alembic import op
import sqlalchemy as sa

revision = '0028_oem_management'
down_revision = '0027_retire_routing'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    groups = connection.execute(sa.text('SELECT id FROM thematic_groups')).scalars().all()
    ownership = {}
    for identity in groups:
        owners = set(connection.execute(sa.text('SELECT DISTINCT b.task_id FROM oem_publications p '
            'JOIN oem_batches b ON b.id=p.batch_id WHERE p.group_id=:id'), {'id': identity}).scalars())
        owners.update(connection.execute(sa.text('SELECT id FROM oem_tasks WHERE group_id=:id'), {'id': identity}).scalars())
        if len(owners) != 1:
            raise RuntimeError(f'OEM 成果组 {identity} 无法唯一归属任务（{len(owners)} 个任务），请先处理历史共享关系；迁移未执行')
        ownership[identity] = owners.pop()
    if len(set(ownership.values())) != len(ownership):
        raise RuntimeError('OEM 历史任务拥有多个成果组，请先处理归属；迁移未执行')
    # Add inline references without rebuilding parent tables: SQLite DROP TABLE
    # would cascade/delete the existing publication history.
    op.execute('ALTER TABLE thematic_groups ADD COLUMN task_id VARCHAR(36) REFERENCES oem_tasks(id)')
    for identity, task in ownership.items():
        connection.execute(sa.text('UPDATE thematic_groups SET task_id=:task, name=(SELECT name FROM oem_tasks WHERE id=:task) WHERE id=:id'), {'task': task, 'id': identity})
    op.create_index('uq_thematic_groups_task', 'thematic_groups', ['task_id'], unique=True)
    for event in ('INSERT', 'UPDATE'):
        op.execute(f"CREATE TRIGGER oem_group_owner_{event.lower()} BEFORE {event} ON thematic_groups "
            "WHEN NEW.task_id IS NULL BEGIN SELECT RAISE(ABORT,'OEM group requires a task'); END")
    op.execute('ALTER TABLE oem_batches ADD COLUMN original_asset_id VARCHAR(36) REFERENCES assets(id)')
    op.add_column('oem_batches', sa.Column('deleted_at', sa.DateTime))
    with op.batch_alter_table('oem_publications') as batch:
        batch.alter_column('batch_id', existing_type=sa.String(36), nullable=True)
    with op.batch_alter_table('assets') as batch:
        batch.add_column(sa.Column('origin', sa.String(16), nullable=False, server_default='ordinary'))
        batch.add_column(sa.Column('oem_task_id', sa.String(36)))
        batch.add_column(sa.Column('oem_task_name', sa.String(120)))
        batch.add_column(sa.Column('oem_batch_id', sa.String(36)))
        batch.add_column(sa.Column('oem_role', sa.String(24)))
        batch.create_index('ix_assets_oem_task_id', ['oem_task_id'])
    for row in connection.execute(sa.text('SELECT b.id,b.task_id,t.name,b.input_asset_id,b.result_asset_id FROM oem_batches b JOIN oem_tasks t ON t.id=b.task_id')).mappings():
        for field, role in (('input_asset_id', 'input'), ('result_asset_id', 'result')):
            if row[field]:
                connection.execute(sa.text("UPDATE assets SET origin='simulation',oem_task_id=:task,oem_task_name=:name,oem_batch_id=:batch,oem_role=:role WHERE id=:id"),
                    dict(task=row['task_id'], name=row['name'], batch=row['id'], role=role, id=row[field]))
    for row in connection.execute(sa.text('SELECT l.asset_id,g.task_id,t.name FROM layers l JOIN thematic_groups g ON l.group_id=g.id JOIN oem_tasks t ON t.id=g.task_id')).mappings():
        connection.execute(sa.text("UPDATE assets SET origin='simulation',oem_task_id=:task,oem_task_name=:name,oem_role='classification' WHERE id=:id"), dict(task=row['task_id'],name=row['name'],id=row['asset_id']))
    op.create_table('oem_operations', sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('task_id', sa.String(36), nullable=False), sa.Column('target_id', sa.String(36), nullable=False),
        sa.Column('kind', sa.String(24), nullable=False), sa.Column('status', sa.String(16), nullable=False),
        sa.Column('stage', sa.String(100), nullable=False), sa.Column('error', sa.Text, nullable=False),
        sa.Column('key', sa.String(200), unique=True), sa.Column('document', sa.JSON, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False))
    op.create_index('ix_oem_operations_task_id', 'oem_operations', ['task_id'])


def downgrade():
    op.drop_table('oem_operations')
    # Keep the referenced parent table and its triggers intact during downgrade.
    op.drop_index('ix_assets_oem_task_id', table_name='assets')
    for name in ('origin','oem_task_id','oem_task_name','oem_batch_id','oem_role'):
        op.drop_column('assets', name)
    op.drop_column('oem_batches', 'original_asset_id')
    op.drop_column('oem_batches', 'deleted_at')
    for event in ('insert', 'update'):
        op.execute(f'DROP TRIGGER oem_group_owner_{event}')
    op.drop_index('uq_thematic_groups_task', table_name='thematic_groups')
    op.drop_column('thematic_groups', 'task_id')
    # Withdrawal publications have no individual batch and cannot be represented by the old schema.
    op.execute('DELETE FROM oem_publications WHERE batch_id IS NULL')
    with op.batch_alter_table('oem_publications') as batch:
        batch.alter_column('batch_id', existing_type=sa.String(36), nullable=False)
