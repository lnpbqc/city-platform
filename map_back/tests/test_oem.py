import io
import json

import numpy as np
import rasterio
from PIL import Image

from app.database import FILES_DIR, SessionLocal
from app.models import Asset


def prepare(client, name='任意区域名', west=113.3, classes=None, task=None):
    if task is None:
        response = client.post('/api/oem/tasks', json={'name': name})
        assert response.status_code == 201, response.text
        task = response.json()
    png = io.BytesIO()
    Image.new('RGB', (4, 4), (100, 150, 180)).save(png, 'PNG')
    manifest = {'geometry': {'type': 'Polygon', 'coordinates': [[[west, 23], [west+.001, 23],
        [west+.001, 23.001], [west, 23.001], [west, 23]]]}, 'crs': 'EPSG:4326',
        'bounds': [west, 23, west+.001, 23.001], 'width': 4, 'height': 4,
        'source': {'provider': 'test imagery', 'level': 18},
        'tiles': [{'x': 0, 'y': 0, 'width': 4, 'height': 4}]}
    options = {'data': {'manifest': json.dumps(manifest)}, 'files': [('files', ('tile.png', png.getvalue(), 'image/png'))],
               'headers': {'Idempotency-Key': 'capture-' + task['id'] + str(west)}}
    response = client.post(f"/api/oem/tasks/{task['id']}/batches", **options)
    assert response.status_code == 201, response.text
    repeated = client.post(f"/api/oem/tasks/{task['id']}/batches", **options)
    assert repeated.json()['id'] == response.json()['id']
    return task, response.json()


def success(batch, class_id=6):
    from app.models.oem import OemBatch
    from app.services.oem.assets import register_file
    with SessionLocal() as session:
        record = session.get(OemBatch, batch['id'])
        asset = session.get(Asset, record.input_asset_id)
        path = FILES_DIR / asset.id / 'input.tif'
        with rasterio.open(path) as source:
            profile = source.profile.copy()
        profile.update(count=1, nodata=0)
        target = path.with_name('test-classes.tif')
        with rasterio.open(target, 'w', **profile) as output:
            output.write(np.full((4, 4), class_id, np.uint8), 1)
        result = register_file(session, target, 'classes.tif', '分类结果', profile_bounds=batch['bounds'])
        from app.services.oem.assets import provenance
        from app.models import OemTask
        provenance(result, session.get(OemTask, record.task_id), 'result', record.id)
        record.result_asset_id, record.status = result.id, 'succeeded'
        session.commit()


def test_task_preview_explicit_submit_idempotency_and_asset_protection(client):
    task, batch = prepare(client)
    assert batch['status'] == 'prepared'
    assert batch['source']['provider'] == 'test imagery'
    assert client.delete(f"/api/assets/{batch['input_asset_id']}").status_code == 409
    first = client.post(f"/api/oem/batches/{batch['id']}/submit")
    assert first.status_code == 200
    assert first.json()['status'] == 'queued'
    assert client.post(f"/api/oem/batches/{batch['id']}/submit").json()['id'] == batch['id']
    assert client.post(f"/api/oem/batches/{batch['id']}/cancel").json()['status'] == 'cancelled'
    assert client.post(f"/api/oem/batches/{batch['id']}/retry").json()['status'] == 'queued'
    assert client.get(f"/api/oem/tasks/{task['id']}").json()['name'] == '任意区域名'


def test_publish_keeps_eight_layers_overwrites_overlap_and_preserves_old_version(client):
    task, first = prepare(client)
    success(first, 6)
    response = client.post(f"/api/oem/batches/{first['id']}/publish",
        json={'name': '我命名的范围', 'expected_version': 0}, headers={'Idempotency-Key': 'one'})
    assert response.status_code == 200, response.text
    group = response.json()
    assert len(group['layers']) == 8
    camera = {'longitude': 113.3, 'latitude': 23, 'height': 1000, 'heading': 0, 'pitch': -1.57, 'roll': 0, 'scene_mode': '3d'}
    scene = client.post('/api/scenes', json={'name': '保存专题画面', 'camera': camera, 'layers': [{
        'layer_id': layer['id'], 'name': layer['name'], 'category': '专题', 'group_id': group['id'],
        'group_name': group['name'], 'class_id': layer['class_id'],
        'asset': {'asset_id': layer['asset_id'], 'version': layer['asset_version']},
        'map_attached': True, 'map_visible': True, 'map_opacity': .65, 'order': index
    } for index, layer in enumerate(group['layers'])]})
    assert scene.status_code == 201, scene.text
    assert scene.json()['layers'][0]['group_id'] == group['id']
    assert group['stats'][5]['area_m2'] > 0
    water = group['layers'][5]
    old_url = water['url']
    _, second = prepare(client, west=113.3005, task=task)
    success(second, 8)
    body = {'group_id': group['id'], 'expected_version': 1}
    response = client.post(f"/api/oem/batches/{second['id']}/publish", json=body,
        headers={'Idempotency-Key': 'two'})
    assert response.status_code == 200, response.text
    merged = response.json()
    assert merged['version'] == 2
    assert {layer['id'] for layer in merged['layers']} == {layer['id'] for layer in group['layers']}
    assert merged['stats'][5]['area_m2'] < group['stats'][5]['area_m2']
    assert merged['stats'][7]['area_m2'] > 0
    assert len(client.get(old_url).json()['features']) > 0
    assert client.post(f"/api/oem/batches/{second['id']}/publish", json=body,
        headers={'Idempotency-Key': 'two'}).json()['version'] == 2
    catalog = client.get('/api/layers/catalog').json()
    members = [layer for layer in catalog if layer.get('group_id') == group['id']]
    assert len(members) == 8
    assert all(layer['group_name'] == task['name'] for layer in members)
    rename = client.patch(f"/api/oem/groups/{group['id']}", json={'name': '新范围名'})
    assert rename.json()['name'] == '新范围名'
    comparison = client.get('/api/oem/comparison', params={'group_id': group['id'], 'version': 2}).json()
    assert comparison['bounds'][0] == 113.3
    assert client.get(comparison['original_url'].replace('{z}', '18').replace('{x}', '213576').replace('{y}', '113857')).status_code == 200


def test_prepared_batch_cannot_publish_and_invalid_polygon_is_rejected(client):
    _, batch = prepare(client)
    assert client.post(f"/api/oem/batches/{batch['id']}/publish",
        json={'name': '范围', 'expected_version': 0}).status_code == 409
    assert client.post('/api/oem/tasks', json={'name': '   '}).status_code == 422


def test_task_owns_one_group_and_preserves_layer_state_when_republished(client):
    task, first = prepare(client, '同名任务')
    success(first)
    group = client.post(f"/api/oem/batches/{first['id']}/publish", json={'expected_version': 0}).json()
    assert group['name'] == task['name']
    assert group['task_id'] == task['id']
    water = group['layers'][5]
    client.patch(f"/api/layers/{water['id']}/map-state", json={
        'map_attached': False, 'map_visible': False, 'map_opacity': .23})
    _, second = prepare(client, west=113.3005, task=task)
    success(second, 8)
    updated = client.post(f"/api/oem/batches/{second['id']}/publish", json={'expected_version': 1})
    assert updated.status_code == 200, updated.text
    member = next(row for row in client.get('/api/layers/catalog').json() if row['id'] == water['id'])
    assert member['map_attached'] is False
    assert member['map_visible'] is False
    assert member['map_opacity'] == .23
    assert member['origin'] == 'simulation'
    assert member['task_id'] == task['id']
    other, third = prepare(client, '同名任务', west=113.301)
    success(third)
    denied = client.post(f"/api/oem/batches/{third['id']}/publish", json={'group_id': group['id'], 'expected_version': 2})
    assert denied.status_code == 409
    own = client.post(f"/api/oem/batches/{third['id']}/publish", json={'expected_version': 0}).json()
    assert own['id'] != group['id'] and own['task_id'] == other['id']
    assert client.patch(f"/api/oem/tasks/{task['id']}", json={'name': '任务新名字'}).status_code == 200
    assert client.get(f"/api/oem/groups/{group['id']}").json()['name'] == '任务新名字'
