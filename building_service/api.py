"""Local HTTP service for building outlines and heights."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
import hashlib
import hmac
import json
import logging
import os
import shutil
from pathlib import Path
from threading import Event, RLock
from time import perf_counter
from typing import Optional
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .inference import infer_geotiff
from .predictors import load_models


logger = logging.getLogger("uvicorn.error.building")
MAX_INPUT_BYTES = 256_000_000
ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")


def configured_inference():
    directory = ROOT / os.environ.get("BUILDING_MODEL_DIR", "models")
    device = os.environ.get("BUILDING_DEVICE", "auto")
    if device not in ("auto", "cpu", "cuda"):
        raise ValueError("BUILDING_DEVICE 应设为 auto、cpu 或 cuda")
    outlines, heights, selected_device = load_models(directory, device)

    def inference(path, *, footprints=None, cancelled=lambda: False, progress=None):
        def report_tiles(completed, total):
            logger.info("Building job %s outline tiles=%d/%d", Path(path).parent.name, completed, total)
            if progress is not None:
                progress("outline", completed, total)

        height_progress = partial(progress, "height") if progress is not None else None
        return infer_geotiff(path, outline=partial(outlines, cancelled=cancelled, progress=report_tiles),
                             height=partial(heights, cancelled=cancelled, progress=height_progress),
                             footprints=footprints, cancelled=cancelled)
    inference.device = selected_device
    return inference


def write_json(path, document):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


class Jobs:
    def __init__(self, root, infer):
        self.root = root
        self.infer = infer
        self.lock = RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.records = {}
        self.processing = None
        self.stopping = Event()
        for path in root.glob("*/job.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            identity = record["id"]
            self.records[identity] = record
            if record["status"] in ("queued", "running"):
                self.update(identity, status="failed", error="服务已重启，请重试推理")
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="building")

    def update(self, identity, **changes):
        record = {**self.records[identity], **changes}
        if record["status"] != "running":
            record.pop("progress", None)
        write_json(self.root / identity / "job.json", record)
        self.records[identity] = record
        return dict(record)

    def submit(self, data, key, footprints=None):
        digest = hashlib.sha256(data).hexdigest()
        if footprints is not None:
            digest = hashlib.sha256(digest.encode() + footprints).hexdigest()
        with self.lock:
            if self.stopping.is_set():
                raise HTTPException(503, "建筑服务正在停止，请重试")
            if key:
                for record in self.records.values():
                    if record["key"] == key:
                        if record["input_sha256"] != digest:
                            raise ValueError("幂等键已用于其他影像或轮廓")
                        return dict(record)
            identity = str(uuid4())
            directory = self.root / identity
            directory.mkdir()
            try:
                (directory / "input.tif").write_bytes(data)
                if footprints is not None:
                    (directory / "footprints.geojson").write_bytes(footprints)
                self.records[identity] = {
                    "id": identity, "key": key, "input_sha256": digest,
                    "status": "queued", "error": "",
                }
                queued = self.update(identity)
            except OSError:
                self.records.pop(identity, None)
                for name in ("input.tif", "footprints.geojson", "job.tmp"):
                    (directory / name).unlink(missing_ok=True)
                directory.rmdir()
                raise
            self.worker.submit(self.run, identity)
            return queued

    def shutdown(self):
        with self.lock:
            self.stopping.set()
        self.worker.shutdown(cancel_futures=True)

    def get(self, identity):
        with self.lock:
            return dict(self.records[identity])

    def cancel(self, identity):
        with self.lock:
            if self.records[identity]["status"] in ("queued", "running"):
                return self.update(identity, status="cancelled")
            return self.get(identity)

    def purge(self, identity, key=None):
        with self.lock:
            if key is not None:
                identity = next((record["id"] for record in self.records.values() if record["key"] == key), None)
            record = self.records.get(identity)
            if record is None:
                return {"purged": True}
            if identity == self.processing or record["status"] in ("queued", "running"):
                raise HTTPException(409, "推理还在运行，请停止后再删除")
            folder = (self.root / identity).resolve()
            if folder.parent != self.root.resolve():
                raise HTTPException(409, "任务目录无效")
            try:
                if folder.exists():
                    shutil.rmtree(folder)
            except OSError as failure:
                raise HTTPException(503, "暂时无法清理推理文件，请重试删除") from failure
            del self.records[identity]
            return {"purged": True}

    def run(self, identity):
        directory = self.root / identity
        cancelled = lambda: self.stopping.is_set() or self.get(identity)["status"] == "cancelled"

        def report_progress(stage, done, total):
            with self.lock:
                record = self.records[identity]
                if record["status"] == "running" and not self.stopping.is_set():
                    record["progress"] = {"stage": stage, "done": done, "total": total}

        try:
            with self.lock:
                if self.stopping.is_set() or identity not in self.records or self.records[identity]["status"] != "queued":
                    return
                self.processing = identity
                self.update(identity, status="running")
            started = perf_counter()
            logger.info("Building job %s started device=%s", identity, getattr(self.infer, "device", "unknown"))
            source = directory / "footprints.geojson"
            if source.is_file():
                footprints = json.loads(source.read_bytes())
                if not isinstance(footprints, dict):
                    raise ValueError("轮廓须为 WGS84 GeoJSON FeatureCollection")
                result = self.infer(directory / "input.tif", footprints=footprints, cancelled=cancelled,
                                    progress=report_progress)
            else:
                result = self.infer(directory / "input.tif", cancelled=cancelled, progress=report_progress)
            with self.lock:
                if self.records[identity]["status"] == "running":
                    if self.stopping.is_set():
                        raise InterruptedError("建筑服务正在停止")
                    write_json(directory / "buildings.geojson", result)
                    self.update(identity, status="succeeded")
                    logger.info("Building job %s succeeded elapsed_s=%.2f", identity, perf_counter() - started)
        except InterruptedError:
            with self.lock:
                if identity in self.records and self.records[identity]["status"] == "running":
                    self.update(identity, status="failed", error="服务停止，推理已中断，请重试")
        except Exception as failure:
            logger.exception("Building job %s failed", identity)
            with self.lock:
                if identity in self.records and self.records[identity]["status"] in ("queued", "running"):
                    try:
                        self.update(identity, status="failed", error=str(failure))
                    except OSError:
                        self.records[identity].pop("progress", None)
                        self.records[identity].update(status="failed", error="任务状态写入失败")
                        logger.exception("Cannot persist Building job %s", identity)
        finally:
            with self.lock:
                if self.processing == identity:
                    self.processing = None


def create_app(storage=None, load_inference=configured_inference, token=None):
    root = Path(storage) if storage is not None else ROOT / os.environ.get("BUILDING_STORAGE", "storage")
    token = os.environ.get("BUILDING_TOKEN", "") if token is None else token

    @asynccontextmanager
    async def lifespan(app):
        try:
            infer, error = load_inference(), ""
        except Exception as failure:
            logger.warning("Building model unavailable: %s", failure)
            infer, error = None, str(failure)
        app.state.model_error = error
        app.state.jobs = Jobs(root, infer)
        try:
            yield
        finally:
            app.state.jobs.shutdown()

    app = FastAPI(title="建筑轮廓与高度推理服务", lifespan=lifespan)

    def authorize(authorization: str = Header(default="")):
        if token and not hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "服务令牌无效")

    def record(identity):
        try:
            return app.state.jobs.get(identity)
        except KeyError:
            raise HTTPException(404, "任务不存在") from None

    @app.get("/health")
    def health():
        infer = app.state.jobs.infer
        return {"ready": infer is not None, "error": app.state.model_error,
                "device": getattr(infer, "device", "cpu")}

    @app.post("/v1/jobs", status_code=202, dependencies=[Depends(authorize)])
    def submit(image: UploadFile, footprints: Optional[UploadFile] = None,
               idempotency_key: Optional[str] = Header(default=None)):
        if app.state.jobs.infer is None:
            raise HTTPException(503, app.state.model_error)
        data = image.file.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise HTTPException(413, "输入文件超过 256 MB")
        vector = footprints.file.read(MAX_INPUT_BYTES + 1) if footprints is not None else None
        if vector is not None and len(vector) > MAX_INPUT_BYTES:
            raise HTTPException(413, "建筑轮廓文件超过 256 MB")
        try:
            return app.state.jobs.submit(data, idempotency_key, vector)
        except ValueError as failure:
            raise HTTPException(409, str(failure)) from failure
        except OSError as failure:
            raise HTTPException(503, "任务写入失败，请稍后重试") from failure

    @app.get("/v1/jobs/{identity}", dependencies=[Depends(authorize)])
    def status(identity: str):
        return record(identity)

    @app.delete("/v1/jobs/{identity}", dependencies=[Depends(authorize)])
    def cancel(identity: str, purge: bool = False, idempotency_key: str | None = None):
        if purge:
            return app.state.jobs.purge(identity, idempotency_key)
        record(identity)
        return app.state.jobs.cancel(identity)

    @app.get("/v1/jobs/{identity}/artifacts", dependencies=[Depends(authorize)])
    def artifacts(identity: str):
        if record(identity)["status"] != "succeeded":
            raise HTTPException(409, "任务尚未成功")
        return FileResponse(root / identity / "buildings.geojson", media_type="application/geo+json",
                            filename="buildings.geojson")

    return app


app = create_app()
