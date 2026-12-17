import asyncio
from contextlib import suppress
from threading import Event, Lock
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database import FILES_DIR, STORAGE_DIR, SessionLocal
from app.services.assets import (TILES_HEIGHT_FIELDS, asset_for_url, bind_asset_version, ensure_initial_version,
                                 inventory, layer_has_calibrated_tiles, lock_catalog, set_calibrated_layer)
from app.cruds.layers import next_layer_order
from app.models import Asset, AssetVersion, Layer
from app.schemas.layers import LayerInput, LayerMapStateInput, LayerOutput
from app.schemas.poi import PoiChange
from app.services.poi_mutations import rewrite as rewrite_poi
from app.services.uploads import GEOJSON_LIMIT, ZIP_LIMIT, cleanup, extract_tiles, receive, validate_geojson
from app.errors import ApiProblem, logger
from app.services.object_index import index_asset
from app.services.rendering import enqueue
from app.services.layer_catalog import layer_orderable
from app.services.asset_metadata import build_metadata

def create_layer(body: LayerInput, session: Session, *, asset: Asset | None = None, map_attached: bool = False, building_display='model'):
    lock_catalog(session)
    asset_id = asset.id if asset is not None else asset_for_url(session, body.url, body.type)
    layer = Layer(id=str(uuid4()), map_attached=map_attached, building_display=building_display,
                  map_opacity=.6 if building_display == 'heatmap' else 1, **body.model_dump())
    bind_asset_version(session, layer, asset_id)
    if layer_has_calibrated_tiles(session, layer):
        set_calibrated_layer(layer, session.get(AssetVersion, (asset_id, layer.asset_version)))
    layer.map_order = next_layer_order(session)
    layer.orderable = building_display == 'heatmap' or layer_orderable(session, layer)
    if asset_id:
        started = perf_counter()
        state = index_asset(session, session.get(Asset, asset_id), session.get(AssetVersion, (asset_id, layer.asset_version)))
        if session.info.get("upload"):
            logger.info("upload asset_id=%s stage=object_index duration_ms=%.2f", asset_id, (perf_counter() - started) * 1000)
            if not state or state.status != "ready":
                raise HTTPException(422, state.error if state else "对象索引建立失败")
    session.add(layer)
    if layer.asset_id:
        enqueue(session, layer.asset_id, layer.asset_version, layer.category)
    from app.services.geojson_stream import check_cancel
    check_cancel(None)
    if callback := session.info.get("before_publish"):
        callback()
    session.commit()
    if session.info.get("upload"):
        session.info["upload_committed"] = True
    session.refresh(layer)
    return layer


async def change_poi(layer_id: str, body: PoiChange, is_disconnected):
    temporary = STORAGE_DIR / "tmp" / str(uuid4())
    temporary.mkdir(parents=True)
    path = temporary / "poi.geojson"
    cancelled = Event()
    async def watch_disconnect():
        while True:
            if await is_disconnected():
                cancelled.set()
                return
            await asyncio.sleep(0.1)
    monitor = asyncio.create_task(watch_disconnect())
    def cancel():
        if cancelled.is_set():
            raise HTTPException(400, "上传已取消")
    try:
        def prepare():
            from app.services.geojson_stream import cancellation
            token = cancellation.set(cancel)
            try:
                with SessionLocal() as worker_session:
                    rewrite_poi(worker_session, layer_id, body, path)
            finally:
                cancellation.reset(token)
        await run_in_threadpool(prepare)
        cancel()
        monitor.cancel()
        with path.open("rb") as stream:
            file = UploadFile(stream, filename="poi.geojson")
            return await publish_layer_upload(is_disconnected, file, "POI", "geojson", "POI", "", "",
                                              poi_target=(layer_id, body.asset_id, body.version))
    finally:
        cancelled.set()
        monitor.cancel()
        await run_in_threadpool(cleanup, temporary)


_import_lock = Lock()


async def publish_layer_upload(
    is_disconnected, file: UploadFile, name: str, type: str, category: str,
    source: str, coordinate_description: str, *, poi_target: tuple[str, str, str] | None = None,
):
    identity = str(uuid4())
    temporary = STORAGE_DIR / "tmp" / identity
    published = FILES_DIR / identity
    temporary.mkdir(parents=True)
    cancelled = Event()
    progress_state = dict(phase='zip_prepare', operation='prepare', current_file='', files_done=0,
                          files_total=None, bytes_done=0, bytes_total=None,
                          phase_started=perf_counter(), operation_started=perf_counter())

    def progress(**changes):
        now = perf_counter()
        if 'phase' in changes and changes['phase'] != progress_state['phase']:
            changes['phase_started'] = now
        if 'operation' in changes:
            changes['operation_started'] = now
        progress_state.update(changes)

    def cancel():
        if cancelled.is_set():
            raise HTTPException(400, "上传已取消")
    def final_cancel():
        from anyio import from_thread
        if from_thread.run(is_disconnected):
            cancelled.set()
        cancel()
    async def watch_disconnect():
        last_report = perf_counter()
        while True:
            if await is_disconnected():
                cancelled.set()
                return
            now = perf_counter()
            if type == '3dtiles' and now - last_report >= 10:
                state = progress_state.copy()
                logger.info('upload asset_id=%s stage=progress phase=%s operation=%s current_file=%r '
                            'files_done=%s files_total=%s bytes_done=%s bytes_total=%s phase_ms=%.2f operation_ms=%.2f',
                            identity, state['phase'], state['operation'], state['current_file'], state['files_done'],
                            state['files_total'], state['bytes_done'], state['bytes_total'],
                            (now - state['phase_started']) * 1000, (now - state['operation_started']) * 1000)
                last_report = now
            await asyncio.sleep(0.1)
    monitor = asyncio.create_task(watch_disconnect())
    try:
        suffix = Path(file.filename or "").suffix.lower()
        if (type == "geojson" and suffix not in (".json", ".geojson")) or (type == "3dtiles" and suffix != ".zip"):
            raise HTTPException(422, "GeoJSON 请上传 .geojson/.json，3D Tiles 请上传 .zip")
        content = temporary / "content"
        content.mkdir()
        target = file.file
        if type == "geojson":
            target = content / "data.geojson"
            started = perf_counter()
            await receive(file, target, GEOJSON_LIMIT, cancel=cancel)
            logger.info("upload asset_id=%s stage=receive duration_ms=%.2f", identity, (perf_counter() - started) * 1000)
        return await run_in_threadpool(_publish_received, identity, temporary, published, target,
            file.filename, name, type, category, source, coordinate_description, poi_target, cancel, final_cancel,
            progress if type == '3dtiles' else None)
    finally:
        cancelled.set()
        monitor.cancel()
        with suppress(asyncio.CancelledError):
            await monitor
        await file.close()
        await run_in_threadpool(cleanup, temporary)


def _publish_received(identity, temporary, published, target, filename, name, type, category,
                      source, coordinate_description, poi_target, cancel, final_cancel, progress=None):
    from app.services.geojson_stream import cancellation
    if type == '3dtiles':
        if progress:
            progress(phase='zip_prepare', operation='seek_archive', current_file='')
        started = perf_counter()
        cancel()
        target.seek(0, 2)
        size = target.tell()
        target.seek(0)
        if size > ZIP_LIMIT:
            raise HTTPException(413, f"上传文件超过 {ZIP_LIMIT // 1024 ** 2} MiB 上限")
        if not size:
            raise HTTPException(422, "文件为空")
        logger.info("upload asset_id=%s stage=zip_prepare bytes=%s duration_ms=%.2f", identity, size, (perf_counter() - started) * 1000)
    if progress:
        progress(phase='wait_import_lock', operation='wait_import_lock', current_file='')
        logger.info('upload asset_id=%s stage=wait_import_lock', identity)
    while not _import_lock.acquire(timeout=0.1):
        cancel()
    if progress:
        logger.info('upload asset_id=%s stage=import_lock_acquired', identity)
    token = cancellation.set(cancel)
    try:
        cancel()
        content = temporary / "content"
        started = perf_counter()
        files = metadata = None
        if type == "geojson":
            validate_geojson(target)
        else:
            files = []
            target = extract_tiles(target, content, cancel=cancel,
                                   on_file=lambda path, size: files.append({'path': path, 'size': size}), progress=progress)
        logger.info("upload asset_id=%s stage=validate_or_extract duration_ms=%.2f", identity, (perf_counter() - started) * 1000)
        relative = target.relative_to(content).as_posix()
        if files is not None:
            if progress:
                progress(phase='prepare_metadata', operation='build_metadata', current_file=relative)
            started_metadata = perf_counter()
            metadata = build_metadata(content, files, relative, type)
            files = metadata['files']
            logger.info('upload asset_id=%s stage=metadata_prepared files=%s duration_ms=%.2f',
                        identity, len(files), (perf_counter() - started_metadata) * 1000)
        try:
            body = LayerInput(name=name, category=category, type=type, source=source, url=f"/data-files/{identity}/{relative}")
        except ValidationError as error:
            raise RequestValidationError(error.errors()) from error
        cancel()
        started = perf_counter()
        with SessionLocal() as session:
            session.info["upload"] = True
            session.info["before_publish"] = final_cancel
            result = _publish_asset(session, body, identity, content, published, filename, type, coordinate_description,
                                    poi_target, cancel, files=files, metadata=metadata, progress=progress)
            logger.info("upload asset_id=%s stage=publish_total duration_ms=%.2f", identity, (perf_counter() - started) * 1000)
            return LayerOutput.model_validate(result)
    finally:
        cancellation.reset(token)
        _import_lock.release()


def _publish_asset(session, body, identity, content, published, filename, type, coordinate_description, poi_target, cancel,
                   *, files=None, metadata=None, progress=None, map_attached=False, building_display='model'):
    owns_directory = False
    try:
        if progress:
            progress(phase='wait_catalog_lock', operation='wait_catalog_lock', current_file='')
        lock_catalog(session)
        if progress:
            progress(phase='register', operation='check_conflict', current_file='')
        layer = None
        if poi_target:
            layer_id, expected_asset, expected_version = poi_target
            layer = session.get(Layer, layer_id)
            if layer is None:
                raise HTTPException(404, "图层登记不存在")
            if (layer.asset_id, layer.asset_version) != (expected_asset, expected_version):
                raise ApiProblem(409, "POI_SNAPSHOT_CONFLICT", "POI 图层已更新，请重新加载后编辑")
            previous = session.get(Asset, expected_asset)
            if (layer.type != "geojson" or not previous
                    or previous.source_kind != "upload" or previous.protected or previous.status != "active"):
                raise HTTPException(422, "只能编辑本地上传的 POI 图层")
            body.name, body.source, body.category = layer.name, layer.source, layer.category
            coordinate_description = previous.coordinate_description
        if session.get(Asset, identity) is not None or published.exists() or published.is_symlink():
            raise ApiProblem(409, "ASSET_PUBLISH_CONFLICT", "上传目录已被占用，请重新上传")
        cancel()
        if progress:
            progress(operation='rename_directory')
        content.rename(published)
        owns_directory = True
        started = perf_counter()
        if files is None:
            files = inventory(FILES_DIR, identity)
            logger.info("upload asset_id=%s stage=file_inventory files=%s duration_ms=%.2f", identity, len(files), (perf_counter() - started) * 1000)
        if progress:
            progress(operation='register_asset')
        registration_started = perf_counter()
        original_name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1][:255] or None
        asset = Asset(id=identity, original_name=original_name, name=body.name, source=body.source,
                      coordinate_description=coordinate_description.strip() or ("WGS84，经纬度；高程单位：米" if type == "geojson" else ""),
                      type=type, entry_url=body.url, byte_size=sum(item["size"] for item in files),
                      file_count=len(files), uploaded_at=datetime.now(timezone.utc), status="active", error="")
        session.add(asset)
        session.flush()
        if metadata is None:
            metadata = build_metadata(published, files, body.url.removeprefix(f'/data-files/{identity}/'), type)
        ensure_initial_version(session, asset, metadata=metadata)
        cancel()
        if layer is not None:
            started = perf_counter()
            state = index_asset(session, asset)
            logger.info("upload asset_id=%s stage=object_index duration_ms=%.2f", identity, (perf_counter() - started) * 1000)
            if not state or state.status != "ready":
                raise HTTPException(422, state.error if state else "对象索引建立失败")
            layer.asset_id, layer.asset_version, layer.url = asset.id, asset.current_version, body.url
            enqueue(session, layer.asset_id, layer.asset_version, layer.category)
            layer.orderable = layer_orderable(session, layer)
            session.flush()
            result = LayerOutput.model_validate(layer)
            cancel()
            session.info["before_publish"]()
            session.commit()
            logger.info("upload asset_id=%s stage=asset_register duration_ms=%.2f", identity, (perf_counter() - registration_started) * 1000)
            return result
        result = create_layer(body, session, asset=asset, map_attached=map_attached, building_display=building_display)
        logger.info("upload asset_id=%s stage=asset_register duration_ms=%.2f", identity, (perf_counter() - registration_started) * 1000)
        return result
    except Exception:
        try:
            if owns_directory and not session.info.get("upload_committed"):
                cleanup(published)
        finally:
            session.rollback()
        raise


def update_layer(layer_id: str, body: LayerInput, session: Session):
    lock_catalog(session)
    layer = session.get(Layer, layer_id)
    if layer is None:
        raise HTTPException(404, "图层登记不存在")
    if layer.group_id:
        raise ApiProblem(409, 'OEM_MANAGED_LAYER', '识别图层由所属任务管理，请在任务中改名或重新发布')
    bind_asset_version(session, layer, asset_for_url(session, body.url, body.type), replace=layer.url != body.url, url=body.url)
    resource_changed = layer.url != body.url or layer.type != body.type
    if resource_changed:
        layer.map_attached = False
    for key, value in body.model_dump().items():
        setattr(layer, key, value)
    if layer_has_calibrated_tiles(session, layer):
        set_calibrated_layer(layer, session.get(AssetVersion, (layer.asset_id, layer.asset_version)))
    if resource_changed:
        layer.orderable = layer_orderable(session, layer)
    session.commit()
    session.refresh(layer)
    return layer


def update_layer_map_state(layer_id: str, body: LayerMapStateInput, session: Session):
    lock_catalog(session)
    layer = session.get(Layer, layer_id)
    if layer is None:
        raise HTTPException(404, "图层登记不存在")
    exclude = TILES_HEIGHT_FIELDS if layer_has_calibrated_tiles(session, layer) else None
    for key, value in body.model_dump(exclude_unset=True, exclude=exclude).items():
        setattr(layer, key, value)
    session.commit()
    session.refresh(layer)
    return layer


def delete_layer(layer_id: str, session: Session):
    lock_catalog(session)
    layer = session.get(Layer, layer_id)
    if layer is None:
        raise HTTPException(404, "图层登记不存在")
    if layer.group_id:
        raise ApiProblem(409, 'OEM_MANAGED_LAYER', '识别类别不可单独永久删除，请从地图移除或删除所属任务')
    session.delete(layer)
    session.commit()
