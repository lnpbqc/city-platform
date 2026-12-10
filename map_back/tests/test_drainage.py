import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException

from app.errors import ApiProblem, http_error
from app.routers.drainage import router
from app.schemas.drainage import DrainageInput
from app.services import drainage
from app.services.drainage import calculate, coordinate, demo_model, polygon
from shapely.geometry import shape


@pytest.mark.parametrize("peak,duration", [(0, 30), (100, 60), (200, 120), (100, 15)])
def test_water_balance_and_rain_peak(peak, duration):
    result = calculate(DrainageInput(peak_rain_mm_h=peak, rain_duration_min=duration))
    for scheme in result["schemes"]:
        assert max(frame["rain_mm_h"] for frame in scheme["frames"]) == pytest.approx(peak)
        assert abs(scheme["metrics"]["mass_balance_error_m3"]) < 1e-7
        last_storage = 0
        for frame in scheme["frames"]:
            assert frame["storage_m3"] >= 0
            inflow = sum(node["inflow_m3_s"] for node in frame["nodes"])
            assert last_storage + (inflow - frame["outflow_m3_s"]) * 300 == pytest.approx(frame["storage_m3"], abs=1e-7)
            last_storage = frame["storage_m3"]
        if peak == 0:
            assert scheme["metrics"]["max_storage_m3"] == 0


def test_spatial_selection_and_cost_calculation():
    selected = calculate(DrainageInput(selection=polygon(-350, -100, -310, -70)))
    assert selected["catchment_ids"] == ["catchment-1"]
    distributed = selected["schemes"][1]
    assert len(distributed["outlets"]) == len(distributed["pipes"]) == 1
    whole = calculate(DrainageInput())
    assert distributed["metrics"]["construction_cny"] < whole["schemes"][1]["metrics"]["construction_cny"]
    longer = calculate(DrainageInput(analysis_years=30))
    assert longer["schemes"][0]["metrics"]["maintenance_npv_cny"] > whole["schemes"][0]["metrics"]["maintenance_npv_cny"]
    assert whole["area_m2"] == pytest.approx(sum(item["area_m2"] for item in demo_model()["catchments"]))


def test_run_api_persists_exports_and_rejects_invalid_input(tmp_path, monkeypatch):
    monkeypatch.setattr(drainage, 'STORAGE_DIR', tmp_path)
    application = FastAPI()
    application.include_router(router)
    application.add_exception_handler(HTTPException, http_error)
    client = TestClient(application)
    model = client.get('/api/drainage/model')
    assert model.status_code == 200
    assert model.json()["synthetic"] is True
    response = client.post('/api/drainage/runs', json={"peak_rain_mm_h": 150})
    assert response.status_code == 201, response.text
    result = response.json()
    assert client.get('/api/drainage/runs/' + result["id"]).json() == result
    assert any(row["id"] == result["id"] for row in client.get('/api/drainage/runs').json())
    download = client.get('/api/drainage/runs/' + result["id"] + '/download')
    assert download.json() == result
    assert 'attachment' in download.headers['content-disposition']
    assert client.post('/api/drainage/runs', json={"peak_rain_mm_h": -1}).status_code == 422
    assert client.post('/api/drainage/runs', json={"selection": {"type": "Point", "coordinates": coordinate(0, 0)}}).status_code == 422
    outside = client.post('/api/drainage/runs', json={"selection": polygon(2000, 2000, 2100, 2100)})
    assert outside.status_code == 422
    assert outside.json()['code'] == 'DRAINAGE_OUTSIDE_MODEL'
    assert client.get('/api/drainage/runs/missing').status_code == 404


@pytest.mark.parametrize("offset", [(2500, 2000), (-7000, 5000)])
def test_new_map_selection_builds_schemes_outside_original_area(offset):
    x, y = offset
    selection = polygon(x, y, x + 500, y + 450)
    result = calculate(DrainageInput(model_id='selected-area-drainage-v2', selection=selection))
    assert result['model_id'] == 'selected-area-drainage-v2'
    assert result['model']['buildings'] == []
    assert result['area_m2'] == pytest.approx(500 * 450, rel=1e-5)
    boundary = shape(selection)
    assert len(result['catchment_ids']) == 3
    for catchment in result['model']['catchments']:
        assert shape(catchment['geometry']).difference(boundary).area < 1e-10
        assert shape(catchment['ponding_geometry']).difference(boundary).area < 1e-10
    for scheme in result['schemes']:
        assert abs(scheme['metrics']['mass_balance_error_m3']) < 1e-7


def test_new_model_requires_area_and_rejects_degenerate_selection():
    with pytest.raises(ValueError, match='框选'):
        DrainageInput(model_id='selected-area-drainage-v2')
    with pytest.raises(ApiProblem, match='10 米'):
        calculate(DrainageInput(model_id='selected-area-drainage-v2', selection=polygon(0, 0, 1, 1)))
