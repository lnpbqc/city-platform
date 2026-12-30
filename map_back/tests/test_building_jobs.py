import io
import json
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from PIL import Image


def test_busy_remote_deletion_reports_inference_not_cleanup(monkeypatch):
    from app.errors import ApiProblem
    from app.services import building_jobs
    response = httpx.Response(409, json={'detail': '推理还在运行，请停止后再删除'},
                              request=httpx.Request('DELETE', 'http://test/v1/jobs/job'))
    monkeypatch.setattr(building_jobs.httpx, 'request', lambda *args, **kwargs: response)
    with pytest.raises(ApiProblem) as raised:
        building_jobs.remote_request('DELETE', '/v1/jobs/job', params={'purge': 'true'})
    assert raised.value.code == 'BUILDING_JOB_BUSY'
    assert '推理尚未退出' in raised.value.message
    assert '清理中' not in raised.value.message


def test_capture_and_registered_upload_use_the_building_job_service(client, monkeypatch):
    from app.services import building_jobs

    submissions = []

    def request(method, path, **kwargs):
        import rasterio

        assert (method, path) == ('POST', '/v1/jobs')
        with rasterio.open(kwargs['files']['image'][1].name) as source:
            assert source.crs is not None
            assert source.shape == (8, 8)
            mask = source.dataset_mask()
            if not submissions:
                assert mask[1, 1] == 255 and mask[6, 6] == 0
            else:
                assert mask.all()
        submissions.append(kwargs['headers']['Idempotency-Key'])
        return {'id': f'worker-{len(submissions)}', 'status': 'queued', 'error': ''}

    monkeypatch.setattr(building_jobs, 'remote_request', request)
    data = io.BytesIO()
    Image.new('RGB', (8, 8), (50, 70, 90)).save(data, 'PNG')
    tile = ('tile.png', data.getvalue(), 'image/png')
    extent = [113.56, 23.29, 113.56004, 23.29004]
    west, south, east, north = extent
    polygon = {'type': 'Polygon', 'coordinates': [[[west, south], [east, north], [west, north], [west, south]]]}
    manifest = {'width': 8, 'height': 8, 'crs': 'EPSG:4326', 'bounds': extent, 'geometry': polygon,
                'tiles': [{'x': 0, 'y': 0, 'width': 8, 'height': 8}]}
    task = client.post('/api/buildings/tasks', json={'name': '校园识别'}).json()['id']
    capture_form = {'manifest': json.dumps(manifest)}
    assert client.post('/api/buildings/jobs/capture', data=capture_form, files=[('files', tile)]).status_code == 422
    capture_form['task_id'] = task
    posted = client.post('/api/buildings/jobs/capture', data=capture_form, files=[('files', tile)])
    assert posted.status_code == 201, posted.text
    assert posted.json()['status'] == 'queued' and posted.json()['task_id'] == task
    assert datetime.fromisoformat(posted.json()['created_at']).utcoffset() == timedelta(0)

    placement = {'mode': 'control_points', 'points': [
        {'x': 0, 'y': 0, 'longitude': west, 'latitude': north},
        {'x': 8, 'y': 0, 'longitude': east, 'latitude': north},
        {'x': 0, 'y': 8, 'longitude': west, 'latitude': south},
    ]}
    upload_form = {'placement': json.dumps(placement)}
    assert client.post('/api/buildings/jobs/upload', data=upload_form, files={'image': tile}).status_code == 422
    assert client.post('/api/buildings/jobs/upload', data={**upload_form, 'task_id': str(uuid4())}, files={'image': tile}).status_code == 404
    upload_form['task_id'] = task
    posted = client.post('/api/buildings/jobs/upload', data=upload_form, files={'image': tile})
    assert posted.status_code == 201, posted.text
    assert posted.json()['status'] == 'queued' and posted.json()['task_id'] == task
    assert len(submissions) == 2 and submissions[0] != submissions[1]


def test_status_exposes_only_current_running_progress(client, monkeypatch):
    from app.database import SessionLocal
    from app.models import BuildingJob
    from app.services import building_jobs

    identity = str(uuid4())
    with SessionLocal() as session:
        session.add(BuildingJob(id=identity, remote_id='worker', input_sha256='test',
                                status='queued', bounds=[0, 0, 1, 1]))
        session.commit()
    outline = {'stage': 'outline', 'done': 6, 'total': 16}
    height = {'stage': 'height', 'done': 1, 'total': 4}
    reports = iter([{'status': 'queued'}, {'status': 'running'},
                    {'status': 'running', 'progress': outline}, {'status': 'running', 'progress': height},
                    {'status': 'cancelled', 'progress': height}])
    monkeypatch.setattr(building_jobs, 'remote_request', lambda method, path: next(reports))
    route = f'/api/buildings/jobs/{identity}'
    for expected in (None, None, outline, height):
        assert client.get(route).json()['progress'] == expected
    cancelled = client.delete(route).json()
    assert cancelled['status'] == 'cancelled' and cancelled['progress'] is None
    assert client.get(route).json()['progress'] is None


def test_completed_result_is_downloadable_and_publish_is_idempotent(client, monkeypatch):
    from app.services import building_jobs

    data = io.BytesIO()
    Image.new('RGB', (8, 8), (50, 70, 90)).save(data, 'PNG')
    placement = {'mode': 'control_points', 'points': [
        {'x': 0, 'y': 0, 'longitude': 113.56, 'latitude': 23.29},
        {'x': 8, 'y': 0, 'longitude': 113.56008, 'latitude': 23.29},
        {'x': 0, 'y': 8, 'longitude': 113.56, 'latitude': 23.28992},
    ]}
    result = {'type': 'FeatureCollection', 'features': [{
        'type': 'Feature',
        'geometry': {'type': 'Polygon', 'coordinates': [[[113.56, 23.29], [113.56001, 23.29],
                       [113.56001, 23.28999], [113.56, 23.29]]]},
        'properties': {'model_height_estimate_m': 8.8, 'footprint_model': 'SAMPolyBuild WHU-Mix'},
    }]}
    pending = {'id': 'test-worker', 'status': 'queued', 'error': ''}
    done = {**pending, 'status': 'succeeded'}

    purges = []

    def request(method, path, **kwargs):
        if method == 'DELETE':
            assert path == '/v1/jobs/test-worker'
            assert kwargs['params'] == {'purge': 'true'}
            purges.append(path)
            return {'purged': True}
        if method == 'POST':
            return pending
        if path.endswith('/artifacts'):
            return json.dumps(result).encode()
        return done

    monkeypatch.setattr(building_jobs, 'remote_request', request)
    task = client.post('/api/buildings/tasks', json={'name': '校园建筑'}).json()['id']
    form = {'placement': json.dumps(placement), 'task_id': task}
    files = {'image': ('test.png', data.getvalue(), 'image/png')}
    headers = {'Idempotency-Key': 'city-building-preview'}
    response = client.post('/api/buildings/jobs/upload', data=form, files=files, headers=headers)
    assert response.status_code == 201, response.text
    identity = response.json()['id']
    assert client.post('/api/buildings/jobs/upload', data=form, files=files, headers=headers).json()['id'] == identity
    base = f'/api/buildings/jobs/{identity}'
    assert client.get(base).json()['status'] == 'succeeded'
    assert client.get(base + '/artifacts').json() == result
    first = client.post(base + '/publish')
    second = client.post(base + '/publish')
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    layer = first.json()
    assert second.json()['id'] == layer['id']
    assert layer['source'] == 'SAMPolyBuild WHU-Mix · RS3DAda'
    assert layer['map_attached'] is True and layer['map_visible'] is True
    assert layer['name'] == '建筑轮廓／白模'
    catalog = client.get('/api/layers/catalog', params={'campus': 'huangpu'}).json()
    entry = next(record for record in catalog if record['id'] == layer['id'])
    assert entry['map_attached'] is True and entry['map_visible'] is True
    assert entry['object_count'] == 1 and entry['origin'] == 'simulation'
    exported = client.get(layer['url']).json()
    assert exported['features'][0]['properties']['map_extrude_height_m'] == 8.8
    assert client.get(base + '/artifacts').json() == result
    assert client.get('/api/objects', params={'layer_id': layer['id']}).json()['total'] == 1
    asset_id = layer['asset_id']
    detail = client.get(f'/api/assets/{asset_id}').json()
    assert detail['origin'] == 'simulation'
    assert detail['files'][0]['path'] == 'data.geojson'

    def asset_nodes(parent=None):
        params = {'kind': 'assets'}
        if parent:
            params['parent'] = parent
        tree = client.get('/api/management/tree', params=params)
        assert tree.status_code == 200, tree.text
        return {node['name']: node for node in tree.json()['items']}

    simulation = asset_nodes()['仿真推演']
    topic = asset_nodes(simulation['id'])['建筑轮廓与高度估计']
    folder = asset_nodes(topic['id'])['校园建筑']
    assert asset_nodes(folder['id'])['校园建筑']['record_id'] == asset_id
    assert client.get(f"/api/assets/{layer['asset_id']}/download").status_code == 200
    folder = building_jobs.STORAGE_DIR / 'building-jobs' / identity
    assert folder.is_dir()
    assert client.delete(base + '?purge=true').status_code == 204
    assert purges == ['/v1/jobs/test-worker']
    assert not folder.exists()
    assert client.get(base).status_code == 404
    assert all(item['id'] != identity for item in client.get('/api/buildings/jobs').json())
    assert client.get(f"/api/assets/{layer['asset_id']}/download").status_code == 200


def test_prepared_input_survives_outage_and_cancelled_job_can_retry(client, monkeypatch):
    from app.errors import ApiProblem
    from app.services import building_jobs

    data = io.BytesIO()
    Image.new('RGB', (8, 8), (50, 70, 90)).save(data, 'PNG')
    placement = {'mode': 'control_points', 'points': [
        {'x': 0, 'y': 0, 'longitude': 114.56, 'latitude': 23.29},
        {'x': 8, 'y': 0, 'longitude': 114.56008, 'latitude': 23.29},
        {'x': 0, 'y': 8, 'longitude': 114.56, 'latitude': 23.28992},
    ]}
    attempts = []

    def request(method, path, **kwargs):
        if method == 'POST':
            attempts.append(kwargs['headers']['Idempotency-Key'])
            if len(attempts) == 1:
                raise ApiProblem(503, 'BUILDING_SERVICE_UNAVAILABLE', '建筑推理服务暂不可用')
            return {'id': 'test-worker', 'status': 'queued', 'error': ''}
        assert method == 'DELETE'
        return {'id': 'test-worker', 'status': 'cancelled', 'error': ''}

    monkeypatch.setattr(building_jobs, 'remote_request', request)
    task = client.post('/api/buildings/tasks', json={'name': '重试识别'}).json()['id']
    response = client.post('/api/buildings/jobs/upload', data={'placement': json.dumps(placement), 'task_id': task},
                           files={'image': ('test.png', data.getvalue(), 'image/png')})
    assert response.status_code == 503
    job = client.get('/api/buildings/jobs').json()[0]
    assert job['status'] == 'prepared'
    route = f"/api/buildings/jobs/{job['id']}"
    assert client.post(route + '/retry').json()['id'] == job['id']
    assert client.delete(route).json()['status'] == 'cancelled'
    assert client.get(route + '/artifacts').status_code == 409
    new_job = client.post(route + '/retry').json()
    assert new_job['id'] != job['id'] and new_job['status'] == 'queued' and new_job['task_id'] == task
    assert attempts == [job['id'], job['id'], new_job['id']]


def test_service_auth_outage_and_missing_job_are_distinct(client, monkeypatch):
    from app.database import SessionLocal
    from app.models import BuildingJob

    identity = str(uuid4())
    with SessionLocal() as session:
        session.add(BuildingJob(id=identity, input_sha256='test', bounds=[0, 0, 1, 1],
                                status='running', remote_id='remote-id'))
        session.commit()
    route = f'/api/buildings/jobs/{identity}'
    replies = iter([(200, {'status': 'queued'}), (401, {'detail': '服务令牌无效'}),
                    (404, {'detail': 'Not Found'}), (404, {'detail': '任务不存在'})])

    def request(method, url, **kwargs):
        status, body = next(replies)
        return httpx.Response(status, json=body, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, 'request', request)
    assert client.get(route).json()['status'] == 'running'
    denial = client.get(route)
    assert denial.status_code == 503 and '鉴权失败' in denial.json()['message']
    assert client.get(route).status_code == 503
    failed = client.get(route).json()
    assert failed['status'] == 'failed' and '重试' in failed['error']


def test_cancel_sees_remote_id_created_during_submission(client, monkeypatch):
    from app.database import SessionLocal
    from app.models import BuildingJob
    from app.services import building_jobs

    calls = []

    def request(method, path):
        calls.append((method, path))
        return {'status': 'queued' if method == 'GET' else 'cancelled'}

    monkeypatch.setattr(building_jobs, 'remote_request', request)
    identity = str(uuid4())
    with SessionLocal() as session, SessionLocal() as worker:
        session.add(BuildingJob(id=identity, input_sha256='test', bounds=[0, 0, 1, 1]))
        session.commit()
        stale = session.get(BuildingJob, identity)
        assert stale.status == 'prepared'
        fresh = worker.get(BuildingJob, identity)
        fresh.remote_id, fresh.status = 'remote-id', 'running'
        worker.commit()
        assert fresh.status == 'running'
        assert building_jobs.cancel(session, stale).status == 'cancelled'
        assert calls == [('DELETE', '/v1/jobs/remote-id')]
        assert building_jobs.refresh(worker, fresh).status == 'cancelled'


def test_supplied_file_layer_and_retry_use_frozen_footprints(client, monkeypatch):
    from app.services import building_jobs

    base = '/api/buildings/jobs'
    extent = [113.56, 23.29, 113.56008, 23.29008]
    w, s, e, n = extent
    polygon = {'type': 'Polygon', 'coordinates': [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
    feature = {'type': 'Feature', 'geometry': polygon, 'properties': {'name': '楼一'}}
    vector = {'type': 'FeatureCollection', 'features': [feature]}
    data = io.BytesIO()
    Image.new('RGB', (8, 8), (50, 70, 90)).save(data, 'PNG')
    tile = ('tile.png', data.getvalue(), 'image/png')
    manifest = {'width': 8, 'height': 8, 'crs': 'EPSG:4326', 'bounds': extent, 'geometry': polygon,
                'tiles': [{'x': 0, 'y': 0, 'width': 8, 'height': 8}]}
    inputs = []

    def request(method, path, **kwargs):
        if method == 'POST':
            inputs.append(json.loads(kwargs['files']['footprints'][1].read()))
            return {'id': str(uuid4()), 'status': 'failed' if len(inputs) == 1 else 'succeeded'}
        return json.dumps(vector).encode()

    monkeypatch.setattr(building_jobs, 'remote_request', request)
    task = client.post('/api/buildings/tasks', json={'name': '已有轮廓'}).json()['id']
    form = {'manifest': json.dumps(manifest), 'task_id': task}
    files = {'files': tile, 'footprints': ('outline.geojson', json.dumps(vector))}
    headers = {'Idempotency-Key': 'footprint-test'}
    first = client.post(base + '/capture', data=form, files=files, headers=headers)
    assert first.status_code == 201, first.text
    assert first.json()['mode'] == 'provided'
    assert client.post(base + '/capture', data=form, files={'files': tile}, headers=headers).status_code == 409
    retry = client.post(f"{base}/{first.json()['id']}/retry")
    layer = client.post(f"{base}/{retry.json()['id']}/publish").json()
    assert 'Pix2Poly' not in layer['source']
    placement = {'mode': 'control_points', 'points': [
        {'x': 0, 'y': 0, 'longitude': w, 'latitude': n},
        {'x': 8, 'y': 0, 'longitude': e, 'latitude': n},
        {'x': 0, 'y': 8, 'longitude': w, 'latitude': s},
    ]}
    fields = {'footprint_asset_id': layer['asset_id'], 'footprint_version': layer['asset_version'],
              'placement': json.dumps(placement), 'task_id': task}
    result = client.post(base + '/upload', data=fields, files={'image': tile})
    assert result.status_code == 201, result.text
    assert inputs == [vector] * 3
    files['footprints'] = ('empty.geojson', '{"type":"FeatureCollection","features":[]}')
    assert client.post(base + '/capture', data=form, files=files).status_code == 422
    assert len(inputs) == 3


def test_geotiff_upload_accepts_4096_pixels_and_rejects_4097(client, monkeypatch):
    import numpy as np
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin
    from app.services import building_jobs

    def request(method, path, **kwargs):
        from rasterio import open as read_raster
        with read_raster(kwargs['files']['image'][1].name) as image:
            assert image.shape == (8, 4096)
        return {'id': 'larger-image', 'status': 'queued'}

    monkeypatch.setattr(building_jobs, 'remote_request', request)
    task = client.post('/api/buildings/tasks', json={'name': '影像尺寸'}).json()['id']
    for width, status in [(4096, 201), (4097, 422)]:
        with MemoryFile() as memory:
            with memory.open(driver='GTiff', width=width, height=8, count=3, dtype='uint8',
                             crs='EPSG:3857', transform=from_origin(100, 200, 1, 1)) as image:
                image.write(np.full((3, 8, width), 41, dtype=np.uint8))
            data = memory.read()
        response = client.post('/api/buildings/jobs/upload', data={'task_id': task}, files={'image': ('test.tif', data, 'image/tiff')})
        assert response.status_code == status, response.text
        if status == 422:
            assert response.json()['code'] == 'BUILDING_IMAGE_TOO_LARGE'


def test_older_building_layer_uses_estimated_height_in_map_viewport(client):
    ring = [[113.56, 23.29], [113.5601, 23.29], [113.5601, 23.2901], [113.56, 23.2901], [113.56, 23.29]]
    feature = {'type': 'Feature', 'geometry': {'type': 'Polygon', 'coordinates': [ring]},
               'properties': {'model_height_estimate_m': 8.8}}
    data = {'type': 'FeatureCollection', 'features': [feature]}
    for category, expected in [('建筑轮廓与高度', 8.8), ('建筑轮廓与高度估计', 8.8), ('自定义图层', None)]:
        result = client.post('/api/layers/upload',
                             data={'name': '旧建筑成果', 'category': category, 'source': 'Pix2Poly WHU · RS3DAda', 'type': 'geojson'},
                             files={'file': ('old.geojson', json.dumps(data))})
        assert result.status_code == 201, result.text
        layer = result.json()
        response = client.post('/api/map/viewport', json={'layer_id': layer['id'], 'asset_id': layer['asset_id'],
            'version': layer['asset_version'], 'bbox': [113.56001, 23.29001, 113.56009, 23.29009],
            'width': 1200, 'height': 800})
        assert response.status_code == 200, response.text
        model = response.json()['features'][0]
        assert model['properties'].get('map_extrude_height_m') == expected
        if expected is not None:
            assert model['geometry'] == feature['geometry']
        assert client.get(layer['url']).json() == data


def test_existing_building_result_belongs_to_its_simulation_topic(client):
    def uploaded(name, source):
        result = client.post('/api/layers/upload',
                             data={'name': name, 'type': 'geojson', 'category': '建筑轮廓与高度', 'source': source},
                             files={'file': ('old.geojson', '{"type":"FeatureCollection","features":[]}')})
        assert result.status_code == 201, result.text
        return result.json()['id']

    building = uploaded('既有建筑推理成果', '已有轮廓 · RS3DAda')
    ordinary = uploaded('我的建筑数据', '人工录入')
    catalog = {r['id']: r for r in client.get('/api/layers/catalog', params={'campus': 'huangpu'}).json()}
    assert catalog[building]['origin'] == 'simulation'
    assert catalog[ordinary]['origin'] == 'ordinary'

    def children(parent=None):
        params = {'kind': 'layers'}
        if parent:
            params['parent'] = parent
        result = client.get('/api/management/tree', params=params)
        assert result.status_code == 200, result.text
        return {r['name']: r for r in result.json()['items']}

    roots = children()
    topics = children(roots['仿真推演']['id'])
    assert topics['建筑轮廓与高度估计']['count'] == 1
    assert list(children(topics['建筑轮廓与高度估计']['id'])) == ['既有建筑推理成果']
    ordinary_topics = children(roots['普通图层']['id'])
    assert list(children(ordinary_topics['建筑轮廓与高度']['id'])) == ['我的建筑数据']
