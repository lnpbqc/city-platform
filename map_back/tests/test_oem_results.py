import io
import json
import time
import zipfile

import numpy as np
import pytest
import rasterio
from rasterio.io import MemoryFile

from app.database import SessionLocal
from app.models import Asset, OemBatch
from test_oem import prepare


def finish(result_id, class_id=6):
    from app.models import OemResult
    from app.services.oem.assets import file_for
    from app.services.oem.worker import attach_result
    with SessionLocal() as session:
        result = session.get(OemResult, result_id)
        batch = session.get(OemBatch, result.batch_id)
        with rasterio.open(file_for(session, batch.input_asset_id)) as source:
            profile = source.profile.copy()
            valid = source.dataset_mask() > 0
        profile.update(count=1, dtype='uint8', nodata=0)
        with MemoryFile() as memory:
            with memory.open(**profile) as target:
                target.write(np.where(valid, class_id, 0).astype('uint8'), 1)
            raster = memory.read()
        content = io.BytesIO()
        with zipfile.ZipFile(content, 'w') as archive:
            archive.writestr('classes.tif', raster)
            archive.writestr('manifest.json', json.dumps({'model_id': result.model_id, 'model_version': result.model_version}))
        attach_result(session, batch, content.getvalue(), result=result)
        session.commit()


def run(client, batch, model='fasterseg', key=None):
    response = client.post(f"/api/oem/batches/{batch['id']}/results", json={'model_id': model},
                           headers={'Idempotency-Key': key or model + str(time.monotonic_ns())})
    assert response.status_code == 201, response.text
    return response.json()


def resolve(client, batch, keep):
    preview = client.post(f"/api/oem/batches/{batch['id']}/result-choice-preview", json={'keep_result_id': keep})
    assert preview.status_code == 200, preview.text
    response = client.post(f"/api/oem/batches/{batch['id']}/result-choice", json={'keep_result_id': keep, 'preview_token': preview.json()['preview_token']},
                           headers={'Idempotency-Key': 'choice-' + str(time.monotonic_ns())})
    assert response.status_code == 202, response.text
    identity = response.json()['id']
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        operation = client.get('/api/oem/operations/' + identity).json()
        if operation['status'] in ('succeeded', 'failed'):
            break
        time.sleep(.02)
    assert operation['status'] == 'succeeded', operation
    return preview.json()


def test_model_results_share_input_and_choice_atomically_updates_published_map(client):
    task, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    current = client.get('/api/oem/batches/' + batch['id']).json()
    assert current['current_result_id'] == first['id']
    published = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    layer_ids = [layer['id'] for layer in published['layers']]
    second = run(client, batch, 'sparsemask', key='second-model')
    repeat = run(client, batch, 'sparsemask', key='second-model')
    assert repeat['id'] == second['id']
    assert second['input_asset_id'] == batch['input_asset_id']
    finish(second['id'], 4)
    current = client.get('/api/oem/batches/' + batch['id']).json()
    assert current['current_result_id'] == first['id']
    assert current['pending_result_id'] == second['id']
    assert client.post(f"/api/oem/batches/{batch['id']}/results", json={'model_id': 'fasterseg'}).status_code == 409
    comparison = client.get('/api/oem/comparison', params={'batch_id': batch['id'], 'result_id': second['id']}).json()
    assert comparison['model_id'] == 'sparsemask'
    assert second['id'] in comparison['result_url']
    impact = resolve(client, batch, second['id'])
    assert impact['will_publish'] is True
    assert impact['retained_assets'], 'published historical input/result references must survive'
    current = client.get('/api/oem/batches/' + batch['id']).json()
    assert current['current_result_id'] == second['id'] and current['pending_result_id'] is None
    group = client.get('/api/oem/groups/' + published['id']).json()
    assert group['version'] == 2
    assert [layer['id'] for layer in group['layers']] == layer_ids
    layers = client.get('/api/layers').json()
    assert all('SparseMask' in row['source'] and 'FasterSeg' not in row['source'] for row in layers if row['group_id'] == group['id'])
    assert 'SparseMask' in client.get('/api/assets/' + group['layers'][0]['asset_id']).json()['source']
    assert group['stats'][3]['area_m2'] > 0 and group['stats'][5]['area_m2'] == 0
    old = client.get('/api/oem/comparison', params={'group_id': published['id'], 'version': 1}).json()
    assert 'version=1' in old['result_url']
    import math
    from PIL import Image
    level = 18
    x = int((113.3005 + 180) / 360 * 2**level)
    y = int((1 - math.asinh(math.tan(math.radians(23.0005))) / math.pi) / 2 * 2**level)
    tile = f'/api/oem/tiles/result/{level}/{x}/{y}.png'
    for parameters, color in [({'batch_id': batch['id'], 'result_id': second['id']}, (255, 255, 255)),
                              ({'group_id': published['id'], 'version': 1}, (0, 0, 255))]:
        response = client.get(tile, params=parameters)
        assert response.status_code == 200
        rgba = np.array(Image.open(io.BytesIO(response.content)))
        assert (rgba[..., 3] > 0).any()
        assert np.all(rgba[rgba[..., 3] > 0, :3] == color)
    with SessionLocal() as session:
        from app.models import OemPublication
        from sqlalchemy import select
        publication = session.scalar(select(OemPublication).where(OemPublication.group_id == published['id'], OemPublication.version == 1))
        assert publication.document['contributions'][0]['result_id'] == first['id']
        assert len(session.scalars(select(Asset).where(Asset.oem_batch_id == batch['id'], Asset.oem_role == 'input')).all()) == 1


def test_keeping_old_result_cleans_new_result_without_changing_map(client):
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    group = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    second = run(client, batch, 'sparsemask')
    finish(second['id'], 4)
    asset_id = client.get('/api/oem/results/' + second['id']).json()['result_asset_id']
    impact = resolve(client, batch, first['id'])
    assert impact['will_publish'] is False
    assert impact['cleanup_assets'][0]['id'] == asset_id
    assert client.get('/api/assets/' + asset_id).status_code == 404
    assert client.get('/api/oem/groups/' + group['id']).json()['version'] == 1
    assert client.get('/api/oem/batches/' + batch['id']).json()['current_result_id'] == first['id']


def test_unpublished_choice_does_not_publish_and_preview_token_is_required(client):
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    second = run(client, batch, 'sparsemask')
    finish(second['id'], 4)
    response = client.post(f"/api/oem/batches/{batch['id']}/result-choice", json={'keep_result_id': second['id'], 'preview_token': 'stale'})
    assert response.status_code == 409
    impact = resolve(client, batch, second['id'])
    assert impact['will_publish'] is False
    assert client.get('/api/oem/groups').json() == []
    assert client.get('/api/oem/batches/' + batch['id']).json()['current_result_id'] == second['id']


@pytest.mark.parametrize('terminal_status', ['cancelled', 'failed'])
def test_retained_success_can_publish_after_a_rerun_stops(client, monkeypatch, terminal_status):
    from app.services.oem import results, worker
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    second = run(client, batch, 'sparsemask')
    url = f"/api/oem/batches/{batch['id']}/publish"
    body = {'expected_version': 0, 'result_id': first['id']}
    assert client.post(url, json=body).status_code == 409
    if terminal_status == 'cancelled':
        assert client.post('/api/oem/results/' + second['id'] + '/cancel').status_code == 200
    else:
        monkeypatch.setattr(results, 'model_catalog', lambda: [{'id': 'sparsemask', 'available': False, 'error': 'test model failure'}])
        worker.oem_queue.tick('http://unused', {})
    current = client.get('/api/oem/batches/' + batch['id']).json()
    assert current['status'] == terminal_status
    assert current['current_result_id'] == first['id']
    response = client.post(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()['contributions'][0]['result_id'] == first['id']


def test_batch_original_tiles_are_independent_of_result_selection(client, monkeypatch):
    import math
    from app.services.oem import comparison
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    second = run(client, batch, 'sparsemask')
    finish(second['id'], 4)
    descriptions = [client.get('/api/oem/comparison', params={'batch_id': batch['id'], 'result_id': row['id']}).json()
                    for row in (first, second)]
    assert descriptions[0]['original_url'] == descriptions[1]['original_url']
    assert 'result_id=' not in descriptions[0]['original_url']
    assert descriptions[0]['result_url'] != descriptions[1]['result_url']
    opened = []
    original = comparison.file_for
    def file_for(session, identity):
        opened.append(identity)
        return original(session, identity)
    monkeypatch.setattr(comparison, 'file_for', file_for)
    level = 18
    x = int((113.3005 + 180) / 360 * 2**level)
    y = int((1 - math.asinh(math.tan(math.radians(23.0005))) / math.pi) / 2 * 2**level)
    url = descriptions[0]['original_url'].replace('{z}', str(level)).replace('{x}', str(x)).replace('{y}', str(y))
    assert client.get(url).status_code == 200
    assert opened == [batch['input_asset_id']]


def test_failed_replacement_keeps_old_map_and_both_results_until_retry(client, monkeypatch):
    from app.services.oem import publication
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    group = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    second = run(client, batch, 'sparsemask')
    finish(second['id'], 4)
    original = publication.write_publication
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('simulated publish failure')
    monkeypatch.setattr(publication, 'write_publication', fail)
    preview = client.post(f"/api/oem/batches/{batch['id']}/result-choice-preview", json={'keep_result_id': second['id']}).json()
    operation = client.post(f"/api/oem/batches/{batch['id']}/result-choice", json={'keep_result_id': second['id'], 'preview_token': preview['preview_token']}).json()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        record = client.get('/api/oem/operations/' + operation['id']).json()
        if record['status'] == 'failed': break
        time.sleep(.02)
    assert record['status'] == 'failed'
    current = client.get('/api/oem/batches/' + batch['id']).json()
    assert current['current_result_id'] == first['id'] and current['pending_result_id'] == second['id']
    assert client.get('/api/oem/groups/' + group['id']).json()['version'] == 1
    assert all(row['result_asset_id'] for row in current['results'])
    monkeypatch.setattr(publication, 'write_publication', original)
    assert client.post('/api/oem/operations/' + operation['id'] + '/retry').status_code == 202
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        record = client.get('/api/oem/operations/' + operation['id']).json()
        if record['status'] in ('succeeded', 'failed'): break
        time.sleep(.02)
    assert record['status'] == 'succeeded', record
    assert client.get('/api/oem/groups/' + group['id']).json()['version'] == 2


def test_remote_job_is_reconciled_without_resubmitting_after_worker_restart(client, monkeypatch):
    import httpx
    from app.services.oem import worker
    _, batch = prepare(client)
    result = run(client, batch)
    posts = []
    class Remote:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, **kwargs):
            posts.append(kwargs)
            return httpx.Response(202, json={'id': 'remote-bound'}, request=httpx.Request('POST', url))
        def get(self, url):
            return httpx.Response(200, json={'status': 'running', 'stage': '分块识别', 'progress': .5}, request=httpx.Request('GET', url))
    monkeypatch.setattr(worker.httpx, 'Client', Remote)
    worker.OemQueue().tick('http://test-inference', {})
    worker.OemQueue().tick('http://test-inference', {})
    assert len(posts) == 1
    assert posts[0]['data']['model_id'] == 'fasterseg'
    assert posts[0]['headers']['Idempotency-Key'] == result['id'] + ':1'
    with SessionLocal() as session:
        from app.models import OemResult
        assert session.get(OemResult, result['id']).remote_id == 'remote-bound'


def test_late_remote_success_cannot_revive_a_cancelled_result(client, monkeypatch):
    import httpx
    from app.services.oem import worker
    _, batch = prepare(client)
    result = run(client, batch)
    class Remote:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, **kwargs):
            return httpx.Response(202, json={'id': 'late-remote'}, request=httpx.Request('POST', url))
        def get(self, url):
            if url.endswith('/artifacts'):
                return httpx.Response(200, content=b'must not be attached', request=httpx.Request('GET', url))
            assert client.post('/api/oem/results/' + result['id'] + '/cancel').status_code == 200
            return httpx.Response(200, json={'status': 'succeeded', 'stage': '识别完成'}, request=httpx.Request('GET', url))
    monkeypatch.setattr(worker.httpx, 'Client', Remote)
    worker.OemQueue().tick('http://test-inference', {})
    state = client.get('/api/oem/results/' + result['id']).json()
    assert state['status'] == 'cancelled' and state['result_asset_id'] is None
    assert client.get('/api/oem/batches/' + batch['id']).json()['current_result_id'] is None


def test_cleanup_failure_can_retry_without_republishing_or_losing_kept_result(client, monkeypatch):
    from app.services.oem import management
    _, batch = prepare(client)
    first = run(client, batch)
    finish(first['id'])
    second = run(client, batch, 'sparsemask')
    finish(second['id'])
    original = management.delete_asset
    monkeypatch.setattr(management, 'delete_asset', lambda *args: (_ for _ in ()).throw(OSError('test cleanup failure')))
    preview = client.post(f"/api/oem/batches/{batch['id']}/result-choice-preview", json={'keep_result_id': first['id']}).json()
    operation = client.post(f"/api/oem/batches/{batch['id']}/result-choice", json={'keep_result_id': first['id'], 'preview_token': preview['preview_token']}).json()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = client.get('/api/oem/operations/' + operation['id']).json()
        if state['status'] == 'failed': break
        time.sleep(.02)
    assert state['status'] == 'failed' and state['detail']['committed'] is True
    assert state['detail']['cleanup_pending']
    kept = client.get('/api/oem/batches/' + batch['id']).json()
    assert kept['current_result_id'] == first['id'] and kept['pending_result_id'] is None
    monkeypatch.setattr(management, 'delete_asset', original)
    assert client.post('/api/oem/operations/' + operation['id'] + '/retry').status_code == 202
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = client.get('/api/oem/operations/' + operation['id']).json()
        if state['status'] in ('succeeded', 'failed'): break
        time.sleep(.02)
    assert state['status'] == 'succeeded', state


def test_result_timestamp_includes_utc_offset_for_browser_local_time(client):
    from datetime import datetime
    _, batch = prepare(client)
    result = run(client, batch)
    assert datetime.fromisoformat(result['created_at']).utcoffset() is not None


def test_queued_sparsemask_never_submits_to_a_legacy_fasterseg_only_service(client, monkeypatch):
    from app.services.oem import worker, results
    _, batch = prepare(client)
    result = run(client, batch, 'sparsemask')
    monkeypatch.setattr(results, 'model_catalog', lambda: [
        {**results.MODELS[0], 'available': True, 'error': ''},
        {**results.MODELS[1], 'available': False, 'error': '请更新推理服务后使用 SparseMask'}])
    requests = []
    def unexpected(**kwargs):
        requests.append(kwargs)
        raise AssertionError('must not send SparseMask to a legacy service')
    monkeypatch.setattr(worker.httpx, 'Client', unexpected)
    worker.OemQueue().tick('http://legacy-service', {})
    assert requests == []
    record = client.get('/api/oem/results/' + result['id']).json()
    assert record['status'] == 'failed' and '请更新推理服务' in record['error']
