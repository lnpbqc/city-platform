"""Concept requirements, conservation, provenance and versioned API replay."""
import pytest

from app.schemas.drainage import DrainageInput
from app.services import drainage, drainage_packages
from test_drainage_comparison import run, graph
from test_drainage_network import line
from test_drainage_packages import archive, documents


def plan(monkeypatch, **kwargs):
    return run(monkeypatch, model_id='uploaded-network-planning-v5', **kwargs)


def assert_forest(result):
    nodes = {node['id'] for node in result['model']['network']['nodes']}
    for scheme in result['schemes']:
        outlets = {row['node_id'] for row in scheme['outlets']}
        assert len(outlets) == (1 if scheme['topology'] == 'centralized' else 3)
        assert len(scheme['pipes']) == len(nodes) - len(outlets)
        parent = {row['start_node_id']: row['end_node_id'] for row in scheme['pipes']}
        assert len(parent) == len(scheme['pipes'])
        owner = {node: group['id'] for group in scheme['subnetworks'] for node in group['node_ids']}
        assert set(owner) == nodes
        for node in nodes:
            visited, current = set(), node
            while current not in outlets:
                assert current not in visited
                visited.add(current)
                target = parent[current]
                assert owner[target] == owner[current]
                current = target
        assert sum(group['area_m2'] for group in scheme['subnetworks']) == pytest.approx(result['area_m2'])


def test_planning_changes_network_and_outfalls_without_changing_source(monkeypatch):
    a, b = [121.567, 25.03], [121.568, 25.031]
    result = plan(monkeypatch, features=graph() + [line('island', [a, b], 'i1', 'i2')])
    assert_forest(result)
    assert result['model']['network']['planning']['candidate_bridge_count'] == 1
    assert result['model']['network']['planning']['original_data_unchanged']
    central, distributed, central_lid, distributed_lid = result['schemes']
    assert central['pipes'] != distributed['pipes']
    assert central['pipes'] == central_lid['pipes']
    assert distributed['pipes'] == distributed_lid['pipes']
    assert any(pipe['is_proposed_connector'] for pipe in central['pipes'])
    for scheme in result['schemes']:
        for pipe in scheme['pipes']:
            if pipe['is_proposed_connector']:
                assert pipe['corridor_basis'] == 'scenario_assumption'
                assert pipe['source_feature_id'] is None
            else:
                coords = pipe['geometry']['coordinates']
                source = pipe['source_geometry']['coordinates']
                assert coords == source or coords == source[::-1]
            assert pipe['capacity_m3_s'] >= pipe['design_flow_m3_s']


@pytest.mark.parametrize('rain,coverage,storage,infiltration', [
    (0, .3, 20, 5), (100, .3, 20, 5), (200, 1, 100, 100),
    (100, 0, 20, 5), (100, .3, 20, 0), (100, .3, 0, 5)])
def test_every_step_conserves_gross_runoff_and_lid_respects_bounds(monkeypatch, rain, coverage, storage, infiltration):
    result = plan(monkeypatch, peak_rain_mm_h=rain, planning_options={
        'lid_coverage_fraction': coverage, 'lid_storage_mm': storage, 'lid_infiltration_mm_h': infiltration})
    for scheme in result['schemes']:
        last = outflow = infiltrated = gross = 0
        for frame in scheme['frames']:
            assert frame['storage_m3'] == pytest.approx(last + frame['source_runoff_m3'] - frame['outflow_m3_s'] * 300 - frame['infiltration_m3'], abs=1e-7)
            assert frame['storage_m3'] == pytest.approx(frame['uncontrolled_storage_m3'] + frame['facility_storage_m3'])
            assert 0 <= frame['facility_storage_m3'] <= result['area_m2'] * coverage * storage / 1000 + 1e-8
            assert frame['infiltration_m3'] <= result['area_m2'] * coverage * infiltration / 1000 / 12 + 1e-8
            last = frame['storage_m3']
            gross += frame['source_runoff_m3']
            outflow += frame['outflow_m3_s'] * 300
            infiltrated += frame['infiltration_m3']
        assert gross == pytest.approx(outflow + infiltrated + last)
        assert abs(scheme['metrics']['mass_balance_error_m3']) < 1e-7
    if coverage == 0 or storage == 0:
        for grey, green in zip(result['schemes'][:2], result['schemes'][2:]):
            assert [f['uncontrolled_storage_m3'] for f in grey['frames']] == [f['uncontrolled_storage_m3'] for f in green['frames']]


def test_common_prices_and_complete_discounted_lifecycle_cost(monkeypatch):
    result = plan(monkeypatch, analysis_years=10, planning_options={'discount_rate': 0, 'maintenance_fraction': .02, 'disposal_fraction': .1})
    for scheme in result['schemes']:
        metric = scheme['metrics']
        assert metric['construction_cny'] == pytest.approx(metric['pipe_construction_cny'] + metric['outfall_construction_cny'] + metric['lid_construction_cny'])
        assert metric['maintenance_npv_cny'] == pytest.approx(metric['construction_cny'] * .2)
        assert metric['disposal_npv_cny'] == pytest.approx(metric['construction_cny'] * .1)
        assert metric['lifecycle_cost_cny'] == pytest.approx(metric['construction_cny'] * 1.3)


def test_repeated_planning_is_deterministic_and_degenerate_two_node_input_works(monkeypatch):
    a = plan(monkeypatch)
    b = plan(monkeypatch)
    assert a['schemes'] == b['schemes']
    result = plan(monkeypatch, features=[line('two', [[121.56, 25.03], [121.561, 25.031]], 'a', 'b')])
    assert len(result['schemes'][0]['outlets']) == 1
    assert len(result['schemes'][1]['outlets']) == 2
    assert len(result['schemes'][1]['pipes']) == 0
    assert result['model']['network']['planning']['actual_distributed_outlets'] == 2


def test_one_package_runs_four_scenarios_replays_and_rejects_invalid_options(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage, 'STORAGE_DIR', tmp_path)
    monkeypatch.setattr(drainage_packages, 'STORAGE_DIR', tmp_path)
    response = client.post('/api/drainage/packages', files={'file': ('test.zip', archive(documents()), 'application/zip')})
    assert response.status_code == 201
    package_id = response.json()['id']
    payload = {'model_id': 'uploaded-network-planning-v5', 'package_id': package_id}
    response = client.post('/api/drainage/runs', json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert len(result['schemes']) == 4
    assert client.get('/api/drainage/runs/' + result['id']).json() == result
    assert client.get('/api/drainage/runs/' + result['id'] + '/download').json() == result
    assert len(client.get('/api/drainage/packages').json()) == 1
    for options in [{'distributed_outlet_count': 1}, {'assumed_slope': 0}, {'lid_coverage_fraction': 2}, {'discount_rate': -1}, {'unknown': 1}]:
        assert client.post('/api/drainage/runs', json={**payload, 'planning_options': options}).status_code == 422
