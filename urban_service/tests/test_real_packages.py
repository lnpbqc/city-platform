"""Integration tests against the real adapted Shenzhen/ComSRE packages.

Skipped automatically when the demonstration packages or the stage-one
reference predictions are not present on the machine.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence

import pytest
from fastapi.testclient import TestClient

from urban_service.api import create_app
from urban_service.tests.builders import copy_registered_package


REPO_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = REPO_ROOT.parent / "DeepSeek项目工作区"
DEMO_DIR = Path(os.environ.get("URBAN_REAL_PACKAGE_DIR", WORKSPACE / "管理页演示包"))
REFERENCE_CSV = Path(
    os.environ.get(
        "URBAN_REAL_REFERENCE_CSV",
        WORKSPACE
        / "深圳ComSRE模型发布_v1.0.0"
        / "专题数据"
        / "城市区域常态表征_深圳模型包_ComSRE_v1.0.0"
        / "predictions"
        / "default_seed42_luohu_holdout.csv",
    )
)
TOKEN = "integration-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
MODEL_DIR = DEMO_DIR / "comsre-holdout-v1.0.0-standard"
DATA_DIR = DEMO_DIR / "shenzhen-urban-grid-v1.2.0-standard"

pytestmark = pytest.mark.skipif(
    not (MODEL_DIR.is_dir() and DATA_DIR.is_dir() and REFERENCE_CSV.is_file()),
    reason=(
        "真实演示包或阶段一参考预测不存在；可通过 URBAN_REAL_PACKAGE_DIR 与 "
        "URBAN_REAL_REFERENCE_CSV 指定路径"
    ),
)


@pytest.fixture(scope="module")
def real_env(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    storage = tmp_path_factory.mktemp("real-worker") / "representation"
    model = copy_registered_package(
        storage,
        "models",
        "real-model-pkg",
        MODEL_DIR,
        DEMO_DIR / "comsre-holdout-v1.0.0-standard.zip",
    )
    data = copy_registered_package(
        storage,
        "data",
        "real-data-pkg",
        DATA_DIR,
        DEMO_DIR / "shenzhen-urban-grid-v1.2.0-standard.zip",
    )
    app = create_app(storage_root=storage, token=TOKEN)
    client = TestClient(app)
    return SimpleNamespace(storage=storage, model=model, data=data, app=app, client=client)


def _reference_rows() -> list[dict[str, str]]:
    with REFERENCE_CSV.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _luohu_grid_ids() -> list[str]:
    mapping_path = DATA_DIR / "mapping" / "grid_regions.csv"
    with mapping_path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            row["grid_id"]
            for row in csv.DictReader(handle)
            if row["region_label"] == "罗湖区"
        ]


def _payload(
    env: SimpleNamespace,
    *,
    tasks: Sequence[str] = ("population", "surface", "volume"),
    seed: int = 42,
    grid_ids: Sequence[str] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": "real-seed42-luohu",
        "runtime": {"type": "torchscript", "adapter": "comsre-tabular-v1", "api_version": "1.0"},
        "model_package_id": env.model.package_id,
        "data_package_id": env.data.package_id,
        "model_archive_sha256": env.model.sha256,
        "data_archive_sha256": env.data.sha256,
        "tasks": list(tasks),
        "seed": seed,
        "output_grid_ids": list(grid_ids if grid_ids is not None else _luohu_grid_ids()),
    }
    payload.update(overrides)
    return payload


def test_health_reports_the_real_runtime(real_env: SimpleNamespace) -> None:
    response = real_env.client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["storage_available"] is True
    assert body["adapters"] == [
        {"runtime_type": "torchscript", "adapter": "comsre-tabular-v1", "api_version": "1.0"}
    ]
    assert body["runtime_versions"]["torch"] == "2.9.1+cpu"
    assert body["runtime_versions"]["numpy"] == "1.26.4"
    assert body["runtime_versions"]["python"].startswith("3.12.")


def test_seed42_luohu_predictions_match_stage_one_reference(real_env: SimpleNamespace) -> None:
    grid_ids = _luohu_grid_ids()
    reference = _reference_rows()
    assert len(grid_ids) == 38
    assert len(reference) == 114
    assert grid_ids == list(dict.fromkeys(row["grid_id"] for row in reference))
    assert real_env.model.manifest["version"] == "1.0.0"
    assert real_env.data.manifest["version"] == "1.2.0"

    response = real_env.client.post("/v1/infer", json=_payload(real_env), headers=HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["run_id"] == "real-seed42-luohu"
    assert body["adapter"] == {
        "runtime_type": "torchscript",
        "adapter": "comsre-tabular-v1",
        "api_version": "1.0",
    }
    assert body["tasks"] == ["population", "surface", "volume"]
    assert body["seed"] == 42
    assert body["inputs"]["encoded_row_count"] == 853
    assert body["inputs"]["output_count"] == 114
    assert body["inputs"]["model_archive_sha256"] == real_env.model.sha256
    assert body["inputs"]["data_archive_sha256"] == real_env.data.sha256
    assert len(body["rows"]) == 114
    assert [row["task"] for row in body["rows"]] == ["population"] * 38 + ["surface"] * 38 + ["volume"] * 38
    assert [row["grid_id"] for row in body["rows"][:38]] == grid_ids

    actual = {(row["task"], row["grid_id"]): row for row in body["rows"]}
    max_difference = 0.0
    for expected in reference:
        key = (expected["task"], expected["grid_id"])
        row = actual[key]
        assert row["seed"] == 42
        for field in ("raw_prediction", "prediction"):
            wanted = float(expected[field])
            difference = abs(row[field] - wanted)
            max_difference = max(max_difference, difference)
            # The clean PyPI NumPy wheel uses a different BLAS from the
            # Anaconda environment used for the stage-one CSV, so float32
            # matrix products may differ by a few ULPs (relative ~5e-7).
            assert difference <= 0.01 + abs(wanted) * 1e-6, (
                expected["task"],
                expected["grid_id"],
                field,
                row[field],
                wanted,
            )
    assert max_difference <= 1.0


def test_predictions_do_not_depend_on_labels(real_env: SimpleNamespace) -> None:
    labels = real_env.data.bundle / "labels"
    hidden = real_env.data.bundle / "labels-hidden-for-test"
    assert labels.is_dir()
    before = real_env.client.post("/v1/infer", json=_payload(real_env), headers=HEADERS)
    assert before.status_code == 200, before.text

    labels.rename(hidden)
    try:
        assert not labels.exists()
        after = real_env.client.post(
            "/v1/infer",
            json=_payload(real_env, run_id="real-without-labels"),
            headers=HEADERS,
        )
    finally:
        hidden.rename(labels)

    assert after.status_code == 200, after.text
    assert after.json()["rows"] == before.json()["rows"]
    assert after.json()["inputs"]["encoded_row_count"] == 853


@pytest.mark.parametrize(
    "overrides",
    [
        {"seed": 99},
        {"tasks": ["population", "not-a-task"]},
        {"grid_ids": ["558", "not-a-grid"]},
    ],
)
def test_requests_outside_the_real_model_contract_are_rejected(
    real_env: SimpleNamespace, overrides: dict[str, Any]
) -> None:
    response = real_env.client.post("/v1/infer", json=_payload(real_env, **overrides), headers=HEADERS)
    assert response.status_code == 422
    assert response.json()["code"] == "COMSRE_CONTRACT_INVALID"


def test_wrong_archive_hash_is_rejected_before_running_the_model(real_env: SimpleNamespace) -> None:
    response = real_env.client.post(
        "/v1/infer",
        json=_payload(real_env, model_archive_sha256="0" * 64),
        headers=HEADERS,
    )
    assert response.status_code == 409
    assert response.json()["code"] == "ARCHIVE_HASH_MISMATCH"


def test_wrong_runtime_selection_is_rejected(real_env: SimpleNamespace) -> None:
    response = real_env.client.post(
        "/v1/infer",
        json=_payload(
            real_env,
            runtime={"type": "torchscript", "adapter": "another-adapter", "api_version": "1.0"},
        ),
        headers=HEADERS,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "UNSUPPORTED_RUNTIME"
