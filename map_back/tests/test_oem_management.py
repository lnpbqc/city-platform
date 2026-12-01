import time
import httpx
import pytest

from test_oem import prepare, success


@pytest.mark.parametrize('ids', [None, 'task-id', 7, [{}], [[]], [1, 'task-id']])
def test_bulk_task_deletion_rejects_invalid_ids(client, ids):
    response = client.post('/api/oem/task-deletion-preview', json={'ids': ids})
    assert response.status_code == 422, response.text
    assert response.json()['code'] == 'OEM_TASK_SELECTION'
    response = client.request('DELETE', '/api/oem/tasks', json={'ids': ids},
        headers={'Idempotency-Key': 'invalid-selection'})
    assert response.status_code == 422, response.text
    assert response.json()['code'] == 'OEM_TASK_SELECTION'


def wait_operation(client, response):
    assert response.status_code == 202, response.text
    identity = response.json()['id']
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        record = client.get(f'/api/oem/operations/{identity}').json()
        if record['status'] in ('succeeded', 'failed'):
            return record
        time.sleep(.02)
    raise AssertionError('management operation did not finish')


def delete(client, kind, identity, key):
    preview = client.get(f'/api/oem/{kind}/{identity}/deletion-preview')
    assert preview.status_code == 200, preview.text
    return client.request('DELETE', f'/api/oem/{kind}/{identity}',
        json={'preview_token': preview.json()['preview_token']}, headers={'Idempotency-Key': key})


def test_withdraw_batch_restores_overlapped_results_and_last_batch_clears_layers(client):
    task, first = prepare(client)
    success(first, 6)
    group = client.post(f"/api/oem/batches/{first['id']}/publish", json={'expected_version': 0}).json()
    _, second = prepare(client, task=task, west=113.3005)
    success(second, 8)
    updated = client.post(f"/api/oem/batches/{second['id']}/publish", json={'expected_version': 1}).json()
    assert updated['stats'][7]['area_m2'] > 0
    operation = wait_operation(client, delete(client, 'batches', second['id'], 'withdraw-second'))
    assert operation['status'] == 'succeeded', operation
    rebuilt = client.get(f"/api/oem/groups/{group['id']}").json()
    assert rebuilt['version'] == 3
    assert rebuilt['batches'] == [first['id']]
    assert rebuilt['stats'][7]['area_m2'] == 0
    assert abs(rebuilt['stats'][5]['area_m2'] - group['stats'][5]['area_m2']) < .01
    assert {layer['id'] for layer in rebuilt['layers']} == {layer['id'] for layer in group['layers']}
    assert client.get(f"/api/oem/batches/{second['id']}").status_code == 404
    assert len(client.get(f"/api/oem/tasks/{task['id']}/batches").json()) == 1
    assert wait_operation(client, delete(client, 'batches', first['id'], 'withdraw-last'))['status'] == 'succeeded'
    assert client.get(f"/api/oem/tasks/{task['id']}").status_code == 200
    assert client.get(f"/api/oem/groups/{group['id']}").json()['layers'] == []
    assert not [row for row in client.get('/api/layers/catalog').json() if row.get('group_id') == group['id']]


def test_delete_task_cleans_unreferenced_files_but_keeps_scene_assets(client):
    task, batch = prepare(client)
    success(batch)
    group = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    layer = group['layers'][5]
    scene = client.post('/api/scenes', json={'name': '保留水体', 'camera': {
        'longitude': 113.3, 'latitude': 23, 'height': 1000, 'heading': 0, 'pitch': -1.57, 'roll': 0, 'scene_mode': '3d'},
        'layers': [{'layer_id': layer['id'], 'asset': {'asset_id': layer['asset_id'], 'version': layer['asset_version']},
                    'map_attached': True, 'map_visible': True, 'map_opacity': .65, 'order': 1}]})
    assert scene.status_code == 201, scene.text
    preview = client.get(f"/api/oem/tasks/{task['id']}/deletion-preview").json()
    assert preview['batch_count'] == 1 and preview['layer_count'] == 8
    assert any(row['id'] == layer['asset_id'] for row in preview['retained_assets'])
    operation = wait_operation(client, delete(client, 'tasks', task['id'], 'delete-task'))
    assert operation['status'] == 'succeeded', operation
    assert client.get(f"/api/oem/tasks/{task['id']}").status_code == 404
    assert client.get(f"/api/oem/groups/{group['id']}").status_code == 404
    assert client.get(f"/api/assets/{batch['input_asset_id']}").status_code == 404
    assert client.get(layer['url']).status_code == 200
    assert client.get(f"/api/scenes/{scene.json()['id']}").status_code == 200
    params = {'kind': 'assets', 'task_id': task['id']}
    root = client.get('/api/management/tree', params=params).json()['items']
    parent = next(row for row in root if row['name'] == '仿真推演')
    for _ in range(4):
        records = client.get('/api/management/tree', params={**params, 'parent': parent['id']}).json()['items']
        parent = records[0]
        if parent['node_type'] == 'asset':
            break
    assert parent['node_type'] == 'asset' and parent['historical']


def test_failed_withdrawal_preserves_version_and_can_retry(client, monkeypatch):
    from app.services.oem import management
    from test_oem_results import run, finish
    task, batch = prepare(client)
    result = run(client, batch)
    finish(result['id'])
    group = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    write = management.write_publication
    def fail(*args, **kwargs):
        write(*args, **kwargs)
        raise RuntimeError('test rebuild failure')
    monkeypatch.setattr(management, 'write_publication', fail)
    failed = wait_operation(client, delete(client, 'batches', batch['id'], 'failed-withdraw'))
    assert failed['status'] == 'failed'
    assert client.get(f"/api/oem/groups/{group['id']}").json()['version'] == 1
    current = client.get(f"/api/oem/batches/{batch['id']}").json()
    assert [row['id'] for row in current['results']] == [result['id']]
    assert current['current_result_id'] == result['id']
    assert client.get('/api/oem/results/' + result['id']).status_code == 200
    assert client.get('/api/oem/comparison', params={'batch_id': batch['id'], 'result_id': result['id']}).status_code == 200
    monkeypatch.setattr(management, 'write_publication', write)
    retried = wait_operation(client, client.post(f"/api/oem/operations/{failed['id']}/retry"))
    assert retried['status'] == 'succeeded', retried
    assert client.get('/api/oem/results/' + result['id']).status_code == 404


@pytest.mark.parametrize('fail_cleanup', [False, True])
def test_withdraw_published_batch_cleans_pending_result_and_preserves_history(client, monkeypatch, fail_cleanup):
    from app.database import SessionLocal
    from app.models import OemResult
    from app.services.oem import management
    from app.services.oem.assets import file_for
    from test_oem_results import run, finish
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    old_asset = client.get('/api/oem/results/' + first['id']).json()['result_asset_id']
    group = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    second = run(client, batch, 'sparsemask')
    finish(second['id'], 4)
    new_asset = client.get('/api/oem/results/' + second['id']).json()['result_asset_id']
    with SessionLocal() as session:
        new_path = file_for(session, new_asset)
    preview = client.get(f"/api/oem/batches/{batch['id']}/deletion-preview").json()
    assert new_asset in [row['id'] for row in preview['cleanup_assets']]
    remove = management.delete_asset
    def fail_once(session, identity):
        if identity == new_asset:
            raise OSError('test cleanup failure')
        return remove(session, identity)
    if fail_cleanup:
        monkeypatch.setattr(management, 'delete_asset', fail_once)
    operation = wait_operation(client, delete(client, 'batches', batch['id'], 'withdraw-pending-result'))
    if fail_cleanup:
        assert operation['status'] == 'failed', operation
        assert new_asset in operation['detail']['cleanup_pending']
        assert new_path.exists()
        monkeypatch.setattr(management, 'delete_asset', remove)
        operation = wait_operation(client, client.post(f"/api/oem/operations/{operation['id']}/retry"))
    assert operation['status'] == 'succeeded', operation
    assert second['id'] in operation['detail']['discard_result_ids']
    assert client.get('/api/oem/batches/' + batch['id']).status_code == 404
    assert client.get('/api/assets/' + new_asset).status_code == 404
    assert not new_path.exists()
    for identity in [batch['input_asset_id'], old_asset]:
        assert client.get('/api/assets/' + identity + '/download').status_code == 200
    assert client.get('/api/oem/comparison', params={'group_id': group['id'], 'version': 1}).status_code == 200
    with SessionLocal() as session:
        assert session.get(OemResult, second['id']).result_asset_id is None


@pytest.mark.parametrize('all_tasks', [False, True])
def test_bulk_task_deletion_is_idempotent_and_keeps_task_scopes_separate(client, all_tasks):
    first, _ = prepare(client, '同名任务')
    second, _ = prepare(client, '同名任务', west=113.301)
    preview = client.post('/api/oem/task-deletion-preview', json={'ids': [first['id'], second['id']]}).json()
    assert preview['task_count'] == 2 and preview['batch_count'] == 2
    options = {'json': {'ids': preview['ids'], 'all': all_tasks, 'preview_token': preview['preview_token']}, 'headers': {'Idempotency-Key': 'bulk-delete'}}
    response = client.request('DELETE', '/api/oem/tasks', **options)
    assert response.status_code == 202, response.text
    for record in response.json():
        assert wait_operation(client, httpx.Response(202, json=record))['status'] == 'succeeded'
    repeat = client.request('DELETE', '/api/oem/tasks', **options)
    assert repeat.status_code == 202
    assert [row['id'] for row in repeat.json()] == [row['id'] for row in response.json()]


def test_restart_resumes_durable_deletion_and_late_remote_is_purged(client, monkeypatch):
    from types import SimpleNamespace
    from app.database import SessionLocal
    from app.models import OemOperation
    from app.services.oem import management, worker
    task, batch = prepare(client)
    management.management_queue.close()
    try:
        response = delete(client, 'tasks', task['id'], 'restart-delete')
        assert response.status_code == 202
        with SessionLocal() as session:
            operation = session.get(OemOperation, response.json()['id'])
            operation.status = 'running'
            session.commit()
    finally:
        management.management_queue.start()
    assert wait_operation(client, response)['status'] == 'succeeded'
    requests = []
    def remote(request):
        requests.append((request.method, str(request.url)))
        return httpx.Response(200, json={'purged': True})
    monkeypatch.setattr(worker, 'service_config', lambda: ('http://inference', {}))
    monkeypatch.setattr(management, 'httpx', SimpleNamespace(HTTPError=httpx.HTTPError,
        Client=lambda **options: httpx.Client(transport=httpx.MockTransport(remote), **options)))
    assert management.remember_late_remote(task['id'], batch['id'], 'late-job')
    assert wait_operation(client, response)['status'] == 'succeeded'
    assert requests == [('DELETE', 'http://inference/v1/jobs/late-job?purge=true')]
    assert client.get(f"/api/oem/tasks/{task['id']}").status_code == 404
    assert client.get(f"/api/oem/batches/{batch['id']}").status_code == 404
