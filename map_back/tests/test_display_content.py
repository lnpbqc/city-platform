import json
from pathlib import Path
from sqlalchemy import event, select, update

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


def test_structured_highway_properties_remain_valid_geojson(client):
    layer = upload(client, [
        feature('Point', [121.5, 25], highway=['bus_stop'], name='数组属性'),
        feature('Point', [121.51, 25], highway={'kind': 'bus_stop'}, amenity='cafe', name='对象属性'),
    ])
    assert layer['display_summary'] == dict(poi=1, point=1, road=0, geometry=0, empty=0, normalized=0)
    reference = dict(layer_id=layer['id'], asset_id=layer['asset_id'], version=layer['asset_version'])
    response = client.post('/api/map/viewport', json=dict(**reference,
        bbox=[121.4, 24.9, 121.6, 25.1], width=640, height=480, meters_per_pixel=1))
    assert response.status_code == 200, response.text
    assert [row['properties']['name'] for row in response.json()['features']] == ['对象属性']
    objects = client.get('/api/objects', params=reference).json()['items']
    assert {row['name']: row['properties']['highway'] for row in objects} == {
        '数组属性': ['bus_stop'], '对象属性': {'kind': 'bus_stop'}}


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


def test_old_nonempty_summary_is_upgraded_once_without_geometry_body(client, monkeypatch):
    layer = upload(client, [feature('Point', [121.5, 25], amenity='cafe') for _ in range(501)] + [
        feature('LineString', [[121.5 + i / 100000, 25] for i in range(2000)], highway='primary')])
    identity, version = layer['asset_id'], layer['asset_version']
    with SessionLocal() as session:
        state = session.get(ObjectIndex, (identity, version))
        assert state.display_rule_version == 2
        state.display_rule_version = None
        state.display_summary = dict(poi=501, point=0, road=1, geometry=0, empty=0, normalized=7)
        session.execute(update(SpatialObject).where(SpatialObject.asset_id == identity).values(display_kind='poi'))
        original = session.execute(select(SpatialObject.id, SpatialObject.asset_version).where(SpatialObject.asset_id == identity)).all()
        session.commit()
    from app.database import FILES_DIR, engine
    (FILES_DIR / identity / 'data.geojson').unlink()
    def no_raw(*args, **kwargs):
        raise AssertionError('must use the existing index')
    monkeypatch.setattr('app.services.object_index.published_files', no_raw)
    statements = []
    def capture(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        with SessionLocal() as session:
            summary = ensure_display_summary(session, identity, version)
            assert summary == dict(poi=0, point=501, road=1, geometry=0, empty=0, normalized=7)
            session.commit()
        projections = [sql for sql in statements if sql.lstrip().upper().startswith('SELECT') and 'spatial_objects' in sql]
        assert projections and all('json_extract(spatial_objects.geometry,' in sql for sql in projections)
        assert all('spatial_objects.geometry,' not in sql.replace('json_extract(spatial_objects.geometry,', '') for sql in projections)
        statements.clear()
        with SessionLocal() as session:
            assert ensure_display_summary(session, identity, version) == summary
        assert not any('spatial_objects' in sql for sql in statements)
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    with SessionLocal() as session:
        assert session.execute(select(SpatialObject.id, SpatialObject.asset_version).where(SpatialObject.asset_id == identity)).all() == original
        assert session.get(ObjectIndex, (identity, version)).display_rule_version == 2


def test_legacy_kinds_are_upgraded_for_detail_list_and_default_nearby(client):
    layer = upload(client, [feature('Point', [121.5, 25], amenity='cafe'),
                            feature('Point', [121.501, 25], amenity='cafe', **{'name:zh': '餐馆', 'name': 'River Cafe'})])
    items = client.get('/api/objects', params={'layer_id': layer['id']}).json()['items']
    unnamed = next(row['object_id'] for row in items if not row['name'])
    named = next(row['object_id'] for row in items if row['name'])
    def reset():
        with SessionLocal() as session:
            session.execute(update(ObjectIndex).where(ObjectIndex.asset_id == layer['asset_id']).values(display_rule_version=None))
            session.execute(update(SpatialObject).where(SpatialObject.asset_id == layer['asset_id']).values(display_kind='poi'))
            session.commit()
    for endpoint in [f'/api/objects/{unnamed}', f'/api/map/objects/{unnamed}']:
        reset()
        response = client.get(endpoint)
        assert response.status_code == 200, response.text
        assert response.json()['display_kind'] == 'point'
        with SessionLocal() as session:
            assert session.get(ObjectIndex, (layer['asset_id'], layer['asset_version'])).display_rule_version == 2
    reset()
    assert next(row for row in client.get('/api/objects').json()['items'] if row['object_id'] == unnamed)['display_kind'] == 'point'
    reset()
    reference = dict(layer_id=layer['id'], asset_id=layer['asset_id'], version=layer['asset_version'])
    response = client.post('/api/map/nearby', json=dict(layers=[reference], longitude=121.5, latitude=25))
    assert response.status_code == 200, response.text
    assert [row['object_id'] for row in response.json()['items']] == [named]
    assert response.json()['items'][0]['display_kind'] == 'poi'
    with SessionLocal() as session:
        assert session.get(ObjectIndex, (layer['asset_id'], layer['asset_version'])).display_rule_version == 2


def test_failed_query_rolls_back_lazy_index_upgrade(client):
    layer = upload(client, [feature('Point', [121.5, 25], amenity='cafe')])
    with SessionLocal() as session:
        session.execute(update(ObjectIndex).where(ObjectIndex.asset_id == layer['asset_id']).values(display_rule_version=None))
        session.execute(update(SpatialObject).where(SpatialObject.asset_id == layer['asset_id']).values(display_kind='poi'))
        session.commit()
    response = client.get('/api/objects', params={'layer_id': layer['id'], 'focus_id': 'missing'})
    assert response.status_code == 404
    with SessionLocal() as session:
        assert session.get(ObjectIndex, (layer['asset_id'], layer['asset_version'])).display_rule_version is None
        assert session.scalar(select(SpatialObject.display_kind).where(SpatialObject.asset_id == layer['asset_id'])) == 'poi'


def test_invalid_geometry_reports_identity(client):
    item = feature('LineString', [[121, 25]], name='短线')
    item['id'] = 'way/123'
    response = client.post('/api/layers/upload', data={'name': 'bad', 'type': 'geojson'},
                           files={'file': ('bad.geojson', json.dumps({'type': 'FeatureCollection', 'features': [item]}))})
    assert response.status_code == 422
    assert 'way/123' in response.text and '索引 0' in response.json()['message']


def test_semantic_geometry_rules():
    import pytest
    assert classify({'type': 'Point'}, {'fclass': 'restaurant'}) == 'point'
    assert classify({'type': 'Point'}, {'fclass': 'restaurant', 'name': '河畔餐厅'}) == 'poi'
    with pytest.raises(ValueError, match='几何类型'):
        normalize_geometry({'type': 'Unknown', 'coordinates': []})
    with pytest.raises(ValueError, match='crs'):
        normalize_geometry({'type': 'Point', 'coordinates': [], 'crs': {}})
    collection = {'type': 'GeometryCollection', 'coordinates': []}
    assert normalize_geometry(collection) == (collection, 0)
    assert classify({'type': 'Point'}, {'highway': 'primary'}) == 'point'
    assert classify({'type': 'LineString'}, {'highway': 'primary'}) == 'road'
    assert classify({'type': 'MultiPoint'}, {'shop': 'bakery'}) == 'point'
    assert normalize_geometry({'type': 'MultiLineString', 'coordinates': [[], []]}) == (None, 2)


def test_shared_browser_and_backend_identification_cases():
    fixtures = Path(__file__).resolve().parents[2] / 'map/tests/fixtures/displayKinds.json'
    for case in json.loads(fixtures.read_text(encoding='utf-8')):
        assert classify(case['geometry'], case['properties']) == case['kind'], case
