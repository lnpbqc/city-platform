import json
from uuid import uuid4

from app.database import SessionLocal
from app.models import BuildingJob
from app.services import building_jobs
from app.services.building_jobs import directory


def building(west, *, height=None):
    south, east, north = 23.29, west + .00006, 23.29006
    properties = {} if height is None else {'model_height_estimate_m': height}
    return {'type': 'Feature', 'properties': properties,
            'geometry': {'type': 'Polygon', 'coordinates': [[
                [west, south], [east, south], [east, north], [west, north], [west, south]]]}}


def finished_job(task, items):
    identity = str(uuid4())
    with SessionLocal() as session:
        job = BuildingJob(id=identity, task_id=task, input_sha256='fixture', status='succeeded',
                          bounds=[113.56, 23.29, 113.561, 23.291])
        session.add(job)
        folder = directory(job)
        folder.mkdir(parents=True)
        (folder / 'buildings.geojson').write_text(
            json.dumps({'type': 'FeatureCollection', 'features': items}), encoding='utf-8')
        session.commit()
    return identity


def test_named_task_merges_whole_buildings_into_one_version_for_both_layers(client):
    response = client.post('/api/buildings/tasks', json={'name': '黄埔校区'})
    assert response.status_code == 201, response.text
    created = response.json()
    task = created['id']
    other = client.post('/api/buildings/tasks', json={'name': '珠江新城'}).json()['id']
    first = finished_job(task, [building(113.56, height=24), building(113.5602, height=16)])
    second = finished_job(task, [building(113.560002), building(113.5604, height=27)])
    isolated = finished_job(other, [building(113.56, height=99)])
    assert {job['id'] for job in client.get('/api/buildings/jobs', params={'task_id': task}).json()} == {first, second}
    assert {job['id'] for job in client.get('/api/buildings/jobs', params={'task_id': other}).json()} == {isolated}

    first_result = client.post(f'/api/buildings/jobs/{first}/publish')
    assert first_result.status_code == 200, first_result.text
    original = first_result.json()
    response = client.post(f'/api/buildings/jobs/{second}/publish')
    assert response.status_code == 200, response.text
    merged = response.json()
    assert merged['id'] == original['id'] and merged['asset_id'] == original['asset_id']
    assert merged['asset_version'] != original['asset_version']
    for identity in (first, second):
        assert client.post(f'/api/buildings/jobs/{identity}/publish').json()['asset_version'] == merged['asset_version']
    assert client.get(original['url']).json()['features'][0]['properties']['map_extrude_height_m'] == 24
    items = client.get(merged['url']).json()['features']
    assert len(items) == 3
    assert items[0]['geometry'] == building(113.560002)['geometry']
    assert 'map_extrude_height_m' not in items[0]['properties']
    assert sorted(item['properties']['map_extrude_height_m'] for item in items if 'map_extrude_height_m' in item['properties']) == [16, 27]

    rename_url = f'/api/buildings/tasks/{task}'
    assert client.patch(rename_url, json={'name': '   '}).status_code == 422
    assert client.patch(f'/api/buildings/tasks/{uuid4()}', json={'name': '新名称'}).status_code == 404
    renamed = client.patch(rename_url, json={'name': ' 黄埔校区建筑普查 '})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {**created, 'name': '黄埔校区建筑普查'}
    assert {job['id'] for job in client.get('/api/buildings/jobs', params={'task_id': task}).json()} == {first, second}

    catalog = client.get('/api/layers/catalog', params={'campus': 'huangpu'}).json()
    results = [layer for layer in catalog if layer.get('task_id') == task]
    assert {layer['building_display'] for layer in results} == {'model', 'heatmap'}
    assert len(results) == 2 and all(layer['task_name'] == '黄埔校区建筑普查' for layer in results)
    assert all(layer['asset'] == {'asset_id': merged['asset_id'], 'version': merged['asset_version']} for layer in results)

    for kind in ('layers', 'assets'):
        def nodes(parent=None):
            params = {'kind': kind, **({'parent': parent} if parent else {})}
            return {node['name']: node for node in client.get('/api/management/tree', params=params).json()['items']}
        topic = nodes(nodes()['仿真推演']['id'])['建筑轮廓与高度估计']
        folder = nodes(topic['id'])['黄埔校区建筑普查']
        assert folder['scope']['task_id'] == task and folder['scope']['topic'] == 'buildings'
        assert len(nodes(folder['id'])) == (2 if kind == 'layers' else 1)


def test_delete_task_keeps_published_asset_and_layers(client, monkeypatch):
    task = client.post('/api/buildings/tasks', json={'name': '待删除的建筑任务'}).json()['id']
    other = client.post('/api/buildings/tasks', json={'name': '另一个建筑任务'}).json()['id']
    result_job = finished_job(task, [building(113.56, height=24)])
    running_job = finished_job(task, [building(113.5602, height=16)])
    other_job = finished_job(other, [building(113.56, height=99)])
    published = client.post(f'/api/buildings/jobs/{result_job}/publish')
    assert published.status_code == 200, published.text
    layer = published.json()
    asset_id = layer['asset_id']
    original_file = client.get(layer['url']).content
    purges = []

    def worker(method, path, **kwargs):
        assert method == 'DELETE'
        if kwargs.get('params', {}).get('purge') == 'true':
            purges.append(path.rsplit('/', 1)[-1])
            return {'purged': True}
        assert path == f'/v1/jobs/{running_job}'
        return {'status': 'cancelled'}

    monkeypatch.setattr(building_jobs, 'remote_request', worker)
    with SessionLocal() as session:
        job = session.get(BuildingJob, running_job)
        job.status, job.remote_id = 'running', running_job
        folder = directory(job)
        session.commit()

    url = f'/api/buildings/tasks/{task}'
    assert client.delete(url).status_code == 409
    assert purges == []
    assert client.delete(f'/api/buildings/jobs/{running_job}').json()['status'] == 'cancelled'
    assert client.delete(url).status_code == 204
    assert sorted(purges) == sorted([result_job, running_job])
    assert not folder.exists()
    assert [item['id'] for item in client.get('/api/buildings/tasks').json()] == [other]
    assert {item['id'] for item in client.get('/api/buildings/jobs').json()} == {other_job}
    assert client.get(layer['url']).content == original_file
    assert client.get(f'/api/assets/{asset_id}/download').status_code == 200

    catalog = client.get('/api/layers/catalog', params={'campus': 'huangpu'}).json()
    kept = [item for item in catalog if item['asset'] == {'asset_id': asset_id, 'version': layer['asset_version']}]
    assert {item['building_display'] for item in kept} == {'model', 'heatmap'}
    assert all(item['task_id'] is None and item['map_attached'] for item in kept)

    def nodes(kind, parent=None):
        params = {'kind': kind, **({'parent': parent} if parent else {})}
        return {item['name']: item for item in client.get('/api/management/tree', params=params).json()['items']}

    for kind in ('layers', 'assets'):
        root = nodes(kind)['仿真推演']
        topic = nodes(kind, root['id'])['建筑轮廓与高度估计']
        assert len(nodes(kind, topic['id'])) == (2 if kind == 'layers' else 1)
