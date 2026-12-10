import asyncio
from copy import deepcopy
import io
import json
from zipfile import ZipFile

import httpx
import pytest

from app.errors import ApiProblem
from app.routers import drainage as drainage_routes
from app.schemas.drainage import DrainageInput
from app.services import drainage, drainage_packages, uploads


def documents():
    points = [[121.56, 25.03], [121.561, 25.0302], [121.562, 25.031]]
    return {
        "manifest.json": {"format": "city-drainage/1.0", "model": "graph-transport-demo", "name": "测试数据包", "dataset_id": "test", "version": "1.0.0",
                          "crs": "EPSG:4326", "units": {"length": "m", "flow": "m3/s", "rain": "mm/h"}, "vertical_datum": "待核验",
                          "source": "测试合成几何", "license": "测试", "flow_basis": "assumed", "assumptions": ["容量与方向是假设"]},
        "pipes.geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "id": "pipe1", "geometry": {"type": "LineString", "coordinates": points},
                          "properties": {"pipe_id": "pipe1", "from_node": "n1", "to_node": "n2", "capacity_m3_s": .003}}]},
        "nodes.geojson": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(points[0])}, "properties": {"node_id": "n1", "kind": "junction"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(points[-1])}, "properties": {"node_id": "n2", "kind": "outfall", "capacity_m3_s": .002}}]},
        "area.geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[121.559, 25.029], [121.563, 25.029], [121.563, 25.032], [121.559, 25.032], [121.559, 25.029]]]}, "properties": {}}]}}


def archive(docs):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as output:
        for name, document in docs.items():
            output.writestr(name, json.dumps(document))
    return stream.getvalue()


def test_drainage_upload_uses_site_zip_limit(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage_packages, "STORAGE_DIR", tmp_path)
    raw = archive(documents())
    monkeypatch.setattr(uploads, "ZIP_LIMIT", len(raw) - 1)
    response = client.post("/api/drainage/packages", files={"file": ("network.zip", raw)})
    assert response.status_code == 413
    assert response.json()["code"] == "DRAINAGE_PACKAGE_TOO_LARGE"
    assert drainage_packages.list_packages() == []

    monkeypatch.setattr(uploads, "ZIP_LIMIT", len(raw))
    response = client.post("/api/drainage/packages", files={"file": ("network.zip", raw)})
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("declared_size", [True, False])
def test_drainage_upload_bounds_multipart_request(client, tmp_path, monkeypatch, declared_size):
    monkeypatch.setattr(drainage_packages, "STORAGE_DIR", tmp_path)
    raw = archive(documents())
    encoded = httpx.Request("POST", "/api/drainage/packages", files={"file": ("network.zip", raw)})
    body = encoded.read()
    monkeypatch.setattr(uploads, "ZIP_LIMIT", len(raw))
    monkeypatch.setattr(drainage_routes, "MULTIPART_OVERHEAD", len(body) - len(raw) - 1)
    headers = dict(encoded.headers)
    if not declared_size:
        headers.pop("content-length")
    read_chunks = []

    async def chunks():
        for chunk in (body[:-1], body[-1:]):
            read_chunks.append(chunk)
            yield chunk

    async def upload():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as requester:
            return await requester.post("/api/drainage/packages", headers=headers, content=chunks())

    response = asyncio.run(upload())
    assert response.status_code == 413
    assert response.json()["code"] == "DRAINAGE_PACKAGE_TOO_LARGE"
    assert len(read_chunks) == (0 if declared_size else 2)
    assert drainage_packages.list_packages() == []


def test_one_upload_reused_for_multiple_rain_scenarios_and_download(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage_packages, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(drainage, "STORAGE_DIR", tmp_path)
    docs = documents()
    raw = archive(docs)
    response = client.post("/api/drainage/packages", files={"file": ("network.zip", raw, "application/zip")})
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["report"]["pipe_count"] == 1
    assert client.post("/api/drainage/packages", files={"file": ("network.zip", raw)}).json() == receipt
    assert len(client.get("/api/drainage/packages").json()) == 1
    assert client.get(f'/api/drainage/packages/{receipt["id"]}/download').content == raw
    for rain in [0, 100]:
        result = client.post("/api/drainage/runs", json={"model_id": "uploaded-network-drainage-v3", "package_id": receipt["id"], "peak_rain_mm_h": rain})
        assert result.status_code == 201, result.text
        data = result.json()
        assert data["model"]["network"]["package_id"] == receipt["id"]
        assert data["model"]["boundary"] == docs["area.geojson"]["features"][0]["geometry"]
        assert data["schemes"][0]["pipes"][0]["capacity_m3_s"] == .003
        assert data["schemes"][0]["outlets"][0]["capacity_m3_s"] == .002
        assert abs(data["schemes"][0]["metrics"]["mass_balance_error_m3"]) < 1e-7
        assert client.get('/api/drainage/runs/' + data["id"]).json() == data
    assert len(client.get("/api/drainage/packages").json()) == 1
    assert client.post("/api/drainage/runs", json={"model_id": "uploaded-network-drainage-v3", "package_id": "f" * 64}).status_code == 404
    with pytest.raises(ValueError, match="修改包"):
        DrainageInput(model_id="uploaded-network-drainage-v3", package_id=receipt["id"], flow_direction="reverse_order")


@pytest.mark.parametrize("change,expected", [
    (lambda d: d.pop("nodes.geojson"), "四个文件"),
    (lambda d: d.update({"../manifest.json": d.pop("manifest.json")}), "四个文件"),
    (lambda d: d["manifest.json"].update(crs="EPSG:3826"), "坐标"),
    (lambda d: d["pipes.geojson"]["features"][0]["properties"].update(to_node="unknown"), "未被"),
    (lambda d: d["pipes.geojson"]["features"][0]["properties"].pop("capacity_m3_s"), "capacity_m3_s"),
    (lambda d: d["nodes.geojson"]["features"][1]["properties"].update(kind="junction"), "至少"),
    (lambda d: d["nodes.geojson"]["features"].append({**deepcopy(d["nodes.geojson"]["features"][0]), "id": "different-source"}), "重复"),
    (lambda d: d["pipes.geojson"]["features"][0]["geometry"]["coordinates"][0].__setitem__(0, 121.57), "超过1米"),
    (lambda d: d["nodes.geojson"]["features"][0].update(geometry=None), "geometry"),
    (lambda d: d["pipes.geojson"]["features"][0].update(geometry="bad"), "geometry"),
])
def test_invalid_package_never_becomes_ready(tmp_path, monkeypatch, change, expected):
    monkeypatch.setattr(drainage_packages, "STORAGE_DIR", tmp_path)
    docs = documents()
    change(docs)
    with pytest.raises(ApiProblem, match=expected):
        drainage_packages.import_package(archive(docs))
    assert drainage_packages.list_packages() == []


def test_corrupt_saved_package_does_not_run(tmp_path, monkeypatch):
    monkeypatch.setattr(drainage_packages, "STORAGE_DIR", tmp_path)
    receipt = drainage_packages.import_package(archive(documents()))
    (tmp_path / "drainage-packages" / receipt["id"] / "package.zip").write_bytes(b"bad")
    with pytest.raises(ApiProblem, match="校验和"):
        drainage_packages.get_package(receipt["id"])


def test_evidenced_repairs_preserve_raw_and_freeze_prepared_data(client, tmp_path, monkeypatch):
    monkeypatch.setattr(drainage_packages, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(drainage, "STORAGE_DIR", tmp_path)
    docs = documents()
    # Create one missing upstream node and one missing pipe capacity with a declared default.
    docs["nodes.geojson"]["features"].pop(0)
    docs["pipes.geojson"]["features"][0]["properties"].pop("capacity_m3_s")
    docs["manifest.json"].update(default_pipe_capacity_m3_s=.004, default_pipe_capacity_m3_s_basis="用户明确指定的演示假设")
    raw = archive(docs)
    result = client.post('/api/drainage/packages', files={"file": ('repair.zip', raw)})
    assert result.status_code == 201, result.text
    receipt = result.json()
    rules = {row["rule"] for row in receipt["report"]["repair"]["changes"]}
    assert rules == {"consistent_referenced_endpoints", "explicit_package_default"}
    assert client.get(f'/api/drainage/packages/{receipt["id"]}/download').content == raw
    prepared = client.get(f'/api/drainage/packages/{receipt["id"]}/prepared-download')
    assert prepared.status_code == 200
    with ZipFile(io.BytesIO(prepared.content)) as output:
        manifest = json.loads(output.read('manifest.json'))
        assert manifest['processing']['source_zip_sha256'] == receipt['id']
        assert json.loads(output.read('pipes.geojson'))['features'][0]['properties']['capacity_m3_s'] == .004
    run = client.post('/api/drainage/runs', json={"model_id": "uploaded-network-drainage-v3", "package_id": receipt["id"]})
    assert run.status_code == 201, run.text
    assert run.json()['schemes'][0]['pipes'][0]['capacity_m3_s'] == .004
    path = tmp_path / 'drainage-packages' / receipt['id'] / 'prepared.json'
    path.write_bytes(b'changed')
    with pytest.raises(ApiProblem, match="派生修复"):
        drainage_packages.get_package(receipt['id'])


def test_exact_orientation_and_duplicate_repairs_have_specific_evidence():
    docs = documents()
    docs['pipes.geojson']['features'][0]['geometry']['coordinates'].reverse()
    docs['nodes.geojson']['features'].append(deepcopy(docs['nodes.geojson']['features'][0]))
    original = deepcopy(docs)
    result = drainage_packages.decode(archive(docs))
    assert docs == original
    assert result['pipes'][0]['geometry']['coordinates'] == original['pipes.geojson']['features'][0]['geometry']['coordinates'][::-1]
    rules = {change['rule'] for change in result['report']['repair']['changes']}
    assert rules == {'coordinate_order_matches_declared_nodes', 'identical_record_deduplication'}


def test_manning_capacity_only_when_all_parameters_units_and_source_exist():
    docs = documents()
    props = docs['pipes.geojson']['features'][0]['properties']
    props.pop('capacity_m3_s')
    props.update(diameter_m=.6, slope_m_m=.002, manning_n=.013, hydraulic_units_confirmed=True,
                 hydraulic_parameter_source="测试：已核验字段单位；采用设计糙率，非实测容量")
    result = drainage_packages.decode(archive(docs))
    expected = 1 / .013 * (3.141592653589793 * .6 ** 2 / 4) * (.6 / 4) ** (2 / 3) * .002 ** .5
    assert result['pipes'][0]['properties']['capacity_m3_s'] == pytest.approx(expected)
    change = result['report']['repair']['changes'][0]
    assert change['rule'] == 'full_pipe_manning_estimate'
    assert 'formula' in change['evidence']
    props.pop('hydraulic_units_confirmed')
    with pytest.raises(ApiProblem, match='capacity_m3_s'):
        drainage_packages.decode(archive(docs))


def test_small_offset_repair_requires_surveyed_node_and_declared_precision():
    docs = documents()
    docs['pipes.geojson']['features'][0]['geometry']['coordinates'][0][0] += .000001
    result = drainage_packages.decode(archive(docs))
    assert not result['report']['repair']['changes']
    docs['nodes.geojson']['features'][0]['properties']['position_basis'] = 'surveyed'
    docs['manifest.json'].update(coordinate_accuracy_m=.2, coordinate_accuracy_source='测试控制点测量精度说明')
    result = drainage_packages.decode(archive(docs))
    assert result['pipes'][0]['geometry']['coordinates'][0] == docs['nodes.geojson']['features'][0]['geometry']['coordinates']
    assert result['report']['repair']['changes'][0]['rule'] == 'surveyed_node_within_declared_precision'


def test_missing_outfall_is_not_invented_and_partial_repairs_are_explained():
    docs = documents()
    docs['nodes.geojson']['features'].pop(1)
    with pytest.raises(ApiProblem, match='至少') as caught:
        drainage_packages.decode(archive(docs))
    audit = caught.value.detail['repair']
    assert audit['changes'][0]['after']['properties']['kind'] == 'junction'
    assert caught.value.detail['unresolved']
