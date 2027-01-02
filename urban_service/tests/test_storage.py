"""Security-boundary tests for read-only package access."""

from __future__ import annotations

from pathlib import Path

import pytest

from urban_service.errors import WorkerError
from urban_service.storage import load_json_file, package_file, resolve_package
from urban_service.tests.builders import write_bundle


def test_resolve_package_checks_archive_hash_and_returns_bundle(tmp_path: Path) -> None:
    package = write_bundle(tmp_path, "models", "model-1", {"package_type": "model"})
    location = resolve_package(tmp_path, "models", "model-1", package.sha256)

    assert location.package_id == "model-1"
    assert location.bundle == package.bundle.resolve()
    assert location.archive_sha256 == package.sha256
    assert location.manifest == {"package_type": "model"}


@pytest.mark.parametrize("package_id", ["../models/model-1", "a/b", "a\\b", ".hidden", "", "a b"])
def test_invalid_package_ids_are_rejected(tmp_path: Path, package_id: str) -> None:
    with pytest.raises(WorkerError) as caught:
        resolve_package(tmp_path, "models", package_id, "0" * 64)
    assert caught.value.code == "INVALID_PACKAGE_ID"
    assert caught.value.status_code == 422


@pytest.mark.parametrize("digest", ["", "abc", "A" * 64, "0" * 63, "0" * 65])
def test_invalid_archive_hashes_are_rejected(tmp_path: Path, digest: str) -> None:
    with pytest.raises(WorkerError) as caught:
        resolve_package(tmp_path, "models", "model-1", digest)
    assert caught.value.code == "INVALID_ARCHIVE_HASH"


def test_unavailable_storage_is_reported(tmp_path: Path) -> None:
    with pytest.raises(WorkerError) as caught:
        resolve_package(tmp_path / "missing", "models", "model-1", "0" * 64)
    assert caught.value.code == "STORAGE_UNAVAILABLE"
    assert caught.value.status_code == 503


def test_valid_package_file_is_resolved_inside_bundle(tmp_path: Path) -> None:
    package = write_bundle(tmp_path, "data", "data-1", {"package_type": "dataset"}, {"nested/file.bin": b"abc"})
    resolved = package_file(package.bundle, "nested/file.bin", "test")

    assert resolved == (package.bundle / "nested" / "file.bin").resolve()
    assert resolved.read_bytes() == b"abc"


@pytest.mark.parametrize(
    "relative",
    [
        "",
        None,
        "../outside.bin",
        "nested/../../outside.bin",
        "/absolute.bin",
        "C:/windows/file.bin",
        "nested\\file.bin",
        "nested//file.bin",
        "./file.bin",
        "nested/",
    ],
)
def test_unsafe_package_paths_are_rejected(tmp_path: Path, relative: object) -> None:
    package = write_bundle(tmp_path, "data", "data-1", {"package_type": "dataset"}, {"nested/file.bin": b"abc"})
    (package.bundle.parent / "outside.bin").write_bytes(b"outside")

    with pytest.raises(WorkerError) as caught:
        package_file(package.bundle, relative, "test")
    assert caught.value.code == "PACKAGE_FILE_INVALID"
    assert caught.value.status_code == 422


def test_missing_package_file_is_reported(tmp_path: Path) -> None:
    package = write_bundle(tmp_path, "data", "data-1", {"package_type": "dataset"})
    with pytest.raises(WorkerError) as caught:
        package_file(package.bundle, "missing.bin", "test")
    assert caught.value.code == "PACKAGE_FILE_MISSING"
    assert caught.value.status_code == 422


def test_json_loader_accepts_bom_and_rejects_ambiguous_or_non_finite_data(tmp_path: Path) -> None:
    valid = tmp_path / "valid.json"
    valid.write_bytes(b"\xef\xbb\xbf{\"ok\": true}")
    assert load_json_file(valid, "test") == {"ok": True}

    cases = {
        "duplicate.json": b'{"a": 1, "a": 2}',
        "nan.json": b'{"a": NaN}',
        "infinity.json": b'{"a": Infinity}',
        "array.json": b"[1, 2, 3]",
        "broken.json": b'{"a": ',
        "encoding.json": b"\xff\xfe\x00",
    }
    for name, payload in cases.items():
        path = tmp_path / name
        path.write_bytes(payload)
        with pytest.raises(WorkerError) as caught:
            load_json_file(path, name)
        assert caught.value.code == "MANIFEST_INVALID"
        assert caught.value.status_code == 422


def test_resolve_package_rejects_manifest_type_mismatch(tmp_path: Path) -> None:
    package = write_bundle(tmp_path, "models", "model-1", {"package_type": "dataset"})
    with pytest.raises(WorkerError) as caught:
        resolve_package(tmp_path, "models", "model-1", package.sha256)
    assert caught.value.code == "MANIFEST_TYPE_MISMATCH"
    assert caught.value.status_code == 422
