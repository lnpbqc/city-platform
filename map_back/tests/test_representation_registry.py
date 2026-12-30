import copy
import csv
import hashlib
import io
import json
import math
import shutil
import threading
import time
import uuid
from zipfile import ZipFile

import numpy as np
import pytest

from app.database import FILES_DIR, SessionLocal
from app.models.representation import (
    RepresentationDataPackage,
    RepresentationModelPackage,
    RepresentationRun,
)
from app.services import representation_packages as packages
from app.services import representation_runs as runs
from app.services import representation_runtime as runtime


@pytest.fixture(autouse=True)
def clean_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(packages, "REPRESENTATION_DIR", tmp_path / "representation")
    monkeypatch.setenv("URBAN_SERVICE_URL", "")
    monkeypatch.setenv("URBAN_SERVICE_TOKEN", "")
    runtime.invalidate_runtime_cache()
    with SessionLocal() as session:
        session.query(RepresentationRun).delete()
        session.query(RepresentationModelPackage).delete()
        session.query(RepresentationDataPackage).delete()
        session.commit()
    yield
    runtime.invalidate_runtime_cache()
    with SessionLocal() as session:
        session.query(RepresentationRun).delete()
        session.query(RepresentationModelPackage).delete()
        session.query(RepresentationDataPackage).delete()
        session.commit()


def dataset_spec():
    files = {
        "features/values.npy": b"",
        "labels/risk.npy": b"",
        "labels/population.csv": b"population\n10\n20\n30\n40\n",
        "mapping/entities.csv": b"cell_id,region\nc1,east\nc2,east\nc3,west\nc4,west\n",
        "geometry/cells.geojson": json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"cell_id": f"c{index}"},
                        "geometry": {"type": "Point", "coordinates": [120 + index / 100, 30]},
                    }
                    for index in range(1, 5)
                ],
            }
        ),
    }
    manifest = {
        "schema_version": "1.0",
        "package_type": "dataset",
        "dataset_id": "city-grid-demo",
        "version": "1.2.0",
        "name": "城市网格示例数据",
        "description": "用于注册表测试的通用数据包",
        "tasks": [
            {"id": "risk", "name": "风险指数"},
            {"id": "population", "name": "人口规模", "unit": "人"},
        ],
        "input_contract": {
            "schema_id": "city-grid-v1",
            "entity": {"type": "cell", "id_field": "cell_id"},
            "row_count": 4,
            "id_order": {"path": "mapping/entities.csv", "format": "csv", "column": "cell_id"},
            "features": [
                {
                    "name": "values",
                    "path": "features/values.npy",
                    "format": "npy",
                    "shape": [4, 2],
                    "dtype": "float32",
                }
            ],
        },
        "labels": {
            "tasks": {
                "risk": {"path": "labels/risk.npy", "format": "npy", "shape": [4], "dtype": "float64"},
                "population": {"path": "labels/population.csv", "format": "csv", "shape": [4, 1]},
            }
        },
        "spatial": {
            "path": "geometry/cells.geojson",
            "format": "geojson",
            "id_field": "cell_id",
            "per_entity": True,
            "crs": "EPSG:4326",
        },
        "provenance": {"source": "synthetic test"},
        "checksums_file": "checksums.sha256",
    }
    return {"manifest": manifest, "files": files}


def model_spec():
    manifest = {
        "schema_version": "1.0",
        "package_type": "model",
        "model_id": "city-risk-model",
        "version": "1.0.0",
        "name": "城市风险示例模型",
        "description": "不绑定 ComSRE 或特定城市的测试模型包",
        "tasks": [
            {"id": "risk", "name": "风险指数"},
            {"id": "population", "name": "人口规模", "unit": "人"},
            {"id": "unlabelled_task", "name": "无标签任务"},
        ],
        "runtime": {
            "type": "torchscript",
            "adapter": "tabular-regressor",
            "artifacts": {"weights": "artifacts/model.pt"},
        },
        "input_contract": {
            "schema_id": "city-grid-v1",
            "entity": {"type": "cell", "id_field": "cell_id"},
            "row_count": 4,
            "required_features": ["values"],
            "accepted_datasets": [{"dataset_id": "city-grid-demo", "version": "1.2.0"}],
        },
        "evaluation_protocol": {
            "mode": "holdout",
            "description": "留出指定实体评估，不参与训练。",
            "default_seed": 42,
        },
        "training_data": [{"dataset_id": "city-grid-demo", "version": "1.2.0"}],
        "model_card": "MODEL_CARD.md",
        "checksums_file": "checksums.sha256",
    }
    files = {
        "artifacts/model.pt": b"not-a-real-torchscript-binary-for-registry-tests",
        "MODEL_CARD.md": "# 示例模型卡\n",
    }
    return {"manifest": manifest, "files": files}


def holdout_model_spec():
    spec = model_spec()
    spec["manifest"]["runtime"]["config"] = {"default_seed": 42, "seeds": [42]}
    spec["manifest"]["evaluation_protocol"].update(
        {
            "seeds": [42],
            "holdout": {
                "name": "东部留出",
                "expected_count": 2,
                "selector": {
                    "type": "csv_column_equals",
                    "path": "mapping/entities.csv",
                    "id_column": "cell_id",
                    "column": "region",
                    "value": "east",
                },
            },
        }
    )
    return spec


def with_arrays(spec):
    spec = copy.deepcopy(spec)
    if spec["manifest"]["package_type"] == "dataset":
        spec["files"]["features/values.npy"] = npy_bytes(np.array([[1, 2], [3, 4], [5, 6], [7, 8]], dtype=np.float32))
        spec["files"]["labels/risk.npy"] = npy_bytes(np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float64))
    return spec


def npy_bytes(array):
    stream = io.BytesIO()
    np.save(stream, array, allow_pickle=False)
    return stream.getvalue()


def pack(spec, *, root="bundle", tampered_checksum=None, extra_entries=None):
    spec = with_arrays(spec)
    files = {}
    for path, content in spec["files"].items():
        files[path] = content.encode("utf-8") if isinstance(content, str) else content
    files["manifest.json"] = json.dumps(spec["manifest"], ensure_ascii=False, indent=2).encode("utf-8")
    checksums = {
        path: hashlib.sha256(content).hexdigest()
        for path, content in files.items()
    }
    if tampered_checksum:
        checksums[tampered_checksum] = "0" * 64
    lines = "\n".join(f"{digest}  {path}" for path, digest in sorted(checksums.items())) + "\n"
    files["checksums.sha256"] = lines.encode("utf-8")
    if extra_entries:
        files.update(extra_entries)
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for path, content in files.items():
            archive.writestr(f"{root}/{path}" if root else path, content)
    return stream.getvalue()


def upload(client, kind, raw, name, description=""):
    endpoint = "/api/urban-representation/model-packages" if kind == "model" else "/api/urban-representation/data-packages"
    return client.post(
        endpoint,
        files={"file": (f"{kind}-package.zip", raw, "application/zip")},
        data={"name": name, "description": description},
    )


def test_generic_package_registration_listing_details_and_compatibility(client):
    raw_data = pack(dataset_spec())
    response = upload(client, "dataset", raw_data, "我的城市网格数据", "可选的说明")
    assert response.status_code == 201, response.text
    dataset = response.json()["item"]
    assert dataset["dataset_id"] == "city-grid-demo"
    assert dataset["version"] == "1.2.0"
    assert dataset["name"] == "我的城市网格数据"
    assert dataset["row_count"] == 4
    assert dataset["label_tasks"] == ["risk", "population"]
    assert dataset["has_labels"] is True
    assert dataset["has_geometry"] is True
    assert dataset["compatible_models"] == []

    raw_model = pack(model_spec())
    response = upload(client, "model", raw_model, "我的风险模型", "")
    assert response.status_code == 201, response.text
    model = response.json()["item"]
    assert model["model_id"] == "city-risk-model"
    assert model["version"] == "1.0.0"
    assert model["runtime"]["type"] == "torchscript"
    assert model["runtime"]["available"] is False
    assert model["runtime"]["code"] == "worker_not_connected"
    assert [item["id"] for item in model["compatible_data"]] == [dataset["id"]]
    assert model["has_model_card"] is True

    models = client.get("/api/urban-representation/model-packages").json()
    datasets = client.get("/api/urban-representation/data-packages").json()
    assert models["total"] == 1 and datasets["total"] == 1
    assert datasets["items"][0]["compatible_models"][0]["id"] == model["id"]

    detail = client.get(f'/api/urban-representation/model-packages/{model["id"]}').json()
    assert detail["manifest"]["runtime"]["adapter"] == "tabular-regressor"
    assert detail["validation"]["passed"] is True
    assert detail["input_contract"]["required_features"] == ["values"]

    data_detail = client.get(f'/api/urban-representation/data-packages/{dataset["id"]}').json()
    assert data_detail["manifest"]["labels"]["tasks"]["risk"]["format"] == "npy"
    assert data_detail["validation"]["verified_files"] == 6

    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["compatible"] is True
    assert compatibility["can_infer"] is False
    assert compatibility["can_evaluate"] is False
    assert compatibility["evaluation_tasks"] == ["risk", "population"]
    assert compatibility["reasons"] == []
    assert compatibility["runtime"]["available"] is False
    assert all(item["passed"] for item in compatibility["checks"])
    assert any("training_data" in warning for warning in compatibility["warnings"])
    assert any("运行时尚未接入" in reason for reason in compatibility["blocked_reasons"])

    model_dir = packages.REPRESENTATION_DIR / "models" / model["id"]
    data_dir = packages.REPRESENTATION_DIR / "data" / dataset["id"]
    assert (model_dir / "source.zip").read_bytes() == raw_model
    assert (model_dir / "bundle" / "manifest.json").is_file()
    assert (data_dir / "source.zip").read_bytes() == raw_data
    assert (data_dir / "bundle" / "features" / "values.npy").is_file()
    assert not model_dir.resolve().is_relative_to(FILES_DIR.resolve())
    assert not data_dir.resolve().is_relative_to(FILES_DIR.resolve())
    assert (packages.REPRESENTATION_DIR / "tmp").exists()
    assert [item for item in (packages.REPRESENTATION_DIR / "tmp").iterdir()] == []


def test_same_bytes_are_deduplicated_and_changed_version_is_required_for_changes(client):
    raw = pack(dataset_spec())
    first = upload(client, "dataset", raw, "第一次")
    assert first.status_code == 201 and first.json()["deduplicated"] is False
    first_id = first.json()["item"]["id"]
    second = upload(client, "dataset", raw, "另一个名字")
    assert second.status_code == 200
    assert second.json()["deduplicated"] is True
    assert second.json()["item"]["id"] == first_id
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 1

    changed = dataset_spec()
    changed["files"]["mapping/entities.csv"] = b"cell_id,region\nc1,north\nc2,north\nc3,south\nc4,south\n"
    response = upload(client, "dataset", pack(changed), "冲突版本")
    assert response.status_code == 409
    assert response.json()["code"] == "REPRESENTATION_PACKAGE_CONFLICT"
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 1

    bumped = copy.deepcopy(changed)
    bumped["manifest"]["version"] = "1.2.1"
    response = upload(client, "dataset", pack(bumped), "新版本")
    assert response.status_code == 201, response.text
    assert response.json()["item"]["version"] == "1.2.1"
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 2
    assert not list((packages.REPRESENTATION_DIR / "tmp").glob("*"))


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (lambda spec: spec["manifest"].update(package_type="dataset"), "package_type"),
        (lambda spec: spec["files"].pop("artifacts/model.pt"), "runtime.artifacts.weights"),
        (lambda spec: spec["manifest"]["runtime"]["artifacts"].update(weights="../outside.pt"), "相对 POSIX 路径"),
        (lambda spec: spec["manifest"]["input_contract"].update(schema_id="bad schema!"), "schema_id"),
        (lambda spec: spec["manifest"]["runtime"]["artifacts"].update(extra="artifacts/missing.pt"), "不存在"),
    ],
)
def test_invalid_model_packages_never_become_visible(client, mutator, message):
    spec = model_spec()
    mutator(spec)
    response = upload(client, "model", pack(spec), "无效模型")
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "REPRESENTATION_PACKAGE_INVALID"
    assert message in response.json()["message"]
    assert client.get("/api/urban-representation/model-packages").json()["total"] == 0
    root = packages.REPRESENTATION_DIR
    assert not (root / "models").exists() or list((root / "models").iterdir()) == []
    assert not (root / "tmp").exists() or list((root / "tmp").iterdir()) == []


def test_corrupt_checksum_and_unlisted_files_are_rejected(client, tmp_path):
    raw = pack(dataset_spec(), tampered_checksum="features/values.npy")
    response = upload(client, "dataset", raw, "校验和错误")
    assert response.status_code == 422
    assert "校验和不匹配" in response.json()["message"]

    raw_unlisted = pack(dataset_spec(), extra_entries={"notes/unlisted.txt": b"unlisted"})
    response = upload(client, "dataset", raw_unlisted, "未校验文件")
    assert response.status_code == 422
    assert "未出现在校验清单" in response.json()["message"]
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 0
    assert list((packages.REPRESENTATION_DIR / "tmp").glob("*")) == []


def test_zip_traversal_is_rejected_without_writing_outside_storage(client):
    raw = pack(dataset_spec(), extra_entries={"../escape.txt": b"escaped"})
    response = upload(client, "dataset", raw, "路径穿越")
    assert response.status_code == 422
    assert response.json()["code"] == "REPRESENTATION_PACKAGE_INVALID"
    assert "上级目录" in response.json()["message"]
    assert not (packages.REPRESENTATION_DIR / "escape.txt").exists()
    assert not (packages.REPRESENTATION_DIR / "tmp").exists() or list((packages.REPRESENTATION_DIR / "tmp").glob("*")) == []
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 0


def test_task_objects_are_required_in_manifests(client):
    spec = dataset_spec()
    spec["manifest"]["tasks"] = ["risk", "population"]
    response = upload(client, "dataset", pack(spec), "任务格式错误")
    assert response.status_code == 422
    assert "tasks[1] 必须是对象" in response.json()["message"]
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 0


def test_incompatible_contracts_report_reasons_instead_of_being_forced(client):
    dataset = upload(client, "dataset", pack(dataset_spec()), "网格数据").json()["item"]
    model_spec_data = model_spec()
    model_spec_data["manifest"]["input_contract"].update(
        schema_id="other-schema-v1", row_count=5, required_features=["not_there"]
    )
    model_spec_data["manifest"]["input_contract"]["accepted_datasets"] = [
        {"dataset_id": "another-dataset", "version": "9.0.0"}
    ]
    model = upload(client, "model", pack(model_spec_data), "不兼容模型").json()["item"]
    assert model["compatible_data"] == []
    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["compatible"] is False
    assert compatibility["can_infer"] is False
    failed = {item["id"] for item in compatibility["checks"] if not item["passed"]}
    assert {"input_schema", "row_count", "features", "accepted_datasets"} <= failed
    assert len(compatibility["reasons"]) >= 4
    assert compatibility["evaluation_tasks"] == []


def test_upload_limit_is_enforced_before_registration(client, monkeypatch):
    raw = pack(dataset_spec())
    monkeypatch.setattr(packages, "ARCHIVE_LIMIT", len(raw) - 1)
    response = upload(client, "dataset", raw, "超限数据")
    assert response.status_code == 413
    assert response.json()["code"] == "REPRESENTATION_PACKAGE_TOO_LARGE"
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 0
    policy = client.get("/api/urban-representation/package-policy").json()
    assert policy["archive_max_bytes"] == len(raw) - 1
    assert policy["runtime"]["available"] is False
    assert list((packages.REPRESENTATION_DIR / "tmp").glob("*")) == []


def test_machine_readable_holdout_protocol_is_validated_and_resolved(client):
    dataset = upload(client, "dataset", pack(dataset_spec()), "网格数据").json()["item"]
    response = upload(client, "model", pack(holdout_model_spec()), "带留出协议的模型")
    assert response.status_code == 201, response.text
    model = response.json()["item"]

    protocol = model["evaluation_protocol"]
    assert protocol["mode"] == "holdout"
    assert protocol["default_seed"] == 42
    assert protocol["seeds"] == [42]
    assert protocol["holdout"] == {
        "name": "东部留出",
        "expected_count": 2,
        "selector": {
            "type": "csv_column_equals",
            "path": "mapping/entities.csv",
            "id_column": "cell_id",
            "column": "region",
            "value": "east",
        },
    }

    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["compatible"] is True
    assert compatibility["holdout"] == {
        "declared": True,
        "resolved": True,
        "mode": "holdout",
        "name": "东部留出",
        "expected_count": 2,
        "count": 2,
        "grid_ids": ["c1", "c2"],
        "selector": {
            "type": "csv_column_equals",
            "path": "mapping/entities.csv",
            "id_column": "cell_id",
            "column": "region",
            "value": "east",
        },
        "default_seed": 42,
        "error": None,
    }
    assert compatibility["evaluation_tasks"] == ["risk", "population"]
    assert compatibility["runtime"]["available"] is False
    assert compatibility["can_infer"] is False
    assert compatibility["can_evaluate"] is False
    assert any("运行时尚未接入" in reason for reason in compatibility["blocked_reasons"])
    assert not any("留出" in reason for reason in compatibility["blocked_reasons"])


def test_model_without_machine_readable_holdout_is_not_runnable(client):
    dataset = upload(client, "dataset", pack(dataset_spec()), "网格数据").json()["item"]
    model = upload(client, "model", pack(model_spec()), "旧协议模型").json()["item"]

    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["compatible"] is True
    assert compatibility["holdout"]["declared"] is False
    assert compatibility["holdout"]["resolved"] is False
    assert compatibility["can_infer"] is False
    assert compatibility["can_evaluate"] is False
    assert any("evaluation_protocol.holdout" in reason for reason in compatibility["blocked_reasons"])
    assert any("evaluation_protocol.holdout" in warning for warning in compatibility["warnings"])


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (lambda spec: spec["manifest"]["evaluation_protocol"].update(mode="custom"), "mode 必须为 holdout"),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"].pop("expected_count"),
            "expected_count 必须是正整数",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"].update(expected_count=0),
            "expected_count 必须是正整数",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"].update(expected_count=True),
            "expected_count 必须是正整数",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(type="region_regex"),
            "selector.type 不受支持",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(path="../outside.csv"),
            "相对 POSIX 路径",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"].update(holdout=[]),
            "holdout 必须是对象",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"].pop("default_seed"),
            "default_seed 不能为空",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"].update(seeds=[43]),
            "必须包含在 evaluation_protocol.seeds 中",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(column=""),
            "selector.column 不能为空",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].pop("id_column"),
            "selector.id_column 不能为空",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"].update(seeds=[42, 42]),
            "不能包含重复种子",
        ),
    ],
)
def test_invalid_holdout_protocols_are_rejected(client, mutator, message):
    spec = holdout_model_spec()
    mutator(spec)
    response = upload(client, "model", pack(spec), "无效留出协议")
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "REPRESENTATION_PACKAGE_INVALID"
    assert message in body["message"]
    assert client.get("/api/urban-representation/model-packages").json()["total"] == 0
    assert not list((packages.REPRESENTATION_DIR / "tmp").glob("*"))


def _mutate_holdout_model(mutator):
    spec = holdout_model_spec()
    mutator(spec)
    return spec


@pytest.mark.parametrize(
    ("model_mutator", "data_mutator", "message"),
    [
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"].update(expected_count=3),
            None,
            "留出范围数量不符",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(value="north"),
            None,
            "未匹配到任何实体",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(column="district"),
            None,
            "缺少列：district",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(path="mapping/missing.csv"),
            None,
            "指向的文件不存在",
        ),
        (
            lambda spec: spec["manifest"]["evaluation_protocol"]["holdout"]["selector"].update(id_column="region"),
            None,
            "必须与数据实体标识字段",
        ),
    ],
)
def test_unresolvable_holdout_blocks_run_gate_but_keeps_static_compatibility(client, model_mutator, data_mutator, message):
    data_spec = dataset_spec()
    if data_mutator is not None:
        data_mutator(data_spec)
    dataset = upload(client, "dataset", pack(data_spec), "网格数据").json()["item"]
    model_spec_data = _mutate_holdout_model(model_mutator)
    response = upload(client, "model", pack(model_spec_data), "模型")
    assert response.status_code == 201, response.text
    model = response.json()["item"]

    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["compatible"] is True
    assert compatibility["holdout"]["declared"] is True
    assert compatibility["holdout"]["resolved"] is False
    assert message in compatibility["holdout"]["error"]
    assert compatibility["can_infer"] is False
    assert compatibility["can_evaluate"] is False
    assert any(message in reason for reason in compatibility["blocked_reasons"])


@pytest.mark.parametrize(
    ("data_csv", "expected_message"),
    [
        (b"cell_id,region\nc1,east\nc1,east\nc2,east\n", "重复实体标识"),
        (b"cell_id,region\nc1,east\nc9,east\n", "不在 id_order 中"),
    ],
)
def test_holdout_selector_ids_must_be_unique_and_belong_to_id_order(client, data_csv, expected_message):
    data_spec = dataset_spec()
    data_spec["files"]["mapping/holdout.csv"] = data_csv
    dataset = upload(client, "dataset", pack(data_spec), "网格数据").json()["item"]
    model_spec_data = holdout_model_spec()
    model_spec_data["manifest"]["evaluation_protocol"]["holdout"]["selector"]["path"] = "mapping/holdout.csv"
    model = upload(client, "model", pack(model_spec_data), "模型").json()["item"]

    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["compatible"] is True
    assert compatibility["holdout"]["resolved"] is False
    assert expected_message in compatibility["holdout"]["error"]
    assert compatibility["can_infer"] is False


@pytest.mark.parametrize(
    ("runtime_config", "message"),
    [
        ({"default_seed": 43, "seeds": [42, 43]}, "evaluation_protocol.seeds 与 runtime.config.seeds 不一致"),
        ({"default_seed": 43, "seeds": [42]}, "evaluation_protocol.default_seed 与 runtime.config.default_seed 不一致"),
        ({"default_seed": 42, "seeds": [43]}, "evaluation_protocol.default_seed 必须包含在 runtime.config.seeds 中"),
    ],
)
def test_seed_declarations_must_be_consistent(client, runtime_config, message):
    spec = holdout_model_spec()
    spec["manifest"]["runtime"]["config"] = runtime_config
    response = upload(client, "model", pack(spec), "种子不一致模型")
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "REPRESENTATION_PACKAGE_INVALID"
    assert message in response.json()["message"]
    assert client.get("/api/urban-representation/model-packages").json()["total"] == 0


RUNNABLE_ADAPTERS = [
    {"runtime_type": "torchscript", "adapter": "tabular-regressor", "api_version": "1.0"}
]
WORKER_RUNTIME_VERSIONS = {
    "service_version": "0.1.0",
    "python": "3.12.7",
    "torch": "2.9.1+cpu",
    "numpy": "1.26.4",
}


def runnable_model_spec():
    spec = holdout_model_spec()
    spec["manifest"]["runtime"]["api_version"] = "1.0"
    spec["manifest"]["tasks"] = [
        {"id": "risk", "name": "风险指数"},
        {"id": "population", "name": "人口规模", "unit": "人"},
    ]
    return spec


def upload_runnable_pair(client):
    dataset = upload(client, "dataset", pack(dataset_spec()), "网格数据").json()["item"]
    response = upload(client, "model", pack(runnable_model_spec()), "可运行模型")
    assert response.status_code == 201, response.text
    return response.json()["item"], dataset


def default_worker_response(payload, rows=None):
    tasks = payload["tasks"]
    grid_ids = payload["output_grid_ids"]
    seed = payload["seed"]
    if rows is None:
        values = {"risk": [0.3, 0.5], "population": [12.0, 18.0]}
        rows = []
        for task in tasks:
            for index, grid_id in enumerate(grid_ids):
                prediction = values[task][index] if task in values and index < len(values[task]) else 1.0
                rows.append(
                    {
                        "task": task,
                        "grid_id": grid_id,
                        "seed": seed,
                        "raw_prediction": prediction - 1.0,
                        "prediction": prediction,
                    }
                )
    adapter = payload["runtime"]
    return {
        "run_id": payload["run_id"],
        "adapter": {
            "runtime_type": adapter["type"],
            "adapter": adapter["adapter"],
            "api_version": adapter["api_version"],
        },
        "tasks": list(tasks),
        "seed": seed,
        "inputs": {
            "model_package_id": payload["model_package_id"],
            "data_package_id": payload["data_package_id"],
            "model_archive_sha256": payload["model_archive_sha256"],
            "data_archive_sha256": payload["data_archive_sha256"],
            "encoded_row_count": 4,
            "output_count": len(rows),
        },
        "runtime_versions": dict(WORKER_RUNTIME_VERSIONS),
        "rows": rows,
        "elapsed_ms": 7.5,
    }


def install_fake_worker(monkeypatch, *, adapters=None, infer=None):
    monkeypatch.setenv("URBAN_SERVICE_URL", "http://worker.test")
    adapter_list = list(adapters) if adapters is not None else list(RUNNABLE_ADAPTERS)

    def health(url, headers):
        return {
            "available": True,
            "code": "ready",
            "message": "真实推理运行时已就绪。",
            "adapters": adapter_list,
            "runtime_versions": dict(WORKER_RUNTIME_VERSIONS),
            "service_version": "0.1.0",
            "api_version": "1.0",
            "checked_at": "test",
        }

    monkeypatch.setattr(runtime, "_fetch_health", health)
    runtime.invalidate_runtime_cache()
    calls = []

    def call(payload):
        calls.append(payload)
        return infer(payload) if infer is not None else default_worker_response(payload)

    monkeypatch.setattr(runtime, "call_worker_infer", call)
    return calls


def run_body(model, data, mode):
    return {
        "model_package_id": model["id"],
        "data_package_id": data["id"],
        "mode": mode,
    }


def wait_for_run(client, run_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        document = client.get(f"/api/urban-representation/runs/{run_id}").json()
        if document["status"] in ("succeeded", "failed"):
            return document
        time.sleep(0.05)
    raise AssertionError("运行未在限定时间内结束")


def test_runtime_probe_requires_matching_worker_adapter(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    install_fake_worker(monkeypatch)

    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["runtime"]["available"] is True
    assert compatibility["runtime"]["type"] == "torchscript"
    assert compatibility["runtime"]["adapter"] == "tabular-regressor"
    assert compatibility["runtime"]["api_version"] == "1.0"
    assert compatibility["can_infer"] is True
    assert compatibility["can_evaluate"] is True
    assert compatibility["all_model_tasks_labelled"] is True
    model_detail = client.get(f'/api/urban-representation/model-packages/{model["id"]}').json()
    assert model_detail["runtime"]["available"] is True
    assert model_detail["runtime"]["type"] == "torchscript"

    install_fake_worker(
        monkeypatch,
        adapters=[{"runtime_type": "torchscript", "adapter": "other-adapter", "api_version": "1.0"}],
    )
    compatibility = client.get(
        "/api/urban-representation/compatibility",
        params={"model_package_id": model["id"], "data_package_id": dataset["id"]},
    ).json()
    assert compatibility["runtime"]["available"] is False
    assert compatibility["runtime"]["code"] == "unsupported_runtime"
    assert compatibility["can_infer"] is False
    assert compatibility["can_evaluate"] is False
    assert any("不支持" in reason for reason in compatibility["blocked_reasons"])


def test_runtime_probe_is_cached(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    hits = []

    def health(url, headers):
        hits.append(url)
        return {
            "available": True,
            "code": "ready",
            "message": "ready",
            "adapters": list(RUNNABLE_ADAPTERS),
            "runtime_versions": dict(WORKER_RUNTIME_VERSIONS),
            "service_version": "0.1.0",
            "api_version": "1.0",
            "checked_at": "test",
        }

    monkeypatch.setenv("URBAN_SERVICE_URL", "http://worker.test")
    monkeypatch.setattr(runtime, "_fetch_health", health)
    runtime.invalidate_runtime_cache()
    params = {"model_package_id": model["id"], "data_package_id": dataset["id"]}
    client.get("/api/urban-representation/compatibility", params=params)
    client.get("/api/urban-representation/compatibility", params=params)
    assert len(hits) == 1
    runtime.invalidate_runtime_cache()
    client.get("/api/urban-representation/compatibility", params=params)
    assert len(hits) == 2


def test_run_creation_requires_runtime_and_machine_readable_holdout(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    assert response.status_code == 503
    assert response.json()["code"] == "REPRESENTATION_RUNTIME_UNAVAILABLE"
    assert client.get("/api/urban-representation/runs").json()["total"] == 0

    legacy_spec = model_spec()
    legacy_spec["manifest"]["model_id"] = "legacy-risk-model"
    legacy_spec["manifest"]["version"] = "1.0.1"
    legacy = upload(client, "model", pack(legacy_spec), "旧协议模型").json()["item"]
    install_fake_worker(monkeypatch)
    response = client.post("/api/urban-representation/runs", json=run_body(legacy, dataset, "infer"))
    assert response.status_code == 422
    assert response.json()["code"] == "REPRESENTATION_RUN_SCOPE_UNAVAILABLE"
    assert client.get("/api/urban-representation/runs").json()["total"] == 0


def test_run_endpoints_validate_requests_and_unknown_runs(client):
    model, dataset = upload_runnable_pair(client)
    invalid_mode = client.post(
        "/api/urban-representation/runs",
        json={**run_body(model, dataset, "predict")},
    )
    assert invalid_mode.status_code == 422
    assert invalid_mode.json()["code"] == "VALIDATION_ERROR"
    extra_field = client.post(
        "/api/urban-representation/runs",
        json={**run_body(model, dataset, "infer"), "output_grid_ids": ["c1"]},
    )
    assert extra_field.status_code == 422
    missing = client.post(
        "/api/urban-representation/runs",
        json={"model_package_id": "missing", "data_package_id": dataset["id"], "mode": "infer"},
    )
    assert missing.status_code == 404
    assert client.get("/api/urban-representation/runs/missing").status_code == 404


def test_infer_run_calls_worker_and_saves_ordered_predictions(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    calls = install_fake_worker(monkeypatch)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert response.headers["location"].endswith(f"/api/urban-representation/runs/{run_id}")

    document = wait_for_run(client, run_id)
    assert document["status"] == "succeeded", document
    assert document["mode"] == "infer"
    assert document["metrics"] is None
    assert document["seed"] == 42
    assert document["tasks"] == ["risk", "population"]
    assert document["scope"] == "东部留出"
    assert document["grid_count"] == 2
    assert document["predictions_url"] == f"/api/urban-representation/runs/{run_id}/predictions"
    snapshot = document["input_snapshot"]
    assert snapshot["mode"] == "infer"
    assert snapshot["scope"]["grid_ids"] == ["c1", "c2"]
    assert snapshot["scope"]["name"] == "东部留出"
    assert snapshot["runtime"] == {"type": "torchscript", "adapter": "tabular-regressor", "api_version": "1.0"}
    assert snapshot["model"]["package_id"] == model["id"]
    assert snapshot["data"]["package_id"] == dataset["id"]
    result = document["result"]
    assert result["metrics"] is None
    assert result["counts"] == {"encoded_rows": 4, "prediction_rows": 4, "grids": 2}
    assert result["files"]["predictions"]["columns"] == [
        "task",
        "grid_id",
        "seed",
        "raw_prediction",
        "prediction",
    ]
    assert result["files"]["predictions"]["rows"] == 4
    assert len(result["files"]["predictions"]["sha256"]) == 64
    assert result["runtime"]["adapter"] == {
        "runtime_type": "torchscript",
        "adapter": "tabular-regressor",
        "api_version": "1.0",
    }
    assert result["runtime"]["versions"] == WORKER_RUNTIME_VERSIONS
    assert result["runtime"]["worker_elapsed_ms"] == 7.5

    assert len(calls) == 1
    call = calls[0]
    assert call["run_id"] == run_id
    assert call["runtime"] == {"type": "torchscript", "adapter": "tabular-regressor", "api_version": "1.0"}
    assert call["model_package_id"] == model["id"]
    assert call["data_package_id"] == dataset["id"]
    assert call["model_archive_sha256"] == model["archive_sha256"]
    assert call["data_archive_sha256"] == dataset["archive_sha256"]
    assert call["tasks"] == ["risk", "population"]
    assert call["seed"] == 42
    assert call["output_grid_ids"] == ["c1", "c2"]

    csv_response = client.get(f"/api/urban-representation/runs/{run_id}/predictions")
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(csv_response.text)))
    assert list(rows[0]) == ["task", "grid_id", "seed", "raw_prediction", "prediction"]
    assert [(row["task"], row["grid_id"]) for row in rows] == [
        ("risk", "c1"),
        ("risk", "c2"),
        ("population", "c1"),
        ("population", "c2"),
    ]
    assert float(rows[0]["raw_prediction"]) == pytest.approx(-0.7)
    assert float(rows[0]["prediction"]) == pytest.approx(0.3)
    assert int(rows[0]["seed"]) == 42

    json_rows = client.get(
        f"/api/urban-representation/runs/{run_id}/predictions", params={"format": "json"}
    ).json()
    assert json_rows["columns"] == ["task", "grid_id", "seed", "raw_prediction", "prediction"]
    assert len(json_rows["rows"]) == 4
    assert json_rows["rows"][0]["task"] == "risk"
    assert json_rows["rows"][0]["grid_id"] == "c1"
    assert json_rows["rows"][0]["prediction"] == pytest.approx(0.3)
    assert json_rows["rows"][0]["raw_prediction"] == pytest.approx(-0.7)

    run_dir = packages.REPRESENTATION_DIR / "runs" / run_id
    assert (run_dir / "predictions.csv").is_file()
    stored_result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    assert stored_result == result

    listing = client.get("/api/urban-representation/runs").json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == run_id
    assert "input_snapshot" not in listing["items"][0]


def test_evaluate_run_reads_holdout_labels_and_computes_metrics(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    install_fake_worker(monkeypatch)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "evaluate"))
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    document = wait_for_run(client, run_id)
    assert document["status"] == "succeeded", document
    result = document["result"]
    assert document["metrics"] == result["metrics"]
    metrics = result["metrics"]
    assert metrics["risk"]["n"] == 2
    assert metrics["risk"]["mae"] == pytest.approx(0.25)
    assert metrics["risk"]["rmse"] == pytest.approx(math.sqrt(0.065))
    assert metrics["risk"]["r2"] == pytest.approx(-25.0)
    assert metrics["population"]["n"] == 2
    assert metrics["population"]["mae"] == pytest.approx(2.0)
    assert metrics["population"]["rmse"] == pytest.approx(2.0)
    assert metrics["population"]["r2"] == pytest.approx(0.84)
    columns = result["files"]["predictions"]["columns"]
    assert columns == [
        "task",
        "grid_id",
        "seed",
        "raw_prediction",
        "prediction",
        "reference",
        "error",
        "absolute_error",
    ]

    csv_response = client.get(f"/api/urban-representation/runs/{run_id}/predictions")
    rows = list(csv.DictReader(io.StringIO(csv_response.text)))
    assert rows[0]["task"] == "risk"
    assert rows[0]["grid_id"] == "c1"
    assert float(rows[0]["prediction"]) == pytest.approx(0.3)
    assert float(rows[0]["reference"]) == pytest.approx(0.1)
    assert float(rows[0]["error"]) == pytest.approx(0.2)
    assert float(rows[0]["absolute_error"]) == pytest.approx(0.2)
    assert float(rows[2]["reference"]) == pytest.approx(10.0)
    assert float(rows[3]["error"]) == pytest.approx(-2.0)
    assert float(rows[3]["absolute_error"]) == pytest.approx(2.0)
    json_rows = client.get(
        f"/api/urban-representation/runs/{run_id}/predictions", params={"format": "json"}
    ).json()
    assert json_rows["rows"][1]["reference"] == pytest.approx(0.2)
    assert json_rows["rows"][1]["absolute_error"] == pytest.approx(0.3)


def test_error_map_uses_p90_signed_sqrt_coloring_and_hover_values(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    install_fake_worker(monkeypatch)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "evaluate"))
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert wait_for_run(client, run_id)["status"] == "succeeded"

    response = client.get(
        f"/api/urban-representation/runs/{run_id}/map",
        params={"task": "risk", "display": "error"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["type"] == "FeatureCollection"
    features = body["features"]
    assert len(features) == 2
    assert [feature["properties"]["urban_grid_id"] for feature in features] == ["c1", "c2"]

    scale = body["urban_scale"]
    assert scale["method"] == "p90_signed_sqrt"
    assert scale["task"] == "risk"
    assert scale["count"] == 2
    expected_scale = float(np.quantile(np.array([0.2, 0.3]), 0.9))
    assert scale["error_scale"] == pytest.approx(expected_scale)
    stops = {stop["position"]: stop["error"] for stop in scale["stops"]}
    assert stops[-1.0] == pytest.approx(-expected_scale)
    assert stops[-0.5] == pytest.approx(-0.25 * expected_scale)
    assert stops[0.0] == pytest.approx(0.0)
    assert stops[0.5] == pytest.approx(0.25 * expected_scale)
    assert stops[1.0] == pytest.approx(expected_scale)

    c1, c2 = features
    assert c1["properties"]["urban_prediction"] == pytest.approx(0.3)
    assert c1["properties"]["urban_reference"] == pytest.approx(0.1)
    assert c1["properties"]["urban_error"] == pytest.approx(0.2)
    assert c2["properties"]["urban_prediction"] == pytest.approx(0.5)
    assert c2["properties"]["urban_reference"] == pytest.approx(0.2)
    assert c2["properties"]["urban_error"] == pytest.approx(0.3)
    assert c1["properties"]["urban_color"] == pytest.approx(math.sqrt(0.2 / expected_scale))
    assert c2["properties"]["urban_color"] == pytest.approx(1.0)
    assert c1["properties"]["urban_color"] < c2["properties"]["urban_color"]

    assert client.get(
        f"/api/urban-representation/runs/{run_id}/map", params={"task": "not-a-task", "display": "error"}
    ).status_code == 422
    assert client.get(
        f"/api/urban-representation/runs/{run_id}/map", params={"task": "risk", "display": "bad"}
    ).status_code == 422


def test_infer_runs_without_labels_but_evaluate_requires_them(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    install_fake_worker(monkeypatch)
    labels_dir = packages.REPRESENTATION_DIR / "data" / dataset["id"] / "bundle" / "labels"
    assert labels_dir.is_dir()
    shutil.rmtree(labels_dir)

    infer = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    assert infer.status_code == 202, infer.text
    assert wait_for_run(client, infer.json()["id"])["status"] == "succeeded"

    evaluate = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "evaluate"))
    assert evaluate.status_code == 422
    assert evaluate.json()["code"] == "REPRESENTATION_EVALUATION_UNAVAILABLE"
    assert client.get("/api/urban-representation/runs").json()["total"] == 1


def test_worker_errors_fail_run_without_partial_artifacts(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)

    def broken(payload):
        raise runtime.WorkerCallError(
            "REPRESENTATION_WORKER_REJECTED",
            "推理服务拒绝了运行请求：COMSRE_CONTRACT_INVALID",
            {"worker_code": "COMSRE_CONTRACT_INVALID"},
        )

    install_fake_worker(monkeypatch, infer=broken)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    document = wait_for_run(client, run_id)
    assert document["status"] == "failed"
    assert document["error"]["code"] == "REPRESENTATION_WORKER_REJECTED"
    assert "COMSRE_CONTRACT_INVALID" in document["error"]["message"]
    assert document["result"] is None
    assert document["metrics"] is None
    assert "predictions_url" not in document
    assert not (packages.REPRESENTATION_DIR / "runs" / run_id).exists()
    download = client.get(f"/api/urban-representation/runs/{run_id}/predictions")
    assert download.status_code == 409
    assert download.json()["code"] == "REPRESENTATION_RUN_NOT_READY"


def test_invalid_worker_response_fails_run(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)

    def incomplete(payload):
        body = default_worker_response(payload)
        body["rows"] = body["rows"][:-1]
        return body

    install_fake_worker(monkeypatch, infer=incomplete)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    assert response.status_code == 202
    run_id = response.json()["id"]
    document = wait_for_run(client, run_id)
    assert document["status"] == "failed"
    assert document["error"]["code"] == "REPRESENTATION_WORKER_RESPONSE_INVALID"
    assert document["error"]["details"]["missing_count"] == 1
    assert document["result"] is None
    assert not (packages.REPRESENTATION_DIR / "runs" / run_id).exists()


def test_interrupted_runs_are_failed_on_recovery(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    runs.representation_queue.close()
    interrupted_ids = []
    with SessionLocal() as session:
        for status in ("running", "queued"):
            run_id = str(uuid.uuid4())
            interrupted_ids.append(run_id)
            session.add(
                RepresentationRun(
                    id=run_id,
                    model_package_id=model["id"],
                    data_package_id=dataset["id"],
                    mode="infer",
                    scope="东部留出",
                    seed=42,
                    tasks=["risk", "population"],
                    status=status,
                    input_snapshot={},
                )
            )
        session.commit()
    for run_id in interrupted_ids:
        directory = packages.REPRESENTATION_DIR / "runs" / run_id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "partial.tmp").write_text("partial", encoding="utf-8")

    assert runs.recover_interrupted_runs() == 2
    with SessionLocal() as session:
        for run_id in interrupted_ids:
            record = session.get(RepresentationRun, run_id)
            assert record.status == "failed"
            assert record.error["code"] == "REPRESENTATION_RUN_INTERRUPTED"
            assert "重启" in record.error["message"]
            assert record.result is None
            assert record.finished_at is not None
    for run_id in interrupted_ids:
        assert not (packages.REPRESENTATION_DIR / "runs" / run_id).exists()


def test_worker_client_maps_transport_and_rejection_errors(monkeypatch):
    monkeypatch.setenv("URBAN_SERVICE_URL", "http://worker.test")

    def unreachable(*args, **kwargs):
        raise runtime.httpx.ConnectError("connection refused")

    monkeypatch.setattr(runtime.httpx, "post", unreachable)
    with pytest.raises(runtime.WorkerCallError) as caught:
        runtime.call_worker_infer({"run_id": "x"})
    assert caught.value.code == "REPRESENTATION_WORKER_UNAVAILABLE"

    class RejectedResponse:
        status_code = 422

        def json(self):
            return {
                "code": "ARCHIVE_HASH_MISMATCH",
                "message": "包归档 SHA-256 与登记值不一致，拒绝执行",
                "details": {"expected": "a"},
            }

    monkeypatch.setattr(runtime.httpx, "post", lambda *args, **kwargs: RejectedResponse())
    with pytest.raises(runtime.WorkerCallError) as caught:
        runtime.call_worker_infer({"run_id": "x"})
    assert caught.value.code == "REPRESENTATION_WORKER_REJECTED"
    assert caught.value.details["worker_code"] == "ARCHIVE_HASH_MISMATCH"
    assert "拒绝执行" in caught.value.message


def test_runs_execute_one_at_a_time(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    started = threading.Event()
    release = threading.Event()
    state_lock = threading.Lock()
    state = {"active": 0, "max_active": 0}

    def blocking(payload):
        with state_lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        started.set()
        try:
            if not release.wait(10):
                raise AssertionError("test did not release the worker call")
        finally:
            with state_lock:
                state["active"] -= 1
        return default_worker_response(payload)

    install_fake_worker(monkeypatch, infer=blocking)
    first = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    second = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "evaluate"))
    assert first.status_code == 202 and second.status_code == 202
    first_id, second_id = first.json()["id"], second.json()["id"]
    try:
        assert started.wait(5), "first run did not reach the worker"
        time.sleep(0.3)
        first_status = client.get(f"/api/urban-representation/runs/{first_id}").json()["status"]
        second_status = client.get(f"/api/urban-representation/runs/{second_id}").json()["status"]
        assert first_status == "running"
        assert second_status == "queued"
        assert state["active"] == 1
    finally:
        release.set()
    assert wait_for_run(client, first_id)["status"] == "succeeded"
    assert wait_for_run(client, second_id)["status"] == "succeeded"
    assert state["max_active"] == 1


def test_delete_unreferenced_packages_removes_storage_and_allows_reupload(client):
    raw_model = pack(runnable_model_spec())
    raw_data = pack(dataset_spec())
    model = upload(client, "model", raw_model, "待删除模型").json()["item"]
    dataset = upload(client, "dataset", raw_data, "待删除数据").json()["item"]
    model_dir = packages.REPRESENTATION_DIR / "models" / model["id"]
    data_dir = packages.REPRESENTATION_DIR / "data" / dataset["id"]
    assert model["run_count"] == 0
    assert dataset["run_count"] == 0

    response = client.delete(f'/api/urban-representation/model-packages/{model["id"]}')
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["kind"] == "model"
    assert body["id"] == model["id"]
    assert body["natural_id"] == model["model_id"]
    assert body["version"] == model["version"]
    assert body["deleted_runs"] == 0
    assert body["cleanup_warnings"] == []
    assert not model_dir.exists()
    assert client.get(f'/api/urban-representation/model-packages/{model["id"]}').status_code == 404
    assert client.delete(f'/api/urban-representation/model-packages/{model["id"]}').status_code == 404
    assert client.get("/api/urban-representation/model-packages").json()["total"] == 0
    assert client.get(f'/api/urban-representation/data-packages/{dataset["id"]}').status_code == 200

    reuploaded = upload(client, "model", raw_model, "重新登记模型")
    assert reuploaded.status_code == 201, reuploaded.text
    assert reuploaded.json()["deduplicated"] is False
    assert reuploaded.json()["item"]["id"] != model["id"]

    response = client.delete(f'/api/urban-representation/data-packages/{dataset["id"]}')
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["kind"] == "dataset"
    assert body["natural_id"] == dataset["dataset_id"]
    assert body["deleted_runs"] == 0
    assert body["cleanup_warnings"] == []
    assert not data_dir.exists()
    assert client.get(f'/api/urban-representation/data-packages/{dataset["id"]}').status_code == 404
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 0
    reuploaded_data = upload(client, "dataset", raw_data, "重新登记数据")
    assert reuploaded_data.status_code == 201, reuploaded_data.text
    assert reuploaded_data.json()["deduplicated"] is False
    assert client.get("/api/urban-representation/data-packages").json()["total"] == 1


@pytest.mark.parametrize("kind", ["model", "dataset"])
def test_delete_package_cascades_finished_runs_and_result_files(client, monkeypatch, kind):
    model, dataset = upload_runnable_pair(client)
    install_fake_worker(monkeypatch)
    first = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    second = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "evaluate"))
    assert first.status_code == 202 and second.status_code == 202
    first_id, second_id = first.json()["id"], second.json()["id"]
    assert wait_for_run(client, first_id)["status"] == "succeeded"
    assert wait_for_run(client, second_id)["status"] == "succeeded"
    run_dir = packages.REPRESENTATION_DIR / "runs"
    assert (run_dir / first_id / "predictions.csv").is_file()
    assert (run_dir / second_id / "predictions.csv").is_file()

    model_list = client.get("/api/urban-representation/model-packages").json()["items"]
    data_list = client.get("/api/urban-representation/data-packages").json()["items"]
    assert model_list[0]["run_count"] == 2
    assert data_list[0]["run_count"] == 2
    model_detail = client.get(f'/api/urban-representation/model-packages/{model["id"]}').json()
    data_detail = client.get(f'/api/urban-representation/data-packages/{dataset["id"]}').json()
    assert model_detail["run_count"] == 2
    assert data_detail["run_count"] == 2

    target = model if kind == "model" else dataset
    other = dataset if kind == "model" else model
    target_dir = packages.REPRESENTATION_DIR / ("models" if kind == "model" else "data") / target["id"]
    endpoint_kind = "model-packages" if kind == "model" else "data-packages"
    response = client.delete(f"/api/urban-representation/{endpoint_kind}/{target['id']}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["kind"] == kind
    assert body["deleted_runs"] == 2
    assert body["cleanup_warnings"] == []
    assert not target_dir.exists()
    assert not (run_dir / first_id).exists()
    assert not (run_dir / second_id).exists()
    assert client.get("/api/urban-representation/runs").json()["total"] == 0
    for run_id in (first_id, second_id):
        assert client.get(f"/api/urban-representation/runs/{run_id}").status_code == 404
        assert client.get(f"/api/urban-representation/runs/{run_id}/predictions").status_code == 404
    if kind == "model":
        assert client.get(f'/api/urban-representation/model-packages/{target["id"]}').status_code == 404
        assert client.get(f'/api/urban-representation/data-packages/{other["id"]}').status_code == 200
        assert client.get("/api/urban-representation/model-packages").json()["total"] == 0
    else:
        assert client.get(f'/api/urban-representation/data-packages/{target["id"]}').status_code == 404
        assert client.get(f'/api/urban-representation/model-packages/{other["id"]}').status_code == 200
        assert client.get("/api/urban-representation/data-packages").json()["total"] == 0


def test_delete_package_is_blocked_while_a_run_is_active(client, monkeypatch):
    model, dataset = upload_runnable_pair(client)
    started = threading.Event()
    release = threading.Event()

    def blocking(payload):
        started.set()
        if not release.wait(10):
            raise AssertionError("test did not release the worker call")
        return default_worker_response(payload)

    install_fake_worker(monkeypatch, infer=blocking)
    response = client.post("/api/urban-representation/runs", json=run_body(model, dataset, "infer"))
    assert response.status_code == 202
    run_id = response.json()["id"]
    try:
        assert started.wait(5), "run did not reach the worker"
        blocked = client.delete(f'/api/urban-representation/model-packages/{model["id"]}')
        assert blocked.status_code == 409, blocked.text
        body = blocked.json()
        assert body["code"] == "REPRESENTATION_PACKAGE_IN_USE"
        assert body["detail"]["active_count"] == 1
        assert body["detail"]["active_run_ids"] == [run_id]
        assert client.get(f'/api/urban-representation/model-packages/{model["id"]}').status_code == 200
        assert (packages.REPRESENTATION_DIR / "models" / model["id"]).is_dir()
    finally:
        release.set()
    assert wait_for_run(client, run_id)["status"] == "succeeded"
    deleted = client.delete(f'/api/urban-representation/model-packages/{model["id"]}')
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_runs"] == 1
    assert client.get("/api/urban-representation/runs").json()["total"] == 0
    assert client.get(f'/api/urban-representation/data-packages/{dataset["id"]}').status_code == 200
