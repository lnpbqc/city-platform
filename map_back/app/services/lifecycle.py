from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.database import SessionLocal
from app.errors import logger
from app.services.rendering import render_queue, recover_retention
from app.services.layer_catalog import initialize_catalog
from app.services.timeseries import ensure_timeseries
from app.services.oem.worker import oem_queue
from app.services.oem.management import management_queue
from app.services.representation_runs import representation_queue

@asynccontextmanager
async def lifespan(application: FastAPI):
    started = perf_counter()
    await run_in_threadpool(recover_retention)
    logger.info("startup stage=retention_recovery duration_ms=%.2f", (perf_counter() - started) * 1000)
    with SessionLocal() as session:
        await run_in_threadpool(initialize_catalog, session)
        await run_in_threadpool(ensure_timeseries, session)
        session.commit()
    started = perf_counter()
    await run_in_threadpool(render_queue.acquire)
    oem_queue.start()
    management_queue.start()
    representation_queue.start()
    try:
        yield
    finally:
        await run_in_threadpool(representation_queue.close)
        await run_in_threadpool(management_queue.close)
        await run_in_threadpool(oem_queue.close)
        await run_in_threadpool(render_queue.release)
