"""Versioned, single-upload drainage packages. Validate fully before atomic publish."""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
from datetime import datetime, timezone
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from pyproj import Geod
from shapely.geometry import shape

from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.services import uploads
from app.services.spatial import area_m2, selection_polygon

FORMAT = "city-drainage/1.0"
FILES = {"manifest.json", "pipes.geojson", "nodes.geojson", "area.geojson"}
MAX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_EXPANDED = 40 * 1024 * 1024
GEOD = Geod(ellps="WGS84")


def invalid(message):
    raise ApiProblem(422, "DRAINAGE_PACKAGE_INVALID", message)


def number(value, label, maximum=100):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= maximum:
        invalid(label + f"须为大于0且不超过{maximum}的数值")
    return value


def point(value, label):
    if not isinstance(value, list) or len(value) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value):
        invalid(label + "须为二维经纬度坐标")
    if not (-180 <= value[0] <= 180 and -90 <= value[1] <= 90):
        invalid(label + "超出WGS84经纬度范围")
    return value


def identity(properties, key, label):
    value = properties.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        invalid(label + f"缺少有效的{key}")
    return value


def features(document, name, limit):
    if not isinstance(document, dict) or document.get("type") != "FeatureCollection" or "crs" in document:
        invalid(name + "须为无旧式crs成员的WGS84 FeatureCollection")
    rows = document.get("features")
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        invalid(name + f"须含1至{limit}个要素")
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("type") != "Feature" or not isinstance(row.get("geometry"), dict) or not isinstance(row.get("properties"), dict):
            invalid(name + f"第{i + 1}个要素须含geometry和properties对象")
    return rows


def validate(documents):
    manifest = documents["manifest.json"]
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or manifest.get("model") != "graph-transport-demo":
        invalid("manifest.json的format须为city-drainage/1.0，model须为graph-transport-demo")
    for key in ["name", "dataset_id", "version", "source", "license", "vertical_datum"]:
        identity(manifest, key, "manifest.json")
    if manifest.get("crs") != "EPSG:4326" or manifest.get("units") != {"length": "m", "flow": "m3/s", "rain": "mm/h"}:
        invalid("坐标须为EPSG:4326；单位须为length:m、flow:m3/s、rain:mm/h")
    if manifest.get("flow_basis") not in ("assumed", "provided"):
        invalid("flow_basis须为assumed（假设）或provided（来源提供、待校核）")
    if not isinstance(manifest.get("assumptions"), list) or not manifest["assumptions"] or not all(isinstance(s, str) and s.strip() for s in manifest["assumptions"]):
        invalid("manifest.json须列出非空assumptions假设说明")
    pipe_features = features(documents["pipes.geojson"], "pipes.geojson", 2000)
    node_features = features(documents["nodes.geojson"], "nodes.geojson", 4000)
    area_features = features(documents["area.geojson"], "area.geojson", 1)
    boundary = area_features[0]["geometry"]
    try:
        region = selection_polygon(boundary)
    except Exception as error:
        invalid("area.geojson须为有效的单一产流范围Polygon：" + str(error))
    if len(region.interiors) or len(boundary["coordinates"][0]) > 256:
        invalid("产流范围须无内孔且最多256个顶点")
    for coordinate in boundary["coordinates"][0]:
        point(coordinate, "产流范围")
    if area_m2(boundary) < 100:
        invalid("产流范围需至少100平方米")
    nodes, normalized_nodes = {}, []
    for feature in node_features:
        props, geometry = feature["properties"], feature["geometry"]
        node_id = identity(props, "node_id", "节点")
        if node_id in nodes:
            invalid(f"节点编号重复：{node_id}")
        if geometry.get("type") != "Point":
            invalid(f"节点{node_id}须为Point")
        coordinate = point(geometry.get("coordinates"), f"节点{node_id}")
        if props.get("kind") not in ("junction", "outfall"):
            invalid(f"节点{node_id}的kind须为junction或outfall")
        if props["kind"] == "outfall":
            number(props.get("capacity_m3_s"), f"出口{node_id}的capacity_m3_s")
        nodes[node_id] = feature
        normalized_nodes.append({**feature, "id": node_id, "properties": {**props, "start_node_id": None}})
    outlets = {key for key, value in nodes.items() if value["properties"]["kind"] == "outfall"}
    if not outlets:
        invalid("至少明确标注一个kind=outfall的出口；不能由系统默认猜测")
    used, ids, outgoing, reverse, normalized_pipes = set(), set(), {}, {}, []
    for feature in pipe_features:
        props, geometry = feature["properties"], feature["geometry"]
        pipe_id = identity(props, "pipe_id", "管线")
        if pipe_id in ids:
            invalid(f"管线编号重复：{pipe_id}")
        ids.add(pipe_id)
        start, end = identity(props, "from_node", pipe_id), identity(props, "to_node", pipe_id)
        if start not in nodes or end not in nodes:
            invalid(f"管线{pipe_id}引用了不存在的节点：{start} → {end}")
        if start == end or start in outlets:
            invalid(f"管线{pipe_id}不能自连或从outfall节点流出")
        if geometry.get("type") != "LineString" or not isinstance(geometry.get("coordinates"), list) or not 2 <= len(geometry["coordinates"]) <= 2000:
            invalid(f"管线{pipe_id}须为含2至2000个顶点的LineString")
        coordinates = [point(p, f"管线{pipe_id}") for p in geometry["coordinates"]]
        if not shape(geometry).is_valid or shape(geometry).length == 0:
            invalid(f"管线{pipe_id}几何退化")
        for coordinate, key in [(coordinates[0], start), (coordinates[-1], end)]:
            if GEOD.inv(*coordinate, *nodes[key]["geometry"]["coordinates"])[2] > 1:
                invalid(f"管线{pipe_id}端点与节点{key}相差超过1米；坐标顺序须从from_node到to_node")
        if not region.buffer(1e-6).covers(shape(geometry)):
            invalid(f"管线{pipe_id}超出area.geojson范围，请准备覆盖整套管网的产流范围")
        number(props.get("capacity_m3_s"), f"管线{pipe_id}的capacity_m3_s")
        used.update([start, end])
        outgoing.setdefault(start, []).append(end)
        reverse.setdefault(end, []).append(start)
        normalized_pipes.append({**feature, "id": pipe_id, "properties": {**props, "start_node_id": start, "end_node_id": end}})
    if set(nodes) - used:
        invalid("存在未被任何管线引用的节点：" + ", ".join(sorted(set(nodes) - used)[:5]))
    terminals = {key for key in nodes if key not in outgoing}
    if terminals - outlets:
        invalid("以下末端尚未声明出口：" + ", ".join(sorted(terminals - outlets)[:5]))
    reachable, stack = set(outlets), list(outlets)
    while stack:
        for predecessor in reverse.get(stack.pop(), []):
            if predecessor not in reachable:
                reachable.add(predecessor)
                stack.append(predecessor)
    warnings = ["当前使用5分钟离散输送演示；容量、产流分配和费用不是经观测校准的水力结果。"]
    if manifest["flow_basis"] == "assumed":
        warnings.append("流向为数据准备者设定的假设；未验证实际上下游。")
    if len(reachable) < len(nodes):
        warnings.append(f"有{len(nodes) - len(reachable)}个节点沿设定流向无法到达出口，其水量将暂存于网络，不补造出口。")
    west, south, east, north = region.bounds
    if GEOD.inv(west, south, east, north)[2] > 50000:
        invalid("当前只支持对角线小于约50公里的区域数据包")
    if "planning_profile" in manifest:
        from app.services.drainage_profiles import validate_profile
        validate_profile(manifest["planning_profile"], nodes, ids)
        warnings.append("包含沿道路/图示规划配置：v5/v6使用包内指定水边排口及主干偏好；道路几何不等于已知地下管线，排水流向与岸边连接仍是设计假设。")
    return {"manifest": manifest, "pipes": normalized_pipes, "nodes": normalized_nodes, "boundary": boundary,
            "report": {"status": "ready", "pipe_count": len(pipe_features), "node_count": len(nodes),
                       "outfall_count": len(outlets), "unreachable_node_count": len(nodes) - len(reachable),
                       "area_m2": area_m2(boundary), "warnings": warnings}}


def upload_limit():
    return min(uploads.ZIP_LIMIT, MAX_EXPANDED)


def upload_too_large():
    limit_mib = upload_limit() // 1024 ** 2
    return ApiProblem(413, "DRAINAGE_PACKAGE_TOO_LARGE", f"排水 ZIP 上传上限为 {limit_mib} MiB")


def decode(raw):
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) != 4 or {entry.filename for entry in entries} != FILES:
                invalid("ZIP根目录须且仅须包含manifest.json、pipes.geojson、nodes.geojson、area.geojson四个文件")
            if sum(entry.file_size for entry in entries) > MAX_EXPANDED or any(entry.file_size > MAX_MEMBER_BYTES or entry.flag_bits & 1 for entry in entries):
                invalid("ZIP解压后不能超过40MiB，单文件不能超过20MiB，且不能加密")
            documents = {entry.filename: json.loads(archive.read(entry), parse_constant=lambda value: invalid("JSON不能包含NaN或Infinity")) for entry in entries}
    except (BadZipFile, RuntimeError, NotImplementedError, UnicodeError, ValueError, KeyError) as error:
        invalid("ZIP或JSON无法读取：" + str(error))
    from app.services.drainage_repair import prepare
    prepared, audit = prepare(documents)
    try:
        result = validate(prepared)
    except ApiProblem as error:
        message = f"已按依据修复{len(audit['changes'])}项；仍有未解决问题：{error.message}" if audit["changes"] else error.message
        raise ApiProblem(error.status_code, error.code, message,
                         {"message": message, "repair": audit, "unresolved": [error.message]}) from error
    result["report"]["repair"] = audit
    result["prepared_documents"] = prepared
    if audit["changes"]:
        result["report"]["warnings"].append(f"已执行{len(audit['changes'])}项有依据的修复，原ZIP保留；请查看修复记录。")
    return result


def directory():
    path = STORAGE_DIR / "drainage-packages"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_package(package_id):
    if len(package_id) != 64 or any(v not in "0123456789abcdef" for v in package_id):
        raise ApiProblem(404, "DRAINAGE_PACKAGE_NOT_FOUND", "排水数据包不存在")
    path = directory() / package_id / "package.zip"
    if not path.is_file():
        raise ApiProblem(404, "DRAINAGE_PACKAGE_NOT_FOUND", "排水数据包不存在")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != package_id:
        raise ApiProblem(409, "DRAINAGE_PACKAGE_CORRUPT", "排水包校验和不一致，请重新导入")
    prepared_path = path.parent / "prepared.json"
    if prepared_path.is_file():
        receipt = json.loads((path.parent / "receipt.json").read_text(encoding="utf-8"))
        prepared_raw = prepared_path.read_bytes()
        if hashlib.sha256(prepared_raw).hexdigest() != receipt.get("prepared_sha256"):
            raise ApiProblem(409, "DRAINAGE_PREPARED_CORRUPT", "派生修复数据校验和不一致，请重新导入")
        return json.loads(prepared_raw)
    return decode(raw)


def prepared_zip(package_id):
    document = get_package(package_id)
    output = io.BytesIO()
    files = document["prepared_documents"]
    manifest = {**files["manifest.json"], "processing": {"source_zip_sha256": package_id, "repair": document["report"]["repair"]}}
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, json.dumps(manifest if name == "manifest.json" else value, ensure_ascii=False, allow_nan=False, indent=2))
    return output.getvalue()


def import_package(raw):
    if len(raw) > upload_limit():
        raise upload_too_large()
    document = decode(raw)
    package_id = hashlib.sha256(raw).hexdigest()
    receipt = {"id": package_id, "name": document["manifest"]["name"], "dataset_id": document["manifest"]["dataset_id"],
               "version": document["manifest"]["version"], "format": FORMAT,
               "flow_basis": document["manifest"]["flow_basis"], "created_at": datetime.now(timezone.utc).isoformat(),
               "manifest": document["manifest"], "report": document["report"]}
    prepared_raw = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    receipt["prepared_sha256"] = hashlib.sha256(prepared_raw).hexdigest()
    root = directory()
    target = root / package_id
    if (target / "receipt.json").is_file():
        existing = json.loads((target / "receipt.json").read_text(encoding="utf-8"))
        if existing.get("prepared_sha256"):
            return existing
        # Upgrade only local pre-repair records; the original archive stays unchanged.
        (target / "prepared.json").write_bytes(prepared_raw)
        (target / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        return receipt
    temporary = Path(tempfile.mkdtemp(prefix=".pending-", dir=root))
    try:
        (temporary / "package.zip").write_bytes(raw)
        (temporary / "prepared.json").write_bytes(prepared_raw)
        (temporary / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        try:
            os.rename(temporary, target)
        except FileExistsError:
            return json.loads((target / "receipt.json").read_text(encoding="utf-8"))
    finally:
        if temporary.exists():
            if not temporary.resolve().is_relative_to(root.resolve()):
                raise RuntimeError("临时目录超出排水包存储范围")
            shutil.rmtree(temporary)
    return receipt


def list_packages():
    paths = sorted(directory().glob("*/receipt.json"), key=lambda path: path.stat().st_mtime, reverse=True)[:100]
    return [json.loads(path.read_text(encoding="utf-8")) for path in paths]
