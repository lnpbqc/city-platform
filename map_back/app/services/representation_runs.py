"""Durable execution of urban representation inference and evaluation runs."""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
from sqlalchemy import func, select

from app.cruds.transactions import reserve_writer
from app.database import SessionLocal
from app.errors import ApiProblem, logger
from app.models.representation import (
    RepresentationDataPackage,
    RepresentationModelPackage,
    RepresentationRun,
)
from app.services import representation_evaluation as evaluation
from app.services import representation_packages as packages
from app.services import representation_runtime as runtime


ACTIVE_STATUSES = ("queued", "running")
PREDICTION_COLUMNS = ["task", "grid_id", "seed", "raw_prediction", "prediction"]
EVALUATION_COLUMNS = ["reference", "error", "absolute_error"]


class RunExecutionError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _runs_root() -> Path:
    return packages.REPRESENTATION_DIR / "runs"


def run_directory(run_id: str) -> Path:
    root = _runs_root().resolve()
    target = (root / run_id).resolve()
    if not target.is_relative_to(root):
        raise ApiProblem(404, "REPRESENTATION_RUN_NOT_FOUND", "运行记录不存在")
    return target


def _remove_run_directory(run_id: str) -> None:
    try:
        root = _runs_root().resolve()
        target = (root / run_id).resolve()
        if target.is_relative_to(root) and target.exists():
            shutil.rmtree(target)
    except OSError:
        logger.exception("无法清理运行目录 %s", run_id)


def _model_ref(model: RepresentationModelPackage) -> dict[str, Any]:
    return {
        "package_id": model.id,
        "model_id": model.model_id,
        "name": model.display_name,
        "version": model.version,
        "archive_sha256": model.archive_sha256,
    }


def _data_ref(data: RepresentationDataPackage) -> dict[str, Any]:
    return {
        "package_id": data.id,
        "dataset_id": data.dataset_id,
        "name": data.display_name,
        "version": data.version,
        "archive_sha256": data.archive_sha256,
    }


def _active_model(session: Any, package_id: str) -> RepresentationModelPackage:
    model = session.get(RepresentationModelPackage, package_id)
    if model is None or model.deleted_at is not None:
        raise ApiProblem(404, "REPRESENTATION_PACKAGE_NOT_FOUND", "模型包不存在")
    return model


def _active_data(session: Any, package_id: str) -> RepresentationDataPackage:
    data = session.get(RepresentationDataPackage, package_id)
    if data is None or data.deleted_at is not None:
        raise ApiProblem(404, "REPRESENTATION_PACKAGE_NOT_FOUND", "数据包不存在")
    return data


def _snapshot_scope(snapshot: dict[str, Any]) -> dict[str, Any]:
    scope = snapshot.get("scope")
    return scope if isinstance(scope, dict) else {}


def get_run(session: Any, run_id: str) -> RepresentationRun:
    run = session.get(RepresentationRun, run_id)
    if run is None:
        raise ApiProblem(404, "REPRESENTATION_RUN_NOT_FOUND", "运行记录不存在")
    return run


def run_document(run: RepresentationRun, *, detail: bool = False) -> dict[str, Any]:
    snapshot = run.input_snapshot if isinstance(run.input_snapshot, dict) else {}
    result = run.result if isinstance(run.result, dict) else None
    scope = _snapshot_scope(snapshot)
    grid_ids = scope.get("grid_ids") if isinstance(scope.get("grid_ids"), list) else []
    document: dict[str, Any] = {
        "id": run.id,
        "mode": run.mode,
        "status": run.status,
        "scope": run.scope,
        "seed": run.seed,
        "tasks": run.tasks or [],
        "model": snapshot.get("model"),
        "data": snapshot.get("data"),
        "grid_count": len(grid_ids),
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "metrics": result.get("metrics") if result else None,
        "error": run.error,
    }
    if run.status == "succeeded":
        document["predictions_url"] = f"/api/urban-representation/runs/{run.id}/predictions"
    if detail:
        document["input_snapshot"] = snapshot
        document["result"] = result
    return document


def list_runs(session: Any, limit: int = 30) -> dict[str, Any]:
    total = session.scalar(select(func.count()).select_from(RepresentationRun)) or 0
    rows = session.scalars(
        select(RepresentationRun).order_by(RepresentationRun.created_at.desc(), RepresentationRun.id).limit(limit)
    )
    return {"items": [run_document(run) for run in rows], "total": int(total)}


def create_run(session: Any, model_package_id: str, data_package_id: str, mode: str) -> str:
    if mode not in ("infer", "evaluate"):
        raise ApiProblem(422, "REPRESENTATION_RUN_MODE_INVALID", "运行模式必须为 infer 或 evaluate")
    model = _active_model(session, model_package_id)
    data = _active_data(session, data_package_id)
    report = packages.get_compatibility(session, model_package_id, data_package_id)
    if not report.get("compatible"):
        raise ApiProblem(
            409,
            "REPRESENTATION_RUN_NOT_COMPATIBLE",
            "模型包与数据包契约不兼容，不能发起运行",
            {"reasons": report.get("reasons") or []},
        )
    holdout = report.get("holdout") or {}
    if not holdout.get("resolved"):
        raise ApiProblem(
            422,
            "REPRESENTATION_RUN_SCOPE_UNAVAILABLE",
            "无法解析机读留出范围，不能发起运行",
            {"error": holdout.get("error") or "留出范围未解析"},
        )
    grid_ids = holdout.get("grid_ids")
    if not isinstance(grid_ids, list) or not grid_ids or any(not isinstance(item, str) or not item for item in grid_ids):
        raise ApiProblem(422, "REPRESENTATION_RUN_SCOPE_UNAVAILABLE", "留出范围为空或格式无效，不能发起运行")
    protocol = report.get("protocol") or {}
    seed = protocol.get("default_seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ApiProblem(422, "REPRESENTATION_RUN_SCOPE_UNAVAILABLE", "模型协议缺少有效的默认 seed，不能发起运行")
    tasks = list(model.capabilities.get("task_ids") or [])
    if not tasks:
        raise ApiProblem(422, "REPRESENTATION_RUN_SCOPE_UNAVAILABLE", "模型包未声明任务，不能发起运行")

    if mode == "evaluate":
        if not report.get("all_model_tasks_labelled"):
            label_tasks = set(data.capabilities.get("label_tasks") or [])
            missing_tasks = [task for task in tasks if task not in label_tasks]
            raise ApiProblem(
                422,
                "REPRESENTATION_EVALUATION_UNAVAILABLE",
                "数据包缺少部分模型任务的标签，不能评估",
                {"missing_tasks": missing_tasks, "tasks": tasks},
            )
        try:
            evaluation.load_holdout_references(data, grid_ids, tasks)
        except evaluation.EvaluationDataError as failure:
            raise ApiProblem(
                422,
                "REPRESENTATION_EVALUATION_UNAVAILABLE",
                f"评估标签不可用：{failure}",
                {"error": str(failure)},
            ) from failure

    runtime_status = report.get("runtime") or {}
    if not runtime_status.get("available"):
        code = (
            "REPRESENTATION_RUNTIME_UNSUPPORTED"
            if runtime_status.get("code") == "unsupported_runtime"
            else "REPRESENTATION_RUNTIME_UNAVAILABLE"
        )
        raise ApiProblem(
            503,
            code,
            runtime_status.get("message") or "推理运行时不可用",
            {"runtime": runtime_status},
        )

    runtime_type, adapter, api_version = runtime.model_runtime_selector(model)
    scope_name = holdout.get("name") or "holdout"
    snapshot = {
        "model": _model_ref(model),
        "data": _data_ref(data),
        "runtime": {"type": runtime_type, "adapter": adapter, "api_version": api_version},
        "mode": mode,
        "tasks": tasks,
        "seed": seed,
        "scope": {
            "type": "holdout",
            "name": scope_name,
            "expected_count": holdout.get("expected_count"),
            "count": len(grid_ids),
            "grid_ids": list(grid_ids),
            "selector": holdout.get("selector"),
        },
        "worker": {
            "service_version": runtime_status.get("service_version"),
            "runtime_versions": runtime_status.get("runtime_versions") or {},
        },
    }
    run = RepresentationRun(
        id=str(uuid.uuid4()),
        model_package_id=model.id,
        data_package_id=data.id,
        mode=mode,
        scope=str(scope_name)[:120],
        seed=seed,
        tasks=tasks,
        status="queued",
        input_snapshot=snapshot,
    )
    reserve_writer(session)
    session.add(run)
    session.commit()
    run_id = run.id
    representation_queue.wake.set()
    return run_id


def _worker_payload(run_id: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    model = snapshot.get("model") or {}
    data = snapshot.get("data") or {}
    scope = _snapshot_scope(snapshot)
    return {
        "run_id": run_id,
        "runtime": snapshot.get("runtime"),
        "model_package_id": model.get("package_id"),
        "data_package_id": data.get("package_id"),
        "model_archive_sha256": model.get("archive_sha256"),
        "data_archive_sha256": data.get("archive_sha256"),
        "tasks": snapshot.get("tasks"),
        "seed": snapshot.get("seed"),
        "output_grid_ids": scope.get("grid_ids"),
    }


def _invalid_response(message: str, details: dict[str, Any] | None = None) -> None:
    raise RunExecutionError("REPRESENTATION_WORKER_RESPONSE_INVALID", message, details)


def _finite(value: Any, field: str, pair: tuple[str, str]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _invalid_response("推理服务返回了非有限的预测值", {"task": pair[0], "grid_id": pair[1], "field": field})
    return float(value)


def validate_worker_response(payload: dict[str, Any], response: Any) -> dict[str, Any]:
    if not isinstance(response, dict):
        _invalid_response("推理服务响应必须是对象")
    if response.get("run_id") != payload.get("run_id"):
        _invalid_response("推理服务响应的 run_id 与请求不一致")
    expected_runtime = payload.get("runtime") or {}
    expected_adapter = {
        "runtime_type": expected_runtime.get("type"),
        "adapter": expected_runtime.get("adapter"),
        "api_version": expected_runtime.get("api_version"),
    }
    if response.get("adapter") != expected_adapter:
        _invalid_response("推理服务响应的适配器与请求不一致", {"expected": expected_adapter, "actual": response.get("adapter")})
    tasks = payload.get("tasks")
    grid_ids = payload.get("output_grid_ids")
    seed = payload.get("seed")
    if not isinstance(tasks, list) or not isinstance(grid_ids, list) or not tasks or not grid_ids:
        _invalid_response("请求的任务或输出网格无效")
    if response.get("tasks") != tasks:
        _invalid_response("推理服务响应的任务列表与请求不一致")
    if response.get("seed") != seed:
        _invalid_response("推理服务响应的 seed 与请求不一致")
    inputs = response.get("inputs")
    if not isinstance(inputs, dict):
        _invalid_response("推理服务响应缺少 inputs")
    for field in ("model_package_id", "data_package_id", "model_archive_sha256", "data_archive_sha256"):
        if inputs.get(field) != payload.get(field):
            _invalid_response("推理服务响应的输入包或归档哈希与请求不一致", {"field": field})
    encoded = inputs.get("encoded_row_count")
    if isinstance(encoded, bool) or not isinstance(encoded, int) or encoded <= 0:
        _invalid_response("推理服务响应的 encoded_row_count 无效")
    if encoded < len(grid_ids):
        _invalid_response("推理服务编码行数少于请求输出网格数")
    expected_pairs = [(task, grid_id) for task in tasks for grid_id in grid_ids]
    if inputs.get("output_count") != len(expected_pairs):
        _invalid_response("推理服务响应的 output_count 与请求不一致")
    raw_rows = response.get("rows")
    if not isinstance(raw_rows, list):
        _invalid_response("推理服务响应 rows 必须是数组")
    positions = {pair: index for index, pair in enumerate(expected_pairs)}
    ordered: list[dict[str, Any] | None] = [None] * len(expected_pairs)
    seen: set[tuple[str, str]] = set()
    duplicates = 0
    unexpected = 0
    for entry in raw_rows:
        if not isinstance(entry, dict):
            _invalid_response("推理服务响应 rows 的每一项必须是对象")
        task = entry.get("task")
        grid_id = entry.get("grid_id")
        if not isinstance(task, str) or not isinstance(grid_id, str):
            unexpected += 1
            continue
        pair = (task, grid_id)
        if pair not in positions:
            unexpected += 1
            continue
        if pair in seen:
            duplicates += 1
            continue
        row_seed = entry.get("seed")
        if isinstance(row_seed, bool) or row_seed != seed:
            _invalid_response("推理服务响应行的 seed 与请求不一致", {"task": task, "grid_id": grid_id})
        raw_prediction = _finite(entry.get("raw_prediction"), "raw_prediction", pair)
        prediction = _finite(entry.get("prediction"), "prediction", pair)
        ordered[positions[pair]] = {
            "task": task,
            "grid_id": grid_id,
            "seed": seed,
            "raw_prediction": raw_prediction,
            "prediction": prediction,
        }
        seen.add(pair)
    missing = [pair for pair in expected_pairs if pair not in seen]
    if missing or duplicates or unexpected:
        _invalid_response(
            "推理服务返回的任务/网格组合与请求不一致",
            {
                "expected": len(expected_pairs),
                "received": len(raw_rows),
                "missing_count": len(missing),
                "duplicate_count": duplicates,
                "unexpected_count": unexpected,
            },
        )
    rows = [row for row in ordered if row is not None]
    if len(rows) != len(expected_pairs):
        _invalid_response("推理服务返回的预测行不完整")
    runtime_versions = response.get("runtime_versions")
    if not isinstance(runtime_versions, dict):
        _invalid_response("推理服务响应缺少 runtime_versions")
    elapsed = response.get("elapsed_ms")
    elapsed_ms = None
    if elapsed is not None:
        if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or not math.isfinite(float(elapsed)) or elapsed < 0:
            _invalid_response("推理服务响应的 elapsed_ms 无效")
        elapsed_ms = float(elapsed)
    return {
        "rows": rows,
        "adapter": response.get("adapter"),
        "encoded_row_count": encoded,
        "runtime_versions": runtime_versions,
        "elapsed_ms": elapsed_ms,
    }


def _write_result_files(
    run_id: str,
    snapshot: dict[str, Any],
    payload: dict[str, Any],
    validated: dict[str, Any],
    rows: list[dict[str, Any]],
    metrics: dict[str, Any] | None,
) -> dict[str, Any]:
    directory = run_directory(run_id)
    directory.mkdir(parents=True, exist_ok=True)
    columns = sorted(PREDICTION_COLUMNS + (EVALUATION_COLUMNS if metrics is not None else []), key=(
        PREDICTION_COLUMNS + EVALUATION_COLUMNS
    ).index)
    csv_path = directory / "predictions.csv"
    temp_csv = directory / "predictions.csv.tmp"
    with temp_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row[key] for key in columns})
    temp_csv.replace(csv_path)

    grid_ids = payload.get("output_grid_ids") or []
    snapshot_scope = _snapshot_scope(snapshot)
    result = {
        "schema_version": "1.0",
        "run_id": run_id,
        "mode": snapshot.get("mode"),
        "completed_at": _iso(_now()),
        "model": snapshot.get("model"),
        "data": snapshot.get("data"),
        "tasks": payload.get("tasks") or [],
        "seed": payload.get("seed"),
        "scope": {
            "type": snapshot_scope.get("type") or "holdout",
            "name": snapshot_scope.get("name"),
            "n": len(grid_ids),
        },
        "counts": {
            "encoded_rows": validated["encoded_row_count"],
            "prediction_rows": len(rows),
            "grids": len(grid_ids),
        },
        "metrics": metrics,
        "files": {
            "predictions": {
                "name": csv_path.name,
                "sha256": _sha256_file(csv_path),
                "rows": len(rows),
                "columns": columns,
            }
        },
        "runtime": {
            "adapter": validated.get("adapter"),
            "versions": validated["runtime_versions"],
            "worker_elapsed_ms": validated["elapsed_ms"],
        },
    }
    temp_json = directory / "result.json.tmp"
    temp_json.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp_json.replace(directory / "result.json")
    return result


def _mark_succeeded(run_id: str, result: dict[str, Any]) -> None:
    with SessionLocal() as session:
        reserve_writer(session)
        run = session.get(RepresentationRun, run_id)
        if run is None or run.status != "running":
            raise RunExecutionError("REPRESENTATION_RUN_STATE_CHANGED", "运行状态已变化，结果未写入")
        run.result = result
        run.status = "succeeded"
        run.error = None
        run.finished_at = _now()
        session.commit()


def _fail_run(run_id: str, code: str, message: str, details: dict[str, Any] | None = None) -> None:
    try:
        with SessionLocal() as session:
            reserve_writer(session)
            run = session.get(RepresentationRun, run_id)
            if run is None or run.status not in ACTIVE_STATUSES:
                return
            run.status = "failed"
            run.error = {"code": code, "message": message, "details": details or {}}
            run.result = None
            run.finished_at = _now()
            session.commit()
    except Exception:
        logger.exception("无法记录运行失败状态 %s", run_id)


def execute_run(run_id: str) -> None:
    try:
        with SessionLocal() as session:
            run = session.get(RepresentationRun, run_id)
            if run is None or run.status != "running":
                return
            snapshot = copy.deepcopy(run.input_snapshot if isinstance(run.input_snapshot, dict) else {})
            data = session.get(RepresentationDataPackage, run.data_package_id)
            mode = run.mode
        if data is None or data.deleted_at is not None:
            raise RunExecutionError("REPRESENTATION_RUN_INPUT_MISSING", "运行引用的数据包不存在")
        payload = _worker_payload(run_id, snapshot)
        tasks = payload.get("tasks")
        grid_ids = payload.get("output_grid_ids")
        if not isinstance(tasks, list) or not tasks or not isinstance(grid_ids, list) or not grid_ids:
            raise RunExecutionError("REPRESENTATION_RUN_SNAPSHOT_INVALID", "运行输入快照缺少任务或输出网格")

        references = None
        if mode == "evaluate":
            try:
                references = evaluation.load_holdout_references(data, grid_ids, tasks)
            except evaluation.EvaluationDataError as failure:
                raise RunExecutionError(
                    "REPRESENTATION_EVALUATION_INPUT_INVALID",
                    f"评估标签不可用：{failure}",
                    {"error": str(failure)},
                ) from failure

        response = runtime.call_worker_infer(payload)
        validated = validate_worker_response(payload, response)
        rows = validated["rows"]
        metrics = None
        if mode == "evaluate":
            try:
                rows, metrics = evaluation.evaluate_predictions(rows, references or {}, tasks, grid_ids)
            except evaluation.EvaluationDataError as failure:
                raise RunExecutionError(
                    "REPRESENTATION_EVALUATION_FAILED",
                    f"评估计算失败：{failure}",
                    {"error": str(failure)},
                ) from failure
        result = _write_result_files(run_id, snapshot, payload, validated, rows, metrics)
        _mark_succeeded(run_id, result)
    except runtime.WorkerCallError as failure:
        _remove_run_directory(run_id)
        if failure.code in ("REPRESENTATION_WORKER_UNAVAILABLE", "REPRESENTATION_WORKER_TIMEOUT"):
            runtime.invalidate_runtime_cache()
        _fail_run(run_id, failure.code, failure.message, failure.details)
    except RunExecutionError as failure:
        _remove_run_directory(run_id)
        _fail_run(run_id, failure.code, failure.message, failure.details)
    except Exception:
        logger.exception("运行 %s 执行失败", run_id)
        _remove_run_directory(run_id)
        _fail_run(run_id, "REPRESENTATION_RUN_FAILED", "运行执行失败，请查看服务日志。")


def claim_next_run() -> str | None:
    with SessionLocal() as session:
        reserve_writer(session)
        run = session.scalar(
            select(RepresentationRun)
            .where(RepresentationRun.status == "queued")
            .order_by(RepresentationRun.created_at, RepresentationRun.id)
            .limit(1)
        )
        if run is None:
            session.rollback()
            return None
        run.status = "running"
        run.started_at = _now()
        run_id = run.id
        session.commit()
        return run_id


def recover_interrupted_runs() -> int:
    with SessionLocal() as session:
        reserve_writer(session)
        runs = list(
            session.scalars(
                select(RepresentationRun).where(RepresentationRun.status.in_(ACTIVE_STATUSES))
            )
        )
        run_ids = [run.id for run in runs]
        for run in runs:
            run.status = "failed"
            run.error = {
                "code": "REPRESENTATION_RUN_INTERRUPTED",
                "message": "后端服务重启导致运行中断，请重新发起运行。",
                "details": {},
            }
            run.result = None
            run.finished_at = _now()
        if runs:
            session.commit()
        else:
            session.rollback()
    for run_id in run_ids:
        _remove_run_directory(run_id)
    return len(run_ids)


def predictions_file(run: RepresentationRun) -> Path:
    if run.status != "succeeded":
        raise ApiProblem(409, "REPRESENTATION_RUN_NOT_READY", "运行尚未成功，暂无预测结果")
    path = run_directory(run.id) / "predictions.csv"
    if not path.is_file():
        raise ApiProblem(404, "REPRESENTATION_RUN_ARTIFACT_MISSING", "预测结果文件不存在")
    return path


def read_prediction_rows(run: RepresentationRun) -> dict[str, Any]:
    path = predictions_file(run)
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        rows: list[dict[str, Any]] = []
        for raw in reader:
            row: dict[str, Any] = {}
            for column in columns:
                value = raw.get(column)
                if column in {"task", "grid_id"}:
                    row[column] = value
                elif column == "seed":
                    row[column] = int(value) if value not in (None, "") else None
                else:
                    try:
                        row[column] = float(value) if value not in (None, "") else None
                    except (TypeError, ValueError):
                        row[column] = value
            rows.append(row)
    return {"run_id": run.id, "mode": run.mode, "columns": columns, "rows": rows}


def read_map_geojson(session: Any, run: RepresentationRun, task: str, display: str) -> dict[str, Any]:
    """Join a successful run's predictions with the registered grid geometry."""
    if display not in {"prediction", "error", "reference"}:
        raise ApiProblem(422, "REPRESENTATION_MAP_DISPLAY_INVALID", "地图显示类型无效")
    if run.status != "succeeded":
        raise ApiProblem(409, "REPRESENTATION_RUN_NOT_READY", "运行尚未成功，暂无地图结果")
    tasks = list(run.tasks or [])
    if task not in tasks:
        raise ApiProblem(422, "REPRESENTATION_MAP_TASK_INVALID", "任务不属于该运行")

    snapshot = run.input_snapshot if isinstance(run.input_snapshot, dict) else {}
    data_ref = snapshot.get("data") if isinstance(snapshot.get("data"), dict) else {}
    data_id = data_ref.get("package_id")
    data = session.get(RepresentationDataPackage, data_id) if isinstance(data_id, str) else None
    if data is None or data.deleted_at is not None:
        raise ApiProblem(404, "REPRESENTATION_DATA_PACKAGE_NOT_FOUND", "运行关联的数据包不存在")
    manifest = data.manifest if isinstance(data.manifest, dict) else {}
    files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    spatial = manifest.get("spatial") if isinstance(manifest.get("spatial"), dict) else {}
    data_contract = data.capabilities.get("input_contract") if isinstance(data.capabilities, dict) else {}
    entity = data_contract.get("entity") if isinstance(data_contract, dict) else {}
    id_field = spatial.get("id_field") or (entity.get("id_field") if isinstance(entity, dict) else None) or "grid_id"
    grid_relative = spatial.get("path") or files.get("grid")
    if not isinstance(grid_relative, str) or not grid_relative:
        raise ApiProblem(422, "REPRESENTATION_GRID_GEOMETRY_UNAVAILABLE", "数据包未声明网格几何文件")
    bundle = (packages.REPRESENTATION_DIR / data.storage_path / "bundle").resolve()
    if not bundle.is_dir():
        raise ApiProblem(404, "REPRESENTATION_DATA_PACKAGE_MISSING", "数据包文件已不存在")
    try:
        grid_path = packages.bundle_file(bundle, grid_relative, "网格几何")
        with grid_path.open("r", encoding="utf-8-sig") as handle:
            collection = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ApiProblem(422, "REPRESENTATION_GRID_GEOMETRY_INVALID", f"网格几何无法读取：{exc}") from exc
    if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection" or not isinstance(collection.get("features"), list):
        raise ApiProblem(422, "REPRESENTATION_GRID_GEOMETRY_INVALID", "网格几何必须是 GeoJSON FeatureCollection")

    rows = read_prediction_rows(run)["rows"]
    keyed = {
        (str(row.get("task")), str(row.get("grid_id"))): row
        for row in rows
        if isinstance(row, dict)
    }
    scope = snapshot.get("scope") if isinstance(snapshot.get("scope"), dict) else {}
    scoped_ids = {str(value) for value in scope.get("grid_ids", [])} if isinstance(scope.get("grid_ids"), list) else set()
    output: list[dict[str, Any]] = []

    def finite_number(raw: Any) -> float | None:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        number = float(raw)
        return number if math.isfinite(number) else None

    for feature in collection["features"]:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            properties = {}
            feature["properties"] = properties
        grid_id = properties.get(id_field)
        if grid_id is None:
            grid_id = properties.get("grid_id")
        if grid_id is None:
            grid_id = properties.get("region_id")
        grid_id = str(grid_id) if grid_id is not None else ""
        # 地图结果只展示本次运行的评价范围。运行快照中的 grid_ids
        # 来自模型协议的机读留出范围，避免把全市背景网格混入罗湖结果图层。
        if scoped_ids and grid_id not in scoped_ids:
            continue
        row = keyed.get((task, grid_id))
        prediction = finite_number(row.get("prediction")) if row else None
        reference = finite_number(row.get("reference")) if row else None
        error = finite_number(row.get("error")) if row else None
        value = {"prediction": prediction, "error": error, "reference": reference}[display]
        properties.update({
            "urban_display_layer": "error" if display == "error" else "result",
            "urban_value": value,
            "urban_prediction": prediction,
            "urban_reference": reference,
            "urban_error": error,
            "urban_selected": grid_id in scoped_ids,
            "urban_grid_id": grid_id,
            "urban_task": task,
        })
        output.append(feature)

    result: dict[str, Any] = {"type": "FeatureCollection", "features": output}
    if display == "error":
        errors = [
            float(feature["properties"]["urban_error"])
            for feature in output
            if feature["properties"].get("urban_error") is not None
        ]
        error_scale = float(np.quantile(np.asarray(errors, dtype=np.float64), 0.9)) if errors else 0.0
        for feature in output:
            error_value = feature["properties"].get("urban_error")
            if error_value is None:
                color_value = None
            elif error_scale <= 0:
                color_value = 0.0
            else:
                ratio = min(abs(float(error_value)) / error_scale, 1.0)
                color_value = math.copysign(math.sqrt(ratio), float(error_value))
            feature["properties"]["urban_color"] = color_value
        result["urban_scale"] = {
            "method": "p90_signed_sqrt",
            "task": task,
            "error_scale": error_scale,
            "count": len(errors),
            "stops": [
                {"position": -1.0, "error": -error_scale},
                {"position": -0.5, "error": -0.25 * error_scale},
                {"position": 0.0, "error": 0.0},
                {"position": 0.5, "error": 0.25 * error_scale},
                {"position": 1.0, "error": error_scale},
            ],
        }
    return result


class RepresentationRunQueue:
    def __init__(self):
        self.closed = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.closed.clear()
        recover_interrupted_runs()
        self.thread = threading.Thread(target=self.loop, name="city-representation-runs", daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.closed.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=130)

    def loop(self) -> None:
        while not self.closed.is_set():
            try:
                run_id = claim_next_run()
            except Exception:
                logger.exception("城市区域表征运行队列领取任务失败")
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            if run_id is None:
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            execute_run(run_id)


representation_queue = RepresentationRunQueue()
