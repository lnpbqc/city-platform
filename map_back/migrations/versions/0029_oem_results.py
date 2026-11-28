"""Separate immutable model runs from their shared imagery input."""
import json
from uuid import NAMESPACE_URL, uuid5

from alembic import op
import sqlalchemy as sa

revision = '0029_oem_results'
down_revision = '0028_oem_management'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    op.add_column('oem_batches', sa.Column('current_result_id', sa.String(36)))
    op.add_column('oem_batches', sa.Column('pending_result_id', sa.String(36)))
    op.add_column('assets', sa.Column('oem_result_id', sa.String(36)))
    op.create_table('oem_results',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('batch_id', sa.String(36), sa.ForeignKey('oem_batches.id', ondelete='CASCADE'), nullable=False),
        sa.Column('input_asset_id', sa.String(36), sa.ForeignKey('assets.id'), nullable=False),
        sa.Column('result_asset_id', sa.String(36), sa.ForeignKey('assets.id')),
        sa.Column('model_id', sa.String(32), nullable=False), sa.Column('model_version', sa.String(120), nullable=False),
        sa.Column('status', sa.String(16), nullable=False), sa.Column('stage', sa.String(100), nullable=False),
        sa.Column('progress', sa.Float, nullable=False), sa.Column('error', sa.Text, nullable=False),
        sa.Column('remote_id', sa.String(36)), sa.Column('attempt', sa.Integer, nullable=False),
        sa.Column('submission_key', sa.String(200), nullable=False), sa.Column('request_key', sa.String(200), unique=True),
        sa.Column('document', sa.JSON, nullable=False), sa.Column('deleted_at', sa.DateTime),
        sa.Column('created_at', sa.DateTime, nullable=False))
    op.create_index('ix_oem_results_batch_id', 'oem_results', ['batch_id'])
    snapshots = {}
    for row in connection.execute(sa.text('SELECT * FROM oem_batches')).mappings():
        if not row['result_asset_id'] and row['status'] in ('prepared', 'positioning'):
            continue
        identity = str(uuid5(NAMESPACE_URL, 'city:oem-result:' + row['id']))
        document = json.loads(row['document']) if isinstance(row['document'], str) else row['document']
        version = document.get('model_version', 'oem-fasterseg-8b301688')
        connection.execute(sa.text('INSERT INTO oem_results '
            '(id,batch_id,input_asset_id,result_asset_id,model_id,model_version,status,stage,progress,error,remote_id,attempt,submission_key,document,deleted_at,created_at) '
            'VALUES (:id,:batch,:input,:asset,:model,:version,:status,:stage,:progress,:error,:remote,:attempt,:key,:document,:deleted,:created)'),
            dict(id=identity, batch=row['id'], input=row['input_asset_id'], asset=row['result_asset_id'], model='fasterseg', version=version,
                 status=row['status'], stage=row['stage'], progress=row['progress'], error=row['error'], remote=row['remote_id'],
                 attempt=row['attempt'], key=f"{row['id']}:{row['attempt']}", document=json.dumps(document), deleted=row['deleted_at'], created=row['created_at']))
        if row['result_asset_id']:
            connection.execute(sa.text('UPDATE oem_batches SET current_result_id=:result WHERE id=:batch'), dict(result=identity,batch=row['id']))
            connection.execute(sa.text('UPDATE assets SET oem_result_id=:result WHERE id=:asset'), dict(result=identity,asset=row['result_asset_id']))
        snapshots[row['id']] = {'batch_id': row['id'], 'result_id': identity, 'input_asset_id': row['input_asset_id'],
                                'result_asset_id': row['result_asset_id'], 'model_id': 'fasterseg', 'model_version': version,
                                'bounds': document.get('bounds')}
    for row in connection.execute(sa.text('SELECT id,document FROM oem_publications')).mappings():
        document = json.loads(row['document']) if isinstance(row['document'], str) else row['document']
        document['contributions'] = [snapshots[identity] for identity in document.get('batches', []) if identity in snapshots]
        connection.execute(sa.text('UPDATE oem_publications SET document=:document WHERE id=:id'), dict(document=json.dumps(document),id=row['id']))
    for row in connection.execute(sa.text('SELECT id,version,document FROM thematic_groups')).mappings():
        latest = connection.execute(sa.text('SELECT document FROM oem_publications WHERE group_id=:id AND version=:version'), dict(id=row['id'],version=row['version'])).scalar()
        document = json.loads(row['document']) if isinstance(row['document'], str) else row['document']
        if latest:
            document['contributions'] = json.loads(latest)['contributions']
        else:
            document['contributions'] = [snapshots[identity] for identity in document.get('batches', []) if identity in snapshots]
        connection.execute(sa.text('UPDATE thematic_groups SET document=:document WHERE id=:id'), dict(document=json.dumps(document),id=row['id']))


def downgrade():
    # Multiple model results cannot be represented by the old one-result schema.
    if op.get_bind().execute(sa.text("SELECT count(*) FROM oem_results WHERE model_id!='fasterseg' OR request_key IS NOT NULL "
            "OR submission_key != (batch_id || ':' || CAST(attempt AS TEXT)) "
            "OR batch_id IN (SELECT batch_id FROM oem_results GROUP BY batch_id HAVING count(*)>1)")).scalar():
        raise RuntimeError('存在新模型识别记录，请恢复升级前备份，不直接降级结果结构')
    op.drop_index('ix_oem_results_batch_id', table_name='oem_results')
    op.drop_table('oem_results')
    op.drop_column('assets', 'oem_result_id')
    op.drop_column('oem_batches', 'pending_result_id')
    op.drop_column('oem_batches', 'current_result_id')
