import json
from pathlib import Path
from sqlalchemy import update

from app.database import SessionLocal
from app.models import ObjectIndex, SpatialObject, TimeSeriesSnapshot
from app.services.display_rules import classify, normalize_geometry
from app.services.object_index import ensure_display_summary


def feature(kind, coordinates, **properties):
    return {'type': 'Feature', 'geometry': {'type': kind, 'coordinates': coordinates}, 'properties': properties}


def upload(client, features, category='生活设施'):
    response = client.post('/api/layers/upload', data={'name': '混合数据', 'category': category, 'type': 'geojson'},
                           files={'file': ('mixed.geojson', json.dumps({'type': 'FeatureCollection', 'features': features}))})
    assert response.status_code == 201, response.text
    return response.json()


def test_mixed_content_summary_is_independent_of_category(client):
    layer = upload(client, [
        feature('Point', [121.5, 25], amenity='restaurant', name='餐饮'),
        feature('Point', [121.51, 25], highway='traffic_signals'),
        feature('LineString', [[121.5, 25], [121.6, 25]], highway='primary'),
        feature('LineString', [[121.5, 25.01], [121.6, 25.01]]),
        feature('MultiLineString', [[], []], name='空线路'),
        feature('MultiLineString', [[], [[121.5, 25.02], [121.6, 25.02]]]),
    ])
    assert layer['display_summary'] == dict(poi=1, point=1, road=1, geometry=2, empty=1, normalized=3)
    items = client.get('/api/objects', params={'layer_id': layer['id']}).json()['items']
    assert len(items) == 6
    assert next(i for i in items if i['name'] == '空线路')['geometry'] is None
    changed = client.patch('/api/layers/' + layer['id'], json={
        'name': '混合数据', 'category': '任意分组', 'type': 'geojson', 'url': layer['url']})
    assert changed.status_code == 200
    assert changed.json()['display_summary'] == layer['display_summary']
    catalog = client.get('/api/layers/catalog').json()
    assert next(r for r in catalog if r['id'] == layer['id'])['category'] == '任意分组'
    reference = dict(layer_id=layer['id'], asset_id=layer['asset_id'], version=layer['asset_version'])
    nearby = client.post('/api/map/nearby', json=dict(layers=[reference], longitude=121.5, latitude=25)).json()
    assert [r['name'] for r in nearby['items']] == ['餐饮']
    place = next(i for i in items if i['name'] == '餐饮')
    edited = client.post(f"/api/layers/{layer['id']}/poi-features", json={
        'asset_id': layer['asset_id'], 'version': layer['asset_version'], 'operation': 'update',
        'object_id': place['object_id'], 'feature': {**feature('Point', [121.5, 25], name='新名称')}})
    assert edited.status_code == 200, edited.text
    assert edited.json()['category'] == '任意分组'
    assert edited.json()['display_summary']['road'] == 1


def test_ordinary_points_are_hidden_without_consuming_poi_density(client):
    layer = upload(client, [feature('Point', [121.5, 25], name='低', weight=1),
                            feature('Point', [121.5, 25], name='高', weight=1000),
                            feature('Point', [121.5, 25], name='地点', amenity='cafe')])
    body = dict(layer_id=layer['id'], asset_id=layer['asset_id'], version=layer['asset_version'],
                bbox=[121.4, 24.9, 121.6, 25.1], width=640, height=480, meters_per_pixel=1)
    first = client.post('/api/map/viewport', json=body).json()
    assert [f['properties']['name'] for f in first['features']] == ['地点']
    assert first['features'][0]['__display']['kind'] == 'poi'
    assert first == client.post('/api/map/viewport', json=body).json()
    assert client.get('/api/objects', params={'layer_id': layer['id']}).json()['total'] == 3


def test_nearby_filters_complete_points_and_deduplicates_multipoint(client):
    layer = upload(client, [
        feature('Point', [121.5, 25], highway='traffic_signals'),
        feature('Point', [121.501, 25], name='地点', amenity='cafe'),
        feature('MultiPoint', [[121.502, 25], [121.503, 25]], name='多点'),
        feature('Point', [], name='空点'),
        feature('LineString', [[121.5, 25], [121.501, 25]], highway='primary'),
    ])
    reference = dict(layer_id=layer['id'], asset_id=layer['asset_id'], version=layer['asset_version'])
    body = dict(layers=[reference, reference], longitude=121.5, latitude=25)
    assert [r['display_kind'] for r in client.post('/api/map/nearby', json=body).json()['items']] == ['poi']
    for kinds, expected in [(['point'], ['point', 'point']), (['poi', 'point'], ['point', 'poi', 'point']), ([], [])]:
        response = client.post('/api/map/nearby', json={**body, 'display_kinds': kinds})
        assert response.status_code == 200, response.text
        rows = response.json()['items']
        assert [r['display_kind'] for r in rows] == expected
        assert len({r['object_id'] for r in rows}) == len(rows)
        assert [r['distance_m'] for r in rows] == sorted(r['distance_m'] for r in rows)
        if rows and rows[-1]['name'] == '多点':
            assert 200 < rows[-1]['distance_m'] < 203
    assert client.post('/api/map/nearby', json={**body, 'display_kinds': ['road']}).status_code == 422


def test_temporal_points_keep_their_viewport_geometry(client):
    layer = upload(client, [feature('Point', [121.5, 25])])
    with SessionLocal() as session:
        session.add(TimeSeriesSnapshot(asset_id=layer['asset_id'], asset_version=layer['asset_version'], unit='cm',
                                      document={'2026-11-22T00:00:00Z': {'sample': 0}}))
        session.commit()
    response = client.post('/api/map/viewport', json=dict(layer_id=layer['id'], asset_id=layer['asset_id'],
        version=layer['asset_version'], bbox=[121.4, 24.9, 121.6, 25.1], width=640, height=480, meters_per_pixel=1))
    assert response.status_code == 200
    assert len(response.json()['features']) == 1


def test_existing_index_backfills_without_original_file(client):
    layer = upload(client, [feature('Point', [121.5, 25], shop='bakery', name='面包')])
    with SessionLocal() as session:
        session.execute(update(ObjectIndex).where(ObjectIndex.asset_id == layer['asset_id']).values(display_summary=None))
        session.execute(update(SpatialObject).where(SpatialObject.asset_id == layer['asset_id']).values(display_kind=None))
        session.commit()
    from app.database import FILES_DIR
    (FILES_DIR / layer['asset_id'] / 'data.geojson').unlink()
    with SessionLocal() as session:
        assert ensure_display_summary(session, layer['asset_id'], layer['asset_version'])['poi'] == 1
        session.commit()


def test_invalid_geometry_reports_identity(client):
    item = feature('LineString', [[121, 25]], name='短线')
    item['id'] = 'way/123'
    response = client.post('/api/layers/upload', data={'name': 'bad', 'type': 'geojson'},
                           files={'file': ('bad.geojson', json.dumps({'type': 'FeatureCollection', 'features': [item]}))})
    assert response.status_code == 422
    assert 'way/123' in response.text and '索引 0' in response.json()['message']


def test_semantic_geometry_rules():
    import pytest
    assert classify({'type': 'Point'}, {'fclass': 'restaurant'}) == 'poi'
    with pytest.raises(ValueError, match='几何类型'):
        normalize_geometry({'type': 'Unknown', 'coordinates': []})
    with pytest.raises(ValueError, match='crs'):
        normalize_geometry({'type': 'Point', 'coordinates': [], 'crs': {}})
    collection = {'type': 'GeometryCollection', 'coordinates': []}
    assert normalize_geometry(collection) == (collection, 0)
    assert classify({'type': 'Point'}, {'highway': 'primary'}) == 'point'
    assert classify({'type': 'LineString'}, {'highway': 'primary'}) == 'road'
    assert classify({'type': 'MultiPoint'}, {'shop': 'bakery'}) == 'poi'
    assert normalize_geometry({'type': 'MultiLineString', 'coordinates': [[], []]}) == (None, 2)


def test_shared_browser_and_backend_identification_cases():
    fixtures = Path(__file__).resolve().parents[2] / 'map/tests/fixtures/displayKinds.json'
    for case in json.loads(fixtures.read_text(encoding='utf-8')):
        assert classify(case['geometry'], case['properties']) == case['kind'], case
