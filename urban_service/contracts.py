"""Request and response schemas for the urban representation worker."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator


ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$"
RUNTIME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,39}$"
VERSION_PATTERN = r"^[0-9]+(?:\.[0-9]+){1,2}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"
TASK_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
GRID_ID_MAX_LENGTH = 128
GRID_ID_LIMIT = 100_000


class RuntimeSelector(BaseModel):
    type: str = Field(pattern=RUNTIME_PATTERN)
    adapter: str = Field(pattern=RUNTIME_PATTERN)
    api_version: str = Field(pattern=VERSION_PATTERN)


class InferRequest(BaseModel):
    run_id: str = Field(pattern=ID_PATTERN)
    runtime: RuntimeSelector
    model_package_id: str = Field(pattern=ID_PATTERN)
    data_package_id: str = Field(pattern=ID_PATTERN)
    model_archive_sha256: str = Field(pattern=SHA256_PATTERN)
    data_archive_sha256: str = Field(pattern=SHA256_PATTERN)
    tasks: list[str] = Field(min_length=1, max_length=64)
    seed: int = Field(ge=0, le=2_147_483_647)
    output_grid_ids: list[str] = Field(min_length=1, max_length=GRID_ID_LIMIT)

    @field_validator("tasks")
    @classmethod
    def validate_tasks(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("tasks 不能包含重复任务")
        for value in values:
            if not re.fullmatch(TASK_PATTERN, value):
                raise ValueError(f"任务标识格式无效：{value}")
        return values

    @field_validator("output_grid_ids")
    @classmethod
    def validate_output_grid_ids(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("output_grid_ids 不能包含重复网格")
        for value in values:
            if not value or len(value) > GRID_ID_MAX_LENGTH or value != value.strip() or "\x00" in value:
                raise ValueError("output_grid_ids 包含空值、超长值或带首尾空白的网格 ID")
        return values


class AdapterInfo(BaseModel):
    runtime_type: str
    adapter: str
    api_version: str


class RuntimeVersions(BaseModel):
    service_version: str
    python: str
    torch: str
    numpy: str


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    ready: bool
    service_version: str
    api_version: str
    adapters: list[AdapterInfo]
    runtime_versions: RuntimeVersions
    storage_available: bool


class PredictionRow(BaseModel):
    grid_id: str
    task: str
    seed: int
    raw_prediction: float
    prediction: float


class InferenceInputs(BaseModel):
    model_package_id: str
    data_package_id: str
    model_archive_sha256: str
    data_archive_sha256: str
    encoded_row_count: int
    output_count: int


class InferResponse(BaseModel):
    run_id: str
    adapter: AdapterInfo
    tasks: list[str]
    seed: int
    inputs: InferenceInputs
    runtime_versions: RuntimeVersions
    rows: list[PredictionRow]
    elapsed_ms: float
