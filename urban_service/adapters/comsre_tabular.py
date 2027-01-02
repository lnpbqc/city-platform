"""Trusted inference adapter for ComSRE packages exported in the standard format.

This adapter only computes predictions. It never reads labels, selects holdout
rows, or calculates metrics; those responsibilities stay in the platform
orchestrator.
"""

from __future__ import annotations

import csv
import io
import math
from pathlib import Path
from typing import Any

import numpy as np
import torch

from ..errors import WorkerError
from ..storage import load_json_file, package_file
from .base import Adapter, AdapterKey, AdapterOutput, InferenceContext


SCHEMA_ID = "shenzhen-grid-comsre-v1"
FEATURE_NAMES = (
    "poi",
    "source_matrix_norm",
    "source_sum",
    "destina_matrix_norm",
    "destina_sum",
)


def _invalid(message: str, details: dict[str, Any] | None = None) -> None:
    raise WorkerError(422, "COMSRE_CONTRACT_INVALID", message, details)


def _require_mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _invalid(f"{field} 必须是对象")
    return value


def _require_nonempty_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _invalid(f"{field} 必须是非空字符串")
    return value.strip()


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _invalid(f"{field} 必须是正整数")
    return value


class ComsreTabularAdapter(Adapter):
    key = AdapterKey("torchscript", "comsre-tabular-v1", "1.0")

    def infer(self, context: InferenceContext) -> AdapterOutput:
        model_manifest = context.model_manifest
        data_manifest = context.data_manifest
        tasks = self._requested_tasks(model_manifest, context.tasks)
        model_contract = _require_mapping(model_manifest.get("input_contract"), "模型清单 input_contract")
        data_contract = _require_mapping(data_manifest.get("input_contract"), "数据清单 input_contract")
        id_field = self._validate_contracts(model_contract, data_contract, model_manifest, data_manifest)

        mapping = self._load_mapping(context.data_bundle, data_contract, id_field)
        row_count = len(mapping)
        data_row_count = _positive_int(data_contract.get("row_count"), "数据 input_contract.row_count")
        declared_model_rows = model_contract.get("row_count")
        if row_count != data_row_count:
            _invalid(
                "id_order 行数与数据清单 row_count 不一致",
                {"id_order_rows": row_count, "declared_row_count": data_row_count},
            )
        if declared_model_rows is not None and _positive_int(declared_model_rows, "模型 input_contract.row_count") != row_count:
            _invalid(
                "数据行数与模型 input_contract.row_count 不一致",
                {"data_rows": row_count, "model_requires": declared_model_rows},
            )

        specs = self._feature_specs(data_contract)
        arrays = {
            name: self._load_feature(context.data_bundle, specs, name, row_count)
            for name in FEATURE_NAMES
        }
        poi, source, destina = self._build_views(arrays, row_count)

        runtime = _require_mapping(model_manifest.get("runtime"), "模型清单 runtime")
        artifacts = _require_mapping(runtime.get("artifacts"), "模型 runtime.artifacts")
        config = _require_mapping(runtime.get("config"), "模型 runtime.config")
        seeds = self._seeds(config)
        seed = context.seed
        if seed not in seeds:
            _invalid("请求的 seed 不在模型包声明的种子范围内", {"seed": seed, "available": seeds})

        heads = self._load_heads(context.model_bundle, artifacts)
        clip_min = self._clip_minimum(context.model_bundle, config)
        coefficient, intercept, embedding_dim = self._select_heads(heads, tasks, seeds, seed, config)
        encoder = self._load_encoder(context.model_bundle, artifacts, seed)
        embedding = self._encode(encoder, poi, source, destina, row_count, embedding_dim)

        unknown = [grid_id for grid_id in context.output_grid_ids if grid_id not in mapping]
        if unknown:
            _invalid(
                "请求输出的网格 ID 不在数据包中",
                {"missing": unknown[:10], "missing_count": len(unknown)},
            )
        index_by_id = {grid_id: index for index, grid_id in enumerate(mapping)}
        rows: list[dict[str, Any]] = []
        for task in tasks:
            raw = embedding @ coefficient[task] + intercept[task]
            clipped = np.maximum(raw, clip_min)
            if raw.shape != (row_count,) or not np.isfinite(raw).all() or not np.isfinite(clipped).all():
                raise WorkerError(422, "COMSRE_INFERENCE_FAILED", "模型输出不是有限的一维预测值", {"task": task})
            for grid_id in context.output_grid_ids:
                index = index_by_id[grid_id]
                rows.append(
                    {
                        "grid_id": grid_id,
                        "task": task,
                        "seed": seed,
                        "raw_prediction": float(raw[index]),
                        "prediction": float(clipped[index]),
                    }
                )
        return AdapterOutput(
            rows=rows,
            encoded_row_count=row_count,
            details={"embedding_dim": embedding_dim, "task_count": len(tasks)},
        )

    def _requested_tasks(self, model_manifest: dict[str, Any], requested: Any) -> list[str]:
        raw_tasks = model_manifest.get("tasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            _invalid("模型清单 tasks 必须是非空数组")
        declared: list[str] = []
        for item in raw_tasks:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
                _invalid("模型清单 tasks 每个任务都需要非空 id")
            declared.append(item["id"].strip())
        if not isinstance(requested, (list, tuple)) or not requested:
            _invalid("tasks 必须是非空数组")
        tasks = list(requested)
        if len(set(tasks)) != len(tasks):
            _invalid("tasks 不能包含重复任务")
        unknown = [task for task in tasks if task not in declared]
        if unknown:
            _invalid("请求包含模型未声明的任务", {"unknown": unknown, "declared": declared})
        return tasks

    def _validate_contracts(
        self,
        model_contract: dict[str, Any],
        data_contract: dict[str, Any],
        model_manifest: dict[str, Any],
        data_manifest: dict[str, Any],
    ) -> str:
        if model_manifest.get("package_type") != "model":
            _invalid("模型包 manifest.package_type 必须为 model")
        if data_manifest.get("package_type") != "dataset":
            _invalid("数据包 manifest.package_type 必须为 dataset")
        model_schema = _require_nonempty_text(model_contract.get("schema_id"), "模型 input_contract.schema_id")
        data_schema = _require_nonempty_text(data_contract.get("schema_id"), "数据 input_contract.schema_id")
        if model_schema != SCHEMA_ID:
            _invalid(f"comsre-tabular-v1 仅支持 schema {SCHEMA_ID}", {"model_schema": model_schema})
        if data_schema != model_schema:
            _invalid("模型与数据的输入 schema 不一致", {"model": model_schema, "data": data_schema})
        model_entity = _require_mapping(model_contract.get("entity"), "模型 input_contract.entity")
        data_entity = _require_mapping(data_contract.get("entity"), "数据 input_contract.entity")
        if model_entity.get("type") != data_entity.get("type") or model_entity.get("id_field") != data_entity.get("id_field"):
            _invalid(
                "模型与数据的实体类型或标识字段不一致",
                {"model": model_entity, "data": data_entity},
            )
        id_field = _require_nonempty_text(model_entity.get("id_field"), "模型 input_contract.entity.id_field")
        required = model_contract.get("required_features", [])
        if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
            _invalid("模型 input_contract.required_features 必须是字符串数组")
        missing_required = [name for name in FEATURE_NAMES if name not in required]
        if missing_required:
            _invalid("模型的 required_features 缺少 ComSRE 适配器所需特征", {"missing": missing_required})
        return id_field

    def _load_mapping(self, data_bundle: Path, data_contract: dict[str, Any], id_field: str) -> list[str]:
        id_order = _require_mapping(data_contract.get("id_order"), "数据 input_contract.id_order")
        if str(id_order.get("format") or "").lower() != "csv":
            _invalid("comsre-tabular-v1 要求 input_contract.id_order 使用 CSV 格式")
        column = _require_nonempty_text(id_order.get("column") or id_field, "input_contract.id_order.column")
        if column != id_field:
            _invalid(
                "id_order.column 必须与实体标识字段一致",
                {"column": column, "id_field": id_field},
            )
        path = package_file(data_bundle, id_order.get("path"), "数据 input_contract.id_order")
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                header = reader.fieldnames or []
                if column not in header:
                    _invalid("id_order CSV 缺少实体标识列", {"column": column, "header": header})
                mapping = [str(row.get(column) or "").strip() for row in reader]
        except (OSError, UnicodeError, csv.Error) as failure:
            _invalid(f"无法读取 id_order CSV：{failure}")
        if not mapping:
            _invalid("id_order CSV 没有数据行")
        if any(not item for item in mapping):
            _invalid("id_order CSV 存在空的实体标识")
        duplicates = sorted({item for item in mapping if mapping.count(item) > 1})
        if duplicates:
            _invalid("id_order CSV 存在重复实体标识", {"duplicates": duplicates[:10]})
        return mapping

    def _feature_specs(self, data_contract: dict[str, Any]) -> dict[str, dict[str, Any]]:
        raw_features = data_contract.get("features")
        if not isinstance(raw_features, list) or not raw_features:
            _invalid("数据 input_contract.features 必须是非空数组")
        specs: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(raw_features, start=1):
            if not isinstance(item, dict):
                _invalid(f"input_contract.features[{index}] 必须是对象")
            name = _require_nonempty_text(item.get("name"), f"input_contract.features[{index}].name")
            if name in specs:
                _invalid("数据特征名称重复", {"name": name})
            specs[name] = item
        missing = [name for name in FEATURE_NAMES if name not in specs]
        if missing:
            _invalid("数据包缺少 ComSRE 适配器所需特征", {"missing": missing})
        return specs

    def _load_feature(
        self,
        data_bundle: Path,
        specs: dict[str, dict[str, Any]],
        name: str,
        row_count: int,
    ) -> np.ndarray:
        spec = specs[name]
        path = package_file(data_bundle, spec.get("path"), f"数据特征 {name}")
        fmt = str(spec.get("format") or path.suffix.lstrip(".")).lower()
        if fmt != "npy":
            _invalid(f"comsre-tabular-v1 要求特征 {name} 为 .npy 格式", {"format": fmt})
        try:
            array = np.load(path, allow_pickle=False)
        except (OSError, ValueError, EOFError) as failure:
            raise WorkerError(422, "COMSRE_FEATURE_INVALID", f"无法读取特征 {name}：{failure}") from failure
        if array.ndim < 1 or array.shape[0] != row_count:
            _invalid(
                f"特征 {name} 的第一维与数据行数不一致",
                {"shape": list(array.shape), "rows": row_count},
            )
        expected_shape = spec.get("shape")
        if isinstance(expected_shape, list) and list(array.shape) != expected_shape:
            _invalid(
                f"特征 {name} 的实际形状与清单不一致",
                {"actual": list(array.shape), "declared": expected_shape},
            )
        if not np.issubdtype(array.dtype, np.number):
            _invalid(f"特征 {name} 必须是数值数组", {"dtype": str(array.dtype)})
        if not np.isfinite(array).all():
            _invalid(f"特征 {name} 包含 NaN 或无穷值")
        return array

    def _build_views(
        self,
        arrays: dict[str, np.ndarray],
        row_count: int,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        poi = arrays["poi"]
        if poi.ndim != 2 or poi.shape[0] != row_count or poi.shape[1] < 1:
            _invalid("POI 特征必须是二维数组", {"shape": list(poi.shape)})
        source_matrix = arrays["source_matrix_norm"]
        destina_matrix = arrays["destina_matrix_norm"]
        if source_matrix.shape != (row_count, row_count) or destina_matrix.shape != (row_count, row_count):
            _invalid(
                "流入/流出矩阵形状必须为 N×N",
                {
                    "rows": row_count,
                    "source_matrix": list(source_matrix.shape),
                    "destina_matrix": list(destina_matrix.shape),
                },
            )
        source_sum = arrays["source_sum"]
        destina_sum = arrays["destina_sum"]
        if source_sum.shape not in {(row_count,), (row_count, 1)} or destina_sum.shape not in {(row_count,), (row_count, 1)}:
            _invalid(
                "流入/流出总量形状必须为 N 或 N×1",
                {
                    "rows": row_count,
                    "source_sum": list(source_sum.shape),
                    "destina_sum": list(destina_sum.shape),
                },
            )
        poi_view = np.ascontiguousarray(poi, dtype=np.float32)
        source_view = np.ascontiguousarray(
            np.concatenate([source_matrix, source_sum.reshape(row_count, 1)], axis=1),
            dtype=np.float32,
        )
        destina_view = np.ascontiguousarray(
            np.concatenate([destina_matrix, destina_sum.reshape(row_count, 1)], axis=1),
            dtype=np.float32,
        )
        return poi_view, source_view, destina_view

    def _seeds(self, config: dict[str, Any]) -> list[int]:
        raw = config.get("seeds")
        if not isinstance(raw, list) or not raw or any(isinstance(item, bool) or not isinstance(item, int) for item in raw):
            _invalid("模型 runtime.config.seeds 必须是非空整数数组")
        if len(set(raw)) != len(raw):
            _invalid("模型 runtime.config.seeds 不能包含重复种子")
        return list(raw)

    def _load_heads(self, model_bundle: Path, artifacts: dict[str, Any]) -> dict[str, np.ndarray]:
        path = package_file(model_bundle, artifacts.get("ridge_heads"), "模型产物 ridge_heads")
        try:
            with np.load(path, allow_pickle=False) as archive:
                return {name: archive[name].copy() for name in archive.files}
        except (OSError, ValueError, EOFError) as failure:
            raise WorkerError(422, "COMSRE_MODEL_INVALID", f"无法读取 Ridge 头：{failure}") from failure

    def _clip_minimum(self, model_bundle: Path, config: dict[str, Any]) -> float:
        value: Any = config.get("prediction_clip_min")
        if value is None:
            metadata_rel = _require_nonempty_text(config.get("heads_metadata"), "模型 runtime.config.heads_metadata")
            metadata = load_json_file(
                package_file(model_bundle, metadata_rel, "模型产物 heads_metadata"),
                "模型 heads_metadata",
            )
            value = metadata.get("prediction_clip_min")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            _invalid("模型包缺少有限的 prediction_clip_min 配置")
        return float(value)

    def _select_heads(
        self,
        heads: dict[str, np.ndarray],
        tasks: list[str],
        seeds: list[int],
        seed: int,
        config: dict[str, Any],
    ) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], int]:
        seed_index = seeds.index(seed)
        seed_count = len(seeds)
        coefficient: dict[str, np.ndarray] = {}
        intercept: dict[str, np.ndarray] = {}
        dims: list[int] = []
        for task in tasks:
            coef = heads.get(f"{task}_coef")
            bias = heads.get(f"{task}_intercept")
            if coef is None or bias is None:
                _invalid("Ridge 头缺少任务参数", {"task": task})
            if coef.ndim != 2 or coef.shape[0] != seed_count:
                _invalid("Ridge 系数形状不符合种子数量", {"task": task, "shape": list(coef.shape), "seeds": seed_count})
            if bias.shape != (seed_count,):
                _invalid("Ridge 截距形状不符合种子数量", {"task": task, "shape": list(bias.shape), "seeds": seed_count})
            if not np.isfinite(coef).all() or not np.isfinite(bias).all():
                _invalid("Ridge 头参数包含 NaN 或无穷值", {"task": task})
            dims.append(int(coef.shape[1]))
            coefficient[task] = coef[seed_index].astype(np.float32, copy=True)
            intercept[task] = np.asarray(bias[seed_index], dtype=np.float32)
        if len(set(dims)) != 1:
            _invalid("不同任务的 Ridge 系数维度不一致", {"dimensions": dims})
        embedding_dim = dims[0]
        declared_dim = config.get("embedding_dim")
        if declared_dim is not None and _positive_int(declared_dim, "模型 runtime.config.embedding_dim") != embedding_dim:
            _invalid(
                "模型声明的 embedding_dim 与 Ridge 头维度不一致",
                {"declared": declared_dim, "head_dim": embedding_dim},
            )
        return coefficient, intercept, embedding_dim

    def _load_encoder(self, model_bundle: Path, artifacts: dict[str, Any], seed: int):
        key = f"encoder_seed{seed}"
        path = package_file(model_bundle, artifacts.get(key), f"模型产物 {key}")
        try:
            return torch.jit.load(io.BytesIO(path.read_bytes()), map_location="cpu")
        except Exception as failure:  # noqa: BLE001 - torch loaders raise multiple exception types
            raise WorkerError(422, "COMSRE_MODEL_INVALID", f"无法加载 TorchScript 编码器 {key}：{failure}") from failure

    def _encode(
        self,
        encoder,
        poi: np.ndarray,
        source: np.ndarray,
        destina: np.ndarray,
        row_count: int,
        embedding_dim: int,
    ) -> np.ndarray:
        try:
            with torch.inference_mode():
                result = encoder(
                    torch.from_numpy(poi),
                    torch.from_numpy(source),
                    torch.from_numpy(destina),
                )
            embedding = result.detach().cpu().numpy()
        except Exception as failure:  # noqa: BLE001 - inference errors are data/model errors
            raise WorkerError(422, "COMSRE_INFERENCE_FAILED", f"TorchScript 编码器前向失败：{failure}") from failure
        if embedding.ndim != 2 or embedding.shape[0] != row_count or embedding.shape[1] != embedding_dim:
            raise WorkerError(
                422,
                "COMSRE_INFERENCE_FAILED",
                "编码器输出形状与模型声明不一致",
                {"actual": list(embedding.shape), "expected": [row_count, embedding_dim]},
            )
        if not np.isfinite(embedding).all():
            raise WorkerError(422, "COMSRE_INFERENCE_FAILED", "编码器输出包含 NaN 或无穷值")
        return np.ascontiguousarray(embedding, dtype=np.float32)
