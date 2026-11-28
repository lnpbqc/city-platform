import json
import sqlite3

from test_oem_management_migration import legacy, migrate


def test_result_migration_freezes_history_and_preserves_inflight_submission(tmp_path):
    legacy(tmp_path)
    result = migrate(tmp_path, '0028_oem_management')
    assert result.returncode == 0, result.stderr
    with sqlite3.connect(tmp_path / 'catalog.db') as db:
        db.execute("INSERT INTO oem_batches (id,task_id,input_asset_id,status,stage,progress,error,document,remote_id,attempt,created_at) "
                   "VALUES ('queued','task','input','running','识别中',0.5,'','{}','remote-kept',4,'2026-11-27 00:00:00')")
        db.commit()
    result = migrate(tmp_path, 'head')
    assert result.returncode == 0, result.stderr
    with sqlite3.connect(tmp_path / 'catalog.db') as db:
        rows = db.execute('SELECT id,batch_id,model_id,result_asset_id,status,remote_id,submission_key FROM oem_results ORDER BY batch_id').fetchall()
        assert len(rows) == 2
        successful, running = rows
        assert successful[1:5] == ('batch', 'fasterseg', 'result', 'succeeded')
        assert running[1:] == ('queued', 'fasterseg', None, 'running', 'remote-kept', 'queued:4')
        assert db.execute("SELECT current_result_id FROM oem_batches WHERE id='batch'").fetchone()[0] == successful[0]
        publication = json.loads(db.execute("SELECT document FROM oem_publications WHERE id='publication'").fetchone()[0])
        assert publication['contributions'][0]['result_id'] == successful[0]
        assert publication['contributions'][0]['result_asset_id'] == 'result'
        assert publication['contributions'][0]['input_asset_id'] == 'input'
        assert json.loads(db.execute('SELECT document FROM thematic_groups').fetchone()[0])['contributions'] == publication['contributions']
        assert db.execute("SELECT oem_result_id FROM assets WHERE id='result'").fetchone()[0] == successful[0]
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_downgrade_refuses_multiple_results_even_when_both_are_fasterseg(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    legacy(tmp_path)
    assert migrate(tmp_path, 'head').returncode == 0
    with sqlite3.connect(tmp_path / 'catalog.db') as db:
        db.execute("INSERT INTO oem_results (id,batch_id,input_asset_id,result_asset_id,model_id,model_version,status,stage,progress,error,attempt,submission_key,document,created_at) "
                   "VALUES ('second','batch','input','result','fasterseg','oem-fasterseg-8b301688','succeeded','done',1,'',1,'second:1','{}','2026-11-27 00:00:00')")
        db.commit()
    env = {**os.environ, 'MAP_STORAGE_DIR': str(tmp_path)}
    env.pop('MAP_DATABASE_URL', None)
    result = subprocess.run([sys.executable, '-m', 'alembic', 'downgrade', '0028_oem_management'],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True)
    assert result.returncode != 0
    with sqlite3.connect(tmp_path / 'catalog.db') as db:
        assert db.execute('SELECT count(*) FROM oem_results').fetchone()[0] == 2
