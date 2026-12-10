from copy import deepcopy
import pytest

from app.schemas.drainage import DrainageInput
from app.services import drainage, drainage_network, drainage_packages
from test_drainage_network import line
from test_drainage_packages import archive, documents


def graph():
    a, b, c, d = [121.56, 25.03], [121.562, 25.03], [121.561, 25.031], [121.561, 25.032]
    return [line("a", [a, [121.5605, 25.0307], c], "a", "c"),
            line("b", [b, c], "b", "c"), line("c", [c, d], "c", "d")]


def run(monkeypatch, features=None, model_id="uploaded-network-comparison-v4", **changes):
    features = graph() if features is None else features
    original = deepcopy(features)
    monkeypatch.setattr(drainage_network, "source_features", lambda ref: (deepcopy(features), {"name": "测试管网", **ref.model_dump()}))
    result = drainage.calculate(DrainageInput(model_id=model_id, pipe_asset={"asset_id": "test", "version": "1.0.0"}, **changes))
    assert features == original
    return result


@pytest.mark.parametrize("rain,depth,release", [(0, 20, .35), (100, 20, .35), (200, 40, 0), (100, 20, 1)])
def test_both_schemes_conserve_water_share_graph_and_equal_budgets(monkeypatch, rain, depth, release):
    result = run(monkeypatch, peak_rain_mm_h=rain, comparison_options={"storage_depth_mm": depth, "release_fraction": release})
    assert result['model_id'] == 'uploaded-network-comparison-v4'
    central, distributed = result['schemes']
    assert [s['id'] for s in result['schemes']] == ['centralized', 'distributed']
    assert central['pipes'] == distributed['pipes']
    assert central['outlets'] == distributed['outlets']
    assert [frame['rain_mm_h'] for frame in central['frames']] == [frame['rain_mm_h'] for frame in distributed['frames']]
    assert sum(f['capacity_m3'] for f in central['facilities']) == pytest.approx(sum(f['capacity_m3'] for f in distributed['facilities']))
    assert sum(f['release_capacity_m3_s'] for f in central['facilities']) == pytest.approx(sum(f['release_capacity_m3_s'] for f in distributed['facilities']))
    assert len(central['facilities']) == 1
    assert len(distributed['facilities']) == 3
    for scheme in result['schemes']:
        facility_map = {facility['id']: facility for facility in scheme['facilities']}
        last = 0
        tanks = {identity: 0 for identity in facility_map}
        for frame in scheme['frames']:
            runoff = frame['rain_mm_h'] * result['input']['runoff_coefficient'] * result['area_m2'] / 3600000 * 300
            assert frame['storage_m3'] == pytest.approx(last + runoff - frame['outflow_m3_s'] * 300, abs=1e-7)
            assert frame['storage_m3'] == pytest.approx(frame['uncontrolled_storage_m3'] + frame['facility_storage_m3'])
            assert sum(node['storage_m3'] for node in frame['junctions']) == pytest.approx(frame['uncontrolled_storage_m3'])
            for tank in frame['facilities']:
                config = facility_map[tank['facility_id']]
                assert 0 <= tank['storage_m3'] <= config['capacity_m3'] + 1e-8
                assert tank['release_m3_s'] <= config['release_capacity_m3_s'] + 1e-8
                assert tank['storage_m3'] == pytest.approx(tanks[tank['facility_id']] + (tank['capture_m3_s'] - tank['release_m3_s']) * 300)
                tanks[tank['facility_id']] = tank['storage_m3']
            last = frame['storage_m3']
        assert abs(scheme['metrics']['mass_balance_error_m3']) < 1e-7
        assert not scheme['metrics']['depth_applicable']
        if rain == 0:
            assert scheme['metrics']['max_storage_m3'] == 0
            assert '峰值相同' in result['recommendation']['text']


def test_storage_location_changes_pipe_transport_not_just_names(monkeypatch):
    result = run(monkeypatch)
    central, distributed = result['schemes']
    assert any(a['pipes'] != b['pipes'] for a, b in zip(central['frames'], distributed['frames']))
    assert central['metrics']['max_uncontrolled_storage_m3'] != distributed['metrics']['max_uncontrolled_storage_m3']
    assert central['metrics']['lifecycle_cost_cny'] != distributed['metrics']['lifecycle_cost_cny']
    assert [f['node_id'] for f in central['facilities']] != [f['node_id'] for f in distributed['facilities']]
    for scheme in result['schemes']:
        assert all(pipe['geometry'] == pipe['source_geometry'] for pipe in scheme['pipes'])
        unit = result['input']['comparison_options'][scheme['id'] + '_unit_cost_cny_m3']
        fixed = result['input']['comparison_options'][scheme['id'] + '_fixed_cost_cny']
        assert scheme['metrics']['construction_cny'] == pytest.approx(sum(f['capacity_m3'] * unit + fixed for f in scheme['facilities']))


def test_zero_storage_is_identical_to_existing_graph_transport(monkeypatch):
    old = run(monkeypatch, model_id='uploaded-network-drainage-v3')['schemes'][0]
    result = run(monkeypatch, comparison_options={"storage_depth_mm": 0})
    for scheme in result['schemes']:
        assert scheme['facilities'] == []
        assert scheme['metrics']['construction_cny'] == 0
        assert scheme['metrics']['maintenance_npv_cny'] == 0
        for expected, actual in zip(old['frames'], scheme['frames']):
            assert actual['storage_m3'] == pytest.approx(expected['storage_m3'])
            assert actual['outflow_m3_s'] == pytest.approx(expected['outflow_m3_s'])
            assert actual['pipes'] == expected['pipes']


def test_separate_components_and_closed_loops_do_not_get_fake_links_or_outlets(monkeypatch):
    a, b, c = [121.565, 25.03], [121.566, 25.03], [121.566, 25.031]
    extra = [line('loop-a', [a, b], 'l1', 'l2'), line('loop-b', [b, c], 'l2', 'l3'), line('loop-c', [c, a], 'l3', 'l1')]
    result = run(monkeypatch, features=graph() + extra)
    assert result['model']['network']['component_count'] == 2
    components = result['model']['network']['comparison']['components']
    node_ids = {row['id'] for row in result['model']['network']['nodes']}
    for scheme in result['schemes']:
        assert len(scheme['pipes']) == 6
        assert len(scheme['outlets']) == 1
        for facility in scheme['facilities']:
            assert facility['node_id'] in node_ids
            group = next(row for row in components if row['id'] == facility['component_id'])
            assert facility['node_id'] in group['node_ids']
            if facility['node_id'].startswith('id:l'):
                assert facility['release_capacity_m3_s'] == 0


def test_comparison_api_reuses_one_package_and_replays_both_schemes(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage, 'STORAGE_DIR', tmp_path)
    monkeypatch.setattr(drainage_packages, 'STORAGE_DIR', tmp_path)
    response = client.post('/api/drainage/packages', files={'file': ('test.zip', archive(documents()), 'application/zip')})
    assert response.status_code == 201
    package_id = response.json()['id']
    response = client.post('/api/drainage/runs', json={'model_id': 'uploaded-network-comparison-v4', 'package_id': package_id})
    assert response.status_code == 201, response.text
    result = response.json()
    assert len(result['schemes']) == len(result['model']['schemes']) == 2
    assert client.get('/api/drainage/runs/' + result['id']).json() == result
    assert client.get('/api/drainage/runs/' + result['id'] + '/download').json() == result
    assert len(client.get('/api/drainage/packages').json()) == 1
    payload = {'model_id': 'uploaded-network-comparison-v4', 'package_id': package_id, 'comparison_options': {'distributed_sites_per_component': 7}}
    assert client.post('/api/drainage/runs', json=payload).status_code == 422
    assert client.post('/api/drainage/runs', json={'model_id': 'uploaded-network-comparison-v4'}).status_code == 422
