from test_oem import prepare, success
from datetime import datetime, timezone

import pytest

from app.database import SessionLocal
from app.models import Asset


def test_tree_dates_use_utc_for_counts_and_selection(client):
    response = client.post('/api/layers/upload', data={'name': 'dated', 'type': 'geojson'},
        files={'file': ('empty.geojson', b'{"type":"FeatureCollection","features":[]}')})
    assert response.status_code == 201, response.text
    identity = response.json()['asset_id']
    with SessionLocal() as session:
        session.get(Asset, identity).uploaded_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        session.commit()
    filters = {'source_kind': 'upload', 'from': '2026-11-01T08:00:00+08:00',
               'to': '2026-11-01T08:00:00+08:00'}
    tree = client.get('/api/management/tree', params={'kind': 'assets', **filters})
    assert tree.status_code == 200, tree.text
    assert sum(row['count'] for row in tree.json()['items']) == 1
    preview = client.post('/api/management/selection-preview', json={'kind': 'assets',
        'rules': [{'node': '', 'selected': True}], 'query': filters})
    assert preview.status_code == 200, preview.text
    assert preview.json()['count'] == 1


@pytest.mark.parametrize('filters', [
    {'from': 'invalid'},
    {'from': '2026-11-01T00:00:00'},
    {'from': '2026-11-02T00:00:00Z', 'to': '2026-11-01T00:00:00Z'},
])
def test_tree_rejects_invalid_date_filters(client, filters):
    response = client.get('/api/management/tree', params={'kind': 'assets', **filters})
    assert response.status_code == 422, response.text
    assert response.json()['code'] == 'VALIDATION_ERROR'
    response = client.post('/api/management/selection-preview', json={'kind': 'assets',
        'rules': [{'node': '', 'selected': True}], 'query': filters})
    assert response.status_code == 422, response.text
    assert response.json()['code'] == 'VALIDATION_ERROR'


def test_independent_trees_use_provenance_and_include_unloaded_children(client):
    task, batch = prepare(client, '树中的任务')
    success(batch)
    client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0})
    def children(kind, parent=None, page_size=100):
        params = {'kind': kind, 'page_size': page_size}
        if parent:
            params['parent'] = parent
        response = client.get('/api/management/tree', params=params)
        assert response.status_code == 200, response.text
        return response.json()
    root = children('layers')
    simulation = next(row for row in root['items'] if row['name'] == '仿真推演')
    topic = children('layers', simulation['id'])['items'][0]
    task_node = children('layers', topic['id'])['items'][0]
    page = children('layers', task_node['id'], 3)
    assert page['total'] == 8 and len(page['items']) == 3
    selected = client.post('/api/management/selection-preview', json={'kind': 'layers',
        'rules': [{'node': task_node['id'], 'selected': True}], 'query': {}})
    assert selected.status_code == 200, selected.text
    assert selected.json()['count'] == 8
    assert selected.json()['task_ids'] == [task['id']]
    partial = client.post('/api/management/selection-preview', json={'kind': 'layers',
        'rules': [{'node': page['items'][0]['id'], 'selected': True}]}).json()
    assert partial['count'] == 1 and partial['task_ids'] == []
    asset_roots = children('assets')['items']
    asset_origin = next(row for row in asset_roots if row['name'] == '仿真推演')
    asset_topic = children('assets', asset_origin['id'])['items'][0]
    asset_task = children('assets', asset_topic['id'])['items'][0]
    roles = children('assets', asset_task['id'])['items']
    assert sum(row['count'] for row in roles) == 10
    assert {row['name'] for row in roles} == {'配准影像', '分类栅格', '分类 GeoJSON'}


def test_tree_layer_removal_preserves_registration_and_files(client):
    task, batch = prepare(client)
    success(batch)
    group = client.post(f"/api/oem/batches/{batch['id']}/publish", json={'expected_version': 0}).json()
    root = client.get('/api/management/tree', params={'kind': 'layers'}).json()['items']
    simulation = next(row for row in root if row['name'] == '仿真推演')
    rules = [{'node': simulation['id'], 'selected': True}]
    preview = client.post('/api/management/selection-preview', json={'kind': 'layers', 'rules': rules}).json()
    response = client.post('/api/management/selection', json={'kind': 'layers', 'rules': rules,
        'action': 'detach', 'preview_token': preview['preview_token']})
    assert response.status_code == 200, response.text
    assert response.json()['count'] == 8
    members = [row for row in client.get('/api/layers/catalog').json() if row.get('task_id') == task['id']]
    assert len(members) == 8 and not any(row['map_attached'] for row in members)
    assert client.get(group['layers'][5]['url']).status_code == 200
    assert client.delete('/api/layers/' + group['layers'][5]['id']).status_code == 409
