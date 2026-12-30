"""Synthetic-package tests for the trusted ComSRE TorchScript adapter."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pytest
import torch

from urban_service.adapters.base import AdapterOutput, InferenceContext
from urban_service.adapters.comsre_tabular import ComsreTabularAdapter
from urban_service.errors import WorkerError
from urban_service.tests.builders import (
    SYNTHETIC_EMBEDDING_DIM,
    SYNTHETIC_GRID_IDS,
    SYNTHETIC_ROW_COUNT,
    SYNTHETIC_SEEDS,
    SYNTHETIC_TASKS,
    SyntheticPackages,
    build_synthetic_packages,
    refresh_archive,
)


@pytest.fixture
def synthetic(tmp_path: Path) -> SyntheticPackages:
    return build_synthetic_packages(tmp_path / "storage")


def run_adapter(
    packages: SyntheticPackages,
    *,
    tasks: Sequence[str] = SYNTHETIC_TASKS,
    seed: int = SYNTHETIC_SEEDS[0],
    output_grid_ids: Sequence[str] = SYNTHETIC_GRID_IDS,
) -> AdapterOutput:
    context = InferenceContext(
        run_id="unit-run",
        model_bundle=packages.model.bundle,
        data_bundle=packages.data.bundle,
        model_manifest=packages.model.manifest,
        data_manifest=packages.data.manifest,
        tasks=list(tasks),
        seed=seed,
        output_grid_ids=list(output_grid_ids),
    )
    return ComsreTabularAdapter().infer(context)


def reference_rows(
    packages: SyntheticPackages,
    *,
    tasks: Sequence[str] = SYNTHETIC_TASKS,
    seed: int = SYNTHETIC_SEEDS[0],
    output_grid_ids: Sequence[str] = SYNTHETIC_GRID_IDS,
) -> list[dict[str, Any]]:
    """Independent NumPy/TorchScript reference for the synthetic package."""

    data_bundle = packages.data.bundle
    model_bundle = packages.model.bundle
    data_contract = packages.data.manifest["input_contract"]
    feature_paths = {item["name"]: item["path"] for item in data_contract["features"]}
    arrays = {
        name: np.load(data_bundle / feature_paths[name], allow_pickle=False)
        for name in (
            "poi",
            "source_matrix_norm",
            "source_sum",
            "destina_matrix_norm",
            "destina_sum",
        )
    }
    id_order = data_contract["id_order"]
    with (data_bundle / id_order["path"]).open(encoding="utf-8-sig", newline="") as handle:
        grid_ids = [str(row[id_order["column"]]) for row in csv.DictReader(handle)]
    count = len(grid_ids)
    assert count == SYNTHETIC_ROW_COUNT
    poi_view = np.ascontiguousarray(arrays["poi"], dtype=np.float32)
    source_view = np.ascontiguousarray(
        np.concatenate([arrays["source_matrix_norm"], arrays["source_sum"].reshape(count, 1)], axis=1),
        dtype=np.float32,
    )
    destina_view = np.ascontiguousarray(
        np.concatenate([arrays["destina_matrix_norm"], arrays["destina_sum"].reshape(count, 1)], axis=1),
        dtype=np.float32,
    )
    encoder = torch.jit.load(
        io.BytesIO((model_bundle / "encoder" / f"encoder_seed{seed}.pt").read_bytes()),
        map_location="cpu",
    )
    with torch.inference_mode():
        embedding = encoder(
            torch.from_numpy(poi_view),
            torch.from_numpy(source_view),
            torch.from_numpy(destina_view),
        ).numpy()
    config = packages.model.manifest["runtime"]["config"]
    seeds = list(config["seeds"])
    seed_index = seeds.index(seed)
    metadata = json.loads((model_bundle / "heads" / "ridge_heads_metadata.json").read_text(encoding="utf-8"))
    clip_min = float(packages.clip_min if "prediction_clip_min" in config else metadata["prediction_clip_min"])
    index_by_id = {grid_id: index for index, grid_id in enumerate(grid_ids)}
    rows: list[dict[str, Any]] = []
    with np.load(model_bundle / "heads" / "ridge_heads.npz", allow_pickle=False) as heads:
        for task in tasks:
            coef = heads[f"{task}_coef"][seed_index]
            intercept = heads[f"{task}_intercept"][seed_index]
            raw = embedding @ coef + intercept
            prediction = np.maximum(raw, clip_min)
            for grid_id in output_grid_ids:
                index = index_by_id[grid_id]
                rows.append(
                    {
                        "task": task,
                        "grid_id": grid_id,
                        "seed": seed,
                        "raw_prediction": float(raw[index]),
                        "prediction": float(prediction[index]),
                    }
                )
    return rows


def assert_matches(actual: AdapterOutput, expected: list[dict[str, Any]]) -> None:
    assert len(actual.rows) == len(expected)
    for got, want in zip(actual.rows, expected, strict=True):
        assert (got["task"], got["grid_id"], got["seed"]) == (want["task"], want["grid_id"], want["seed"])
        assert got["raw_prediction"] == pytest.approx(want["raw_prediction"], abs=1e-5, rel=0)
        assert got["prediction"] == pytest.approx(want["prediction"], abs=1e-5, rel=0)


def assert_contract_error(packages: SyntheticPackages, **kwargs: Any) -> WorkerError:
    with pytest.raises(WorkerError) as caught:
        run_adapter(packages, **kwargs)
    assert caught.value.code == "COMSRE_CONTRACT_INVALID"
    assert caught.value.status_code == 422
    return caught.value


def test_predictions_match_reference_and_request_order(synthetic: SyntheticPackages) -> None:
    tasks = ["beta", "alpha"]
    grid_ids = ["G4", "G1"]
    output = run_adapter(synthetic, tasks=tasks, output_grid_ids=grid_ids)

    assert output.encoded_row_count == SYNTHETIC_ROW_COUNT
    assert output.details == {"embedding_dim": SYNTHETIC_EMBEDDING_DIM, "task_count": 2}
    assert [(row["task"], row["grid_id"]) for row in output.rows] == [
        (task, grid_id) for task in tasks for grid_id in grid_ids
    ]
    assert_matches(output, reference_rows(synthetic, tasks=tasks, output_grid_ids=grid_ids))


def test_all_rows_are_encoded_even_when_only_a_subset_is_requested(synthetic: SyntheticPackages) -> None:
    # The synthetic encoder is batch-dependent, so encoding only the two
    # requested rows would produce different numbers.
    output = run_adapter(synthetic, output_grid_ids=["G4", "G1"])

    assert output.encoded_row_count == SYNTHETIC_ROW_COUNT
    assert_matches(output, reference_rows(synthetic, output_grid_ids=["G4", "G1"]))


def test_clipping_keeps_raw_predictions_and_clamps_only_predictions(synthetic: SyntheticPackages) -> None:
    output = run_adapter(synthetic)
    raw_values = [row["raw_prediction"] for row in output.rows]

    assert min(raw_values) < 0, "fixture must exercise clipping"
    assert max(raw_values) > 0, "fixture must also contain unclipped rows"
    for row in output.rows:
        assert row["prediction"] == pytest.approx(max(row["raw_prediction"], 0.0), abs=1e-6, rel=0)
        if row["raw_prediction"] < 0:
            assert row["prediction"] == 0.0


def test_seed_selects_its_own_encoder_and_ridge_head(synthetic: SyntheticPackages) -> None:
    first = run_adapter(synthetic, tasks=["alpha"], seed=11, output_grid_ids=["G0", "G1"])
    second = run_adapter(synthetic, tasks=["alpha"], seed=12, output_grid_ids=["G0", "G1"])

    assert_matches(first, reference_rows(synthetic, tasks=["alpha"], seed=11, output_grid_ids=["G0", "G1"]))
    assert_matches(second, reference_rows(synthetic, tasks=["alpha"], seed=12, output_grid_ids=["G0", "G1"]))
    assert [row["raw_prediction"] for row in first.rows] != [row["raw_prediction"] for row in second.rows]


def test_models_with_one_dimensional_flow_totals_are_supported(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage", sum_is_2d=False)
    output = run_adapter(packages)
    assert_matches(output, reference_rows(packages))


def test_clip_minimum_can_come_from_heads_metadata(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage", clip_min=0.25, clip_in_metadata=True)
    output = run_adapter(packages)
    assert_matches(output, reference_rows(packages))
    assert all(row["prediction"] >= 0.25 - 1e-6 for row in output.rows)


def test_labels_and_unused_features_are_not_required(synthetic: SyntheticPackages) -> None:
    assert not (synthetic.data.bundle / "labels").exists()
    assert not (synthetic.data.bundle / "features" / "od_counts_missing.npy").exists()
    output = run_adapter(synthetic)
    assert_matches(output, reference_rows(synthetic))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tasks": ["alpha", "gamma"]},
        {"seed": 99},
        {"output_grid_ids": ["G0", "GX"]},
    ],
)
def test_requests_outside_declared_tasks_seeds_or_grids_are_rejected(
    synthetic: SyntheticPackages, kwargs: dict[str, Any]
) -> None:
    assert_contract_error(synthetic, **kwargs)


def test_wrong_input_schema_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        manifest["input_contract"]["schema_id"] = "another-schema"

    packages = build_synthetic_packages(tmp_path / "storage", mutate_model=mutate)
    assert_contract_error(packages)


def test_missing_required_feature_declaration_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        manifest["input_contract"]["required_features"].remove("destina_sum")

    packages = build_synthetic_packages(tmp_path / "storage", mutate_model=mutate)
    assert_contract_error(packages)


def test_row_count_mismatch_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        manifest["input_contract"]["row_count"] = 4

    packages = build_synthetic_packages(tmp_path / "storage", mutate_model=mutate)
    assert_contract_error(packages)


def test_feature_array_shape_mismatch_is_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage")
    np.save(packages.data.bundle / "features" / "poi_matrix.npy", np.zeros((4, 7), dtype=np.int32), allow_pickle=False)
    packages = replace(packages, data=refresh_archive(packages.data))
    error = assert_contract_error(packages)
    assert "第一维" in error.message


def test_non_finite_feature_value_is_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage")
    path = packages.data.bundle / "features" / "source_sum.npy"
    array = np.load(path, allow_pickle=False)
    array[0, 0] = np.nan
    np.save(path, array, allow_pickle=False)
    packages = replace(packages, data=refresh_archive(packages.data))
    error = assert_contract_error(packages)
    assert "NaN" in error.message


def test_declared_non_npy_feature_format_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        for feature in manifest["input_contract"]["features"]:
            if feature["name"] == "poi":
                feature["format"] = "npz"

    packages = build_synthetic_packages(tmp_path / "storage", mutate_data=mutate)
    error = assert_contract_error(packages)
    assert "npy" in error.message


def test_pickled_feature_array_is_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage")
    path = packages.data.bundle / "features" / "source_sum.npy"
    np.save(path, np.array([{"payload": index} for index in range(SYNTHETIC_ROW_COUNT)], dtype=object))
    packages = replace(packages, data=refresh_archive(packages.data))
    with pytest.raises(WorkerError) as caught:
        run_adapter(packages)
    assert caught.value.code == "COMSRE_FEATURE_INVALID"
    assert caught.value.status_code == 422


def test_feature_path_escaping_bundle_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        for feature in manifest["input_contract"]["features"]:
            if feature["name"] == "poi":
                feature["path"] = "../outside.npy"

    packages = build_synthetic_packages(tmp_path / "storage", mutate_data=mutate)
    (packages.data.bundle.parent / "outside.npy").write_bytes(b"not allowed")
    with pytest.raises(WorkerError) as caught:
        run_adapter(packages)
    assert caught.value.code == "PACKAGE_FILE_INVALID"
    assert caught.value.status_code == 422


def test_non_finite_ridge_parameters_are_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage")
    heads_path = packages.model.bundle / "heads" / "ridge_heads.npz"
    with np.load(heads_path, allow_pickle=False) as archive:
        heads = {name: archive[name].copy() for name in archive.files}
    heads["alpha_coef"][0, 0] = np.nan
    np.savez(heads_path, **heads)
    packages = replace(packages, model=refresh_archive(packages.model))
    error = assert_contract_error(packages)
    assert "NaN" in error.message


def test_missing_ridge_task_head_is_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage")
    heads_path = packages.model.bundle / "heads" / "ridge_heads.npz"
    with np.load(heads_path, allow_pickle=False) as archive:
        heads = {name: archive[name].copy() for name in archive.files}
    del heads["beta_intercept"]
    np.savez(heads_path, **heads)
    packages = replace(packages, model=refresh_archive(packages.model))
    error = assert_contract_error(packages)
    assert "Ridge 头缺少任务参数" in error.message


def test_missing_encoder_artifact_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        del manifest["runtime"]["artifacts"]["encoder_seed11"]

    packages = build_synthetic_packages(tmp_path / "storage", mutate_model=mutate)
    with pytest.raises(WorkerError) as caught:
        run_adapter(packages, seed=11)
    assert caught.value.code == "PACKAGE_FILE_INVALID"
    assert caught.value.status_code == 422


def test_missing_prediction_clip_minimum_is_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage", clip_in_metadata=True)
    metadata_path = packages.model.bundle / "heads" / "ridge_heads_metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    del metadata["prediction_clip_min"]
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    packages = replace(packages, model=refresh_archive(packages.model))
    error = assert_contract_error(packages)
    assert "prediction_clip_min" in error.message


def test_empty_seed_list_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        manifest["runtime"]["config"]["seeds"] = []

    packages = build_synthetic_packages(tmp_path / "storage", mutate_model=mutate)
    error = assert_contract_error(packages)
    assert "seeds" in error.message


def test_duplicate_entity_ids_in_id_order_are_rejected(tmp_path: Path) -> None:
    packages = build_synthetic_packages(tmp_path / "storage")
    mapping_path = packages.data.bundle / "mapping" / "grid_regions.csv"
    lines = mapping_path.read_text(encoding="utf-8").splitlines()
    lines[2] = lines[1]
    mapping_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    packages = replace(packages, data=refresh_archive(packages.data))
    error = assert_contract_error(packages)
    assert "重复实体标识" in error.message


def test_data_schema_mismatch_is_rejected(tmp_path: Path) -> None:
    def mutate(manifest: dict[str, Any]) -> None:
        manifest["input_contract"]["schema_id"] = "shenzhen-grid-comsre-v2"

    packages = build_synthetic_packages(tmp_path / "storage", mutate_data=mutate)
    assert_contract_error(packages)
