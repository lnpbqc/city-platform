"""Registry of trusted inference adapters."""

from __future__ import annotations

from collections.abc import Iterable

from ..contracts import AdapterInfo, RuntimeSelector
from ..errors import WorkerError
from .base import Adapter, AdapterKey


class AdapterRegistry:
    def __init__(self, adapters: Iterable[Adapter] = ()):
        self._adapters: dict[tuple[str, str, str], Adapter] = {}
        for adapter in adapters:
            self.register(adapter)

    @staticmethod
    def _key(adapter: Adapter) -> tuple[str, str, str]:
        return (adapter.key.runtime_type, adapter.key.adapter, adapter.key.api_version)

    def register(self, adapter: Adapter) -> None:
        key = self._key(adapter)
        if key in self._adapters:
            raise ValueError(f"Adapter already registered: {key}")
        self._adapters[key] = adapter

    def resolve(self, runtime: RuntimeSelector) -> Adapter:
        key = (runtime.type, runtime.adapter, runtime.api_version)
        adapter = self._adapters.get(key)
        if adapter is None:
            raise WorkerError(
                422,
                "UNSUPPORTED_RUNTIME",
                "当前 worker 不支持该模型的运行时或适配器",
                details={
                    "requested": {"runtime_type": key[0], "adapter": key[1], "api_version": key[2]},
                    "supported": [info.model_dump() for info in self.infos()],
                },
            )
        return adapter

    def infos(self) -> list[AdapterInfo]:
        return [
            AdapterInfo(runtime_type=key[0], adapter=key[1], api_version=key[2])
            for key in sorted(self._adapters)
        ]

    def keys(self) -> list[AdapterKey]:
        return [AdapterKey(*key) for key in sorted(self._adapters)]


def default_registry() -> AdapterRegistry:
    from .comsre_tabular import ComsreTabularAdapter

    return AdapterRegistry([ComsreTabularAdapter()])
