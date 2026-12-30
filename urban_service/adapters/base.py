"""Adapter protocol implemented by trusted, platform-owned model runtimes."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence


@dataclass(frozen=True)
class AdapterKey:
    runtime_type: str
    adapter: str
    api_version: str


@dataclass(frozen=True)
class InferenceContext:
    run_id: str
    model_bundle: Path
    data_bundle: Path
    model_manifest: dict[str, Any]
    data_manifest: dict[str, Any]
    tasks: Sequence[str]
    seed: int
    output_grid_ids: Sequence[str]


@dataclass
class AdapterOutput:
    rows: list[dict[str, Any]]
    encoded_row_count: int
    details: dict[str, Any] = field(default_factory=dict)


class Adapter(ABC):
    key: AdapterKey

    @abstractmethod
    def infer(self, context: InferenceContext) -> AdapterOutput:
        """Return predictions for every requested (task, grid_id) pair."""
