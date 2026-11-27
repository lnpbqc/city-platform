import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path

import rasterio
import torch
from fastapi import Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from rasterio.io import MemoryFile

from .inference import FasterSeg
from .jobs import Jobs, MODEL_VERSION


def create_app(storage=None, predictor=None, token=None):
    token = os.environ.get('OEM_SERVICE_TOKEN', '') if token is None else token
    root = Path(storage or os.environ.get('OEM_STORAGE', 'storage'))
    error = ''

    @asynccontextmanager
    async def lifespan(app):
        nonlocal predictor, error
        if predictor is None:
            try:
                models = Path(os.environ.get('OEM_MODEL_DIR', 'models'))
                device = os.environ.get('OEM_DEVICE', 'cpu')
                torch.set_num_threads(int(os.environ.get('OEM_CPU_THREADS', '4')))
                predictor = FasterSeg(models / 'arch_1.pt', models / 'weights1.pt', device)
            except Exception as failure:
                error = str(failure)
        app.state.jobs = Jobs(root, predictor)
        yield
        app.state.jobs.close()

    app = FastAPI(title='OEM FasterSeg 推理服务', lifespan=lifespan)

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
        return {'ready': predictor is not None, 'model_version': MODEL_VERSION,
                'device': str(getattr(predictor, 'device', 'cpu')), 'error': error, 'job_purge': True}

    @app.post('/v1/jobs', status_code=202, dependencies=[Depends(authorize)])
    def submit(image: UploadFile, idempotency_key: str | None = Header(default=None)):
        if predictor is None:
            raise HTTPException(503, '模型未就绪：' + error)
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
            return app.state.jobs.add(data, idempotency_key)
        except ValueError as failure:
            raise HTTPException(409, str(failure)) from failure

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
