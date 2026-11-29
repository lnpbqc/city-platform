import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path

import rasterio
import torch
from fastapi import Depends, FastAPI, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from rasterio.io import MemoryFile

from .jobs import Jobs, MODEL_VERSION
from .models import Models


def create_app(storage=None, predictor=None, token=None, models=None):
    token = os.environ.get('OEM_SERVICE_TOKEN', '') if token is None else token
    root = Path(storage or os.environ.get('OEM_STORAGE', 'storage'))
    @asynccontextmanager
    async def lifespan(app):
        nonlocal models
        torch.set_num_threads(int(os.environ.get('OEM_CPU_THREADS', '4')))
        if models is None:
            models = Models(os.environ.get('OEM_MODEL_DIR', 'models'), os.environ.get('OEM_DEVICE', 'cpu'),
                            predictors={'fasterseg': predictor} if predictor is not None else None)
        app.state.jobs = Jobs(root, models)
        yield
        app.state.jobs.close()

    app = FastAPI(title='OEM 遥感解译推理服务', lifespan=lifespan)

    def authorize(authorization: str = Header(default='')):
        if token and not hmac.compare_digest(authorization, 'Bearer ' + token):
            raise HTTPException(401, '服务令牌无效')

    def record(identity):
        try:
            return app.state.jobs.get(identity)
        except KeyError:
            raise HTTPException(404, '任务不存在') from None

    @app.get('/health')
    def health():
        available = any(item['available'] for item in models.list())
        state = app.state.jobs.health()
        error = (state['error'] or '推理队列未运行') if not all((state['worker_alive'], state['storage_ready'])) else ''
        return {**state, 'ready': available and state['worker_alive'] and state['storage_ready'],
                'model_version': MODEL_VERSION, 'models': models.list(), 'device': str(models.device),
                'error': error or ('' if available else '没有可用模型'), 'job_purge': True}

    @app.get('/v1/models', dependencies=[Depends(authorize)])
    def model_list():
        return models.list()

    @app.post('/v1/jobs', status_code=202, dependencies=[Depends(authorize)])
    def submit(image: UploadFile, model_id: str = Form(default='fasterseg'),
               model_version: str | None = Form(default=None), idempotency_key: str | None = Header(default=None)):
        state = app.state.jobs.health()
        if not state['worker_alive'] or not state['storage_ready']:
            raise HTTPException(503, state['error'] or '推理队列未运行')
        info = models.info(model_id)
        if info is None:
            raise HTTPException(422, '未知识别模型')
        if not info['available']:
            raise HTTPException(503, info['error'])
        if model_version is not None and model_version != info['model_version']:
            raise HTTPException(409, '模型版本已变化，请重新选择后识别')
        # Input is a georeferenced RGB TIFF prepared by the main backend.
        data = image.file.read(256_000_001)
        if len(data) > 256_000_000:
            raise HTTPException(413, '输入文件超过 256 MB')
        try:
            with MemoryFile(data) as memory, memory.open() as source:
                if source.crs is None or source.count < 3 or source.dtypes[0] != 'uint8':
                    raise ValueError('需要地理配准的 uint8 RGB GeoTIFF')
                if source.width * source.height > 64_000_000:
                    raise ValueError('单批超过 6400 万像素，请拆分范围')
        except (rasterio.errors.RasterioError, ValueError) as failure:
            raise HTTPException(422, str(failure)) from failure
        try:
            return app.state.jobs.add(data, idempotency_key, model_id)
        except ValueError as failure:
            raise HTTPException(409, str(failure)) from failure
        except OSError as failure:
            raise HTTPException(503, '任务写入失败，请稍后重试') from failure

    @app.get('/v1/jobs/{identity}', dependencies=[Depends(authorize)])
    def get_job(identity: str):
        return record(identity)

    @app.delete('/v1/jobs/{identity}', dependencies=[Depends(authorize)])
    def cancel_job(identity: str, purge: bool = False):
        record(identity)
        return app.state.jobs.purge(identity) if purge else app.state.jobs.cancel(identity)

    @app.get('/v1/jobs/{identity}/artifacts', dependencies=[Depends(authorize)])
    def artifacts(identity: str):
        if record(identity)['status'] != 'succeeded':
            raise HTTPException(409, '任务尚未成功')
        return FileResponse(root / identity / 'artifacts.zip', filename='artifacts.zip')

    return app


app = create_app()
