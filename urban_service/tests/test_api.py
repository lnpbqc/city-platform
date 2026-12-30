"""HTTP contract tests for the urban representation inference worker."""

from __future__ import annotations

import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
from typing import Any, Callable

import pytest
import torch
from fastapi.testclient import TestClient

from urban_service.adapters import AdapterRegistry
from urban_service.adapters.base import AdapterOutput, InferenceContext
from urban_service.api import create_app
from urban_service.tests.builders import (
    FAKE_RUNTIME,
    FakeAdapter,
    fake_data_manifest,
    fake_model_manifest,
    fake_rows,
    infer_payload,
    write_bundle,
)


TOKEN = "unit-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_env(
    tmp_path: Path,
    adapter: FakeAdapter | None = None,
    *,
    model_manifest: dict[str, Any] | None = None,
    data_manifest: dict[str, Any] | None = None,
    token: str = TOKEN,
) -> SimpleNamespace:
    storage = tmp_path / "representation"
    model = write_bundle(storage, "models", "model-pkg", model_manifest or fake_model_manifest())
    data = write_bundle(storage, "data", "data-pkg", data_manifest or fake_data_manifest())
    adapter = adapter or FakeAdapter()
    app = create_app(storage_root=storage, registry=AdapterRegistry([adapter]), token=token)
    client = TestClient(app)
    env = SimpleNamespace(
        storage=storage,
        model=model,
        data=data,
        adapter=adapter,
        app=app,
        client=client,
        headers=AUTH,
    )
    env.payload = lambda **overrides: infer_payload(model, data, **overrides)
    return env


def test_health_is_public_and_reports_adapter_and_runtime(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    response = env.client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["ready"] is True
    assert body["service_version"] == "0.1.0"
    assert body["api_version"] == "1.0"
    assert body["storage_available"] is True
    assert body["adapters"] == [
        {"runtime_type": "fake-runtime", "adapter": "fake-adapter-v1", "api_version": "1.0"}
    ]
    assert body["runtime_versions"] == {
        "service_version": "0.1.0",
        "python": body["runtime_versions"]["python"],
        "torch": torch.__version__,
        "numpy": "1.26.4",
    }


def test_health_reports_unavailable_storage(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    app = create_app(storage_root=tmp_path / "missing", registry=AdapterRegistry([adapter]), token="")
    client = TestClient(app)

    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["ready"] is False
    assert response.json()["storage_available"] is False
    assert response.json()["adapters"][0]["adapter"] == "fake-adapter-v1"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": TOKEN},
        {"Authorization": "Basic dW5pdC10ZXN0LXRva2Vu"},
    ],
)
def test_infer_rejects_missing_or_invalid_bearer_token(tmp_path: Path, headers: dict[str, str]) -> None:
    env = make_env(tmp_path)
    response = env.client.post("/v1/infer", json=env.payload(), headers=headers)

    assert response.status_code == 401
    assert response.json() == {
        "code": "UNAUTHORIZED",
        "message": "缺少或无效的 Bearer 令牌",
        "details": {},
    }
    assert env.adapter.calls == []


def test_authentication_runs_before_body_validation(tmp_path: Path) -> None:
    env = make_env(tmp_path)

    anonymous = env.client.post("/v1/infer", content=b"{broken", headers={"Content-Type": "application/json"})
    assert anonymous.status_code == 401
    assert anonymous.json()["code"] == "UNAUTHORIZED"

    authenticated = env.client.post("/v1/infer", content=b"{broken", headers={**AUTH, "Content-Type": "application/json"})
    assert authenticated.status_code == 422
    assert authenticated.json()["code"] == "INVALID_REQUEST"


def test_token_can_be_disabled_explicitly_for_local_development(tmp_path: Path) -> None:
    env = make_env(tmp_path, token="")
    response = env.client.post("/v1/infer", json=env.payload())
    assert response.status_code == 200


def test_infer_returns_ordered_rows_and_passes_full_context(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    response = env.client.post(
        "/v1/infer",
        json=env.payload(run_id="run-xyz", tasks=["beta", "alpha"], output_grid_ids=["g2", "g1"]),
        headers=AUTH,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == "run-xyz"
    assert body["adapter"] == {
        "runtime_type": "fake-runtime",
        "adapter": "fake-adapter-v1",
        "api_version": "1.0",
    }
    assert body["tasks"] == ["beta", "alpha"]
    assert body["seed"] == 7
    assert body["inputs"] == {
        "model_package_id": "model-pkg",
        "data_package_id": "data-pkg",
        "model_archive_sha256": env.model.sha256,
        "data_archive_sha256": env.data.sha256,
        "encoded_row_count": 2,
        "output_count": 4,
    }
    assert body["rows"] == [
        {"grid_id": "g2", "task": "beta", "seed": 7, "raw_prediction": 0.5, "prediction": 1.0},
        {"grid_id": "g1", "task": "beta", "seed": 7, "raw_prediction": 1.5, "prediction": 3.0},
        {"grid_id": "g2", "task": "alpha", "seed": 7, "raw_prediction": 100.5, "prediction": 201.0},
        {"grid_id": "g1", "task": "alpha", "seed": 7, "raw_prediction": 101.5, "prediction": 203.0},
    ]
    assert body["runtime_versions"]["service_version"] == "0.1.0"
    assert body["elapsed_ms"] >= 0

    assert len(env.adapter.calls) == 1
    context = env.adapter.calls[0]
    assert context.run_id == "run-xyz"
    assert context.model_bundle == env.model.bundle
    assert context.data_bundle == env.data.bundle
    assert context.model_manifest == env.model.manifest
    assert context.data_manifest == env.data.manifest
    assert list(context.tasks) == ["beta", "alpha"]
    assert context.seed == 7
    assert list(context.output_grid_ids) == ["g2", "g1"]


def test_adapter_rows_are_normalized_to_request_order(tmp_path: Path) -> None:
    adapter = FakeAdapter(
        build=lambda context: AdapterOutput(
            rows=list(reversed(fake_rows(context))),
            encoded_row_count=len(context.output_grid_ids),
        )
    )
    env = make_env(tmp_path, adapter)
    response = env.client.post(
        "/v1/infer",
        json=env.payload(tasks=["beta", "alpha"], output_grid_ids=["g2", "g1"]),
        headers=AUTH,
    )

    assert response.status_code == 200
    assert [(row["task"], row["grid_id"]) for row in response.json()["rows"]] == [
        ("beta", "g2"),
        ("beta", "g1"),
        ("alpha", "g2"),
        ("alpha", "g1"),
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"tasks": []},
        {"tasks": ["alpha", "alpha"]},
        {"tasks": ["bad task"]},
        {"output_grid_ids": []},
        {"output_grid_ids": ["g1", "g1"]},
        {"output_grid_ids": [" g1"]},
        {"output_grid_ids": ["x" * 129]},
        {"seed": -1},
        {"seed": 2_147_483_648},
        {"model_package_id": "../models"},
        {"data_package_id": "data pkg"},
        {"model_archive_sha256": "abc123"},
        {"data_archive_sha256": "A" * 64},
        {"runtime": {"type": "Fake", "adapter": "fake-adapter-v1", "api_version": "1.0"}},
        {"run_id": ""},
    ],
)
def test_invalid_requests_are_rejected_before_inference(tmp_path: Path, overrides: dict[str, Any]) -> None:
    env = make_env(tmp_path)
    response = env.client.post("/v1/infer", json=env.payload(**overrides), headers=AUTH)

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_REQUEST"
    assert env.adapter.calls == []


def test_unknown_runtime_is_rejected_with_supported_list(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    runtime = {**FAKE_RUNTIME, "adapter": "other-adapter"}
    response = env.client.post("/v1/infer", json=env.payload(runtime=runtime), headers=AUTH)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "UNSUPPORTED_RUNTIME"
    assert body["details"]["requested"] == {
        "runtime_type": "fake-runtime",
        "adapter": "other-adapter",
        "api_version": "1.0",
    }
    assert body["details"]["supported"] == [
        {"runtime_type": "fake-runtime", "adapter": "fake-adapter-v1", "api_version": "1.0"}
    ]
    assert env.adapter.calls == []


def test_model_runtime_mismatch_is_rejected(tmp_path: Path) -> None:
    declared = {**FAKE_RUNTIME, "adapter": "declared-adapter"}
    env = make_env(tmp_path, model_manifest=fake_model_manifest(declared))
    response = env.client.post("/v1/infer", json=env.payload(), headers=AUTH)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "MODEL_RUNTIME_MISMATCH"
    assert body["details"]["declared"]["adapter"] == "declared-adapter"
    assert body["details"]["requested"]["adapter"] == "fake-adapter-v1"
    assert env.adapter.calls == []


@pytest.mark.parametrize("field", ["model_archive_sha256", "data_archive_sha256"])
def test_archive_hash_mismatch_is_rejected(tmp_path: Path, field: str) -> None:
    env = make_env(tmp_path)
    response = env.client.post("/v1/infer", json=env.payload(**{field: "0" * 64}), headers=AUTH)

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "ARCHIVE_HASH_MISMATCH"
    assert body["details"]["expected"] == "0" * 64
    assert body["details"]["actual"] in {env.model.sha256, env.data.sha256}
    assert env.adapter.calls == []


@pytest.mark.parametrize(
    "field",
    ["model_package_id", "data_package_id"],
)
def test_missing_package_returns_404(tmp_path: Path, field: str) -> None:
    env = make_env(tmp_path)
    response = env.client.post("/v1/infer", json=env.payload(**{field: "missing-package"}), headers=AUTH)

    assert response.status_code == 404
    assert response.json()["code"] == "PACKAGE_NOT_FOUND"
    assert env.adapter.calls == []


def test_manifest_type_mismatch_is_rejected(tmp_path: Path) -> None:
    bad_manifest = fake_model_manifest()
    bad_manifest["package_type"] = "dataset"
    env = make_env(tmp_path, model_manifest=bad_manifest)
    response = env.client.post("/v1/infer", json=env.payload(), headers=AUTH)

    assert response.status_code == 422
    assert response.json()["code"] == "MANIFEST_TYPE_MISMATCH"
    assert env.adapter.calls == []


@pytest.mark.parametrize(
    "missing, code",
    [
        ("bundle", "PACKAGE_BUNDLE_MISSING"),
        ("archive", "PACKAGE_ARCHIVE_MISSING"),
        ("manifest", "PACKAGE_MANIFEST_MISSING"),
    ],
)
def test_incomplete_package_is_rejected(tmp_path: Path, missing: str, code: str) -> None:
    env = make_env(tmp_path)
    if missing == "bundle":
        shutil.rmtree(env.model.bundle)
    elif missing == "archive":
        env.data.archive.unlink()
    else:
        (env.model.bundle / "manifest.json").unlink()
    response = env.client.post("/v1/infer", json=env.payload(), headers=AUTH)

    assert response.status_code == 404
    assert response.json()["code"] == code
    assert env.adapter.calls == []


def test_missing_storage_root_returns_503(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    app = create_app(storage_root=tmp_path / "gone", registry=AdapterRegistry([FakeAdapter()]), token=TOKEN)
    client = TestClient(app)
    response = client.post("/v1/infer", json=env.payload(), headers=AUTH)

    assert response.status_code == 503
    assert response.json()["code"] == "STORAGE_UNAVAILABLE"


def test_openapi_exposes_only_health_and_infer(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    schema = env.client.get("/openapi.json").json()
    assert sorted(schema["paths"]) == ["/health", "/v1/infer"]


def test_unknown_routes_use_the_error_envelope(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    not_found = env.client.get("/does-not-exist")
    wrong_method = env.client.post("/health")

    assert not_found.status_code == 404
    assert not_found.json()["code"] == "NOT_FOUND"
    assert wrong_method.status_code == 405
    assert wrong_method.json()["code"] == "HTTP_ERROR"


def _drop_last_row(context: InferenceContext) -> AdapterOutput:
    return AdapterOutput(rows=fake_rows(context)[:-1], encoded_row_count=len(context.output_grid_ids))


def _duplicate_row(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    return AdapterOutput(rows=[*rows, dict(rows[0])], encoded_row_count=len(context.output_grid_ids))


def _unexpected_grid(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    extra = dict(rows[0])
    extra["grid_id"] = "not-requested"
    return AdapterOutput(rows=[*rows, extra], encoded_row_count=len(context.output_grid_ids))


def _wrong_seed(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    rows[0]["seed"] = context.seed + 1
    return AdapterOutput(rows=rows, encoded_row_count=len(context.output_grid_ids))


def _nan_prediction(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    rows[0]["raw_prediction"] = float("nan")
    return AdapterOutput(rows=rows, encoded_row_count=len(context.output_grid_ids))


def _infinite_prediction(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    rows[0]["prediction"] = float("inf")
    return AdapterOutput(rows=rows, encoded_row_count=len(context.output_grid_ids))


def _boolean_prediction(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    rows[0]["raw_prediction"] = True
    return AdapterOutput(rows=rows, encoded_row_count=len(context.output_grid_ids))


def _string_prediction(context: InferenceContext) -> AdapterOutput:
    rows = fake_rows(context)
    rows[0]["prediction"] = "1.0"
    return AdapterOutput(rows=rows, encoded_row_count=len(context.output_grid_ids))


def _non_object_row(context: InferenceContext) -> AdapterOutput:
    return AdapterOutput(rows=[*fake_rows(context), "row"], encoded_row_count=len(context.output_grid_ids))


def _zero_encoded_rows(context: InferenceContext) -> AdapterOutput:
    return AdapterOutput(rows=fake_rows(context), encoded_row_count=0)


def _too_few_encoded_rows(context: InferenceContext) -> AdapterOutput:
    return AdapterOutput(rows=fake_rows(context), encoded_row_count=len(context.output_grid_ids) - 1)


def _not_adapter_output(context: InferenceContext) -> Any:
    return {"rows": fake_rows(context), "encoded_row_count": 2}


def _explode(context: InferenceContext) -> AdapterOutput:
    raise RuntimeError("boom: internal detail")


@pytest.mark.parametrize(
    "build, code",
    [
        (_drop_last_row, "ADAPTER_OUTPUT_INVALID"),
        (_duplicate_row, "ADAPTER_OUTPUT_INVALID"),
        (_unexpected_grid, "ADAPTER_OUTPUT_INVALID"),
        (_wrong_seed, "ADAPTER_OUTPUT_INVALID"),
        (_nan_prediction, "ADAPTER_OUTPUT_INVALID"),
        (_infinite_prediction, "ADAPTER_OUTPUT_INVALID"),
        (_boolean_prediction, "ADAPTER_OUTPUT_INVALID"),
        (_string_prediction, "ADAPTER_OUTPUT_INVALID"),
        (_non_object_row, "ADAPTER_OUTPUT_INVALID"),
        (_zero_encoded_rows, "ADAPTER_OUTPUT_INVALID"),
        (_too_few_encoded_rows, "ADAPTER_OUTPUT_INVALID"),
        (_not_adapter_output, "ADAPTER_OUTPUT_INVALID"),
        (_explode, "INTERNAL_ERROR"),
    ],
    ids=lambda value: getattr(value, "__name__", value),
)
def test_adapter_output_is_validated(
    tmp_path: Path,
    build: Callable[[InferenceContext], Any],
    code: str,
) -> None:
    env = make_env(tmp_path, FakeAdapter(build=build))
    response = env.client.post("/v1/infer", json=env.payload(), headers=AUTH)

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == code
    assert "boom" not in json.dumps(body)


def test_missing_and_unexpected_row_counts_are_explained(tmp_path: Path) -> None:
    env = make_env(tmp_path, FakeAdapter(build=_drop_last_row))
    body = env.client.post("/v1/infer", json=env.payload(), headers=AUTH).json()
    assert body["details"]["expected"] == 4
    assert body["details"]["received"] == 3
    assert body["details"]["missing_count"] == 1

    env = make_env(tmp_path / "duplicate", FakeAdapter(build=_duplicate_row))
    body = env.client.post("/v1/infer", json=env.payload(), headers=AUTH).json()
    assert body["details"]["duplicate_count"] == 1

    env = make_env(tmp_path / "unexpected", FakeAdapter(build=_unexpected_grid))
    body = env.client.post("/v1/infer", json=env.payload(), headers=AUTH).json()
    assert body["details"]["unexpected_count"] == 1


def test_inference_requests_are_serialized(tmp_path: Path) -> None:
    started = Event()
    release = Event()
    state_lock = Lock()
    state = {"active": 0, "max_active": 0}

    def build(context: InferenceContext) -> AdapterOutput:
        with state_lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        started.set()
        try:
            if not release.wait(5):
                raise RuntimeError("test did not release first inference")
        finally:
            with state_lock:
                state["active"] -= 1
        return AdapterOutput(rows=fake_rows(context), encoded_row_count=len(context.output_grid_ids))

    env = make_env(tmp_path, FakeAdapter(build=build))

    def post() -> Any:
        return env.client.post("/v1/infer", json=env.payload(), headers=AUTH)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(post)
        try:
            assert started.wait(5), "first inference did not start"
            second = pool.submit(post)
            time.sleep(0.3)
            assert len(env.adapter.calls) == 1, "second request entered the adapter while the first was running"
        finally:
            release.set()
        first_response = first.result(timeout=10)
        second_response = second.result(timeout=10)

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert state["max_active"] == 1
    assert len(env.adapter.calls) == 2
