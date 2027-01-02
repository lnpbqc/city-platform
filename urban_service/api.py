"""Local HTTP inference worker for registered urban representation packages.

The worker only executes trusted, platform-owned adapters. It never reads
labels, selects holdout rows, or calculates metrics; orchestration and
evaluation belong to ``map_back``.
"""

from __future__ import annotations

import hmac
import logging
import math
import os
import platform
import sys
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Any

import numpy as np
import torch
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .adapters import AdapterRegistry, default_registry
from .adapters.base import AdapterOutput, InferenceContext
from .contracts import (
    AdapterInfo,
    HealthResponse,
    InferRequest,
    InferResponse,
    InferenceInputs,
    PredictionRow,
    RuntimeVersions,
)
from .errors import WorkerError
from .storage import PackageLocation, resolve_package


logger = logging.getLogger("uvicorn.error.urban")
SERVICE_DIR = Path(__file__).resolve().parent
DEFAULT_STORAGE_ROOT = "../map_back/storage/representation"
API_VERSION = "1.0"

load_dotenv(SERVICE_DIR / ".env", encoding="utf-8-sig")


def runtime_versions() -> RuntimeVersions:
    return RuntimeVersions(
        service_version=__version__,
        python=platform.python_version(),
        torch=str(torch.__version__),
        numpy=str(np.__version__),
    )


def _resolve_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (SERVICE_DIR / path).resolve()
    return path


def _configured_storage_root() -> Path:
    raw = os.environ.get("URBAN_STORAGE_ROOT", "").strip()
    return _resolve_path(raw or DEFAULT_STORAGE_ROOT)


def _error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details or {}}


def _adapter_failure(message: str, details: dict[str, Any] | None = None) -> WorkerError:
    return WorkerError(500, "ADAPTER_OUTPUT_INVALID", message, details)


def _validate_model_runtime(manifest: dict[str, Any], request: InferRequest) -> None:
    runtime = manifest.get("runtime")
    if not isinstance(runtime, dict):
        raise WorkerError(422, "MODEL_RUNTIME_INVALID", "模型清单缺少有效的 runtime 声明")
    declared = {
        "type": runtime.get("type"),
        "adapter": runtime.get("adapter"),
        "api_version": runtime.get("api_version"),
    }
    requested = {
        "type": request.runtime.type,
        "adapter": request.runtime.adapter,
        "api_version": request.runtime.api_version,
    }
    if declared != requested:
        raise WorkerError(
            422,
            "MODEL_RUNTIME_MISMATCH",
            "请求的运行时与模型包声明不一致",
            {"declared": declared, "requested": requested},
        )


def _finite_number(value: Any, field: str, pair: tuple[str, str]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _adapter_failure(
            "适配器返回的预测值不是数值",
            {"task": pair[0], "grid_id": pair[1], "field": field},
        )
    number = float(value)
    if not math.isfinite(number):
        raise _adapter_failure(
            "适配器返回了 NaN 或无穷预测值",
            {"task": pair[0], "grid_id": pair[1], "field": field},
        )
    return number


def _validated_rows(
    output: AdapterOutput,
    tasks: list[str],
    grid_ids: list[str],
    seed: int,
) -> tuple[list[PredictionRow], int]:
    if not isinstance(output, AdapterOutput):
        raise _adapter_failure("适配器未返回 AdapterOutput")
    encoded_row_count = output.encoded_row_count
    if isinstance(encoded_row_count, bool) or not isinstance(encoded_row_count, int) or encoded_row_count <= 0:
        raise _adapter_failure("适配器返回的 encoded_row_count 必须是正整数")
    if encoded_row_count < len(grid_ids):
        raise _adapter_failure(
            "适配器编码的行数少于请求输出的网格数",
            {"encoded_row_count": encoded_row_count, "output_count": len(grid_ids)},
        )
    entries = output.rows
    if not isinstance(entries, list):
        raise _adapter_failure("适配器返回的 rows 必须是数组")

    expected_pairs = [(task, grid_id) for task in tasks for grid_id in grid_ids]
    positions = {pair: index for index, pair in enumerate(expected_pairs)}
    ordered: list[PredictionRow | None] = [None] * len(expected_pairs)
    seen: set[tuple[str, str]] = set()
    duplicates = 0
    unexpected = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise _adapter_failure("适配器返回的每一行都必须是对象")
        task = entry.get("task")
        grid_id = entry.get("grid_id")
        if not isinstance(task, str) or not isinstance(grid_id, str):
            unexpected += 1
            continue
        pair = (task, grid_id)
        if task not in tasks or grid_id not in grid_ids:
            unexpected += 1
            continue
        if pair in seen:
            duplicates += 1
            continue
        row_seed = entry.get("seed")
        if isinstance(row_seed, bool) or row_seed != seed:
            raise _adapter_failure(
                "适配器返回的行 seed 与请求不一致",
                {"task": task, "grid_id": grid_id, "expected": seed, "actual": row_seed},
            )
        raw_prediction = _finite_number(entry.get("raw_prediction"), "raw_prediction", pair)
        prediction = _finite_number(entry.get("prediction"), "prediction", pair)
        ordered[positions[pair]] = PredictionRow(
            grid_id=grid_id,
            task=task,
            seed=seed,
            raw_prediction=raw_prediction,
            prediction=prediction,
        )
        seen.add(pair)

    missing = [pair for pair in expected_pairs if pair not in seen]
    if missing or duplicates or unexpected:
        raise _adapter_failure(
            "适配器输出与请求的任务/网格组合不一致",
            {
                "expected": len(expected_pairs),
                "received": len(entries),
                "missing_count": len(missing),
                "duplicate_count": duplicates,
                "unexpected_count": unexpected,
                "missing_examples": [
                    {"task": task, "grid_id": grid_id} for task, grid_id in missing[:5]
                ],
            },
        )
    rows = [row for row in ordered if row is not None]
    if len(rows) != len(expected_pairs):
        raise _adapter_failure("适配器输出行数不完整", {"expected": len(expected_pairs), "actual": len(rows)})
    return rows, encoded_row_count


def create_app(
    storage_root: str | Path | None = None,
    registry: AdapterRegistry | None = None,
    token: str | None = None,
) -> FastAPI:
    root = _resolve_path(storage_root) if storage_root is not None else _configured_storage_root()
    adapter_registry = registry if registry is not None else default_registry()
    expected_token = os.environ.get("URBAN_SERVICE_TOKEN", "") if token is None else token
    inference_lock = Lock()

    app = FastAPI(
        title="城市区域表征推理 worker",
        version=__version__,
        description="执行已登记模型包的受信任适配器；不读取标签、不计算指标。",
    )
    app.state.storage_root = root
    app.state.registry = adapter_registry
    app.state.inference_lock = inference_lock

    def authorize(request: Request) -> bool:
        if not expected_token:
            return True
        provided = request.headers.get("authorization", "")
        expected = f"Bearer {expected_token}"
        return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))

    @app.middleware("http")
    async def guard_inference(request: Request, call_next):
        if request.url.path == "/v1/infer" and not authorize(request):
            return JSONResponse(
                status_code=401,
                content=_error_payload("UNAUTHORIZED", "缺少或无效的 Bearer 令牌"),
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)

    @app.exception_handler(WorkerError)
    async def worker_error_handler(_request: Request, failure: WorkerError) -> JSONResponse:
        return JSONResponse(
            status_code=failure.status_code,
            content=_error_payload(failure.code, failure.message, failure.details),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, failure: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "loc": [str(part) for part in error.get("loc", [])],
                "msg": str(error.get("msg", "")),
                "type": str(error.get("type", "")),
            }
            for error in failure.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_error_payload("INVALID_REQUEST", "请求参数校验失败", {"errors": errors[:20]}),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, failure: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if failure.status_code == 404 else "HTTP_ERROR"
        detail = failure.detail if isinstance(failure.detail, str) else "请求失败"
        return JSONResponse(
            status_code=failure.status_code,
            content=_error_payload(code, detail),
            headers=getattr(failure, "headers", None),
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, failure: Exception) -> JSONResponse:
        logger.exception("未捕获的 worker 错误 path=%s", request.url.path)
        return JSONResponse(
            status_code=500,
            content=_error_payload("INTERNAL_ERROR", "worker 内部错误"),
        )

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        storage_available = root.is_dir()
        adapters = adapter_registry.infos()
        return HealthResponse(
            ready=storage_available and bool(adapters),
            service_version=__version__,
            api_version=API_VERSION,
            adapters=adapters,
            runtime_versions=runtime_versions(),
            storage_available=storage_available,
        )

    @app.post("/v1/infer", response_model=InferResponse)
    def infer(payload: InferRequest) -> InferResponse:
        started = perf_counter()
        try:
            adapter = adapter_registry.resolve(payload.runtime)
            model = resolve_package(
                root,
                "models",
                payload.model_package_id,
                payload.model_archive_sha256,
            )
            data = resolve_package(
                root,
                "data",
                payload.data_package_id,
                payload.data_archive_sha256,
            )
            _validate_model_runtime(model.manifest, payload)
            context = InferenceContext(
                run_id=payload.run_id,
                model_bundle=model.bundle,
                data_bundle=data.bundle,
                model_manifest=model.manifest,
                data_manifest=data.manifest,
                tasks=list(payload.tasks),
                seed=payload.seed,
                output_grid_ids=list(payload.output_grid_ids),
            )
            with inference_lock:
                output = adapter.infer(context)
            rows, encoded_row_count = _validated_rows(
                output,
                list(payload.tasks),
                list(payload.output_grid_ids),
                payload.seed,
            )
            elapsed_ms = round((perf_counter() - started) * 1000.0, 3)
            response = InferResponse(
                run_id=payload.run_id,
                adapter=AdapterInfo(
                    runtime_type=adapter.key.runtime_type,
                    adapter=adapter.key.adapter,
                    api_version=adapter.key.api_version,
                ),
                tasks=list(payload.tasks),
                seed=payload.seed,
                inputs=InferenceInputs(
                    model_package_id=model.package_id,
                    data_package_id=data.package_id,
                    model_archive_sha256=model.archive_sha256,
                    data_archive_sha256=data.archive_sha256,
                    encoded_row_count=encoded_row_count,
                    output_count=len(rows),
                ),
                runtime_versions=runtime_versions(),
                rows=rows,
                elapsed_ms=elapsed_ms,
            )
            logger.info(
                "推理完成 run_id=%s adapter=%s/%s/%s model=%s data=%s seed=%s tasks=%d grids=%d encoded_rows=%d rows=%d elapsed_ms=%.1f",
                payload.run_id,
                adapter.key.runtime_type,
                adapter.key.adapter,
                adapter.key.api_version,
                model.package_id,
                data.package_id,
                payload.seed,
                len(payload.tasks),
                len(payload.output_grid_ids),
                encoded_row_count,
                len(rows),
                elapsed_ms,
            )
            return response
        except WorkerError as failure:
            logger.warning(
                "推理被拒绝 run_id=%s model=%s data=%s code=%s status=%d",
                payload.run_id,
                payload.model_package_id,
                payload.data_package_id,
                failure.code,
                failure.status_code,
            )
            raise
        except Exception:
            logger.exception("推理执行异常 run_id=%s", payload.run_id)
            raise WorkerError(500, "INTERNAL_ERROR", "worker 内部错误") from None

    return app


app = create_app()
