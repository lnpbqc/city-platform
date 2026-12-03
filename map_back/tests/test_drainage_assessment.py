"""Accounting identities, honest payback boundaries, annualization and API replay."""
import math
import pytest

from app.services import drainage, drainage_packages
from app.services.drainage_assessment import discounted_cashflow, payback
from test_drainage_comparison import run
from test_drainage_packages import archive, documents


def assess(monkeypatch, **changes):
    return run(monkeypatch, model_id='uploaded-network-assessment-v6', **changes)


def test_four_scenarios_share_hydrology_with_v5_and_complete_discounted_account(monkeypatch):
    result = assess(monkeypatch, analysis_years=80)
    old = run(monkeypatch, model_id='uploaded-network-planning-v5')
    assert result['model_id'] == result['model']['id'] == 'uploaded-network-assessment-v6'
    assert result['assessment']['factor_basis'] == 'illustrative_unverified'
    assert result['assessment']['horizon_years'] == 80
    for scheme, baseline in zip(result['schemes'], old['schemes']):
        assert scheme['pipes'] == baseline['pipes']
        assert scheme['outlets'] == baseline['outlets']
        assert scheme['frames'] == baseline['frames']
        a = scheme['assessment']
        carbon = a['carbon']
        assert carbon['total_kgco2e'] == pytest.approx(sum(carbon['stages_kgco2e'].values()))
        assert a['internal_lcc_cny'] == scheme['metrics']['lifecycle_cost_cny']
        assert a['gross_lifecycle_cost_cny'] == pytest.approx(a['internal_lcc_cny'] + a['external_carbon_npv_cny'])
        assert a['net_lifecycle_cost_cny'] == pytest.approx(a['gross_lifecycle_cost_cny'] - a['benefit']['npv_cny'])
        annualizer = sum(1 / 1.03**year for year in range(1, 81))
        assert a['benefit']['npv_cny'] == pytest.approx(a['benefit']['annual_cny'] * annualizer)
        assert a['benefit']['event_credited_infiltration_m3'] <= scheme['metrics']['infiltrated_volume_m3']
    by_id = {s['id']: s for s in result['schemes']}
    for comparison in result['assessment']['comparisons']:
        grey = by_id[comparison['reference_scheme_id']]['assessment']
        green = by_id[comparison['scheme_id']]['assessment']
        assert comparison['incremental_npv_cny'] == pytest.approx(grey['net_lifecycle_cost_cny'] - green['net_lifecycle_cost_cny'])
        assert len(comparison['cashflow']) == 81
        assert comparison['sensitivity'][0]['npv_cny'] <= comparison['sensitivity'][1]['npv_cny'] <= comparison['sensitivity'][2]['npv_cny']


@pytest.mark.parametrize('options,rain', [({'annual_event_count': 0}, 100), ({'infiltration_value_cny_m3': 0}, 100), ({}, 0)])
def test_zero_event_value_or_rain_does_not_create_benefit_or_a_fake_payback(monkeypatch, options, rain):
    result = assess(monkeypatch, assessment_options=options, peak_rain_mm_h=rain)
    for scheme in result['schemes']:
        assert scheme['assessment']['benefit']['annual_cny'] == 0
    for comparison in result['assessment']['comparisons']:
        assert comparison['payback']['status'] == 'not_recovered_within_horizon'
        assert comparison['payback']['years'] is None


def test_storage_is_not_credited_as_annual_benefit(monkeypatch):
    result = assess(monkeypatch, planning_options={'lid_infiltration_mm_h': 0})
    for scheme in result['schemes'][2:]:
        benefit = scheme['assessment']['benefit']
        assert benefit['event_reduced_network_inflow_m3'] > 0
        assert benefit['excluded_lid_end_storage_m3'] > 0
        assert benefit['event_credited_infiltration_m3'] == benefit['annual_cny'] == 0


def test_zero_lid_identical_to_grey_has_no_additional_investment_not_zero_years(monkeypatch):
    result = assess(monkeypatch, planning_options={'lid_coverage_fraction': 0})
    for grey, green in zip(result['schemes'][:2], result['schemes'][2:]):
        assert grey['assessment']['carbon'] == green['assessment']['carbon']
        assert grey['assessment']['net_lifecycle_cost_cny'] == green['assessment']['net_lifecycle_cost_cny']
    for comparison in result['assessment']['comparisons']:
        assert abs(comparison['incremental_npv_cny']) < 1e-7
        assert comparison['payback'] == {'status': 'no_additional_investment', 'years': None}


def test_physical_carbon_is_not_discounted_and_zero_carbon_price_does_not_erase_emissions(monkeypatch):
    baseline = assess(monkeypatch, analysis_years=30, planning_options={'discount_rate': 0})
    discounted = assess(monkeypatch, analysis_years=30, planning_options={'discount_rate': .1})
    free_carbon = assess(monkeypatch, analysis_years=30, assessment_options={'carbon_value_cny_tonne': 0})
    for a, b, c in zip(baseline['schemes'], discounted['schemes'], free_carbon['schemes']):
        assert a['assessment']['carbon'] == b['assessment']['carbon'] == c['assessment']['carbon']
        assert b['assessment']['external_carbon_npv_cny'] < a['assessment']['external_carbon_npv_cny']
        assert c['assessment']['external_carbon_npv_cny'] == 0
        assert c['assessment']['carbon']['total_kgco2e'] > 0


def test_recovery_is_computed_from_cashflow_and_includes_terminal_cost():
    recovered = discounted_cashflow(100, 0, 60, 0, 0, 3)
    assert payback(recovered)['years'] == pytest.approx(1 + 40/60)
    temporary = discounted_cashflow(100, 0, 60, 100, 0, 3)
    assert temporary[2]['cumulative_npv_cny'] > 0
    assert payback(temporary) == {'status': 'not_recovered_within_horizon', 'years': None}
    assert payback(discounted_cashflow(0, 0, 0, 0, 0, 3))['years'] is None


def test_high_valued_benefit_can_recover_and_is_not_forced_to_paper_numbers(monkeypatch):
    result = assess(monkeypatch, analysis_years=80, assessment_options={'infiltration_value_cny_m3': 1000, 'annual_event_count': 80})
    for comparison in result['assessment']['comparisons']:
        assert comparison['payback']['status'] == 'recovered'
        assert 0 < comparison['payback']['years'] < 80
        assert comparison['payback']['years'] not in [55, 70]


def test_api_reuses_one_package_freezes_parameters_and_preserves_legacy(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage, 'STORAGE_DIR', tmp_path)
    monkeypatch.setattr(drainage_packages, 'STORAGE_DIR', tmp_path)
    response = client.post('/api/drainage/packages', files={'file': ('test.zip', archive(documents()), 'application/zip')})
    package_id = response.json()['id']
    old = client.post('/api/drainage/runs', json={'model_id': 'uploaded-network-planning-v5', 'package_id': package_id}).json()
    payload = {'model_id': 'uploaded-network-assessment-v6', 'package_id': package_id, 'analysis_years': 80,
        'assessment_options': {'factor_source': '测试情景输入，非实测'}}
    response = client.post('/api/drainage/runs', json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result['assessment']['options']['factor_source'] == '测试情景输入，非实测'
    assert client.get('/api/drainage/runs/' + result['id']).json() == result
    assert client.get('/api/drainage/runs/' + result['id'] + '/download').json() == result
    assert client.get('/api/drainage/runs/' + old['id']).json() == old
    assert len(client.get('/api/drainage/packages').json()) == 1
    for options in [{'annual_event_count': -1}, {'infiltration_value_cny_m3': -1}, {'carbon_value_cny_tonne': -1},
                    {'sensitivity_fraction': 1}, {'factor_source': ''}, {'unrecognized': 1}]:
        assert client.post('/api/drainage/runs', json={**payload, 'assessment_options': options}).status_code == 422
    assert client.post('/api/drainage/runs', json={**payload, 'analysis_years': 101}).status_code == 422
    assert client.post('/api/drainage/runs', json={**payload, 'model_id': 'uploaded-network-planning-v5'}).status_code == 422
