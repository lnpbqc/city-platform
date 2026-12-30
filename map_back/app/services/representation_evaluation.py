"""Holdout label loading and evaluation metrics for urban representation runs."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from app.services import representation_packages as packages


class EvaluationDataError(ValueError):
    pass


def _data_bundle(data: Any) -> Path:
    root = packages.REPRESENTATION_DIR.resolve()
    bundle = (packages.REPRESENTATION_DIR / data.storage_path / "bundle").resolve()
    if not bundle.is_relative_to(root) or not bundle.is_dir():
        raise EvaluationDataError("数据包存储文件缺失，无法读取评估标签")
    return bundle


def _id_order(data: Any, bundle: Path) -> list[str]:
    contract = (data.capabilities or {}).get("input_contract") or {}
    id_order = contract.get("id_order") or {}
    path = id_order.get("path")
    column = id_order.get("column")
    if id_order.get("format") != "csv" or not isinstance(path, str) or not isinstance(column, str):
        raise EvaluationDataError("数据包缺少可解析的 CSV id_order，无法对齐评估标签")
    try:
        rows = packages.read_bundle_csv(
            packages.bundle_file(bundle, path, "数据 id_order"),
            [column],
            "数据 id_order",
        )
    except ValueError as exc:
        raise EvaluationDataError(str(exc)) from exc
    ids = [(row.get(column) or "").strip() for row in rows]
    if not ids or any(not item for item in ids):
        raise EvaluationDataError("数据 id_order 中存在空实体标识")
    if len(set(ids)) != len(ids):
        raise EvaluationDataError("数据 id_order 中存在重复实体标识")
    return ids


def _label_values(path: Path, fmt: str, row_count: int, task: str) -> np.ndarray:
    if fmt == "npy":
        try:
            array = np.load(path, allow_pickle=False)
        except (OSError, ValueError, EOFError) as exc:
            raise EvaluationDataError(f"无法读取任务 {task} 的标签：{exc}") from exc
        if array.ndim < 1 or array.shape[0] != row_count or any(dim != 1 for dim in array.shape[1:]):
            raise EvaluationDataError(f"任务 {task} 的标签形状必须为长度 {row_count} 的向量")
        if not np.issubdtype(array.dtype, np.number):
            raise EvaluationDataError(f"任务 {task} 的标签必须是数值数组")
        values = array.reshape(row_count)
        if not np.isfinite(values).all():
            raise EvaluationDataError(f"任务 {task} 的标签包含 NaN 或无穷值")
        return values.astype(np.float64)
    if fmt == "csv":
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                header = next(reader, None)
                if not header:
                    raise EvaluationDataError(f"任务 {task} 的标签 CSV 缺少表头")
                rows = [row for row in reader if any(cell.strip() for cell in row)]
        except (OSError, UnicodeError, csv.Error) as exc:
            raise EvaluationDataError(f"无法读取任务 {task} 的标签 CSV：{exc}") from exc
        if len(rows) != row_count:
            raise EvaluationDataError(f"任务 {task} 的标签行数与数据行数不一致")
        values: list[float] = []
        for index, row in enumerate(rows, start=1):
            cells = [cell.strip() for cell in row if cell.strip()]
            if len(cells) != 1:
                raise EvaluationDataError(f"任务 {task} 的标签 CSV 第 {index} 行必须只有一个数值")
            try:
                value = float(cells[0])
            except ValueError as exc:
                raise EvaluationDataError(f"任务 {task} 的标签 CSV 第 {index} 行不是数值") from exc
            if not np.isfinite(value):
                raise EvaluationDataError(f"任务 {task} 的标签包含 NaN 或无穷值")
            values.append(value)
        return np.asarray(values, dtype=np.float64)
    raise EvaluationDataError(f"任务 {task} 的标签格式不受支持：{fmt or '未声明'}")


def load_holdout_references(
    data: Any,
    grid_ids: Sequence[str],
    tasks: Sequence[str],
) -> dict[str, np.ndarray]:
    """Load labels only for the resolved holdout grid order and requested tasks."""

    bundle = _data_bundle(data)
    id_order = _id_order(data, bundle)
    index = {grid_id: position for position, grid_id in enumerate(id_order)}
    if len(set(grid_ids)) != len(grid_ids):
        raise EvaluationDataError("留出网格列表存在重复")
    missing_grids = [grid_id for grid_id in grid_ids if grid_id not in index]
    if missing_grids:
        raise EvaluationDataError(f"留出网格不在数据 id_order 中：{', '.join(missing_grids[:5])}")
    labels = (data.manifest or {}).get("labels")
    label_tasks = labels.get("tasks") if isinstance(labels, dict) else None
    if not isinstance(label_tasks, dict):
        raise EvaluationDataError("数据包未声明可用标签，无法评估")

    row_count = len(id_order)
    indices = [index[grid_id] for grid_id in grid_ids]
    references: dict[str, np.ndarray] = {}
    for task in tasks:
        spec = label_tasks.get(task)
        if not isinstance(spec, dict) or not isinstance(spec.get("path"), str) or not spec["path"].strip():
            raise EvaluationDataError(f"任务 {task} 缺少标签声明，无法评估")
        fmt = str(spec.get("format") or Path(spec["path"]).suffix.lstrip(".")).lower()
        try:
            path = packages.bundle_file(bundle, spec["path"], f"任务 {task} 标签")
        except ValueError as exc:
            raise EvaluationDataError(str(exc)) from exc
        values = _label_values(path, fmt, row_count, task)
        references[task] = values[indices]
    return references


def evaluate_predictions(
    rows: Sequence[dict[str, Any]],
    references: dict[str, np.ndarray],
    tasks: Sequence[str],
    grid_ids: Sequence[str],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Attach reference/error columns and compute MAE, RMSE and R² per task."""

    keyed = {(row["task"], row["grid_id"]): row for row in rows}
    augmented: list[dict[str, Any]] = []
    metrics: dict[str, dict[str, Any]] = {}
    for task in tasks:
        reference = np.asarray(references[task], dtype=np.float64)
        if reference.shape != (len(grid_ids),):
            raise EvaluationDataError(f"任务 {task} 的留出标签数量与解析范围不一致")
        predictions: list[float] = []
        task_rows: list[dict[str, Any]] = []
        for index, grid_id in enumerate(grid_ids):
            row = keyed.get((task, grid_id))
            if row is None:
                raise EvaluationDataError(f"任务 {task} 缺少网格 {grid_id} 的预测值")
            prediction = float(row["prediction"])
            wanted = float(reference[index])
            if not np.isfinite(prediction) or not np.isfinite(wanted):
                raise EvaluationDataError(f"任务 {task} 的预测或标签包含非有限值")
            error = prediction - wanted
            predictions.append(prediction)
            task_rows.append(
                {
                    **row,
                    "reference": wanted,
                    "error": error,
                    "absolute_error": abs(error),
                }
            )
        predicted = np.asarray(predictions, dtype=np.float64)
        errors = predicted - reference
        mae = float(np.mean(np.abs(errors)))
        rmse = float(np.sqrt(np.mean(errors**2)))
        centered = reference - np.mean(reference)
        total = float(np.sum(centered**2))
        r2 = None if total == 0 else float(1.0 - float(np.sum(errors**2)) / total)
        metrics[task] = {"n": len(grid_ids), "mae": mae, "rmse": rmse, "r2": r2}
        augmented.extend(task_rows)
    return augmented, metrics
