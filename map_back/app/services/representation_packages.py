"""Validated, versioned model and dataset packages for the urban representation topic.

The registry is intentionally contract-driven: it validates the platform package
standard, evaluates input-contract compatibility and resolves declared machine-readable
holdout scopes, but does not know about any particular model family or city dataset.
Runtime execution belongs to a separate trusted worker.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO
from zipfile import BadZipFile, ZipFile

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cruds.transactions import reserve_writer
from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.models.representation import (
    RepresentationDataPackage,
    RepresentationModelPackage,
    RepresentationRun,
)
from app.services.representation_runtime import model_runtime_status, probe_worker


REPRESENTATION_DIR = STORAGE_DIR / "representation"


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is not None:
        try:
            value = int(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return default


ARCHIVE_LIMIT = _positive_int_env("MAP_REPRESENTATION_ZIP_MAX_MIB", 2048) * 1024 ** 2
EXPANDED_LIMIT = _positive_int_env("MAP_REPRESENTATION_ZIP_EXPANDED_MAX_MIB", 4096) * 1024 ** 2
ENTRY_LIMIT = _positive_int_env("MAP_REPRESENTATION_ZIP_MAX_ENTRIES", 100_000)

SCHEMA_VERSION = "1.0"
MODEL_FORMAT = "representation-model/1.0"
DATA_FORMAT = "representation-dataset/1.0"
NAME_MAX_LENGTH = 80
DESCRIPTION_MAX_LENGTH = 500
MANIFEST_MAX_BYTES = 2 * 1024 ** 2
SPATIAL_PARSE_LIMIT = 128 * 1024 ** 2

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
RUNTIME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
SCHEMA_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
CHECKSUM_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")
HOLDOUT_SELECTOR_TYPES = {"csv_column_equals"}
MAX_SEED = 2_147_483_647


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _invalid(errors: list[str]):
    messages = list(dict.fromkeys(item for item in errors if item))
    summary = "；".join(messages[:4])
    if len(messages) > 4:
        summary += f"；另有 {len(messages) - 4} 项问题"
    message = f"包校验失败：{summary}" if summary else "包校验失败"
    raise ApiProblem(422, "REPRESENTATION_PACKAGE_INVALID", message, {"errors": messages})


def _not_found(package_type: str):
    label = "模型包" if package_type == "model" else "数据包"
    raise ApiProblem(404, "REPRESENTATION_PACKAGE_NOT_FOUND", f"{label}不存在")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def package_policy() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "accepted_extensions": [".zip"],
        "archive_max_bytes": ARCHIVE_LIMIT,
        "expanded_max_bytes": EXPANDED_LIMIT,
        "max_entries": ENTRY_LIMIT,
        "name_max_length": NAME_MAX_LENGTH,
        "description_max_length": DESCRIPTION_MAX_LENGTH,
        "runtime": probe_worker(),
    }


def _root() -> Path:
    return REPRESENTATION_DIR


def _kind_label(kind: str) -> str:
    return "模型包" if kind == "model" else "数据包"


def _normalize_relative_path(raw: Any, context: str, errors: list[str]) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        errors.append(f"{context} 必须是非空相对路径")
        return None
    text = raw.strip()
    candidate = PurePosixPath(text)
    if (
        "\\" in text
        or "\x00" in text
        or candidate.is_absolute()
        or ".." in candidate.parts
        or any(":" in part for part in candidate.parts)
        or not candidate.parts
        or candidate.as_posix() != text
    ):
        errors.append(f"{context} 必须使用规范的包内相对 POSIX 路径：{text}")
        return None
    return text


def _resolve_file(root: Path, raw: Any, context: str, errors: list[str]) -> tuple[Path | None, str | None]:
    text = _normalize_relative_path(raw, context, errors)
    if text is None:
        return None, None
    candidate = PurePosixPath(text)
    target = root.joinpath(*candidate.parts)
    try:
        resolved = target.resolve()
        root_resolved = root.resolve()
    except OSError as exc:
        errors.append(f"{context} 路径无法解析：{exc}")
        return None, None
    if not target.is_file() or not resolved.is_relative_to(root_resolved):
        errors.append(f"{context} 指向的文件不存在：{text}")
        return None, None
    return target, text


def _text_field(
    value: Any,
    field: str,
    errors: list[str],
    *,
    required: bool = True,
    max_length: int = 120,
    pattern: re.Pattern[str] | None = None,
) -> str | None:
    if value is None:
        if required:
            errors.append(f"{field} 不能为空")
        return None
    if not isinstance(value, str):
        errors.append(f"{field} 必须是字符串")
        return None
    text = value.strip()
    if not text:
        if required:
            errors.append(f"{field} 不能为空")
        return None
    if len(text) > max_length:
        errors.append(f"{field} 超过 {max_length} 个字符")
        return None
    if pattern is not None and not pattern.fullmatch(text):
        errors.append(f"{field} 格式无效：{text}")
        return None
    return text


def _positive_int(value: Any, field: str, errors: list[str]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        errors.append(f"{field} 必须是正整数")
        return None
    return value


def _parse_shape(value: Any, field: str, errors: list[str]) -> list[int] | None:
    if not isinstance(value, list) or not value:
        errors.append(f"{field} 必须是非空正整数数组")
        return None
    result: list[int] = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            errors.append(f"{field}[{index}] 必须是正整数")
            return None
        result.append(item)
    return result


def _parse_tasks(raw: Any, field: str, errors: list[str]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        errors.append(f"{field} 必须是非空数组")
        return []
    tasks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw, start=1):
        prefix = f"{field}[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} 必须是对象")
            continue
        task_id = _text_field(item.get("id"), f"{prefix}.id", errors, max_length=64, pattern=TASK_ID_RE)
        task_name = _text_field(item.get("name"), f"{prefix}.name", errors, max_length=80)
        unit = _text_field(item.get("unit"), f"{prefix}.unit", errors, required=False, max_length=24)
        if task_id and task_id in seen:
            errors.append(f"{prefix}.id 重复：{task_id}")
            continue
        if task_id:
            seen.add(task_id)
        if task_id and task_name:
            task: dict[str, Any] = {"id": task_id, "name": task_name}
            if unit:
                task["unit"] = unit
            tasks.append(task)
    return tasks


def _artifact_format(path: Path, declared: Any, field: str, errors: list[str]) -> str | None:
    if declared is None:
        inferred = path.suffix.lstrip(".").lower()
        if not inferred:
            errors.append(f"{field} 缺少 format，无法从扩展名推断")
            return None
        return inferred
    if not isinstance(declared, str) or not declared.strip():
        errors.append(f"{field} 必须是非空字符串")
        return None
    fmt = declared.strip().lower()
    if len(fmt) > 24:
        errors.append(f"{field} 过长")
        return None
    return fmt


def _inspect_npy(
    path: Path,
    field: str,
    errors: list[str],
    *,
    expected_shape: list[int] | None = None,
    expected_dtype: str | None = None,
    allow_row_count: int | None = None,
) -> None:
    array = None
    try:
        array = np.load(path, allow_pickle=False, mmap_mode="r")
        actual_shape = [int(value) for value in array.shape]
        if expected_shape is not None and actual_shape != expected_shape:
            errors.append(f"{field} 声明形状 {expected_shape} 与实际形状 {actual_shape} 不一致")
        if allow_row_count is not None and (not actual_shape or actual_shape[0] != allow_row_count):
            errors.append(f"{field} 第一维 {actual_shape[0] if actual_shape else 0} 与行数 {allow_row_count} 不一致")
        if expected_dtype:
            try:
                declared = np.dtype(expected_dtype)
            except TypeError:
                errors.append(f"{field} 的 dtype 声明无效：{expected_dtype}")
            else:
                if declared != array.dtype:
                    errors.append(f"{field} 声明 dtype {expected_dtype} 与实际 {array.dtype} 不一致")
    except Exception as exc:  # noqa: BLE001 - corrupt arrays must become readable validation errors
        errors.append(f"{field} 不是可读取的 .npy 文件：{exc}")
    finally:
        memory_map = getattr(array, "_mmap", None)
        if memory_map is not None:
            memory_map.close()


def _inspect_csv(
    path: Path,
    field: str,
    errors: list[str],
    *,
    expected_shape: list[int] | None = None,
    expected_columns: list[str] | None = None,
    required_column: str | None = None,
    allow_row_count: int | None = None,
) -> tuple[list[str], int] | None:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if not header or not any(cell.strip() for cell in header):
                errors.append(f"{field} 缺少 CSV 表头")
                return None
            header = [cell.strip() for cell in header]
            if len(set(header)) != len(header):
                errors.append(f"{field} 的 CSV 表头存在重复列名")
            if expected_columns:
                missing_columns = [item for item in expected_columns if item not in header]
                if missing_columns:
                    errors.append(f"{field} 缺少 CSV 列：{', '.join(missing_columns)}")
            if required_column and required_column not in header:
                errors.append(f"{field} 缺少标识列 {required_column}")
            row_count = 0
            for row in reader:
                if any(cell.strip() for cell in row):
                    row_count += 1
            shape = [row_count, len(header)]
            if expected_shape is not None and shape != expected_shape:
                errors.append(f"{field} 声明形状 {expected_shape} 与实际（不含表头）{shape} 不一致")
            if allow_row_count is not None and row_count != allow_row_count:
                errors.append(f"{field} 的数据行数 {row_count} 与行数 {allow_row_count} 不一致")
            return header, row_count
    except (OSError, UnicodeError, csv.Error) as exc:
        errors.append(f"{field} 不是可读取的 CSV 文件：{exc}")
        return None


def _normalize_entity(raw: Any, field: str, errors: list[str]) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        errors.append(f"{field} 必须是包含 type 与 id_field 的对象")
        return None
    entity_type = _text_field(raw.get("type"), f"{field}.type", errors, max_length=40)
    id_field = _text_field(raw.get("id_field"), f"{field}.id_field", errors, max_length=80)
    if not entity_type or not id_field:
        return None
    return {"type": entity_type, "id_field": id_field}


def _validate_checksums(root: Path, manifest: dict[str, Any], errors: list[str]) -> int:
    checksums_raw = manifest.get("checksums_file", "checksums.sha256")
    checksums_path, checksums_rel = _resolve_file(root, checksums_raw, "checksums_file", errors)
    if checksums_path is None or checksums_rel is None:
        return 0
    entries: dict[str, tuple[Path, str]] = {}
    try:
        lines = checksums_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        errors.append(f"checksums.sha256 无法读取：{exc}")
        return 0
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        match = CHECKSUM_LINE_RE.fullmatch(line)
        if not match:
            errors.append(f"校验清单第 {line_number} 行格式无效")
            continue
        relative = match.group(2).strip()
        target, normalized = _resolve_file(root, relative, f"校验清单第 {line_number} 行", errors)
        if target is None or normalized is None:
            continue
        if normalized == checksums_rel:
            errors.append("校验清单不能把 checksums.sha256 自身列为被校验文件")
            continue
        if normalized in entries:
            errors.append(f"校验清单重复列出文件：{normalized}")
            continue
        entries[normalized] = (target, match.group(1).lower())

    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.relative_to(root).as_posix() != checksums_rel
    }
    listed = set(entries)
    missing = sorted(actual - listed)
    unexpected = sorted(listed - actual)
    if missing:
        errors.append(f"以下文件未出现在校验清单中：{', '.join(missing[:8])}{' 等' if len(missing) > 8 else ''}")
    if unexpected:
        errors.append(f"校验清单包含不存在的文件：{', '.join(unexpected[:8])}{' 等' if len(unexpected) > 8 else ''}")
    verified = 0
    for relative, (target, expected) in sorted(entries.items()):
        actual_hash = _sha256_file(target)
        if actual_hash != expected:
            errors.append(f"文件校验和不匹配：{relative}")
        else:
            verified += 1
    return verified


def _validate_input_contract_shape(
    raw: Any,
    errors: list[str],
    *,
    require_row_count: bool,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        errors.append("input_contract 必须是对象")
        return None
    schema_id = _text_field(raw.get("schema_id"), "input_contract.schema_id", errors, max_length=80, pattern=SCHEMA_ID_RE)
    entity = _normalize_entity(raw.get("entity"), "input_contract.entity", errors)
    row_count_raw = raw.get("row_count")
    row_count = None
    if row_count_raw is not None:
        row_count = _positive_int(row_count_raw, "input_contract.row_count", errors)
    elif require_row_count:
        errors.append("input_contract.row_count 不能为空")
    result: dict[str, Any] = {}
    if schema_id:
        result["schema_id"] = schema_id
    if entity:
        result["entity"] = entity
    if row_count is not None:
        result["row_count"] = row_count
    return result if schema_id and entity else None


def _validate_seed(value: Any, field: str, errors: list[str]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_SEED:
        errors.append(f"{field} 必须是非负整数且不超过 {MAX_SEED}")
        return None
    return value


def _validate_seed_list(value: Any, field: str, errors: list[str]) -> list[int] | None:
    if not isinstance(value, list) or not value:
        errors.append(f"{field} 必须是非空整数数组")
        return None
    seeds: list[int] = []
    for index, item in enumerate(value, start=1):
        if isinstance(item, bool) or not isinstance(item, int) or item < 0 or item > MAX_SEED:
            errors.append(f"{field}[{index}] 必须是非负整数且不超过 {MAX_SEED}")
            return None
        seeds.append(item)
    if len(set(seeds)) != len(seeds):
        errors.append(f"{field} 不能包含重复种子")
        return None
    return seeds


def _validate_holdout(raw: Any, errors: list[str]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        errors.append("evaluation_protocol.holdout 必须是对象")
        return None
    name = _text_field(raw.get("name"), "evaluation_protocol.holdout.name", errors, required=False, max_length=120)
    expected_count = _positive_int(
        raw.get("expected_count"), "evaluation_protocol.holdout.expected_count", errors
    )
    selector_raw = raw.get("selector")
    selector: dict[str, Any] | None = None
    if not isinstance(selector_raw, dict):
        errors.append("evaluation_protocol.holdout.selector 必须是对象")
    else:
        selector_type = _text_field(
            selector_raw.get("type"), "evaluation_protocol.holdout.selector.type", errors, max_length=64
        )
        if selector_type and selector_type not in HOLDOUT_SELECTOR_TYPES:
            errors.append(
                "evaluation_protocol.holdout.selector.type 不受支持："
                f"{selector_type}（当前仅支持 {', '.join(sorted(HOLDOUT_SELECTOR_TYPES))}）"
            )
        path = _normalize_relative_path(
            selector_raw.get("path"), "evaluation_protocol.holdout.selector.path", errors
        )
        id_column = _text_field(
            selector_raw.get("id_column"), "evaluation_protocol.holdout.selector.id_column", errors, max_length=80
        )
        column = _text_field(
            selector_raw.get("column"), "evaluation_protocol.holdout.selector.column", errors, max_length=80
        )
        value = _text_field(
            selector_raw.get("value"), "evaluation_protocol.holdout.selector.value", errors, max_length=200
        )
        if selector_type in HOLDOUT_SELECTOR_TYPES and path and id_column and column and value:
            selector = {
                "type": selector_type,
                "path": path,
                "id_column": id_column,
                "column": column,
                "value": value,
            }
    if expected_count is None or selector is None:
        return None
    holdout: dict[str, Any] = {"expected_count": expected_count, "selector": selector}
    if name:
        holdout["name"] = name
    return holdout


def _validate_evaluation_protocol(
    raw: Any,
    runtime_config: Any,
    errors: list[str],
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        errors.append("evaluation_protocol 必须是对象")
        return None
    protocol = dict(raw)
    if "mode" in protocol:
        if not isinstance(protocol["mode"], str) or not protocol["mode"].strip():
            errors.append("evaluation_protocol.mode 必须是非空字符串")
        else:
            protocol["mode"] = protocol["mode"].strip()
    if "description" in protocol and not isinstance(protocol["description"], str):
        errors.append("evaluation_protocol.description 必须是字符串")

    protocol_default_seed: int | None = None
    if "default_seed" in protocol:
        protocol_default_seed = _validate_seed(
            protocol.get("default_seed"), "evaluation_protocol.default_seed", errors
        )
        if protocol_default_seed is not None:
            protocol["default_seed"] = protocol_default_seed
    protocol_seeds: list[int] | None = None
    if "seeds" in protocol:
        protocol_seeds = _validate_seed_list(protocol.get("seeds"), "evaluation_protocol.seeds", errors)
        if protocol_seeds is not None:
            protocol["seeds"] = protocol_seeds

    runtime_seeds: list[int] | None = None
    runtime_default_seed: int | None = None
    if runtime_config is not None:
        if not isinstance(runtime_config, dict):
            errors.append("runtime.config 必须是对象")
        else:
            if "seeds" in runtime_config:
                runtime_seeds = _validate_seed_list(runtime_config.get("seeds"), "runtime.config.seeds", errors)
            if "default_seed" in runtime_config:
                runtime_default_seed = _validate_seed(
                    runtime_config.get("default_seed"), "runtime.config.default_seed", errors
                )

    if protocol_seeds is not None and runtime_seeds is not None and set(protocol_seeds) != set(runtime_seeds):
        errors.append("evaluation_protocol.seeds 与 runtime.config.seeds 不一致")
    if (
        protocol_default_seed is not None
        and runtime_default_seed is not None
        and protocol_default_seed != runtime_default_seed
    ):
        errors.append("evaluation_protocol.default_seed 与 runtime.config.default_seed 不一致")
    if protocol_default_seed is not None and protocol_seeds is not None and protocol_default_seed not in protocol_seeds:
        errors.append("evaluation_protocol.default_seed 必须包含在 evaluation_protocol.seeds 中")
    if protocol_default_seed is not None and runtime_seeds is not None and protocol_default_seed not in runtime_seeds:
        errors.append("evaluation_protocol.default_seed 必须包含在 runtime.config.seeds 中")
    if runtime_default_seed is not None and runtime_seeds is not None and runtime_default_seed not in runtime_seeds:
        errors.append("runtime.config.default_seed 必须包含在 runtime.config.seeds 中")

    if "holdout" in protocol:
        if protocol.get("mode") != "holdout":
            errors.append("声明 evaluation_protocol.holdout 时，mode 必须为 holdout")
        if protocol_default_seed is None:
            errors.append("声明 evaluation_protocol.holdout 时，evaluation_protocol.default_seed 不能为空")
        holdout = _validate_holdout(protocol.get("holdout"), errors)
        if holdout is not None:
            protocol["holdout"] = holdout
    return protocol


def _validate_model_package(
    root: Path,
    manifest: dict[str, Any],
    tasks: list[dict[str, Any]],
    errors: list[str],
    warnings: list[str],
) -> dict[str, Any]:
    runtime = manifest.get("runtime")
    if not isinstance(runtime, dict):
        errors.append("runtime 必须是对象")
        runtime = {}
    runtime_type = _text_field(
        runtime.get("type"), "runtime.type", errors, max_length=40, pattern=RUNTIME_ID_RE
    )
    adapter_raw = runtime.get("adapter")
    runtime_adapter = _text_field(
        adapter_raw, "runtime.adapter", errors, required=False, max_length=80, pattern=RUNTIME_ID_RE
    ) if adapter_raw not in (None, "") else None
    runtime_api_version = _text_field(
        runtime.get("api_version"), "runtime.api_version", errors, required=False, max_length=40
    )
    artifacts_raw = runtime.get("artifacts")
    artifacts: dict[str, str] = {}
    if not isinstance(artifacts_raw, dict) or not artifacts_raw:
        errors.append("runtime.artifacts 必须是非空对象，并声明需要运行的模型文件")
    else:
        for name, relative in artifacts_raw.items():
            artifact_name = _text_field(name, "runtime.artifacts 名称", errors, max_length=80)
            target, normalized = _resolve_file(root, relative, f"runtime.artifacts.{name}", errors)
            if artifact_name and target is not None and normalized:
                if artifact_name in artifacts:
                    errors.append(f"runtime.artifacts 名称重复：{artifact_name}")
                else:
                    artifacts[artifact_name] = normalized
    if not artifacts:
        errors.append("runtime.artifacts 至少需要一个可读取的模型文件")

    model_card_raw = manifest.get("model_card")
    model_card = None
    if model_card_raw is not None:
        target, model_card = _resolve_file(root, model_card_raw, "model_card", errors)
        if target is None:
            model_card = None

    contract = _validate_input_contract_shape(manifest.get("input_contract"), errors, require_row_count=False)
    normalized_contract: dict[str, Any] = dict(contract or {})
    raw_contract = manifest.get("input_contract") if isinstance(manifest.get("input_contract"), dict) else {}
    required_features_raw = raw_contract.get("required_features")
    required_features: list[str] = []
    if required_features_raw is not None:
        if not isinstance(required_features_raw, list) or any(
            not isinstance(item, str) or not item.strip() for item in required_features_raw
        ):
            errors.append("input_contract.required_features 必须是非空字符串数组")
        else:
            required_features = list(dict.fromkeys(item.strip() for item in required_features_raw))
    normalized_contract["required_features"] = required_features

    accepted_raw = raw_contract.get("accepted_datasets")
    accepted: list[dict[str, str]] = []
    if accepted_raw is not None:
        if not isinstance(accepted_raw, list):
            errors.append("input_contract.accepted_datasets 必须是数组")
        else:
            for index, item in enumerate(accepted_raw, start=1):
                if not isinstance(item, dict):
                    errors.append(f"input_contract.accepted_datasets[{index}] 必须是对象")
                    continue
                dataset_id = _text_field(
                    item.get("dataset_id"),
                    f"input_contract.accepted_datasets[{index}].dataset_id",
                    errors,
                    max_length=80,
                    pattern=ID_RE,
                )
                version = _text_field(
                    item.get("version"),
                    f"input_contract.accepted_datasets[{index}].version",
                    errors,
                    required=False,
                    max_length=32,
                    pattern=VERSION_RE,
                )
                if dataset_id:
                    normalized: dict[str, str] = {"dataset_id": dataset_id}
                    if version:
                        normalized["version"] = version
                    accepted.append(normalized)
    normalized_contract["accepted_datasets"] = accepted

    training_raw = manifest.get("training_data")
    training: list[dict[str, str]] = []
    if training_raw is not None:
        if not isinstance(training_raw, list):
            errors.append("training_data 必须是数组")
        else:
            for index, item in enumerate(training_raw, start=1):
                if not isinstance(item, dict):
                    errors.append(f"training_data[{index}] 必须是对象")
                    continue
                dataset_id = _text_field(
                    item.get("dataset_id"),
                    f"training_data[{index}].dataset_id",
                    errors,
                    max_length=80,
                    pattern=ID_RE,
                )
                version = _text_field(
                    item.get("version"),
                    f"training_data[{index}].version",
                    errors,
                    required=False,
                    max_length=32,
                    pattern=VERSION_RE,
                )
                if dataset_id:
                    row = {"dataset_id": dataset_id}
                    if version:
                        row["version"] = version
                    training.append(row)

    protocol = manifest.get("evaluation_protocol")
    normalized_protocol: dict[str, Any] | None = None
    if protocol is not None:
        normalized_protocol = _validate_evaluation_protocol(protocol, runtime.get("config"), errors)

    capabilities = {
        "tasks": tasks,
        "task_ids": [task["id"] for task in tasks],
        "runtime_type": runtime_type,
        "runtime_adapter": runtime_adapter,
        "runtime_api_version": runtime_api_version,
        "input_schema": normalized_contract.get("schema_id"),
        "input_contract": normalized_contract,
        "evaluation_protocol": normalized_protocol,
        "training_data": training,
        "model_card": model_card,
        "artifacts": artifacts,
    }
    return capabilities


def _validate_data_package(
    root: Path,
    manifest: dict[str, Any],
    tasks: list[dict[str, Any]],
    errors: list[str],
    warnings: list[str],
) -> dict[str, Any]:
    task_ids = [task["id"] for task in tasks]
    contract = _validate_input_contract_shape(manifest.get("input_contract"), errors, require_row_count=True)
    raw_contract = manifest.get("input_contract") if isinstance(manifest.get("input_contract"), dict) else {}
    row_count = contract.get("row_count") if contract else None
    normalized_contract: dict[str, Any] = dict(contract or {})

    feature_names: list[str] = []
    normalized_features: list[dict[str, Any]] = []
    features_raw = raw_contract.get("features")
    if not isinstance(features_raw, list) or not features_raw:
        errors.append("input_contract.features 必须是非空数组")
        features_raw = []
    for index, item in enumerate(features_raw, start=1):
        prefix = f"input_contract.features[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} 必须是对象")
            continue
        name = _text_field(item.get("name"), f"{prefix}.name", errors, max_length=80)
        if name:
            if name in feature_names:
                errors.append(f"{prefix}.name 重复：{name}")
            else:
                feature_names.append(name)
        target, relative = _resolve_file(root, item.get("path"), f"{prefix}.path", errors)
        shape = _parse_shape(item.get("shape"), f"{prefix}.shape", errors)
        if shape is not None and row_count is not None and shape[0] != row_count:
            errors.append(f"{prefix}.shape 第一维 {shape[0]} 与数据集行数 {row_count} 不一致")
        if target is None or relative is None:
            continue
        fmt = _artifact_format(target, item.get("format"), f"{prefix}.format", errors)
        if not fmt:
            continue
        dtype = item.get("dtype")
        if dtype is not None and not isinstance(dtype, str):
            errors.append(f"{prefix}.dtype 必须是字符串")
            dtype = None
        columns = item.get("columns")
        if columns is not None and (
            not isinstance(columns, list) or any(not isinstance(column, str) or not column.strip() for column in columns)
        ):
            errors.append(f"{prefix}.columns 必须是非空字符串数组")
            columns = None
        if fmt == "npy":
            _inspect_npy(target, f"{prefix}.path", errors, expected_shape=shape, expected_dtype=dtype, allow_row_count=row_count)
        elif fmt == "csv":
            _inspect_csv(
                target,
                f"{prefix}.path",
                errors,
                expected_shape=shape,
                expected_columns=columns,
                allow_row_count=row_count,
            )
        else:
            warnings.append(f"{prefix} 使用平台未解析的格式 {fmt}，仅核对了文件存在与校验和")
        feature: dict[str, Any] = {"name": name or f"feature_{index}", "path": relative, "format": fmt}
        if shape is not None:
            feature["shape"] = shape
        if dtype:
            feature["dtype"] = dtype
        if columns:
            feature["columns"] = columns
        normalized_features.append(feature)

    normalized_contract["features"] = normalized_features
    normalized_contract["feature_names"] = feature_names

    id_order = raw_contract.get("id_order")
    normalized_id_order: dict[str, Any] | None = None
    if id_order is not None:
        if not isinstance(id_order, dict):
            errors.append("input_contract.id_order 必须是对象")
        else:
            target, relative = _resolve_file(root, id_order.get("path"), "input_contract.id_order.path", errors)
            if target is not None and relative is not None:
                fmt = _artifact_format(target, id_order.get("format"), "input_contract.id_order.format", errors)
                if fmt == "csv":
                    column = _text_field(
                        id_order.get("column"), "input_contract.id_order.column", errors, required=False, max_length=80
                    )
                    if column:
                        _inspect_csv(target, "input_contract.id_order.path", errors, required_column=column, allow_row_count=row_count)
                        normalized_id_order = {"path": relative, "format": fmt, "column": column}
                    else:
                        errors.append("input_contract.id_order.column 不能为空")
                elif fmt == "npy":
                    _inspect_npy(target, "input_contract.id_order.path", errors, allow_row_count=row_count)
                    normalized_id_order = {"path": relative, "format": fmt}
                elif fmt:
                    warnings.append(f"input_contract.id_order 使用平台未解析的格式 {fmt}，仅核对文件存在与校验和")
                    normalized_id_order = {"path": relative, "format": fmt}
    normalized_contract["id_order"] = normalized_id_order

    labels_raw = manifest.get("labels")
    normalized_labels: dict[str, dict[str, Any]] = {}
    label_tasks: list[str] = []
    if labels_raw is not None:
        if not isinstance(labels_raw, dict):
            errors.append("labels 必须是对象")
            labels_raw = {}
        tasks_raw = labels_raw.get("tasks")
        if tasks_raw is None:
            tasks_raw = {}
        if not isinstance(tasks_raw, dict):
            errors.append("labels.tasks 必须是以任务 ID 为键的对象")
            tasks_raw = {}
        for task_id, artifact in tasks_raw.items():
            prefix = f"labels.tasks.{task_id}"
            if not isinstance(task_id, str) or task_id not in task_ids:
                errors.append(f"{prefix} 不在 tasks 声明中")
                continue
            if not isinstance(artifact, dict):
                errors.append(f"{prefix} 必须是对象")
                continue
            shape = _parse_shape(artifact.get("shape"), f"{prefix}.shape", errors)
            if shape is not None and row_count is not None and shape[0] != row_count:
                errors.append(f"{prefix}.shape 第一维 {shape[0]} 与数据集行数 {row_count} 不一致")
            target, relative = _resolve_file(root, artifact.get("path"), f"{prefix}.path", errors)
            if target is None or relative is None:
                continue
            fmt = _artifact_format(target, artifact.get("format"), f"{prefix}.format", errors)
            if not fmt:
                continue
            dtype = artifact.get("dtype")
            if dtype is not None and not isinstance(dtype, str):
                errors.append(f"{prefix}.dtype 必须是字符串")
                dtype = None
            if fmt == "npy":
                _inspect_npy(target, f"{prefix}.path", errors, expected_shape=shape, expected_dtype=dtype, allow_row_count=row_count)
            elif fmt == "csv":
                _inspect_csv(target, f"{prefix}.path", errors, expected_shape=shape, allow_row_count=row_count)
            else:
                warnings.append(f"{prefix} 使用平台未解析的格式 {fmt}，仅核对了文件存在与校验和")
            label_tasks.append(task_id)
            normalized_labels[task_id] = {"path": relative, "format": fmt, **({"shape": shape} if shape else {})}
    normalized_contract["labels"] = normalized_labels

    geometry_info = manifest.get("spatial")
    normalized_spatial: dict[str, Any] | None = None
    has_geometry = False
    if geometry_info is not None:
        if not isinstance(geometry_info, dict):
            errors.append("spatial 必须是对象")
        else:
            target, relative = _resolve_file(root, geometry_info.get("path"), "spatial.path", errors)
            id_field = _text_field(geometry_info.get("id_field") or (contract or {}).get("entity", {}).get("id_field"),
                                   "spatial.id_field", errors, max_length=80)
            per_entity = geometry_info.get("per_entity", True)
            if not isinstance(per_entity, bool):
                errors.append("spatial.per_entity 必须是布尔值")
                per_entity = True
            if target is not None and relative is not None:
                fmt = _artifact_format(target, geometry_info.get("format"), "spatial.format", errors) or target.suffix.lstrip(".").lower()
                if fmt not in {"geojson", "json"}:
                    errors.append("spatial.path 仅支持 GeoJSON 格式")
                elif target.stat().st_size > SPATIAL_PARSE_LIMIT:
                    warnings.append("空间文件较大，未解析其要素数量；仍已核对文件存在与校验和")
                    has_geometry = True
                    normalized_spatial = {"path": relative, "format": fmt, "id_field": id_field, "per_entity": per_entity}
                else:
                    try:
                        raw_geometry = target.read_text(encoding="utf-8-sig")
                        document = json.loads(raw_geometry, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
                        if not isinstance(document, dict) or document.get("type") != "FeatureCollection" or not isinstance(document.get("features"), list):
                            errors.append("spatial.path 必须是 GeoJSON FeatureCollection")
                        else:
                            features = document["features"]
                            if per_entity and row_count is not None and len(features) != row_count:
                                errors.append(f"spatial 要素数量 {len(features)} 与数据集行数 {row_count} 不一致")
                            if per_entity and id_field:
                                missing_ids = sum(
                                    1
                                    for feature in features
                                    if not isinstance(feature, dict)
                                    or not isinstance(feature.get("properties"), dict)
                                    or id_field not in feature["properties"]
                                )
                                if missing_ids:
                                    errors.append(f"spatial 中有 {missing_ids} 个要素缺少 {id_field} 属性")
                            has_geometry = True
                            normalized_spatial = {"path": relative, "format": fmt, "id_field": id_field, "per_entity": per_entity}
                    except (OSError, UnicodeError, ValueError) as exc:
                        errors.append(f"spatial.path 不是可读取的 GeoJSON：{exc}")
    normalized_contract["spatial"] = normalized_spatial

    if row_count is not None and not feature_names:
        errors.append("input_contract.features 必须至少声明一个特征文件")
    if not label_tasks:
        warnings.append("数据包未声明可用标签，可用于预测但不可用于评估")
    if not has_geometry:
        warnings.append("数据包未声明可用 GeoJSON 空间信息，后续无法在地图上显示预测结果")

    capabilities = {
        "tasks": tasks,
        "task_ids": task_ids,
        "input_schema": normalized_contract.get("schema_id"),
        "input_contract": normalized_contract,
        "row_count": row_count,
        "feature_names": feature_names,
        "label_tasks": label_tasks,
        "has_labels": bool(label_tasks),
        "has_geometry": has_geometry,
    }
    return capabilities


def _validate_package(root: Path, manifest: dict[str, Any], expected_type: str) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version 必须为 {SCHEMA_VERSION}")
    package_type = manifest.get("package_type")
    if package_type != expected_type:
        actual = "数据包" if package_type == "dataset" else "模型包" if package_type == "model" else repr(package_type)
        errors.append(f"上传入口是{_kind_label(expected_type)}，但清单 package_type 为 {actual}")
    name = _text_field(manifest.get("name"), "name", errors, max_length=120)
    _text_field(manifest.get("description"), "description", errors, required=False, max_length=2000)
    version = _text_field(manifest.get("version"), "version", errors, max_length=32, pattern=VERSION_RE)
    id_field = "model_id" if expected_type == "model" else "dataset_id"
    natural_id = _text_field(manifest.get(id_field), id_field, errors, max_length=80, pattern=ID_RE)
    tasks = _parse_tasks(manifest.get("tasks"), "tasks", errors)
    if errors:
        _invalid(errors)
    assert version and name and natural_id

    if expected_type == "model":
        capabilities = _validate_model_package(root, manifest, tasks, errors, warnings)
        if not capabilities.get("runtime_type"):
            errors.append("runtime.type 不能为空")
        if not capabilities.get("input_schema"):
            errors.append("input_contract.schema_id 不能为空")
    else:
        capabilities = _validate_data_package(root, manifest, tasks, errors, warnings)
        if not capabilities.get("input_schema"):
            errors.append("input_contract.schema_id 不能为空")
    if errors:
        _invalid(errors)
    verified = _validate_checksums(root, manifest, errors)
    if errors:
        _invalid(errors)

    label = _kind_label(expected_type)
    checks = [
        {"id": "zip", "label": "ZIP 结构与路径安全", "passed": True},
        {"id": "manifest", "label": "清单与公共字段", "passed": True},
        {
            "id": "type-specific",
            "label": f"{label}输入契约与产物",
            "passed": True,
            "detail": f"{len(capabilities.get('artifacts', {}))} 个产物" if expected_type == "model" else f"{capabilities.get('row_count')} 行 / {len(capabilities.get('feature_names', []))} 个特征",
        },
        {"id": "checksums", "label": "SHA-256 完整性校验", "passed": True, "detail": f"{verified} 个文件"},
    ]
    validation = {
        "standard": "representation-package/1.0",
        "passed": True,
        "checks": checks,
        "warnings": warnings,
        "verified_files": verified,
    }
    return {
        "version": version,
        "manifest_name": name,
        "package_format": MODEL_FORMAT if expected_type == "model" else DATA_FORMAT,
        "natural_id": natural_id,
        "tasks": tasks,
        "capabilities": capabilities,
        "validation": validation,
    }


def _read_manifest(root: Path) -> tuple[dict[str, Any], str]:
    path = root / "manifest.json"
    if not path.is_file():
        _invalid(["ZIP 根目录缺少 manifest.json"])
    if path.stat().st_size > MANIFEST_MAX_BYTES:
        _invalid(["manifest.json 超过 2 MiB 上限"])

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"重复字段 {key}")
            result[key] = value
        return result

    try:
        raw = path.read_text(encoding="utf-8-sig")
        manifest = json.loads(
            raw,
            object_pairs_hook=unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"不允许非有限数值 {value}")),
        )
    except (OSError, UnicodeError, ValueError) as exc:
        _invalid([f"manifest.json 不是有效的 UTF-8 JSON：{exc}"])
    if not isinstance(manifest, dict):
        _invalid(["manifest.json 顶层必须是对象"])
    return manifest, _sha256_file(path)


def _extract_archive(archive: Path, destination: Path) -> None:
    try:
        bundle = ZipFile(archive)
    except (BadZipFile, OSError) as exc:
        _invalid([f"无法读取 ZIP 文件：{exc}"])
    with bundle:
        entries = bundle.infolist()
        if not entries:
            _invalid(["ZIP 文件为空"])
        if len(entries) > ENTRY_LIMIT:
            raise ApiProblem(413, "REPRESENTATION_PACKAGE_TOO_LARGE", f"ZIP 文件数超过 {ENTRY_LIMIT:,} 上限")
        expanded = 0
        for entry in entries:
            if entry.file_size > 0:
                expanded += entry.file_size
        if expanded > EXPANDED_LIMIT:
            raise ApiProblem(413, "REPRESENTATION_PACKAGE_TOO_LARGE", f"ZIP 解压总量超过 {EXPANDED_LIMIT // 1024 ** 2} MiB")
        seen: set[str] = set()
        destination.mkdir(parents=True, exist_ok=True)
        written = 0
        for entry in entries:
            filename = entry.filename
            path = PurePosixPath(filename)
            if entry.flag_bits & 1:
                _invalid(["ZIP 不允许包含加密文件"])
            if stat.S_ISLNK(entry.external_attr >> 16):
                _invalid(["ZIP 不允许包含符号链接"])
            if "\\" in entry.orig_filename or "\x00" in filename or path.is_absolute() or any(":" in part for part in path.parts):
                _invalid(["ZIP 路径必须使用相对 POSIX 路径，不能包含盘符或反斜杠"])
            if ".." in path.parts or not path.parts:
                _invalid(["ZIP 路径不能包含上级目录"])
            # Finder metadata is common in archives and never part of the package.
            if path.parts and path.parts[0] == "__MACOSX":
                continue
            if filename.endswith(".DS_Store"):
                continue
            key = path.as_posix().casefold()
            if key in seen:
                _invalid([f"ZIP 包含重复文件路径：{filename}"])
            seen.add(key)
            target = destination.joinpath(*path.parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry) as source, target.open("wb") as output:
                while chunk := source.read(1024 * 1024):
                    written += len(chunk)
                    if written > EXPANDED_LIMIT:
                        raise ApiProblem(413, "REPRESENTATION_PACKAGE_TOO_LARGE", f"ZIP 解压总量超过 {EXPANDED_LIMIT // 1024 ** 2} MiB")
                    output.write(chunk)


def _normalize_bundle(extracted: Path, bundle: Path) -> None:
    direct = extracted / "manifest.json"
    if direct.is_file():
        extracted.rename(bundle)
        return
    children = [item for item in extracted.iterdir() if item.name not in {"__MACOSX"}]
    if len(children) == 1 and children[0].is_dir() and (children[0] / "manifest.json").is_file():
        children[0].rename(bundle)
        shutil.rmtree(extracted, ignore_errors=True)
        return
    _invalid(["ZIP 根目录必须包含 manifest.json，或只包含一个带 manifest.json 的目录"])


def _receive_archive(stream: BinaryIO, destination: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with destination.open("wb") as output:
        while chunk := stream.read(1024 * 1024):
            total += len(chunk)
            if total > ARCHIVE_LIMIT:
                raise ApiProblem(413, "REPRESENTATION_PACKAGE_TOO_LARGE", f"ZIP 文件超过 {ARCHIVE_LIMIT // 1024 ** 2} MiB 上限")
            digest.update(chunk)
            output.write(chunk)
    if total == 0:
        _invalid(["上传文件为空"])
    return digest.hexdigest(), total


def _cleanup(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _find_by_sha(session: Session, package_type: str, sha: str):
    model = RepresentationModelPackage if package_type == "model" else RepresentationDataPackage
    return session.scalar(select(model).where(model.archive_sha256 == sha))


def _find_by_natural_key(session: Session, package_type: str, natural_id: str, version: str):
    if package_type == "model":
        return session.scalar(
            select(RepresentationModelPackage).where(
                RepresentationModelPackage.model_id == natural_id,
                RepresentationModelPackage.version == version,
            )
        )
    return session.scalar(
        select(RepresentationDataPackage).where(
            RepresentationDataPackage.dataset_id == natural_id,
            RepresentationDataPackage.version == version,
        )
    )


def store_package(
    session: Session,
    *,
    expected_type: str,
    stream: BinaryIO,
    filename: str | None,
    display_name: str,
    description: str = "",
) -> tuple[RepresentationModelPackage | RepresentationDataPackage, bool]:
    """Validate and atomically register an uploaded package.

    Returns (record, deduplicated). A structurally invalid package never becomes
    visible in the registry and never leaves published files in place.
    """

    if expected_type not in {"model", "dataset"}:
        raise ValueError("expected_type must be model or dataset")
    name = (display_name or "").strip()
    desc = (description or "").strip()
    if not name:
        _invalid(["模型名称不能为空" if expected_type == "model" else "数据名称不能为空"])
    if len(name) > NAME_MAX_LENGTH:
        _invalid([f"名称不能超过 {NAME_MAX_LENGTH} 个字符"])
    if len(desc) > DESCRIPTION_MAX_LENGTH:
        _invalid([f"说明不能超过 {DESCRIPTION_MAX_LENGTH} 个字符"])
    original_name = Path(filename or "package.zip").name[:255] or "package.zip"

    root = _root()
    upload_id = str(uuid.uuid4())
    workdir = root / "tmp" / upload_id
    final_dir = root / ("models" if expected_type == "model" else "data") / upload_id
    published = False
    archive_sha = ""
    try:
        workdir.mkdir(parents=True, exist_ok=False)
        stream.seek(0)
        archive = workdir / "source.zip"
        archive_sha, size_bytes = _receive_archive(stream, archive)
        archive_sha256 = archive_sha

        existing = _find_by_sha(session, expected_type, archive_sha256)
        if existing is not None:
            if existing.deleted_at is not None:
                raise ApiProblem(409, "REPRESENTATION_PACKAGE_CONFLICT", "相同文件此前已登记但已归档，不能重复登记")
            return existing, True

        extracted = workdir / "extracted"
        bundle = workdir / "bundle"
        _extract_archive(archive, extracted)
        _normalize_bundle(extracted, bundle)
        manifest, manifest_sha = _read_manifest(bundle)
        validation = _validate_package(bundle, manifest, expected_type)
        natural_id = validation["natural_id"]
        version = validation["version"]
        existing_key = _find_by_natural_key(session, expected_type, natural_id, version)
        if existing_key is not None:
            raise ApiProblem(
                409,
                "REPRESENTATION_PACKAGE_CONFLICT",
                f"版本已存在：{natural_id}@{version}。请修改清单中的 version 后重新打包上传，不能覆盖已有版本。",
            )

        final_dir.parent.mkdir(parents=True, exist_ok=True)
        if final_dir.exists():
            raise ApiProblem(409, "REPRESENTATION_PACKAGE_CONFLICT", "存储目录冲突，请重试")
        workdir.rename(final_dir)
        published = True

        validated_at = _now()
        capabilities = validation["capabilities"]
        row: RepresentationModelPackage | RepresentationDataPackage
        if expected_type == "model":
            row = RepresentationModelPackage(
                id=upload_id,
                model_id=natural_id,
                version=version,
                display_name=name,
                description=desc,
                schema_version=SCHEMA_VERSION,
                package_format=validation["package_format"],
                input_schema=capabilities["input_schema"],
                runtime_type=capabilities["runtime_type"],
                runtime_adapter=capabilities.get("runtime_adapter"),
                archive_sha256=archive_sha256,
                manifest_sha256=manifest_sha,
                source_filename=original_name,
                size_bytes=size_bytes,
                storage_path=f"models/{upload_id}",
                manifest=manifest,
                capabilities=capabilities,
                validation=validation["validation"],
                validated_at=validated_at,
                created_at=validated_at,
            )
        else:
            row = RepresentationDataPackage(
                id=upload_id,
                dataset_id=natural_id,
                version=version,
                display_name=name,
                description=desc,
                schema_version=SCHEMA_VERSION,
                package_format=validation["package_format"],
                input_schema=capabilities["input_schema"],
                archive_sha256=archive_sha256,
                manifest_sha256=manifest_sha,
                source_filename=original_name,
                size_bytes=size_bytes,
                storage_path=f"data/{upload_id}",
                manifest=manifest,
                capabilities=capabilities,
                validation=validation["validation"],
                validated_at=validated_at,
                created_at=validated_at,
            )
        session.add(row)
        session.commit()
        return row, False
    except IntegrityError:
        session.rollback()
        if published:
            _cleanup(final_dir)
            published = False
        existing = _find_by_sha(session, expected_type, archive_sha)
        if existing is not None and existing.deleted_at is None:
            return existing, True
        raise ApiProblem(
            409,
            "REPRESENTATION_PACKAGE_CONFLICT",
            "登记冲突：相同文件或相同 ID/版本已存在，请刷新后查看。",
        )
    except Exception:
        session.rollback()
        if published:
            _cleanup(final_dir)
        raise
    finally:
        _cleanup(workdir)


def _active_models(session: Session) -> list[RepresentationModelPackage]:
    return list(
        session.scalars(
            select(RepresentationModelPackage)
            .where(RepresentationModelPackage.deleted_at.is_(None))
            .order_by(RepresentationModelPackage.created_at.desc())
        )
    )


def _active_data_packages(session: Session) -> list[RepresentationDataPackage]:
    return list(
        session.scalars(
            select(RepresentationDataPackage)
            .where(RepresentationDataPackage.deleted_at.is_(None))
            .order_by(RepresentationDataPackage.created_at.desc())
        )
    )


def bundle_file(bundle: Path, raw: Any, context: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{context} 必须是非空相对路径")
    text = raw.strip()
    candidate = PurePosixPath(text)
    if (
        "\\" in text
        or "\x00" in text
        or candidate.is_absolute()
        or ".." in candidate.parts
        or any(":" in part for part in candidate.parts)
        or not candidate.parts
        or candidate.as_posix() != text
    ):
        raise ValueError(f"{context} 必须使用规范的包内相对 POSIX 路径：{text}")
    resolved_bundle = bundle.resolve()
    target = bundle.joinpath(*candidate.parts)
    resolved = target.resolve()
    if not resolved.is_relative_to(resolved_bundle) or not target.is_file():
        raise ValueError(f"{context} 指向的文件不存在：{text}")
    return target


def read_bundle_csv(path: Path, columns: list[str], context: str) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header_raw = next(reader, None)
            if not header_raw or not any(cell.strip() for cell in header_raw):
                raise ValueError(f"{context} 缺少 CSV 表头")
            header = [cell.strip() for cell in header_raw]
            if len(set(header)) != len(header):
                raise ValueError(f"{context} 的 CSV 表头存在重复列名")
            missing = [item for item in columns if item not in header]
            if missing:
                raise ValueError(f"{context} 缺少列：{', '.join(missing)}")
            rows: list[dict[str, str]] = []
            for row in reader:
                if not any(cell.strip() for cell in row):
                    continue
                values = {name: (row[index] if index < len(row) else "") for index, name in enumerate(header)}
                rows.append(values)
            return rows
    except (OSError, UnicodeError, csv.Error) as exc:
        raise ValueError(f"{context} 不是可读取的 CSV 文件：{exc}") from exc


def _resolve_holdout(model: RepresentationModelPackage, data: RepresentationDataPackage, compatible: bool) -> dict[str, Any]:
    protocol = model.capabilities.get("evaluation_protocol")
    protocol = protocol if isinstance(protocol, dict) else {}
    holdout = protocol.get("holdout")
    result: dict[str, Any] = {
        "declared": isinstance(holdout, dict),
        "resolved": False,
        "mode": protocol.get("mode"),
        "name": holdout.get("name") if isinstance(holdout, dict) else None,
        "expected_count": holdout.get("expected_count") if isinstance(holdout, dict) else None,
        "count": 0,
        "grid_ids": [],
        "selector": holdout.get("selector") if isinstance(holdout, dict) else None,
        "default_seed": protocol.get("default_seed"),
        "error": None,
    }
    if not isinstance(holdout, dict):
        result["error"] = "模型未声明 evaluation_protocol.holdout，V1 规则下不能发起运行"
        return result
    if not compatible:
        result["error"] = "模型与数据契约不兼容，未解析留出范围"
        return result
    try:
        if protocol.get("mode") != "holdout":
            raise ValueError("V1 仅支持 mode=holdout 的留出协议")
        default_seed = protocol.get("default_seed")
        if isinstance(default_seed, bool) or not isinstance(default_seed, int) or default_seed < 0:
            raise ValueError("留出协议缺少有效的 default_seed")
        expected_count = holdout.get("expected_count")
        if isinstance(expected_count, bool) or not isinstance(expected_count, int) or expected_count <= 0:
            raise ValueError("留出协议缺少有效的 expected_count")
        selector = holdout.get("selector")
        if not isinstance(selector, dict):
            raise ValueError("留出协议缺少 selector")
        selector_type = selector.get("type")
        if selector_type not in HOLDOUT_SELECTOR_TYPES:
            raise ValueError(f"不支持的留出选择器类型：{selector_type}")
        selector_path = selector.get("path")
        id_column = selector.get("id_column")
        filter_column = selector.get("column")
        target_value = selector.get("value")
        if (
            not isinstance(selector_path, str)
            or not isinstance(id_column, str)
            or not isinstance(filter_column, str)
            or not isinstance(target_value, str)
            or not target_value.strip()
        ):
            raise ValueError("留出选择器字段不完整")
        target_value = target_value.strip()

        data_contract = data.capabilities.get("input_contract") or {}
        entity = data_contract.get("entity") or {}
        id_field = entity.get("id_field")
        id_order = data_contract.get("id_order") or {}
        id_order_path = id_order.get("path")
        id_order_column = id_order.get("column")
        if (
            id_order.get("format") != "csv"
            or not isinstance(id_order_path, str)
            or not isinstance(id_order_column, str)
        ):
            raise ValueError("数据包缺少可解析的 CSV id_order，无法核对留出范围")
        if id_column != id_field or id_order_column != id_field:
            raise ValueError(
                f"留出选择器的 id_column（{id_column}）必须与数据实体标识字段（{id_field}）一致"
            )

        root = _root().resolve()
        bundle = (_root() / data.storage_path / "bundle").resolve()
        if not bundle.is_relative_to(root) or not bundle.is_dir():
            raise ValueError("数据包存储文件缺失，无法解析留出范围")

        id_order_rows = read_bundle_csv(
            bundle_file(bundle, id_order_path, "数据 id_order"),
            [id_order_column],
            "数据 id_order",
        )
        id_order_ids = [(row.get(id_order_column) or "").strip() for row in id_order_rows]
        if not id_order_ids or any(not item for item in id_order_ids):
            raise ValueError("数据 id_order 中存在空实体标识")
        id_order_set = set(id_order_ids)

        rows = read_bundle_csv(
            bundle_file(bundle, selector_path, "留出选择器文件"),
            [filter_column, id_column],
            "留出选择器文件",
        )
        selected: list[str] = []
        for row in rows:
            if (row.get(filter_column) or "").strip() == target_value:
                selected_id = (row.get(id_column) or "").strip()
                if not selected_id:
                    raise ValueError("留出选择器匹配到的实体缺少标识")
                selected.append(selected_id)
        result["count"] = len(selected)
        if not selected:
            raise ValueError(f"留出选择器未匹配到任何实体（{filter_column} = {target_value}）")
        seen: set[str] = set()
        duplicates: list[str] = []
        for item in selected:
            if item in seen and item not in duplicates:
                duplicates.append(item)
            seen.add(item)
        if duplicates:
            raise ValueError(f"留出选择器匹配到重复实体标识：{', '.join(duplicates[:5])}")
        unknown_ids = [item for item in selected if item not in id_order_set]
        if unknown_ids:
            raise ValueError(f"留出选择器包含不在 id_order 中的实体标识：{', '.join(unknown_ids[:5])}")
        if len(selected) != expected_count:
            raise ValueError(f"留出范围数量不符：协议预期 {expected_count}，实际解析 {len(selected)}")
        result.update({"resolved": True, "grid_ids": selected, "count": len(selected), "error": None})
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        result["error"] = str(exc)
    return result


def _static_compatibility(
    model: RepresentationModelPackage, data: RepresentationDataPackage
) -> dict[str, Any]:
    model_contract = model.capabilities.get("input_contract") or {}
    data_contract = data.capabilities.get("input_contract") or {}
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    reasons: list[str] = []

    def add(check_id: str, label: str, passed: bool, detail: str):
        checks.append({"id": check_id, "label": label, "passed": bool(passed), "detail": detail})
        if not passed:
            reasons.append(detail)

    expected_schema = model.input_schema
    actual_schema = data.input_schema
    add("input_schema", "输入 schema 匹配", expected_schema == actual_schema, f"模型要求 {expected_schema}，数据提供 {actual_schema}")

    model_entity = model_contract.get("entity") or {}
    data_entity = data_contract.get("entity") or {}
    entity_ok = model_entity.get("type") == data_entity.get("type") and model_entity.get("id_field") == data_entity.get("id_field")
    add(
        "entity",
        "实体类型与标识字段匹配",
        entity_ok,
        f"模型要求 {model_entity.get('type')}/{model_entity.get('id_field')}，数据提供 {data_entity.get('type')}/{data_entity.get('id_field')}",
    )

    model_rows = model_contract.get("row_count")
    data_rows = data.capabilities.get("row_count")
    if model_rows is None:
        add("row_count", "行数约束", True, f"模型未限制行数，数据为 {data_rows} 行")
    else:
        add("row_count", "行数匹配", model_rows == data_rows, f"模型要求 {model_rows} 行，数据为 {data_rows} 行")

    required_features = model_contract.get("required_features") or []
    data_features = data.capabilities.get("feature_names") or []
    missing_features = [name for name in required_features if name not in data_features]
    add(
        "features",
        "所需特征齐全",
        not missing_features,
        "所需特征均已提供" if not missing_features else f"数据缺少特征：{', '.join(missing_features)}",
    )

    accepted_datasets = model_contract.get("accepted_datasets") or []
    pin_ok = True
    pin_detail = "模型未限定特定数据集"
    if accepted_datasets:
        pin_ok = any(
            item.get("dataset_id") == data.dataset_id and (not item.get("version") or item.get("version") == data.version)
            for item in accepted_datasets
        )
        pin_detail = "数据在模型声明的兼容数据集内" if pin_ok else "数据不在模型声明的 accepted_datasets 中"
    add("accepted_datasets", "数据集范围", pin_ok, pin_detail)

    compatible = all(item["passed"] for item in checks)
    model_task_ids = model.capabilities.get("task_ids") or []
    data_task_ids = data.capabilities.get("task_ids") or []
    label_tasks = data.capabilities.get("label_tasks") or []
    evaluation_tasks = [task for task in model_task_ids if task in label_tasks] if compatible else []
    common_tasks = [task for task in model_task_ids if task in data_task_ids] if compatible else []
    if not evaluation_tasks:
        warnings.append("该数据包没有与模型任务匹配的标签，只能预测，暂不能评估。")
    for training in model.capabilities.get("training_data") or []:
        if training.get("dataset_id") == data.dataset_id and (
            not training.get("version") or training.get("version") == data.version
        ):
            warnings.append("所选数据包出现在模型声明的 training_data 中，评估结果可能不是留出评估。")
            break
    if not data.capabilities.get("has_geometry"):
        warnings.append("数据包未声明空间信息，后续无法在地图上显示预测结果。")
    protocol = model.capabilities.get("evaluation_protocol")
    holdout = _resolve_holdout(model, data, compatible)
    if not protocol:
        warnings.append("模型包未声明 evaluation_protocol，不支持协议化评估，也不能按 V1 留出规则运行。")
    elif not holdout["declared"]:
        warnings.append("模型包未声明 evaluation_protocol.holdout 机读留出范围，不能按 V1 留出规则运行。")

    all_model_tasks_labelled = bool(model_task_ids) and all(task in label_tasks for task in model_task_ids)
    runtime = model_runtime_status(model)
    blocked = list(reasons)
    if not runtime["available"]:
        blocked.append(runtime["message"])
    if compatible and not holdout["resolved"]:
        blocked.append(str(holdout["error"] or "留出范围未解析"))
    return {
        "compatible": compatible,
        "checks": checks,
        "reasons": reasons,
        "warnings": warnings,
        "runtime": runtime,
        "can_infer": compatible and runtime["available"] and holdout["resolved"],
        "can_evaluate": compatible and runtime["available"] and holdout["resolved"] and all_model_tasks_labelled,
        "blocked_reasons": blocked,
        "evaluation_tasks": evaluation_tasks,
        "all_model_tasks_labelled": all_model_tasks_labelled,
        "common_tasks": common_tasks,
        "protocol": protocol,
        "holdout": holdout,
    }


def _ref_model(model: RepresentationModelPackage) -> dict[str, Any]:
    return {"id": model.id, "model_id": model.model_id, "name": model.display_name, "version": model.version}


def _ref_data(data: RepresentationDataPackage) -> dict[str, Any]:
    return {
        "id": data.id,
        "dataset_id": data.dataset_id,
        "name": data.display_name,
        "version": data.version,
        "row_count": data.capabilities.get("row_count"),
    }


def _run_count_map(session: Session, column: Any) -> dict[str, int]:
    rows = session.execute(select(column, func.count()).group_by(column)).all()
    return {str(key): int(count) for key, count in rows}


def _run_count(session: Session, package_type: str, package_id: str) -> int:
    column = RepresentationRun.model_package_id if package_type == "model" else RepresentationRun.data_package_id
    return int(session.scalar(select(func.count()).select_from(RepresentationRun).where(column == package_id)) or 0)


def _model_summary(
    model: RepresentationModelPackage,
    compatible_data: list[RepresentationDataPackage],
    run_count: int = 0,
) -> dict[str, Any]:
    runtime = model_runtime_status(model)
    return {
        "id": model.id,
        "kind": "model",
        "model_id": model.model_id,
        "version": model.version,
        "name": model.display_name,
        "description": model.description,
        "schema_version": model.schema_version,
        "input_schema": model.input_schema,
        "tasks": model.capabilities.get("tasks") or [],
        "runtime": {**runtime, "type": model.runtime_type, "adapter": model.runtime_adapter},
        "evaluation_protocol": model.capabilities.get("evaluation_protocol"),
        "compatible_data": [_ref_data(item) for item in compatible_data],
        "run_count": run_count,
        "has_model_card": bool(model.capabilities.get("model_card")),
        "size_bytes": model.size_bytes,
        "source_filename": model.source_filename,
        "archive_sha256": model.archive_sha256,
        "created_at": _iso(model.created_at),
        "validated_at": _iso(model.validated_at),
    }


def _data_summary(
    data: RepresentationDataPackage,
    compatible_models: list[RepresentationModelPackage],
    run_count: int = 0,
) -> dict[str, Any]:
    return {
        "id": data.id,
        "kind": "dataset",
        "dataset_id": data.dataset_id,
        "version": data.version,
        "name": data.display_name,
        "description": data.description,
        "schema_version": data.schema_version,
        "input_schema": data.input_schema,
        "row_count": data.capabilities.get("row_count"),
        "tasks": data.capabilities.get("tasks") or [],
        "label_tasks": data.capabilities.get("label_tasks") or [],
        "has_labels": bool(data.capabilities.get("has_labels")),
        "has_geometry": bool(data.capabilities.get("has_geometry")),
        "feature_names": data.capabilities.get("feature_names") or [],
        "compatible_models": [_ref_model(item) for item in compatible_models],
        "run_count": run_count,
        "size_bytes": data.size_bytes,
        "source_filename": data.source_filename,
        "archive_sha256": data.archive_sha256,
        "created_at": _iso(data.created_at),
        "validated_at": _iso(data.validated_at),
    }


def _model_detail(
    model: RepresentationModelPackage,
    compatible_data: list[RepresentationDataPackage],
    run_count: int = 0,
) -> dict[str, Any]:
    payload = _model_summary(model, compatible_data, run_count)
    payload.update(
        {
            "manifest": model.manifest,
            "validation": model.validation,
            "input_contract": model.capabilities.get("input_contract") or {},
            "training_data": model.capabilities.get("training_data") or [],
        }
    )
    return payload


def _data_detail(
    data: RepresentationDataPackage,
    compatible_models: list[RepresentationModelPackage],
    run_count: int = 0,
) -> dict[str, Any]:
    payload = _data_summary(data, compatible_models, run_count)
    payload.update(
        {
            "manifest": data.manifest,
            "validation": data.validation,
            "input_contract": data.capabilities.get("input_contract") or {},
        }
    )
    return payload


def _compatible_models_for(data: RepresentationDataPackage, models: list[RepresentationModelPackage]) -> list[RepresentationModelPackage]:
    return [model for model in models if _static_compatibility(model, data)["compatible"]]


def _compatible_data_for(model: RepresentationModelPackage, datasets: list[RepresentationDataPackage]) -> list[RepresentationDataPackage]:
    return [data for data in datasets if _static_compatibility(model, data)["compatible"]]


def list_models(session: Session) -> dict[str, Any]:
    models = _active_models(session)
    datasets = _active_data_packages(session)
    run_counts = _run_count_map(session, RepresentationRun.model_package_id)
    items = [
        _model_summary(model, _compatible_data_for(model, datasets), run_counts.get(model.id, 0))
        for model in models
    ]
    return {"items": items, "total": len(items)}


def list_data_packages(session: Session) -> dict[str, Any]:
    models = _active_models(session)
    datasets = _active_data_packages(session)
    run_counts = _run_count_map(session, RepresentationRun.data_package_id)
    items = [
        _data_summary(data, _compatible_models_for(data, models), run_counts.get(data.id, 0))
        for data in datasets
    ]
    return {"items": items, "total": len(items)}


def get_model(session: Session, package_id: str) -> dict[str, Any]:
    model = session.get(RepresentationModelPackage, package_id)
    if model is None or model.deleted_at is not None:
        _not_found("model")
    return _model_detail(
        model,
        _compatible_data_for(model, _active_data_packages(session)),
        _run_count(session, "model", model.id),
    )


def get_data_package(session: Session, package_id: str) -> dict[str, Any]:
    data = session.get(RepresentationDataPackage, package_id)
    if data is None or data.deleted_at is not None:
        _not_found("dataset")
    return _data_detail(
        data,
        _compatible_models_for(data, _active_models(session)),
        _run_count(session, "dataset", data.id),
    )


def get_compatibility(session: Session, model_package_id: str, data_package_id: str) -> dict[str, Any]:
    model = session.get(RepresentationModelPackage, model_package_id)
    if model is None or model.deleted_at is not None:
        _not_found("model")
    data = session.get(RepresentationDataPackage, data_package_id)
    if data is None or data.deleted_at is not None:
        _not_found("dataset")
    report = _static_compatibility(model, data)
    evaluation_ref = {
        "model": _ref_model(model),
        "data": _ref_data(data),
        **report,
    }
    return evaluation_ref


def model_upload_payload(session: Session, record: RepresentationModelPackage) -> dict[str, Any]:
    return _model_detail(
        record,
        _compatible_data_for(record, _active_data_packages(session)),
        _run_count(session, "model", record.id),
    )


def data_upload_payload(session: Session, record: RepresentationDataPackage) -> dict[str, Any]:
    return _data_detail(
        record,
        _compatible_models_for(record, _active_models(session)),
        _run_count(session, "dataset", record.id),
    )


def _delete_storage_path(path: Path, label: str) -> str | None:
    try:
        root = _root().resolve()
        target = path.resolve()
        if target == root or not target.is_relative_to(root):
            return f"{label}路径不在登记存储内，未清理"
        if target.exists():
            shutil.rmtree(target)
    except OSError as exc:
        return f"{label}清理失败：{exc}"
    return None


def delete_package(session: Session, expected_type: str, package_id: str) -> dict[str, Any]:
    """Delete an unreferenced package, or a package whose runs are all finished.

    Finished runs that reference the package are removed together with their
    result directories. Active runs block deletion so a package cannot vanish
    under the execution queue.
    """

    if expected_type not in {"model", "dataset"}:
        raise ValueError("expected_type must be model or dataset")
    package_class = RepresentationModelPackage if expected_type == "model" else RepresentationDataPackage
    run_column = RepresentationRun.model_package_id if expected_type == "model" else RepresentationRun.data_package_id
    reserve_writer(session)
    record = session.get(package_class, package_id)
    if record is None or record.deleted_at is not None:
        _not_found(expected_type)
    rows = session.execute(
        select(RepresentationRun.id, RepresentationRun.status).where(run_column == package_id)
    ).all()
    active_run_ids = [run_id for run_id, status in rows if status in ("queued", "running")]
    if active_run_ids:
        raise ApiProblem(
            409,
            "REPRESENTATION_PACKAGE_IN_USE",
            f"该{_kind_label(expected_type)}有正在排队或执行的运行，暂不能删除",
            {"active_run_ids": active_run_ids, "active_count": len(active_run_ids)},
        )
    run_ids = [run_id for run_id, _status in rows]
    natural_id = record.model_id if expected_type == "model" else record.dataset_id
    name = record.display_name
    version = record.version
    storage_path = record.storage_path
    try:
        if run_ids:
            session.execute(delete(RepresentationRun).where(RepresentationRun.id.in_(run_ids)))
        session.delete(record)
        session.commit()
    except IntegrityError as failure:
        session.rollback()
        raise ApiProblem(
            409,
            "REPRESENTATION_PACKAGE_IN_USE",
            f"该{_kind_label(expected_type)}仍被运行记录引用，暂不能删除",
        ) from failure
    except Exception:
        session.rollback()
        raise

    warnings: list[str] = []
    for run_id in run_ids:
        warning = _delete_storage_path(_root() / "runs" / run_id, f"运行 {run_id} 结果")
        if warning:
            warnings.append(warning)
    if isinstance(storage_path, str) and storage_path:
        warning = _delete_storage_path(_root() / storage_path, f"{_kind_label(expected_type)}文件")
        if warning:
            warnings.append(warning)
    else:
        warnings.append(f"{_kind_label(expected_type)}存储路径缺失，未清理包文件")
    return {
        "deleted": True,
        "kind": "model" if expected_type == "model" else "dataset",
        "id": package_id,
        "name": name,
        "natural_id": natural_id,
        "version": version,
        "deleted_runs": len(run_ids),
        "cleanup_warnings": warnings,
    }
