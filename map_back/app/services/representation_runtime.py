"""Worker capability probe and HTTP client for urban representation runs."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Any

import httpx


DEFAULT_SERVICE_URL = "http://127.0.0.1:18747"
HEALTH_TIMEOUT_SECONDS = 2.0
PROBE_TTL_SECONDS = 3.0
INFERENCE_TIMEOUT_SECONDS = 120.0

_probe_lock = Lock()
_probe_cache: dict[str, Any] | None = None
_probe_cached_at = 0.0


class WorkerCallError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def worker_config() -> tuple[str, dict[str, str]]:
    raw_url = os.environ.get("URBAN_SERVICE_URL", DEFAULT_SERVICE_URL)
    url = raw_url.strip().rstrip("/")
    token = os.environ.get("URBAN_SERVICE_TOKEN", "")
    headers = {"Authorization": "Bearer " + token} if token else {}
    return url, headers


def _unavailable(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {
        "available": False,
        "code": code,
        "message": message,
        "adapters": [],
        "runtime_versions": {},
        "checked_at": _now_iso(),
        **extra,
    }


def invalidate_runtime_cache() -> None:
    global _probe_cache, _probe_cached_at
    with _probe_lock:
        _probe_cache = None
        _probe_cached_at = 0.0


def _fetch_health(url: str, headers: dict[str, str]) -> dict[str, Any]:
    try:
        response = httpx.get(
            url + "/health",
            headers=headers,
            timeout=HEALTH_TIMEOUT_SECONDS,
            trust_env=False,
        )
    except (httpx.HTTPError, ValueError):
        return _unavailable(
            "worker_not_connected",
            "真实推理运行时尚未接入；无法连接 urban_service worker，请确认服务已启动。",
        )
    if response.status_code != 200:
        return _unavailable("worker_health_failed", f"真实推理运行时不健康（HTTP {response.status_code}）。")
    try:
        payload = response.json()
    except ValueError:
        return _unavailable("worker_health_failed", "真实推理运行时的健康检查返回了无效 JSON。")
    if not isinstance(payload, dict):
        return _unavailable("worker_health_failed", "真实推理运行时的健康检查返回了无效结构。")

    adapters: list[dict[str, str]] = []
    raw_adapters = payload.get("adapters")
    if isinstance(raw_adapters, list):
        for item in raw_adapters:
            if not isinstance(item, dict):
                continue
            runtime_type = item.get("runtime_type")
            adapter = item.get("adapter")
            api_version = item.get("api_version")
            if all(isinstance(value, str) and value for value in (runtime_type, adapter, api_version)):
                adapters.append(
                    {
                        "runtime_type": runtime_type,
                        "adapter": adapter,
                        "api_version": api_version,
                    }
                )
    if payload.get("ready") is not True:
        return _unavailable(
            "worker_not_ready",
            "真实推理运行时尚未就绪；请检查 worker 存储目录与适配器状态。",
            adapters=adapters,
        )
    if not adapters:
        return _unavailable("worker_not_ready", "真实推理运行时尚未就绪：未注册可用适配器。")
    runtime_versions = payload.get("runtime_versions")
    return {
        "available": True,
        "code": "ready",
        "message": "真实推理运行时已就绪。",
        "adapters": adapters,
        "runtime_versions": runtime_versions if isinstance(runtime_versions, dict) else {},
        "service_version": payload.get("service_version"),
        "api_version": payload.get("api_version"),
        "checked_at": _now_iso(),
    }


def probe_worker(force: bool = False) -> dict[str, Any]:
    global _probe_cache, _probe_cached_at
    now = monotonic()
    with _probe_lock:
        if not force and _probe_cache is not None and now - _probe_cached_at < PROBE_TTL_SECONDS:
            return copy.deepcopy(_probe_cache)
    url, headers = worker_config()
    if not url:
        result = _unavailable(
            "worker_not_connected",
            "真实推理运行时尚未接入；请配置并启动 urban_service worker。",
        )
    else:
        result = _fetch_health(url, headers)
    with _probe_lock:
        _probe_cache = copy.deepcopy(result)
        _probe_cached_at = monotonic()
    return copy.deepcopy(result)


def model_runtime_selector(model: Any) -> tuple[str | None, str | None, str | None]:
    manifest = getattr(model, "manifest", None)
    runtime = manifest.get("runtime") if isinstance(manifest, dict) else None
    capabilities = getattr(model, "capabilities", None)
    api_version = runtime.get("api_version") if isinstance(runtime, dict) else None
    if not isinstance(api_version, str) or not api_version.strip():
        api_version = capabilities.get("runtime_api_version") if isinstance(capabilities, dict) else None
    adapter = getattr(model, "runtime_adapter", None)
    if not isinstance(adapter, str) or not adapter:
        adapter = runtime.get("adapter") if isinstance(runtime, dict) else None
    runtime_type = getattr(model, "runtime_type", None)
    if not isinstance(runtime_type, str) or not runtime_type:
        runtime_type = runtime.get("type") if isinstance(runtime, dict) else None
    return (
        runtime_type if isinstance(runtime_type, str) and runtime_type else None,
        adapter if isinstance(adapter, str) and adapter else None,
        api_version.strip() if isinstance(api_version, str) and api_version.strip() else None,
    )


def model_runtime_status(model: Any) -> dict[str, Any]:
    status = probe_worker()
    runtime_type, adapter, api_version = model_runtime_selector(model)
    result = {**status, "type": runtime_type, "adapter": adapter, "api_version": api_version}
    if not status.get("available"):
        return result
    if not runtime_type or not adapter or not api_version:
        return {
            **result,
            "available": False,
            "code": "unsupported_runtime",
            "message": "当前推理运行时无法匹配该模型：模型未完整声明 runtime.type / adapter / api_version。",
        }
    matched = any(
        item.get("runtime_type") == runtime_type
        and item.get("adapter") == adapter
        and item.get("api_version") == api_version
        for item in status.get("adapters") or []
    )
    if not matched:
        return {
            **result,
            "available": False,
            "code": "unsupported_runtime",
            "message": f"当前推理运行时不支持模型运行时 {runtime_type}/{adapter}/{api_version}。",
        }
    return result


def call_worker_infer(payload: dict[str, Any]) -> dict[str, Any]:
    url, headers = worker_config()
    if not url:
        raise WorkerCallError(
            "REPRESENTATION_WORKER_UNAVAILABLE",
            "推理运行时尚未配置，请设置 URBAN_SERVICE_URL。",
        )
    try:
        response = httpx.post(
            url + "/v1/infer",
            json=payload,
            headers=headers,
            timeout=httpx.Timeout(INFERENCE_TIMEOUT_SECONDS, connect=2.0),
            trust_env=False,
        )
    except httpx.TimeoutException as failure:
        invalidate_runtime_cache()
        raise WorkerCallError(
            "REPRESENTATION_WORKER_TIMEOUT",
            "推理服务响应超时，请稍后重试。",
        ) from failure
    except (httpx.HTTPError, ValueError) as failure:
        invalidate_runtime_cache()
        raise WorkerCallError(
            "REPRESENTATION_WORKER_UNAVAILABLE",
            "推理服务暂不可用，请确认 urban_service worker 已启动。",
        ) from failure

    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code in (401, 403):
        raise WorkerCallError(
            "REPRESENTATION_WORKER_AUTH_FAILED",
            "推理服务鉴权失败，请核对两端共享令牌。",
            {"status": response.status_code},
        )
    if response.status_code != 200:
        worker_code = body.get("code") if isinstance(body, dict) else None
        worker_message = body.get("message") if isinstance(body, dict) else None
        worker_details = body.get("details") if isinstance(body, dict) else None
        code = "REPRESENTATION_WORKER_FAILED" if response.status_code >= 500 else "REPRESENTATION_WORKER_REJECTED"
        if isinstance(worker_message, str) and worker_message:
            message = f"推理服务拒绝了运行请求：{worker_message}"
        else:
            message = f"推理服务拒绝了运行请求（HTTP {response.status_code}）。"
        raise WorkerCallError(
            code,
            message,
            {
                "worker_status": response.status_code,
                "worker_code": worker_code,
                "worker_details": worker_details if isinstance(worker_details, dict) else {},
            },
        )
    if not isinstance(body, dict):
        raise WorkerCallError("REPRESENTATION_WORKER_RESPONSE_INVALID", "推理服务返回了无效的响应。")
    return body
