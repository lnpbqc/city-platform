import json
from uuid import uuid4

import pytest

from app.services.building_heatmap import grid


def building(height=30, lon=113.56, lat=23.29):
    return {'type': 'Feature', 'geometry': {'type': 'Polygon', 'coordinates': [[
        [lon, lat], [lon + .0001, lat], [lon + .0001, lat + .0001], [lon, lat + .0001], [lon, lat]]]},
        'properties': {'model_height_estimate_m': height}}


def test_normalized_height_does_not_accumulate_density():
    one = grid([building()])
    many = grid([building()] * 10)
    assert one['heights'] == many['heights']
    assert one['alpha'] == many['alpha']
    assert {v for v in one['heights'] if v is not None} == {30}
    assert None in one['heights']
    assert one['building_count'] == 1 and many['building_count'] == 10


def test_height_average_mask_and_distance():
    same = grid([building(10), building(90)])
    assert {v for v in same['heights'] if v is not None} == {50}
    separated = grid([building(10), building(90, lon=113.563)])
    values = [v for v in separated['heights'] if v is not None]
    assert min(values) == 10 and max(values) == 90
    assert any(10 < v < 90 for v in values)
    center = separated['height'] // 2 * separated['width'] + separated['width'] // 2
    assert 35 < separated['heights'][center] < 65
    assert 0 < separated['alpha'][center] < 1
    # Row-major data starts at the north edge of the geographic extent.
    assert len(separated['heights']) == separated['width'] * separated['height']


def test_five_metre_grid_has_a_smooth_fade_and_transparent_outside():
    result = grid([building(30)])
    assert result['cell_size_m'] == 5
    assert result['width'] == result['height'] == 80
    assert len(result['alpha']) == len(result['heights'])
    row = result['height'] // 2 * result['width']
    left_half = result['alpha'][row:row + result['width'] // 2]
    assert left_half[0] < .01 and left_half[-1] == 1
    assert left_half == sorted(left_half)
    assert sum(0 < alpha < 1 for alpha in left_half) > 10
    assert all(alpha == 0 for h, alpha in zip(result['heights'], result['alpha']) if h is None)
    assert result['alpha'][0] == 0


def test_statistics_use_raw_valid_building_heights_not_clamped_grid_values():
    result = grid([building(h) for h in [5, 30, 150, 200, 201, 600, None, 1001]])
    assert result['height_stats'] == {'min_m': 5, 'median_m': 175, 'max_m': 600, 'above_200_count': 2}
    assert result['building_count'] == 6
    assert {v for v in grid([building(600)])['heights'] if v is not None} == {600}


@pytest.mark.parametrize('height', [None, True, '20', 0, -1, 1001, float('nan'), float('inf')])
def test_invalid_height_is_empty(height):
    result = grid([building(height)])
    assert result['building_count'] == 0 and result['bounds'] is None
    assert result['alpha'] == [] and result['height_stats'] is None


def test_grid_side_is_bounded_and_sparse_gaps_stay_empty():
    result = grid([building(10), building(30, lon=114)])
    assert max(result['width'], result['height']) <= 1024
    assert result['cell_size_m'] > 20
    assert result['heights'].count(None) > len(result['heights']) / 2
    assert sum(a == 0 for a in result['alpha']) > len(result['alpha']) / 2


def task(features):
    from app.database import SessionLocal
    from app.models import BuildingJob
    from app.services import building_jobs
    with SessionLocal() as session:
        job = BuildingJob(id=str(uuid4()), input_sha256='test', remote_id='worker', status='succeeded', bounds=[113.55, 23.28, 113.57, 23.3])
        session.add(job)
        session.commit()
        folder = building_jobs.directory(job)
        folder.mkdir(parents=True)
        (folder / 'buildings.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'features': features}), encoding='utf8')
        return job.id


def test_heatmap_publication_survives_task_deletion_and_catalog_reload(client, monkeypatch):
    from app.services import building_jobs, building_heatmap
    identity = task([building(20), building(60, lon=113.561)])
    base = f'/api/buildings/jobs/{identity}'
    preview = client.get(base + '/heatmap').json()
    assert preview['building_count'] == 2 and preview['cell_size_m'] == 5
    assert preview['height_stats'] == {'min_m': 20, 'median_m': 40, 'max_m': 60, 'above_200_count': 0}
    response = client.post(base + '/publish?display=heatmap')
    assert response.status_code == 200, response.text
    layer = response.json()
    assert layer['building_display'] == 'heatmap' and layer['map_opacity'] == .6
    assert client.post(base + '/publish?display=heatmap').json()['id'] == layer['id']
    model = client.post(base + '/publish').json()
    assert model['id'] != layer['id'] and model['asset_id'] == layer['asset_id']
    assert model['building_display'] == 'model'
    reference = {'layer_id': layer['id'], 'asset_id': layer['asset_id'], 'version': layer['asset_version']}
    published = client.post('/api/map/building-height-heatmap', json=reference)
    assert published.status_code == 200, published.text
    assert published.json() == preview
    catalog = client.get('/api/layers/catalog').json()
    assert next(item for item in catalog if item['id'] == layer['id'])['building_display'] == 'heatmap'
    monkeypatch.setattr(building_jobs, 'remote_request', lambda *a, **kw: {'purged': True})
    assert client.delete(base + '?purge=true').status_code == 204
    building_heatmap._cache.clear()
    assert client.post('/api/map/building-height-heatmap', json=reference).json() == published.json()
    assert client.post('/api/map/building-height-heatmap', json={**reference, 'version': 'missing'}).status_code != 200


def test_empty_heatmap_cannot_publish(client):
    identity = task([building(None)])
    result = client.post(f'/api/buildings/jobs/{identity}/publish?display=heatmap')
    assert result.status_code == 422, result.text


def test_published_heatmap_reads_all_buildings_not_viewport_budget(client):
    identity = task([building(25)] * 2001)
    layer = client.post(f'/api/buildings/jobs/{identity}/publish?display=heatmap').json()
    result = client.post('/api/map/building-height-heatmap', json={
        'layer_id': layer['id'], 'asset_id': layer['asset_id'], 'version': layer['asset_version']})
    assert result.status_code == 200, result.text
    assert result.json()['building_count'] == 2001
    assert {v for v in result.json()['heights'] if v is not None} == {25}


def test_heatmap_display_is_saved_in_the_asset_publication_transaction(client, monkeypatch):
    from app.database import SessionLocal
    from app.models import Layer
    from app.services import layers
    original = layers._publish_asset
    observed = []
    def publish(*args, **kwargs):
        result = original(*args, **kwargs)
        with SessionLocal() as session:
            committed = session.get(Layer, result.id)
            observed.append((committed.building_display, committed.map_opacity))
        return result
    monkeypatch.setattr(layers, '_publish_asset', publish)
    identity = task([building(25)])
    response = client.post(f'/api/buildings/jobs/{identity}/publish?display=heatmap')
    assert response.status_code == 200, response.text
    assert observed == [('heatmap', .6)]


def test_heatmap_display_roundtrips_scene_schema():
    from app.schemas.scenes import SceneLayerState
    state = {'layer_id': 'heat', 'asset': {'asset_id': 'asset', 'version': '1.0.0'},
             'map_attached': True, 'map_visible': True, 'map_opacity': .6, 'order': 0,
             'building_display': 'heatmap'}
    assert SceneLayerState.model_validate(state).model_dump()['building_display'] == 'heatmap'
