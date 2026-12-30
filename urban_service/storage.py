"""Read-only access to registered model and data packages."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .contracts import ID_PATTERN, SHA256_PATTERN
from .errors import WorkerError


KIND_TYPES = {"models": "model", "data": "dataset"}


@dataclass(frozen=True)
class PackageLocation:
    package_id: str
    bundle: Path
    archive: Path
    manifest: dict[str, Any]
    archive_sha256: str


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段 {key}")
        result[key] = value
    return result


def load_json_file(path: Path, context: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
        value = json.loads(
            raw,
            object_pairs_hook=_unique_object,
            parse_constant=lambda constant: (_ for _ in ()).throw(ValueError(f"不允许非有限数值 {constant}")),
        )
    except (OSError, UnicodeError, ValueError) as failure:
        raise WorkerError(422, "MANIFEST_INVALID", f"{context} 不是有效的 UTF-8 JSON：{failure}") from failure
    if not isinstance(value, dict):
        raise WorkerError(422, "MANIFEST_INVALID", f"{context} 顶层必须是对象")
    return value


def package_file(bundle: Path, relative: Any, context: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise WorkerError(422, "PACKAGE_FILE_INVALID", f"{context} 缺少相对文件路径")
    text = relative.strip()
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
        raise WorkerError(422, "PACKAGE_FILE_INVALID", f"{context} 必须是包内相对 POSIX 路径")
    root = bundle.resolve()
    target = bundle.joinpath(*candidate.parts)
    try:
        resolved = target.resolve()
    except OSError as failure:
        raise WorkerError(422, "PACKAGE_FILE_INVALID", f"{context} 无法解析：{failure}") from failure
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise WorkerError(422, "PACKAGE_FILE_MISSING", f"{context} 指向的文件不存在或越出包根目录")
    return resolved


def resolve_package(
    storage_root: Path,
    kind: str,
    package_id: str,
    expected_archive_sha256: str,
) -> PackageLocation:
    if kind not in KIND_TYPES:
        raise ValueError("kind must be models or data")
    if not re.fullmatch(ID_PATTERN, package_id):
        raise WorkerError(422, "INVALID_PACKAGE_ID", "包 ID 格式无效")
    if not re.fullmatch(SHA256_PATTERN, expected_archive_sha256):
        raise WorkerError(422, "INVALID_ARCHIVE_HASH", "归档 SHA-256 格式无效")
    root = Path(storage_root).resolve()
    if not root.is_dir():
        raise WorkerError(503, "STORAGE_UNAVAILABLE", "推理存储目录不可用")
    kind_root = (root / kind).resolve()
    package_dir = (root / kind / package_id).resolve()
    if package_dir.parent != kind_root or not package_dir.is_dir():
        raise WorkerError(404, "PACKAGE_NOT_FOUND", "模型包或数据包不存在")
    bundle = (package_dir / "bundle").resolve()
    archive = (package_dir / "source.zip").resolve()
    if not bundle.is_relative_to(package_dir) or not bundle.is_dir():
        raise WorkerError(404, "PACKAGE_BUNDLE_MISSING", "包目录缺少已解压的 bundle", details={"package_id": package_id})
    if not archive.is_relative_to(package_dir) or not archive.is_file():
        raise WorkerError(404, "PACKAGE_ARCHIVE_MISSING", "包目录缺少原始 source.zip", details={"package_id": package_id})
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file() or not manifest_path.resolve().is_relative_to(bundle):
        raise WorkerError(404, "PACKAGE_MANIFEST_MISSING", "包缺少 manifest.json", details={"package_id": package_id})
    actual_sha256 = _sha256_file(archive)
    if actual_sha256 != expected_archive_sha256:
        raise WorkerError(
            409,
            "ARCHIVE_HASH_MISMATCH",
            "包归档 SHA-256 与登记值不一致，拒绝执行",
            details={"package_id": package_id, "expected": expected_archive_sha256, "actual": actual_sha256},
        )
    manifest = load_json_file(manifest_path, "manifest.json")
    expected_type = KIND_TYPES[kind]
    if manifest.get("package_type") != expected_type:
        raise WorkerError(
            422,
            "MANIFEST_TYPE_MISMATCH",
            f"包清单 package_type 应为 {expected_type}",
            details={"package_id": package_id, "package_type": manifest.get("package_type")},
        )
    return PackageLocation(
        package_id=package_id,
        bundle=bundle,
        archive=archive,
        manifest=manifest,
        archive_sha256=actual_sha256,
    )
