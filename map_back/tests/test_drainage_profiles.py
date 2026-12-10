"""Explicit image-design constraints, routing and frozen package replay."""
from copy import deepcopy

import pytest

from app.errors import ApiProblem
from app.schemas.drainage import DrainageInput
from app.services import drainage, drainage_packages
from app.services.drainage_network import build_network
from app.services.drainage_planning import calculate_planning, drainage_forest
from test_drainage_packages import archive, documents


def design():
    docs = documents()
    points = {'A': [113.321, 23.116], 'B': [113.325, 23.116], 'C': [113.323, 23.118],
              'S': [113.321, 23.112], 'E': [113.327, 23.115]}
    docs['nodes.geojson']['features'] = [
        {'type': 'Feature', 'id': key, 'geometry': {'type': 'Point', 'coordinates': coord},
         'properties': {'node_id': key, 'kind': 'outfall' if key in ['S', 'E'] else 'junction',
                        **({'capacity_m3_s': .08, 'receiving_water': '图示水道',
                            'boundary_basis': 'image_digitized_assumption'} if key in ['S', 'E'] else {})}}
        for key, coord in points.items()]
    docs['pipes.geojson']['features'] = [
        {'type': 'Feature', 'id': key, 'geometry': {'type': 'LineString', 'coordinates': [points[a], points[b]]},
         'properties': {'pipe_id': key, 'from_node': a, 'to_node': b, 'capacity_m3_s': .08}}
        for key, a, b in [('CA', 'C', 'A'), ('CB', 'C', 'B'), ('BA', 'B', 'A'), ('AS', 'A', 'S'), ('BE', 'B', 'E')]]
    docs['area.geojson']['features'][0]['geometry']['coordinates'] = [
        [[113.32, 23.111], [113.328, 23.111], [113.328, 23.119], [113.32, 23.119], [113.32, 23.111]]]
    docs['manifest.json']['planning_profile'] = {
        'format': 'city-drainage-planning/1.0', 'basis': 'image_based_scenario_design', 'source_image_sha256': 'a' * 64,
        'central_outfall_node_id': 'E', 'distributed_outfall_node_ids': ['E', 'S'],
        'central_trunk_pipe_ids': ['CA', 'BA', 'BE'], 'central_trunk_weight': .25,
        'outfall_labels': {'E': '东侧图示排口', 'S': '南侧图示排口'}}
    return docs


@pytest.mark.parametrize('change', [
    lambda p: p.update(format='other'), lambda p: p.update(basis='surveyed'),
    lambda p: p.update(source_image_sha256='invalid'), lambda p: p.update(distributed_outfall_node_ids=['E', 'E']),
    lambda p: p.update(distributed_outfall_node_ids=['E', 'unknown']), lambda p: p.update(central_outfall_node_id='A'),
    lambda p: p.update(central_trunk_pipe_ids=['unknown']), lambda p: p.update(central_trunk_weight=0),
    lambda p: p.update(central_trunk_weight=True), lambda p: p.update(outfall_labels={'unknown': 'fake'})])
def test_profile_rejects_untraceable_or_invalid_constraints(change):
    docs = design()
    change(docs['manifest.json']['planning_profile'])
    with pytest.raises(ApiProblem) as caught:
        drainage_packages.validate(docs)
    assert caught.value.code == 'DRAINAGE_PLANNING_PROFILE_INVALID'


def test_outfall_requires_recorded_water_boundary():
    docs = design()
    docs['nodes.geojson']['features'][-1]['properties'].pop('receiving_water')
    with pytest.raises(ApiProblem, match='receiving_water'):
        drainage_packages.validate(docs)


def base_model(docs):
    package = drainage_packages.validate(docs)
    body = DrainageInput(model_id='uploaded-network-planning-v5', package_id='b' * 64,
                         planning_options={'distributed_outlet_count': 2})
    model, _, _ = build_network(body, package['pipes'], package['nodes'], [{'name': '图示测试', 'version': '1'}], package)
    return body, model


def test_explicit_roots_override_convex_hull_and_every_node_has_unique_drainage():
    body, model = base_model(design())
    before = deepcopy(model)
    result = calculate_planning(body, model)
    assert model == before
    assert result['model']['network']['planning']['layout_basis'] == 'package_image_profile'
    for scheme in result['schemes']:
        roots = [o['node_id'] for o in scheme['outlets']]
        assert roots == (['id:E'] if scheme['topology'] == 'centralized' else ['id:E', 'id:S'])
        parent = {p['start_node_id']: p['end_node_id'] for p in scheme['pipes']}
        assert len(parent) == 5 - len(roots)
        owner = {key: group['id'] for group in scheme['subnetworks'] for key in group['node_ids']}
        for key in owner:
            seen = set()
            while key not in roots:
                assert key not in seen
                seen.add(key)
                assert owner[key] == owner[parent[key]]
                key = parent[key]
        assert abs(scheme['metrics']['mass_balance_error_m3']) < 1e-7
    assert any(p['routing_weight_factor'] < 1 for p in result['schemes'][0]['pipes'])
    assert all(p['routing_weight_factor'] == 1 for p in result['schemes'][1]['pipes'])
    assert result['schemes'][0]['outlets'][0]['map_label'] == 'E·总口（假设）'


def test_cropped_or_disconnected_design_does_not_invent_new_boundaries_or_bridges():
    body, model = base_model(design())
    cropped = deepcopy(model)
    cropped['network']['nodes'] = [n for n in cropped['network']['nodes'] if n['id'] != 'id:S']
    cropped['schemes'][0]['pipes'] = [p for p in cropped['schemes'][0]['pipes'] if p['end_node_id'] != 'id:S']
    cropped['schemes'][0]['outlets'] = [o for o in cropped['schemes'][0]['outlets'] if o['node_id'] != 'id:S']
    with pytest.raises(ApiProblem, match='全部排口'):
        calculate_planning(body, cropped)
    disconnected = deepcopy(model)
    disconnected['schemes'][0]['pipes'] = [p for p in disconnected['schemes'][0]['pipes'] if p['source_feature_id'] in ['AS', 'BE']]
    with pytest.raises(ApiProblem, match='未在原图之外自动补连管'):
        calculate_planning(body, disconnected)
    body.planning_options.distributed_outlet_count = 3
    with pytest.raises(ApiProblem, match='只声明了2个'):
        calculate_planning(body, model)


def test_trunk_preference_changes_routing_without_changing_physical_length():
    body, _ = base_model(design())
    nodes = {key: {'coordinate': [113.32, 23.12], 'weight_m': 1} for key in ['R', 'A', 'B']}
    edges = [{'id': str(i), 'start_node_id': a, 'end_node_id': b, 'length_m': length,
              'geometry': {'coordinates': [[113.32, 23.12], [113.321, 23.121]]}, 'is_proposed_connector': False}
             for i, (a, b, length) in enumerate([('R', 'A', 10), ('A', 'B', 10), ('R', 'B', 15)])]
    adjacent = {'R': [('A', 10, 0), ('B', 15, 2)], 'A': [('R', 10, 0), ('B', 10, 1)], 'B': [('A', 10, 1), ('R', 15, 2)]}
    direct, _ = drainage_forest(nodes, edges, adjacent, ['R'], body.planning_options, 1000)
    preferred, _ = drainage_forest(nodes, edges, adjacent, ['R'], body.planning_options, 1000, {0: .3, 1: .3})
    assert {p['start_node_id']: p['end_node_id'] for p in direct['pipes']}['B'] == 'R'
    assert {p['start_node_id']: p['end_node_id'] for p in preferred['pipes']}['B'] == 'A'
    assert sum(p['length_m'] for p in preferred['pipes']) == 20


def test_profile_is_preserved_in_uploaded_snapshot_and_replay(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage, 'STORAGE_DIR', tmp_path)
    monkeypatch.setattr(drainage_packages, 'STORAGE_DIR', tmp_path)
    docs = design()
    response = client.post('/api/drainage/packages', files={'file': ('image-plan.zip', archive(docs), 'application/zip')})
    assert response.status_code == 201, response.text
    receipt = response.json()
    result = client.post('/api/drainage/runs', json={'model_id': 'uploaded-network-assessment-v6',
        'package_id': receipt['id'], 'planning_options': {'distributed_outlet_count': 2}, 'analysis_years': 80})
    assert result.status_code == 201, result.text
    run = result.json()
    assert run['model']['network']['package_manifest']['planning_profile'] == docs['manifest.json']['planning_profile']
    assert client.get('/api/drainage/runs/' + run['id']).json() == run
    assert client.get('/api/drainage/runs/' + run['id'] + '/download').json() == run
    assert receipt['report']['repair']['changes'] == []
