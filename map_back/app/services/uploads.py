import json
import os
import shutil
import stat
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile
from app.services.spatial import parse_geometry

def _positive_int(name: str, default: int):
    try:
        value = int(os.environ.get(name, str(default)))
        if value > 0:
            return value
    except ValueError:
        pass
    raise ValueError(f'{name} 必须为正整数')


GEOJSON_LIMIT = _positive_int('MAP_UPLOAD_GEOJSON_MAX_MIB', 1024) * 1024 ** 2
ZIP_LIMIT = _positive_int('MAP_UPLOAD_ZIP_MAX_MIB', 10240) * 1024 ** 2
EXPANDED_LIMIT = _positive_int('MAP_UPLOAD_ZIP_EXPANDED_MAX_MIB', 20480) * 1024 ** 2
FILE_LIMIT = _positive_int('MAP_UPLOAD_ZIP_MAX_ENTRIES', 10_000_000)


def invalid(message: str):
    raise HTTPException(422, message)


async def receive(file: UploadFile, target: Path, limit: int, *, cancel=None):
    total = 0
    with target.open("wb") as output:
        while chunk := await file.read(1024 * 1024):
            if cancel:
                cancel()
            total += len(chunk)
            if total > limit:
                raise HTTPException(413, f"上传文件超过 {limit // 1024 // 1024} MiB 上限")
            output.write(chunk)
    if not total:
        invalid("文件为空")


def read_json(path: Path):
    def nonfinite(value):
        invalid(f"JSON包含非有限数值 {value}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=nonfinite)
    except (ValueError, UnicodeError):
        invalid(f"{path.name} 不是有效的 UTF-8 JSON")


def _validate_geojson(path: Path, *, point_only: bool = False, cancel=None):
    from app.services.display_rules import normalize_geometry
    from app.services.geojson_stream import features
    depths = {"Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}
    for index, feature in enumerate(features(path, cancel)):
        properties = feature.get("properties") if isinstance(feature, dict) else None
        identity = feature.get("id", properties.get("@id", "") if isinstance(properties, dict) else "") if isinstance(feature, dict) else ""
        try:
            if not isinstance(feature, dict) or feature.get("type") != "Feature":
                raise ValueError("features 内必须是 Feature")
            if feature.get("properties") is not None and not isinstance(feature["properties"], dict):
                raise ValueError("Feature properties 必须为对象或 null")
            geometry, _ = normalize_geometry(feature.get("geometry"))
            if point_only and (not geometry or geometry.get("type") != "Point"):
                raise ValueError("地点编辑只接受 WGS84 Point 要素")
            if geometry is not None:
                if geometry.get("type") not in depths:
                    raise ValueError("仅支持点、线、面及对应多部件几何")
                parse_geometry(geometry)
        except (ValueError, TypeError, OverflowError) as error:
            invalid(f"要素 #{index + 1}（索引 {index}，ID {identity or '未提供'}）：{error}")


def validate_geojson(path: Path, *, point_only: bool = False, cancel=None):
    try:
        return _validate_geojson(path, point_only=point_only, cancel=cancel)
    except ValueError as error:
        invalid(str(error))


def extract_tiles(archive: Path | BinaryIO, destination: Path, *, cancel=None,
                  on_file: Callable[[str, int], None] | None = None, progress=None):
    def report(operation, path='', **counts):
        if progress:
            progress(phase='extract', operation=operation, current_file=path, **counts)

    created = set()

    def ensure_directory(folder):
        if folder in created:
            return
        report('mkdir', folder.relative_to(destination).as_posix())
        folder.mkdir(parents=True, exist_ok=True)
        while folder.is_relative_to(destination):
            created.add(folder)
            if folder == destination:
                break
            folder = folder.parent

    try:
        report('read_zip_index')
        with ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if len(entries) > FILE_LIMIT:
                invalid(f"ZIP 文件数超过 {FILE_LIMIT:,} 上限")
            if sum(item.file_size for item in entries) > EXPANDED_LIMIT:
                raise HTTPException(413, f"ZIP 解压总量超过 {EXPANDED_LIMIT // 1024 // 1024} MiB")
            report('validate_paths', files_total=sum(not item.is_dir() for item in entries),
                   bytes_total=sum(item.file_size for item in entries))
            seen = set()
            for item in entries:
                if cancel:
                    cancel()
                report('validate_paths', item.filename)
                path = PurePosixPath(item.filename)
                if item.flag_bits & 1:
                    invalid("ZIP 包含加密文件")
                if stat.S_ISLNK(item.external_attr >> 16):
                    invalid("ZIP 包含符号链接")
                if "\\" in item.orig_filename:
                    invalid("ZIP 路径含反斜杠，请使用 / 分隔目录")
                if path.is_absolute() or any(":" in part for part in path.parts):
                    invalid("ZIP 包含绝对路径或驱动器路径")
                if ".." in path.parts:
                    invalid("ZIP 路径包含上级目录 ..")
                if not path.parts:
                    invalid("ZIP 包含空路径")
                key = str(path).casefold()
                if key in seen:
                    invalid("ZIP 包含重复文件路径")
                seen.add(key)
            written = 0
            completed = 0
            for item in entries:
                if cancel:
                    cancel()
                target = destination.joinpath(*PurePosixPath(item.filename).parts)
                relative = target.relative_to(destination).as_posix()
                if item.is_dir():
                    ensure_directory(target)
                    continue
                ensure_directory(target.parent)
                size = 0
                report('open_archive_entry', relative)
                with bundle.open(item) as source:
                    report('open_file', relative)
                    with target.open("wb") as output:
                        while True:
                            if cancel:
                                cancel()
                            report('read', relative)
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            if written + len(chunk) > EXPANDED_LIMIT:
                                raise HTTPException(413, f"ZIP 解压总量超过 {EXPANDED_LIMIT // 1024 // 1024} MiB")
                            report('write', relative)
                            output.write(chunk)
                            written += len(chunk)
                            size += len(chunk)
                            if progress:
                                progress(bytes_done=written)
                        report('close_file', relative)
                    report('close_archive_entry', relative)
                if on_file:
                    on_file(relative, size)
                completed += 1
                if progress:
                    progress(files_done=completed)
    except (BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as error:
        invalid(f"无法解压 ZIP：{error}")

    report('find_entry')
    entry = destination / "tileset.json"
    if not entry.is_file():
        children = list(destination.iterdir())
        if len(children) == 1 and children[0].is_dir():
            entry = children[0] / "tileset.json"
    if not entry.is_file():
        invalid("ZIP 根目录或唯一顶层文件夹内必须包含 tileset.json")
    report('read_entry_json', entry.relative_to(destination).as_posix())
    manifest = read_json(entry)
    if (not isinstance(manifest, dict) or not isinstance(manifest.get("asset"), dict)
        or manifest["asset"].get("version") not in ("1.0", "1.1")
        or not isinstance(manifest.get("root"), dict) or "boundingVolume" not in manifest["root"]):
        invalid("tileset.json 缺少有效的 asset.version、root 或 boundingVolume")
    return entry


def cleanup(path: Path):
    if path.exists():
        shutil.rmtree(path)
