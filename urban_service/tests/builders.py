"""Package builders and test doubles shared by worker tests."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import shutil
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

import numpy as np
import torch

from urban_service.adapters.base import Adapter, AdapterKey, AdapterOutput, InferenceContext


FAKE_RUNTIME = {"type": "fake-runtime", "adapter": "fake-adapter-v1", "api_version": "1.0"}
FAKE_KEY = AdapterKey("fake-runtime", "fake-adapter-v1", "1.0")

SYNTHETIC_TASKS = ("alpha", "beta")
SYNTHETIC_SEEDS = (11, 12)
SYNTHETIC_GRID_IDS = ("G0", "G1", "G2", "G3", "G4")
SYNTHETIC_ROW_COUNT = 5
SYNTHETIC_POI_DIM = 7
SYNTHETIC_EMBEDDING_DIM = 4


class TinyBatchDependentEncoder(torch.nn.Module):
    """Small scriptable encoder whose per-row output depends on the whole batch.

    The batch mean makes it possible to prove that the adapter encodes every
    data row instead of only the requested output rows.
    """

    def __init__(self, poi_dim: int, flow_dim: int, embedding_dim: int):
        super().__init__()
        self.poi = torch.nn.Linear(poi_dim, embedding_dim)
        self.source = torch.nn.Linear(flow_dim, embedding_dim)
        self.destina = torch.nn.Linear(flow_dim, embedding_dim)

    def forward(self, poi: torch.Tensor, source: torch.Tensor, destina: torch.Tensor) -> torch.Tensor:
        combined = self.poi(poi) + self.source(source) + self.destina(destina)
        return combined - combined.mean(dim=0, keepdim=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _archive_bundle(bundle: Path, archive: Path) -> None:
    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                handle.write(path, path.relative_to(bundle).as_posix())


@dataclass(frozen=True)
class RegisteredPackage:
    package_id: str
    bundle: Path
    archive: Path
    sha256: str
    manifest: dict[str, Any]


def write_bundle(
    storage_root: Path,
    kind: str,
    package_id: str,
    manifest: dict[str, Any],
    files: dict[str, bytes | str] | None = None,
) -> RegisteredPackage:
    """Write a minimal registered package (bundle + source.zip) into storage."""

    package_dir = storage_root / kind / package_id
    bundle = package_dir / "bundle"
    bundle.mkdir(parents=True, exist_ok=True)
    write_json(bundle / "manifest.json", manifest)
    for relative, content in (files or {}).items():
        target = bundle / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    archive = package_dir / "source.zip"
    _archive_bundle(bundle, archive)
    return RegisteredPackage(package_id, bundle, archive, sha256_file(archive), manifest)


def copy_registered_package(
    storage_root: Path,
    kind: str,
    package_id: str,
    bundle_source: Path,
    zip_source: Path,
) -> RegisteredPackage:
    package_dir = storage_root / kind / package_id
    bundle = package_dir / "bundle"
    bundle.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(bundle_source, bundle)
    archive = package_dir / "source.zip"
    shutil.copy2(zip_source, archive)
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8-sig"))
    return RegisteredPackage(package_id, bundle, archive, sha256_file(archive), manifest)


def refresh_archive(package: RegisteredPackage) -> RegisteredPackage:
    """Rebuild source.zip after a test modified files inside the bundle."""

    _archive_bundle(package.bundle, package.archive)
    return replace(package, sha256=sha256_file(package.archive))


def edit_manifest(
    package: RegisteredPackage,
    mutate: Callable[[dict[str, Any]], None],
) -> RegisteredPackage:
    manifest = copy.deepcopy(package.manifest)
    mutate(manifest)
    write_json(package.bundle / "manifest.json", manifest)
    return replace(refresh_archive(package), manifest=manifest)


def fake_model_manifest(runtime: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "package_type": "model",
        "model_id": "fake-model",
        "version": "1.0.0",
        "runtime": dict(runtime or FAKE_RUNTIME),
    }


def fake_data_manifest() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "package_type": "dataset",
        "dataset_id": "fake-data",
        "version": "1.0.0",
    }


def fake_rows(context: InferenceContext) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for task_index, task in enumerate(context.tasks):
        for grid_index, grid_id in enumerate(context.output_grid_ids):
            raw = task_index * 100.0 + grid_index + 0.5
            rows.append(
                {
                    "grid_id": grid_id,
                    "task": task,
                    "seed": context.seed,
                    "raw_prediction": raw,
                    "prediction": raw * 2.0,
                }
            )
    return rows


class FakeAdapter(Adapter):
    key = FAKE_KEY

    def __init__(self, build: Callable[[InferenceContext], AdapterOutput] | None = None):
        self.build = build
        self.calls: list[InferenceContext] = []

    def infer(self, context: InferenceContext) -> AdapterOutput:
        self.calls.append(context)
        if self.build is not None:
            return self.build(context)
        return AdapterOutput(
            rows=fake_rows(context),
            encoded_row_count=max(len(context.output_grid_ids), 1),
        )


def infer_payload(
    model: RegisteredPackage,
    data: RegisteredPackage,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": "run-001",
        "runtime": dict(FAKE_RUNTIME),
        "model_package_id": model.package_id,
        "data_package_id": data.package_id,
        "model_archive_sha256": model.sha256,
        "data_archive_sha256": data.sha256,
        "tasks": ["alpha", "beta"],
        "seed": 7,
        "output_grid_ids": ["g1", "g2"],
    }
    payload.update(overrides)
    return payload


@dataclass(frozen=True)
class SyntheticPackages:
    storage_root: Path
    model: RegisteredPackage
    data: RegisteredPackage
    clip_min: float


def _build_views(
    poi: np.ndarray,
    source_matrix: np.ndarray,
    source_sum: np.ndarray,
    destina_matrix: np.ndarray,
    destina_sum: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    row_count = poi.shape[0]
    poi_view = np.ascontiguousarray(poi, dtype=np.float32)
    source_view = np.ascontiguousarray(
        np.concatenate([source_matrix, np.asarray(source_sum).reshape(row_count, 1)], axis=1),
        dtype=np.float32,
    )
    destina_view = np.ascontiguousarray(
        np.concatenate([destina_matrix, np.asarray(destina_sum).reshape(row_count, 1)], axis=1),
        dtype=np.float32,
    )
    return poi_view, source_view, destina_view


def _make_encoder(seed: int, poi_dim: int, flow_dim: int, embedding_dim: int) -> torch.jit.ScriptModule:
    torch.manual_seed(1000 + seed)
    module = TinyBatchDependentEncoder(poi_dim, flow_dim, embedding_dim)
    return torch.jit.script(module)


def build_synthetic_packages(
    storage_root: Path,
    *,
    clip_min: float = 0.0,
    clip_in_metadata: bool = False,
    sum_is_2d: bool = True,
    mutate_model: Callable[[dict[str, Any]], None] | None = None,
    mutate_data: Callable[[dict[str, Any]], None] | None = None,
) -> SyntheticPackages:
    """Create a tiny complete ComSRE-style model/data package pair."""

    model_id = "synthetic-model"
    data_id = "synthetic-data"
    model_bundle = storage_root / "models" / model_id / "bundle"
    data_bundle = storage_root / "data" / data_id / "bundle"
    model_bundle.mkdir(parents=True, exist_ok=True)
    data_bundle.mkdir(parents=True, exist_ok=True)

    row_count = SYNTHETIC_ROW_COUNT
    poi_dim = SYNTHETIC_POI_DIM
    embedding_dim = SYNTHETIC_EMBEDDING_DIM
    flow_dim = row_count + 1

    rng = np.random.default_rng(20261229)
    poi = rng.integers(0, 8, size=(row_count, poi_dim)).astype(np.int32)
    source_matrix = rng.normal(size=(row_count, row_count)).astype(np.float64)
    destina_matrix = rng.normal(size=(row_count, row_count)).astype(np.float64)
    source_sum = rng.normal(size=(row_count, 1)).astype(np.float64)
    destina_sum = rng.normal(size=(row_count, 1)).astype(np.float64)
    if not sum_is_2d:
        source_sum = source_sum.reshape(row_count)
        destina_sum = destina_sum.reshape(row_count)

    features = {
        "poi": ("features/poi_matrix.npy", poi),
        "source_matrix_norm": ("features/source_matrix_norm.npy", source_matrix),
        "source_sum": ("features/source_sum.npy", source_sum),
        "destina_matrix_norm": ("features/destina_matrix_norm.npy", destina_matrix),
        "destina_sum": ("features/destina_sum.npy", destina_sum),
    }
    for relative, array in features.values():
        target = data_bundle / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        np.save(target, array, allow_pickle=False)

    mapping_lines = ["region_index,grid_id,note"]
    mapping_lines.extend(f"R{index},{grid_id},synthetic" for index, grid_id in enumerate(SYNTHETIC_GRID_IDS))
    mapping_text = "\n".join(mapping_lines) + "\n"
    mapping_path = data_bundle / "mapping" / "grid_regions.csv"
    mapping_path.parent.mkdir(parents=True, exist_ok=True)
    mapping_path.write_text(mapping_text, encoding="utf-8")

    # The adapter must encode every row, so reference embeddings are computed once.
    poi_view, source_view, destina_view = _build_views(
        poi, source_matrix, source_sum, destina_matrix, destina_sum
    )
    embeddings: dict[int, np.ndarray] = {}
    for seed in SYNTHETIC_SEEDS:
        encoder = _make_encoder(seed, poi_dim, flow_dim, embedding_dim)
        encoder_path = model_bundle / "encoder" / f"encoder_seed{seed}.pt"
        encoder_path.parent.mkdir(parents=True, exist_ok=True)
        torch.jit.save(encoder, str(encoder_path))
        loaded = torch.jit.load(io.BytesIO(encoder_path.read_bytes()), map_location="cpu")
        with torch.inference_mode():
            embedding = loaded(
                torch.from_numpy(poi_view),
                torch.from_numpy(source_view),
                torch.from_numpy(destina_view),
            )
        embeddings[seed] = embedding.detach().cpu().numpy().astype(np.float32)

    head_rng = np.random.default_rng(4242)
    heads: dict[str, np.ndarray] = {}
    for task in SYNTHETIC_TASKS:
        coef = head_rng.normal(scale=0.25, size=(len(SYNTHETIC_SEEDS), embedding_dim)).astype(np.float32)
        intercept = np.empty(len(SYNTHETIC_SEEDS), dtype=np.float32)
        for index, seed in enumerate(SYNTHETIC_SEEDS):
            raw_without_bias = embeddings[seed] @ coef[index]
            midpoint = (float(raw_without_bias.min()) + float(raw_without_bias.max())) / 2.0
            intercept[index] = np.float32(-midpoint)
        heads[f"{task}_coef"] = coef
        heads[f"{task}_intercept"] = intercept
    heads_path = model_bundle / "heads" / "ridge_heads.npz"
    heads_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(heads_path, **heads)
    write_json(
        model_bundle / "heads" / "ridge_heads_metadata.json",
        {"prediction_clip_min": clip_min, "tasks": list(SYNTHETIC_TASKS), "seeds": list(SYNTHETIC_SEEDS)},
    )
    write_json(model_bundle / "encoder" / "inference_config.json", {"embedding_dim": embedding_dim})

    feature_shapes = {
        "poi": [row_count, poi_dim],
        "source_matrix_norm": [row_count, row_count],
        "source_sum": [row_count, 1] if sum_is_2d else [row_count],
        "destina_matrix_norm": [row_count, row_count],
        "destina_sum": [row_count, 1] if sum_is_2d else [row_count],
    }
    manifest_features = [
        {
            "name": "source_matrix_norm",
            "path": "features/source_matrix_norm.npy",
            "format": "npy",
            "shape": feature_shapes["source_matrix_norm"],
        },
        {"name": "poi", "path": "features/poi_matrix.npy", "format": "npy", "shape": feature_shapes["poi"]},
        {
            "name": "destina_sum",
            "path": "features/destina_sum.npy",
            "format": "npy",
            "shape": feature_shapes["destina_sum"],
        },
        {
            "name": "source_sum",
            "path": "features/source_sum.npy",
            "format": "npy",
            "shape": feature_shapes["source_sum"],
        },
        {
            "name": "destina_matrix_norm",
            "path": "features/destina_matrix_norm.npy",
            "format": "npy",
            "shape": feature_shapes["destina_matrix_norm"],
        },
        # Declared but not required for ComSRE inference; the file is deliberately absent.
        {"name": "od_counts", "path": "features/od_counts_missing.npy", "format": "npy", "shape": [row_count, row_count]},
    ]
    data_manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "package_type": "dataset",
        "dataset_id": "synthetic-grid",
        "version": "1.0.0",
        "tasks": [{"id": task, "name": task} for task in SYNTHETIC_TASKS],
        "input_contract": {
            "schema_id": "shenzhen-grid-comsre-v1",
            "entity": {"type": "grid", "id_field": "grid_id"},
            "row_count": row_count,
            "id_order": {"path": "mapping/grid_regions.csv", "format": "csv", "column": "grid_id"},
            "features": manifest_features,
        },
        # Labels are declared but deliberately absent: inference must not read them.
        "labels": {
            "tasks": {
                task: {"path": f"labels/{task}.missing.npy", "format": "npy", "shape": [row_count]}
                for task in SYNTHETIC_TASKS
            }
        },
    }

    artifacts: dict[str, str] = {
        f"encoder_seed{seed}": f"encoder/encoder_seed{seed}.pt" for seed in SYNTHETIC_SEEDS
    }
    artifacts["ridge_heads"] = "heads/ridge_heads.npz"
    config: dict[str, Any] = {
        "inference_config": "encoder/inference_config.json",
        "heads_metadata": "heads/ridge_heads_metadata.json",
        "default_seed": SYNTHETIC_SEEDS[0],
        "seeds": list(SYNTHETIC_SEEDS),
        "embedding_dim": embedding_dim,
    }
    if not clip_in_metadata:
        config["prediction_clip_min"] = clip_min
    model_manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "package_type": "model",
        "model_id": "synthetic-comsre",
        "version": "1.0.0",
        "tasks": [{"id": task, "name": task} for task in SYNTHETIC_TASKS],
        "runtime": {
            "type": "torchscript",
            "adapter": "comsre-tabular-v1",
            "api_version": "1.0",
            "artifacts": artifacts,
            "config": config,
        },
        "input_contract": {
            "schema_id": "shenzhen-grid-comsre-v1",
            "entity": {"type": "grid", "id_field": "grid_id"},
            "row_count": row_count,
            "required_features": [
                "poi",
                "source_matrix_norm",
                "source_sum",
                "destina_matrix_norm",
                "destina_sum",
            ],
        },
    }

    if mutate_model is not None:
        mutate_model(model_manifest)
    if mutate_data is not None:
        mutate_data(data_manifest)

    write_json(model_bundle / "manifest.json", model_manifest)
    write_json(data_bundle / "manifest.json", data_manifest)
    model = refresh_archive(
        RegisteredPackage(
            model_id,
            model_bundle,
            storage_root / "models" / model_id / "source.zip",
            "",
            model_manifest,
        )
    )
    data = refresh_archive(
        RegisteredPackage(
            data_id,
            data_bundle,
            storage_root / "data" / data_id / "source.zip",
            "",
            data_manifest,
        )
    )
    return SyntheticPackages(storage_root=storage_root, model=model, data=data, clip_min=clip_min)
