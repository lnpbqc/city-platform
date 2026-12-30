"""Local, directory-scoped assets; external layer URLs are never fetched."""
import json
from datetime import timezone
import shutil
import stat
import tempfile
import re
from pathlib import Path, PurePosixPath
from threading import Lock
from urllib.parse import unquote, urlsplit
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import FILES_DIR, STORAGE_DIR
from app.cruds.transactions import reserve_writer
from app.models import Asset, AssetVersion, Layer, Scene, SceneAssetReference
from app.errors import ApiProblem
from app.services.asset_metadata import build_metadata
from app.services.building_height import is_building_asset
from app.services.builtin_assets import RETIRED_ASSET_IDS, builtin_asset_files, builtin_asset_for_url, builtin_asset_location

_deletion_lock = Lock()
TILES_VERSIONS_DIR = STORAGE_DIR / "tiles-versions"
TILES_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
TILES_HEIGHT_FIELDS = {"tiles_height_offset_m", "tiles_ground_anchor", "tiles_align_to_terrain"}


def lock_catalog(session: Session):
    # Reserve SQLite's writer before checking references or creating new ones.
    reserve_writer(session)


def valid_identity(identity: str):
    try:
        return str(UUID(identity)) == identity
    except ValueError:
        return False


def reject_link(path: Path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("目录含符号链接或目录联接，禁止访问和删除")
    return info


def directory(root: Path, identity: str):
    if not valid_identity(identity):
        raise ValueError("资产目录标识无效")
    reject_link(STORAGE_DIR)
    reject_link(root)
    target = root / identity
    reject_link(target)
    if target.resolve().parent != root.resolve() or not target.is_dir():
        raise ValueError("资产目录越界或不是目录")
    return target


def inventory(root: Path, identity: str):
    return inventory_directory(directory(root, identity))


def inventory_directory(target: Path):
    files = []
    resolved = target.resolve()

    def walk(folder: Path):
        for child in folder.iterdir():
            info = reject_link(child)
            if not child.resolve().is_relative_to(resolved):
                raise ValueError("资产内部路径越界")
            if stat.S_ISDIR(info.st_mode):
                walk(child)
            elif stat.S_ISREG(info.st_mode):
                files.append({"path": child.relative_to(target).as_posix(), "size": info.st_size})
            else:
                raise ValueError("资产包含非常规文件")

    walk(target)
    return sorted(files, key=lambda item: item["path"])


def relative_asset_path(path: str):
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\\" in part or ":" in part or "\x00" in part for part in parts):
        raise ValueError("本地文件地址包含不安全路径")
    return PurePosixPath(*parts).as_posix()


def calibrated_parts(url: str):
    parts = urlsplit(url)
    match = re.fullmatch(r"/api/assets/([^/]+)/versions/([^/]+)/tiles/(.*)", parts.path)
    if not match or parts.netloc or parts.scheme:
        return None
    identity, version, entry = match.groups()
    if parts.query or parts.fragment or not valid_identity(identity) or not TILES_VERSION.fullmatch(version):
        raise ValueError("校准版本入口无效")
    return identity, version, relative_asset_path(unquote(entry))


def version_directory(identity: str, version: str):
    if not TILES_VERSION.fullmatch(version):
        raise ValueError("资产版本号无效")
    parent = directory(TILES_VERSIONS_DIR, identity)
    target = parent / version
    if not stat.S_ISDIR(reject_link(target).st_mode) or target.resolve().parent != parent.resolve():
        raise ValueError("校准版本目录无效")
    return target


def version_file(root: Path, relative: str):
    parts = PurePosixPath(relative_asset_path(relative)).parts
    current = root
    for part in parts[:-1]:
        current /= part
        if not stat.S_ISDIR(reject_link(current).st_mode):
            raise ValueError("资产文件的上级路径不是目录")
    path = current / parts[-1]
    if not stat.S_ISREG(reject_link(path).st_mode):
        raise ValueError("资产包含非常规文件")
    return path


def can_calibrate(asset: Asset | None) -> bool:
    return bool(asset and asset.type == "3dtiles" and asset.source_kind == "upload"
                and not asset.protected and asset.status == "active" and valid_identity(asset.id))


def detect_entry(identity: str, files: list[dict]):
    paths = {item["path"] for item in files}
    tiles = [path for path in paths if path == "tileset.json" or (path.count("/") == 1 and path.endswith("/tileset.json"))]
    geo = [item["path"] for item in files if item["size"] <= 1024 * 1024 * 1024 and Path(item["path"]).suffix.lower() in (".json", ".geojson")]
    for kind, candidates in (("3dtiles", tiles), ("geojson", geo)):
        valid = []
        for relative in candidates:
            try:
                if kind == "geojson":
                    from app.services.geojson_stream import members
                    for _ in members(FILES_DIR / identity / relative, allow_crs=True):
                        pass
                    valid.append(relative)
                    continue
                data = json.loads((FILES_DIR / identity / relative).read_text(encoding="utf-8-sig"))
                if isinstance(data, dict) and ((kind == "geojson" and data.get("type") == "FeatureCollection") or (kind == "3dtiles" and isinstance(data.get("asset"), dict) and isinstance(data.get("root"), dict))):
                    valid.append(relative)
            except (OSError, ValueError):
                continue
        if len(valid) == 1:
            return kind, f"/data-files/{identity}/{valid[0]}"
    return "unknown", None


def local_parts(url: str):
    parsed = urlsplit(url)
    if parsed.scheme:
        try:
            known_host = parsed.hostname in ("localhost", "127.0.0.1", "::1") and parsed.port in (8000, 5173, 4173)
        except ValueError:
            raise HTTPException(422, "本地文件地址端口无效")
        if not known_host or not parsed.path.startswith("/data-files/"):
            return None
    if not parsed.path.startswith("/data-files/"):
        return None
    if parsed.query or parsed.fragment:
        raise HTTPException(422, "本地文件地址不能包含查询参数或片段")
    decoded = unquote(parsed.path.removeprefix("/data-files/"))
    parts = decoded.split("/")
    if len(parts) < 2 or not valid_identity(parts[0]) or any(part in ("", ".", "..") or "\\" in part or ":" in part for part in parts):
        raise HTTPException(422, "本地文件地址包含不安全路径")
    return parts[0], PurePosixPath(*parts[1:]).as_posix()


def published_geojson_identity(session: Session, identity: str, relative_path: str):
    asset = session.get(Asset, identity)
    if asset and asset.status == 'active' and asset.type == 'geojson' and asset.source_kind == 'upload':
        entry = local_parts(asset.entry_url)
        if entry and entry[1] == relative_path:
            return asset.id
    return None


def geojson_version_parts(url: str):
    parts = urlsplit(url)
    match = re.fullmatch(r"/api/assets/([a-zA-Z0-9_-]{1,80})/versions/([a-zA-Z0-9._-]{1,32})/geojson", parts.path)
    if match and not (parts.scheme or parts.netloc or parts.query or parts.fragment):
        return match.groups()
    return None


def asset_for_url(session: Session, url: str, kind: str):
    if reference := geojson_version_parts(url):
        from app.services.geojson_snapshot import ready_snapshot
        identity, version = reference
        asset = session.get(Asset, identity)
        if (kind != "geojson" or not asset or asset.type != kind or asset.status != "active"
                or not session.get(AssetVersion, reference) or not ready_snapshot(session, identity, version)):
            raise HTTPException(422, "GeoJSON 版本入口不存在或完整快照不可用")
        return identity
    try:
        calibrated = calibrated_parts(url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if calibrated:
        identity, version, entry = calibrated
        asset = session.get(Asset, identity)
        record = session.get(AssetVersion, (identity, version))
        if (not can_calibrate(asset) or kind != "3dtiles" or not record or not record.tiles_calibrated
                or calibrated_parts(record.entry_url) != calibrated):
            raise HTTPException(422, "校准模型入口不存在或不可用")
        try:
            version_file(version_directory(identity, version), entry)
        except (OSError, ValueError) as error:
            raise HTTPException(422, "校准模型入口无法读取") from error
        return identity
    builtin_id = builtin_asset_for_url(url)
    if builtin_id:
        asset = session.get(Asset, builtin_id)
        if asset is None:
            raise HTTPException(422, "默认样例尚未纳入资产目录")
        if asset.type != kind:
            raise HTTPException(422, "图层类型与默认资产类型不一致")
        if asset.status != "active":
            raise HTTPException(409, "默认资产不可用，不能新增引用")
        try:
            _, files, entry = builtin_asset_files(asset.id, asset.entry_url)
        except (OSError, ValueError) as error:
            raise HTTPException(422, f"默认资产不可用：{error}") from error
        if entry not in {item["path"] for item in files}:
            raise HTTPException(422, "默认资产入口缺失")
        return asset.id
    parts = local_parts(url)
    if parts is None:
        key = external_registration_key(url)
        asset = session.scalar(select(Asset).where(Asset.registration_key == key))
        if asset is None:
            return None
        if asset.type != kind or asset.status != "active":
            raise ApiProblem(422, "CONTENT_INVALID", "外部资产类型不符或不可用")
        return asset.id
    identity, relative = parts
    asset = session.get(Asset, identity)
    if asset is None:
        raise HTTPException(422, "本地文件未纳入资产台账，请先扫描存储目录")
    if asset.status != "active":
        raise HTTPException(409, "文件资产不可用或正在删除，不能新增引用")
    try:
        files = inventory(FILES_DIR, identity)
    except (OSError, ValueError) as error:
        raise HTTPException(422, f"本地文件资产不可用：{error}") from error
    from app.services.rendering import expired_source
    from app.services.geojson_snapshot import ready_snapshot
    expired_entry = (kind == 'geojson' and asset.type == kind and local_parts(asset.entry_url) == parts
                     and expired_source(session, asset.id, asset.current_version)
                     and ready_snapshot(session, asset.id, asset.current_version))
    if relative not in {item["path"] for item in files} and not expired_entry:
        raise HTTPException(422, "本地文件不存在")
    if asset.type != kind:
        raise HTTPException(422, "图层类型与文件资产类型不一致")
    if (kind == "geojson" and Path(relative).suffix.lower() not in (".json", ".geojson")) or (kind == "3dtiles" and Path(relative).name != "tileset.json"):
        raise HTTPException(422, "请使用有效的图层入口文件")
    return asset.id


def references(session: Session, identity: str):
    from app.models import OemBatch, OemResult, OemPublication, ThematicGroup
    linked = [{"id": layer.id, "name": layer.name} for layer in session.scalars(select(Layer).where(Layer.asset_id == identity).order_by(Layer.created_at))]
    linked.extend({"type": "scene", "id": scene.id, "name": scene.document["name"], "version": scene.version,
                   "asset_version": reference.asset_version} for scene, reference in session.execute(
                       select(Scene, SceneAssetReference).join(SceneAssetReference, Scene.id == SceneAssetReference.scene_id)
                       .where(SceneAssetReference.asset_id == identity).order_by(Scene.created_at, Scene.id, SceneAssetReference.asset_version)))
    linked.extend({'type': 'oem_batch', 'task_id': batch.task_id, 'id': batch.id, 'name': 'OEM 识别批次 ' + batch.id} for batch in session.scalars(
        select(OemBatch).where((OemBatch.input_asset_id == identity) | (OemBatch.result_asset_id == identity) |
                              (OemBatch.original_asset_id == identity))))
    linked.extend({'type': 'oem_result', 'task_id': batch.task_id, 'id': result.id,
                   'name': {'fasterseg': 'FasterSeg', 'sparsemask': 'SparseMask'}.get(result.model_id, result.model_id) + ' 识别结果'}
                  for result, batch in session.execute(select(OemResult, OemBatch).join(OemBatch, OemResult.batch_id == OemBatch.id)
                      .where((OemResult.input_asset_id == identity) | (OemResult.result_asset_id == identity))))
    asset = session.get(Asset, identity)
    if asset and asset.origin == 'simulation':
        for publication in session.scalars(select(OemPublication)):
            if (any(row['asset_id'] == identity for row in publication.document.get('layers', [])) or
                any(identity in (row['input_asset_id'], row['result_asset_id']) for row in publication.document.get('contributions', []))):
                group = session.get(ThematicGroup, publication.group_id)
                linked.append({'type': 'oem_publication', 'id': publication.id, 'task_id': group.task_id,
                    'name': f'{group.name} · 成果版本 {publication.version}'})
    return linked


def published_files(asset: Asset, entry_url: str | None = None):
    entry_url = asset.entry_url if entry_url is None else entry_url
    if asset.source_kind == "default":
        return builtin_asset_files(asset.id, entry_url)
    calibrated = calibrated_parts(entry_url) if entry_url else None
    if calibrated:
        identity, version, entry = calibrated
        if identity != asset.id:
            raise ValueError("资产入口与目录标识不一致")
        root = version_directory(identity, version)
        return root, inventory_directory(root), entry
    parts = local_parts(entry_url) if entry_url else None
    if parts and parts[0] != asset.id:
        raise ValueError("资产入口与目录标识不一致")
    root = directory(FILES_DIR, asset.id)
    if parts and asset.original_name == 'buildings.geojson' and is_building_asset(asset):
        entry = version_file(root, parts[1])
        return root, [{"path": parts[1], "size": entry.stat().st_size}], parts[1]
    return root, inventory_directory(root), parts[1] if parts else ""


def published_location(asset: Asset, entry_url: str):
    """Resolve a version's entry without walking the model directory."""
    if asset.source_kind == 'default':
        return builtin_asset_location(asset.id, entry_url)
    calibrated = calibrated_parts(entry_url)
    if calibrated:
        identity, version, entry = calibrated
        if identity != asset.id:
            raise ValueError('资产入口与目录标识不一致')
        return version_directory(identity, version), entry
    parts = local_parts(entry_url)
    if not parts or parts[0] != asset.id:
        raise ValueError('资产入口与目录标识不一致')
    return directory(FILES_DIR, asset.id), parts[1]


def check_published_entries(session: Session):
    from app.services.geojson_snapshot import ready_snapshot
    from app.services.rendering import expired_source

    assets = session.scalars(select(Asset).where(Asset.source_kind != "external", Asset.status == "active"))
    for asset in assets:
        try:
            if asset.source_kind == "default":
                root, entry = builtin_asset_location(asset.id, asset.entry_url)
            elif asset.entry_url and (calibrated := calibrated_parts(asset.entry_url)):
                identity, version, entry = calibrated
                if identity != asset.id:
                    raise ValueError("资产入口与目录标识不一致")
                root = version_directory(identity, version)
            else:
                parts = local_parts(asset.entry_url) if asset.entry_url else None
                if (asset.entry_url and not parts) or (parts and parts[0] != asset.id):
                    raise ValueError("资产入口与目录标识不一致")
                root = directory(FILES_DIR, asset.id)
                entry = parts[1] if parts else None
            if entry:
                path = root / entry
                parent = root
                for part in PurePosixPath(entry).parts[:-1]:
                    parent /= part
                    if not stat.S_ISDIR(reject_link(parent).st_mode):
                        raise ValueError("资产入口路径不是目录")
                if not stat.S_ISREG(reject_link(path).st_mode) or not path.resolve().is_relative_to(root.resolve()):
                    raise ValueError("资产入口不是目录内的常规文件")
        except FileNotFoundError:
            if (asset.type == "geojson" and asset.source_kind == "upload"
                    and expired_source(session, asset.id, asset.current_version)
                    and ready_snapshot(session, asset.id, asset.current_version)):
                continue
            asset.status, asset.error = "missing", "发布目录或图层入口缺失"
        except HTTPException as error:
            asset.status, asset.error = "unsafe", str(error.detail)[:1000]
        except (OSError, ValueError) as error:
            asset.status, asset.error = "unsafe", str(error)[:1000]


def ensure_initial_version(session: Session, asset: Asset, *, metadata: dict | None = None):
    version = session.get(AssetVersion, (asset.id, asset.current_version))
    if version is None:
        version = AssetVersion(asset_id=asset.id, version=asset.current_version, entry_url=asset.entry_url,
                               byte_size=asset.byte_size, file_count=asset.file_count,
                               created_at=asset.uploaded_at or asset.discovered_at)
        session.add(version)
    from app.services.rendering import expired_source
    if expired_source(session, asset.id, version.version):
        return version
    if asset.source_kind != "external" and asset.status == "active":
        if metadata is None:
            root, files, entry = published_files(asset, version.entry_url)
            metadata = build_metadata(root, files, entry, asset.type, include_bounds=version.file_manifest is None)
        if version.file_manifest is None:
            version.file_manifest = metadata["files"]
            version.bounds = metadata["bounds"]
        elif version.file_manifest != metadata["files"]:
            asset.status, asset.error = "unsafe", "资产文件路径或大小与发布版本不一致"
    return version


def external_registration_key(url: str):
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password
            or any(character.isspace() for character in url)):
            raise ValueError("unsupported URL")
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        port = parts.port
        if port and (parts.scheme, port) not in (("http", 80), ("https", 443)):
            host += f":{port}"
        return parts._replace(scheme=parts.scheme.lower(), netloc=host, path=parts.path or "/", fragment="").geturl()
    except ValueError as error:
        raise ApiProblem(422, "CONTENT_INVALID", "请使用无嵌入凭据的 HTTP(S) 地址或已受管入口，不支持原始磁盘路径") from error


def version_record(asset: Asset, version: AssetVersion):
    from app.database import SessionLocal
    from app.services.rendering import describe, expired_source
    with SessionLocal() as lookup:
        render = describe(lookup, asset.id, version.version)
        expired = expired_source(lookup, asset.id, version.version)
    from sqlalchemy.orm import object_session
    from app.models import ObjectIndex
    session = object_session(version)
    state = session.get(ObjectIndex, (asset.id, version.version)) if session else None
    created_at = version.created_at
    external = asset.source_kind == "external"
    return {"asset_id": asset.id, "version": version.version,
            "name": asset.name or asset.original_name or asset.id, "type": asset.type,
            "source_kind": asset.source_kind, "protected": asset.protected, "source": asset.source,
            "coordinate_description": asset.coordinate_description,
            "entry_url": f'/api/assets/{asset.id}/versions/{version.version}/geojson' if expired else version.entry_url,
            "render": render, "display_summary": state.display_summary if state else None,
            "byte_size": None if external else sum(item["size"] for item in version.file_manifest) if version.file_manifest is not None else version.byte_size,
            "file_count": None if external else len(version.file_manifest) if version.file_manifest is not None else version.file_count,
            "files": version.file_manifest or [], "bounds": version.bounds,
            "tiles_calibrated": version.tiles_calibrated,
            "revision": version.revision, "tiles_terrain_anchor": version.tiles_terrain_anchor,
            "status": {"active": "ready", "missing": "missing"}.get(asset.status, "unsafe"),
            "created_at": created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at.astimezone(timezone.utc)}


def bind_asset_version(session: Session, layer: Layer, asset_id: str | None, replace=False, *, url=None):
    if asset_id is None:
        layer.asset_version = None
    elif (reference := (geojson_version_parts(layer.url if url is None else url)
                        or calibrated_parts(layer.url if url is None else url))) and reference[0] == asset_id:
        layer.asset_version = reference[1]
    elif replace or layer.asset_id != asset_id or layer.asset_version is None:
        layer.asset_version = session.get(Asset, asset_id).current_version
    layer.asset_id = asset_id


def layer_has_calibrated_tiles(session: Session, layer: Layer) -> bool:
    if layer.asset_id and layer.asset_version:
        return bool(session.scalar(select(AssetVersion.tiles_calibrated)
                                   .where(AssetVersion.asset_id == layer.asset_id,
                                          AssetVersion.version == layer.asset_version)))
    return False


def set_calibrated_layer(layer: Layer, version: AssetVersion) -> None:
    layer.asset_version = version.version
    layer.url = version.entry_url
    layer.tiles_height_offset_m = 0
    layer.tiles_ground_anchor = None
    layer.tiles_align_to_terrain = False


def asset_record(session: Session, asset: Asset, detail=False, inspect_files=True):
    from app.services.rendering import describe, expired_source
    fields = ("id", "original_name", "type", "entry_url", "byte_size", "file_count", "uploaded_at", "discovered_at", "status", "error", "current_version", "source_kind", "protected", "name", "source", "coordinate_description", "origin", "oem_task_id", "oem_task_name", "oem_batch_id", "oem_result_id", "oem_role")
    result = {key: getattr(asset, key) for key in fields}
    if is_building_asset(asset):
        result['origin'] = 'simulation'
    from app.models import ObjectIndex
    state = session.get(ObjectIndex, (asset.id, asset.current_version))
    result['display_summary'] = state.display_summary if state else None
    version = session.get(AssetVersion, (asset.id, asset.current_version))
    expired = expired_source(session, asset.id, asset.current_version)
    result['render'] = describe(session, asset.id, asset.current_version)
    result.update(bounds=version.bounds if version else None)
    result["tiles_calibrated"] = bool(version and version.tiles_calibrated)
    result["revision"] = version.revision if version else 0
    result["tiles_terrain_anchor"] = version.tiles_terrain_anchor if version else None
    files = []
    if asset.source_kind == "external":
        result.update(byte_size=None, file_count=None)
    elif inspect_files and asset.status not in ("deleting", "delete_error"):
        try:
            _, files, entry = published_files(asset)
            result.update(byte_size=sum(item["size"] for item in files), file_count=len(files))
            if entry and entry not in {item["path"] for item in files} and not expired:
                result.update(status="missing", error="图层入口文件缺失")
        except FileNotFoundError:
            result.update(status="missing", error="发布目录或文件缺失", byte_size=0, file_count=0)
        except (OSError, ValueError) as error:
            result.update(status="unsafe", error=str(error))
    result["references"] = references(session, asset.id)
    result["reference_count"] = len(result["references"])
    if detail:
        result["files"] = files
    return result


def reconcile(session: Session):
    from app.services.rendering import expired_source
    lock_catalog(session)
    reject_link(STORAGE_DIR)
    reject_link(FILES_DIR)
    discovered = 0
    for child in FILES_DIR.iterdir():
        if not valid_identity(child.name):
            continue
        asset = session.get(Asset, child.name)
        if asset and (asset.status in ("deleting", "delete_error") or asset.source_kind in ("external", "default")):
            continue
        discovered_asset = asset is None
        if asset is None:
            asset = Asset(id=child.name, original_name=None, type="unknown", entry_url=None, uploaded_at=None, byte_size=0, file_count=0, status="active", error="")
            session.add(asset)
            discovered += 1
        try:
            if discovered_asset:
                files = inventory(FILES_DIR, child.name)
                asset.type, asset.entry_url = detect_entry(child.name, files)
                parts = local_parts(asset.entry_url) if asset.entry_url else None
                entry = parts[1] if parts else ""
            else:
                _, files, entry = published_files(asset)
            asset.byte_size = sum(item["size"] for item in files)
            asset.file_count = len(files)
            asset.status, asset.error = "active", ""
            if entry and entry not in {item["path"] for item in files} and not expired_source(session, asset.id, asset.current_version):
                asset.status, asset.error = "missing", "图层入口文件缺失"
        except HTTPException as error:
            asset.status, asset.error = "unsafe", str(error.detail)[:1000]
        except (OSError, ValueError) as error:
            asset.status, asset.error = "unsafe", str(error)[:1000]
    session.flush()
    for asset in session.scalars(select(Asset)):
        try:
            if asset.source_kind == "default":
                _, files, entry = published_files(asset)
                asset.byte_size, asset.file_count = sum(item["size"] for item in files), len(files)
                asset.status, asset.error = ("active", "") if entry in {item["path"] for item in files} else ("missing", "图层入口文件缺失")
            elif asset.source_kind != "external" and not (FILES_DIR / asset.id).exists() and asset.status not in ("deleting", "delete_error"):
                asset.status, asset.error = "missing", "发布目录缺失"
                asset.byte_size, asset.file_count = 0, 0
            ensure_initial_version(session, asset)
        except FileNotFoundError:
            asset.status, asset.error = "missing", "发布目录或文件缺失"
            asset.byte_size, asset.file_count = 0, 0
        except HTTPException as error:
            asset.status, asset.error = "unsafe", str(error.detail)[:1000]
        except (OSError, ValueError) as error:
            asset.status, asset.error = "unsafe", str(error)[:1000]
    for layer in session.scalars(select(Layer)):
        try:
            bind_asset_version(session, layer, asset_for_url(session, layer.url, layer.type))
        except HTTPException:
            # Keep known references even when files are unavailable or unsafe.
            try:
                parts = calibrated_parts(layer.url) or local_parts(layer.url)
            except (HTTPException, ValueError):
                parts = None
            try:
                builtin_id = builtin_asset_for_url(layer.url)
            except HTTPException:
                builtin_id = None
            if builtin_id and session.get(Asset, builtin_id):
                bind_asset_version(session, layer, builtin_id)
            elif parts and session.get(Asset, parts[0]):
                bind_asset_version(session, layer, parts[0])
    return {"assets": [asset_record(session, item) for item in session.scalars(
        select(Asset).where(Asset.id.not_in(RETIRED_ASSET_IDS)).order_by(Asset.discovered_at.desc()))], "discovered": discovered}


def delete_asset(session: Session, identity: str):
    # File operations are outside the database transaction; serialize local
    # deletions so a duplicate request cannot race a retry or the final commit.
    with _deletion_lock:
        _delete_asset(session, identity)


def tiles_zip_filename(asset: Asset) -> str:
    name = asset.name or Path((asset.original_name or "模型").replace("\\", "/")).stem
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip().strip(".")
    if name.lower().endswith(".zip"):
        name = name[:-4]
    return f"{name or '模型'}.zip"


def prepare_download(session: Session, identity: str):
    # Snapshot into non-public temporary storage before releasing the deletion lock.
    with _deletion_lock:
        lock_catalog(session)
        asset = session.get(Asset, identity)
        if asset is None:
            raise HTTPException(404, "文件资产不存在")
        if asset.status != "active":
            raise HTTPException(409, "文件资产不可用或正在删除，不能下载")
        if asset.source_kind == "external":
            raise ApiProblem(409, "EXTERNAL_ASSET", "外部资产请打开数据源，后端不代理下载")
        from app.services.rendering import expired_source
        if expired_source(session, asset.id, asset.current_version):
            raise ApiProblem(410, 'SOURCE_EXPIRED', '上传原文件已到期清理，请使用导出 GeoJSON')
        temporary = None
        try:
            root, files, entry = published_files(asset)
            if not entry or entry not in {item["path"] for item in files}:
                raise HTTPException(409, "文件资产入口缺失，不能下载")
            version = session.get(AssetVersion, (asset.id, asset.current_version))
            staging = STORAGE_DIR / "tmp"
            staging.mkdir(exist_ok=True)
            reject_link(staging)
            temporary = Path(tempfile.mkdtemp(prefix="download-", dir=staging))
            if asset.type == "geojson":
                target = temporary / "data.geojson"
                shutil.copyfile(root / entry, target)
                filename = Path((asset.original_name or "data.geojson").replace("\\", "/")).name
                media_type = "application/geo+json"
            elif asset.type == 'raster':
                target = temporary / 'image.tif'
                shutil.copyfile(root / entry, target)
                filename = Path(asset.original_name or 'image.tif').name
                media_type = 'image/tiff'
            elif (asset.type in ('network', 'unknown') and asset.source_kind == 'upload'
                  and Path(entry).suffix.lower() in ('.json', '.geojson')):
                target = temporary / 'source.json'
                shutil.copyfile(root / entry, target)
                filename = Path((asset.original_name or Path(entry).name).replace('\\', '/')).name
                media_type = 'application/json'
            else:
                raise HTTPException(409, "未识别的数据类型，不能下载")
            if version and version.file_manifest:
                expected = next((item['size'] for item in version.file_manifest if item['path'] == entry), None)
                if target.stat().st_size != expected:
                    raise ApiProblem(409, "ASSET_CONTENT_CHANGED", "文件大小与发布版本不一致")
            session.rollback()
            return target, filename, media_type, temporary
        except Exception as error:
            if temporary:
                shutil.rmtree(temporary)
            if isinstance(error, HTTPException):
                raise
            raise HTTPException(409, "文件资产不可用，下载未完成，请检查文件状态后重试") from error


def _delete_asset(session: Session, identity: str):
    lock_catalog(session)
    asset = session.get(Asset, identity)
    if asset is None:
        raise HTTPException(404, "文件资产不存在")
    if asset.protected or asset.source_kind == "default":
        raise ApiProblem(403, "ASSET_PROTECTED", "默认数据仅可移除图层登记，禁止删除实体文件")
    linked = references(session, identity)
    if linked:
        counts = {kind: len({reference["id"] for reference in linked if reference.get("type", "layer") == kind})
                  for kind in ("layer", "scene", "run")}
        message = f"资产仍被 {len(linked)} 处引用，请先在所属任务、图层或场景中解除引用"
        raise HTTPException(409, {"message": message, "references": linked, "reference_count": len(linked)})
    if asset.source_kind == "external":
        session.delete(asset)
        session.commit()
        return
    asset.status, asset.error = "deleting", ""
    session.commit()
    # From this commit onwards create/update reject references to this asset.
    staging = STORAGE_DIR / "deleting"
    try:
        from app.services.rendering import cancel_asset
        cancel_asset(session, identity)
        session.commit()
        reject_link(STORAGE_DIR)
        staging.mkdir(exist_ok=True)
        reject_link(staging)
        versions = TILES_VERSIONS_DIR / identity
        if versions.exists() or versions.is_symlink() or versions.is_junction():
            inventory(TILES_VERSIONS_DIR, identity)
            shutil.rmtree(directory(TILES_VERSIONS_DIR, identity))
        published = FILES_DIR / identity
        staged = staging / identity
        if published.exists() or published.is_symlink() or published.is_junction():
            inventory(FILES_DIR, identity)
            if staged.exists() or staged.is_symlink() or staged.is_junction():
                raise ValueError("删除暂存目录已存在，需检查文件状态")
            shutil.move(str(directory(FILES_DIR, identity)), str(staged))
        if staged.exists() or staged.is_symlink() or staged.is_junction():
            inventory(staging, identity)
            shutil.rmtree(directory(staging, identity))
        session.delete(asset)
        session.commit()
    except Exception as error:
        session.rollback()
        asset = session.get(Asset, identity)
        asset.status, asset.error = "delete_error", str(error)[:1000]
        session.commit()
        raise HTTPException(500, "文件删除未完成，已保留错误状态，可重试") from error
