"""Stream a coherent 3D Tiles ZIP using bounded chunks and ZIP64 support."""
import os
import shutil
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile
from time import perf_counter

from app.errors import ApiProblem, logger
from app.models import Asset, AssetVersion
from app.services.assets import lock_catalog, tiles_zip_filename, published_location, version_file
from app.services.tiles_calibration import temporary_tile_directory

CHUNK_SIZE = 1024 * 1024


def download_version(session, asset_id, version=None, *, revision=None, snapshot=True):
    started = perf_counter()
    lock_catalog(session)
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise ApiProblem(404, "ASSET_NOT_FOUND", "文件资产不存在")
    if asset.status != "active":
        raise ApiProblem(409, "TILES_SOURCE_UNAVAILABLE", "模型资产不可用或正在删除")
    if asset.type != "3dtiles" or asset.source_kind == "external":
        raise ApiProblem(422, "TILES_EXPORT_UNSUPPORTED", "只能下载本地 3D Tiles 模型的版本压缩包")
    version = version or asset.current_version
    record = session.get(AssetVersion, (asset_id, version))
    if record is None:
        raise ApiProblem(404, "ASSET_VERSION_NOT_FOUND", "资产版本不存在")
    if revision is not None and revision != record.revision:
        raise ApiProblem(409, "ASSET_VERSION_CONFLICT", "模型已更新，请重新加载后下载")
    if not record.entry_url or not record.file_manifest:
        raise ApiProblem(409, "TILES_SOURCE_UNAVAILABLE", "模型版本缺少可下载的文件清单")
    files = record.file_manifest
    temporary = None
    try:
        root, entry = published_location(asset, record.entry_url)
        if not any(item["path"] == entry for item in files):
            raise ValueError("入口不在资产清单中")
        filename = quote(tiles_zip_filename(asset))
        version_file(root, entry)
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{filename}", "Cache-Control": "no-store"}
        if not snapshot:
            logger.info('download asset_id=%s stage=preflight duration_ms=%.2f', asset_id, (perf_counter() - started) * 1000)
            return None, files, headers
        temporary = temporary_tile_directory("tiles-download-")
        for item in files:
            source = version_file(root, item["path"])
            if source.stat().st_size != item['size']:
                raise ValueError(f"模型文件大小与清单不一致：{item['path']}")
            target = temporary / item["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            if asset.source_kind == "default":
                shutil.copyfile(source, target)
            else:
                os.link(source, target, follow_symlinks=False)
    except (OSError, ValueError, TypeError) as error:
        if temporary:
            shutil.rmtree(temporary, ignore_errors=True)
        raise ApiProblem(409, "ASSET_CONTENT_CHANGED", "无法读取已发布的模型文件") from error
    finally:
        session.rollback()
    logger.info('download asset_id=%s stage=snapshot duration_ms=%.2f', asset_id, (perf_counter() - started) * 1000)
    return temporary, files, headers


class _ZipOutput:
    def __init__(self):
        self.pending = bytearray()

    def write(self, data):
        self.pending.extend(data)
        return len(data)

    def flush(self):
        pass

    def drain(self):
        data = bytes(self.pending)
        self.pending.clear()
        return data


def stream_zip(root, files):
    output = _ZipOutput()
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=1, allowZip64=True) as archive:
        for item in files:
            path = item["path"]
            length = 0
            with (version_file(root, path).open("rb") as source,
                  archive.open(path, "w", force_zip64=item["size"] >= 2**31 - 1) as target):
                while chunk := source.read(CHUNK_SIZE):
                    length += len(chunk)
                    target.write(chunk)
                    if len(output.pending) >= CHUNK_SIZE:
                        yield output.drain()
            if length != item["size"]:
                raise ValueError(f"模型文件与已发布版本不一致：{path}")
            if len(output.pending) >= CHUNK_SIZE:
                yield output.drain()
    if output.pending:
        yield output.drain()
