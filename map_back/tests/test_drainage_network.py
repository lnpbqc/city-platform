import json
from copy import deepcopy

import pytest

from app.errors import ApiProblem
from app.schemas.drainage import DrainageInput
from app.services import drainage, drainage_network


def line(identity, coords, start=None, end=None):
    return {"type": "Feature", "id": identity, "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"start_node_id": start, "end_node_id": end}}


def body(**changes):
    return DrainageInput(model_id="uploaded-network-drainage-v3", pipe_asset={"asset_id": "pipes", "version": "1.0.0"}, **changes)


def run_network(monkeypatch, features, **changes):
    monkeypatch.setattr(drainage_network, "source_features", lambda reference: (deepcopy(features), {"name": "测试管网", **reference.model_dump()}))
    return drainage.calculate(body(**changes))


def test_original_bent_lines_and_reverse_are_preserved_with_node_routing(monkeypatch):
    points = [[121.56, 25.03], [121.561, 25.0303], [121.561, 25.031]]
    features = [line("a", points, "n1", "n2"), line("b", [points[-1], [121.562, 25.031]], "n2", "n3")]
    original = deepcopy(features)
    forward = run_network(monkeypatch, features)
    reverse = run_network(monkeypatch, features, flow_direction="reverse_order")
    assert features == original
    assert forward["model"]["network"]["node_count"] == 3
    assert len(forward["schemes"]) == 1
    assert forward["schemes"][0]["pipes"][0]["geometry"]["coordinates"] == points
    assert reverse["schemes"][0]["pipes"][0]["geometry"]["coordinates"] == points[::-1]
    assert forward["schemes"][0]["outlets"][0]["coordinate"] == [121.562, 25.031]
    assert reverse["schemes"][0]["outlets"][0]["coordinate"] == points[0]
    for result in [forward, reverse]:
        scheme = result["schemes"][0]
        assert abs(scheme["metrics"]["mass_balance_error_m3"]) < 1e-7
        assert result["recommendation"]["scheme_id"] is None
        assert not scheme["metrics"]["depth_applicable"]
        last_storage = runoff_total = 0
        for frame in scheme["frames"]:
            runoff = frame["rain_mm_h"] * result["input"]["runoff_coefficient"] * result["area_m2"] / 3600000 * 300
            assert frame["storage_m3"] == pytest.approx(last_storage + runoff - frame["outflow_m3_s"] * 300)
            assert len(frame["pipes"]) == 2
            assert all(0 <= pipe["outflow_m3_s"] <= .08 for pipe in frame["pipes"])
            last_storage = frame["storage_m3"]
            runoff_total += runoff
        assert scheme["metrics"]["runoff_volume_m3"] == pytest.approx(runoff_total)


def test_closed_loop_has_internal_flow_without_invented_outfall(monkeypatch):
    a, b, c = [121.56, 25.03], [121.561, 25.03], [121.561, 25.031]
    result = run_network(monkeypatch, [line("a", [a, b], "1", "2"), line("b", [b, c], "2", "3"), line("c", [c, a], "3", "1")])
    scheme = result["schemes"][0]
    assert scheme["outlets"] == []
    assert all(frame["outflow_m3_s"] == 0 for frame in scheme["frames"])
    assert any(p["outflow_m3_s"] > 0 for f in scheme["frames"] for p in f["pipes"])
    assert scheme["metrics"]["end_storage_m3"] == pytest.approx(scheme["metrics"]["runoff_volume_m3"])


def test_zero_rain_and_capacity_changes_follow_graph(monkeypatch):
    features = [line("a", [[121.56, 25.03], [121.561, 25.031]])]
    dry = run_network(monkeypatch, features, peak_rain_mm_h=0)
    assert all(p["outflow_m3_s"] == 0 for f in dry["schemes"][0]["frames"] for p in f["pipes"])
    low = run_network(monkeypatch, features, pipe_capacity_m3_s=.001)
    high = run_network(monkeypatch, features, pipe_capacity_m3_s=10)
    assert low["schemes"][0]["metrics"]["max_storage_m3"] > high["schemes"][0]["metrics"]["max_storage_m3"]


def test_crossings_are_not_connected_and_outside_selection_is_error(monkeypatch):
    features = [line("a", [[121.56, 25.03], [121.562, 25.032]]), line("b", [[121.56, 25.032], [121.562, 25.03]])]
    result = run_network(monkeypatch, features)
    assert result["model"]["network"]["node_count"] == 4
    with pytest.raises(ApiProblem, match="没有雨水管线"):
        run_network(monkeypatch, features, selection={"type": "Polygon", "coordinates": [[[113, 23], [113.01, 23], [113.01, 23.01], [113, 23.01], [113, 23]]]})
    with pytest.raises(ApiProblem, match="没有雨水管线"):
        run_network(monkeypatch, [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [121.56, 25.03]}, "properties": {}}])


def test_conflicting_endpoint_ids_are_not_silently_snapped(monkeypatch):
    features = [line("a", [[121.56, 25.03], [121.561, 25.031]], "1", "2"),
                line("b", [[121.57, 25.03], [121.571, 25.031]], "2", "3")]
    with pytest.raises(ApiProblem, match="超过 1 米"):
        run_network(monkeypatch, features)


def test_uploaded_asset_api_references_snapshots_and_keeps_replay(client, monkeypatch, tmp_path):
    monkeypatch.setattr(drainage, "STORAGE_DIR", tmp_path)
    doc = {"type": "FeatureCollection", "attribution": "来源机构 / 测试数据", "license": "测试许可",
           "features": [line("curved-pipe", [[121.56, 25.03], [121.561, 25.0302], [121.561, 25.031]], "n1", "n2")]}
    response = client.post("/api/layers/upload", data={"name": "雨水管线", "category": "排水", "type": "geojson"},
                           files={"file": ("pipes.geojson", json.dumps(doc), "application/geo+json")})
    assert response.status_code == 201, response.text
    layer = response.json()
    payload = {"model_id": "uploaded-network-drainage-v3", "pipe_asset": {"asset_id": layer["asset_id"], "version": layer["asset_version"]}}
    response = client.post("/api/drainage/runs", json=payload)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["model"]["network"]["sources"][0]["attribution"] == doc["attribution"]
    assert result["model"]["network"]["snapshot_sha256"]
    assert result["schemes"][0]["pipes"][0]["source_feature_id"] == "curved-pipe"
    assert client.get("/api/drainage/runs/" + result["id"]).json() == result
    assert client.get("/api/drainage/runs/" + result["id"] + "/download").json() == result
    payload["pipe_asset"]["version"] = "missing"
    assert client.post("/api/drainage/runs", json=payload).status_code == 404
    assert client.post("/api/drainage/runs", json={"model_id": "uploaded-network-drainage-v3"}).status_code == 422
    payload["pipe_asset"]["version"] = layer["asset_version"]
    payload["pipe_capacity_m3_s"] = 0
    assert client.post("/api/drainage/runs", json=payload).status_code == 422
