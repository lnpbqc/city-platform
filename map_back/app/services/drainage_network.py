"""Uploaded pipe geometry with explicit assumed directions and conservative graph routing.

This is a discrete storage/transport demonstration, not a hydraulic solver. Crossings
do not create junctions. Raw dimensions/elevations are never used without unit/datum
verification. Every rendered segment comes from the selected versioned snapshot.
"""
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from pyproj import Geod
from shapely.geometry import LineString, box, mapping, shape
from sqlalchemy import select

from app.database import SessionLocal
from app.errors import ApiProblem
from app.models import Asset, GeoJSONMember
from app.services.geojson_snapshot import feature_value, iter_features
from app.services.render_assets import require_snapshot
from app.services.spatial import area_m2, selection_polygon

GEOD = Geod(ellps="WGS84")
STEP = 300
MODEL_ID = "uploaded-network-drainage-v3"
VERSION = "uploaded-graph-transport/3.0.0"


def source_features(reference):
    """Read local versioned semantic data, never a caller-supplied URL or path."""
    with SessionLocal() as session:
        if session.get_bind().dialect.name == "sqlite":
            session.connection().exec_driver_sql("BEGIN")
        snapshot = require_snapshot(session, reference.asset_id, reference.version)
        if snapshot.feature_count > 20000:
            raise ApiProblem(422, "DRAINAGE_SOURCE_TOO_LARGE", "请先裁取不超过两万个要素的小区域管网")
        asset = session.get(Asset, reference.asset_id)
        metadata = dict(session.execute(select(GeoJSONMember.name, GeoJSONMember.value).where(
            GeoJSONMember.asset_id == reference.asset_id, GeoJSONMember.asset_version == reference.version,
            GeoJSONMember.name.in_(["source", "attribution", "license", "limitations"]))).all())
        values = []
        vertices = 0
        for row in iter_features(session, reference.asset_id, reference.version):
            value = feature_value(row)
            vertices += len(json.dumps(value.get("geometry")))
            if vertices > 12000000:
                raise ApiProblem(422, "DRAINAGE_SOURCE_TOO_LARGE", "管网几何过大，请先裁取街区小样")
            value["source_object_id"] = row.id
            values.append(value)
        return values, {**reference.model_dump(), "name": asset.name, "source": asset.source, **metadata}


def xy(coordinate):
    if len(coordinate) < 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in coordinate[:2]):
        raise ApiProblem(422, "DRAINAGE_INVALID_GEOMETRY", "管网含无效坐标")
    point = list(coordinate[:2])
    if not (-180 <= point[0] <= 180 and -90 <= point[1] <= 90):
        raise ApiProblem(422, "DRAINAGE_INVALID_GEOMETRY", "管网必须使用 WGS84 经纬度坐标")
    return point


def first_value(properties, names):
    for key in names:
        if properties.get(key) is not None and str(properties[key]).strip():
            return str(properties[key]).strip()
    return None


def build_network(body, features, node_features, sources, package=None):
    selection = selection_polygon(body.selection) if body.selection else None
    selected, ignored = [], 0
    for ordinal, feature in enumerate(features):
        geometry = feature.get("geometry") or {}
        if geometry.get("type") not in ("LineString", "MultiLineString"):
            ignored += 1
            continue
        parts = [geometry["coordinates"]] if geometry["type"] == "LineString" else geometry["coordinates"]
        for part_index, raw in enumerate(parts):
            coords = [xy(p) for p in raw]
            if len(coords) < 2 or not LineString(coords).is_valid or LineString(coords).length == 0:
                raise ApiProblem(422, "DRAINAGE_INVALID_GEOMETRY", "管线存在退化折线，请核对源数据")
            if selection is None or LineString(coords).intersects(selection):
                selected.append((feature, ordinal, part_index, len(parts), coords))
            if len(selected) > 2000:
                raise ApiProblem(422, "DRAINAGE_NETWORK_TOO_LARGE", "单次演示最多两千条管段，请缩小框选范围")
    if not selected:
        raise ApiProblem(422, "DRAINAGE_NO_PIPES", "所选图层或框选范围内没有雨水管线，请选择线图层或重新框选")
    coordinates = [p for *_, coords in selected for p in coords]
    west, south = min(p[0] for p in coordinates), min(p[1] for p in coordinates)
    east, north = max(p[0] for p in coordinates), max(p[1] for p in coordinates)
    if GEOD.inv(west, south, east, north)[2] > 50000:
        raise ApiProblem(422, "DRAINAGE_NETWORK_TOO_LARGE", "请使用范围小于约 50 公里的管网小样")
    boundary = body.selection or (package["boundary"] if package else None) or mapping(box(west - .00005, south - .00005, east + .00005, north + .00005))
    area = area_m2(boundary)
    if area < 100:
        raise ApiProblem(422, "DRAINAGE_AREA_TOO_SMALL", "产流范围需至少 100 平方米")
    aliases = {}
    for feature in node_features:
        geometry, props = feature.get("geometry") or {}, feature.get("properties") or {}
        if geometry.get("type") != "Point":
            continue
        point = xy(geometry["coordinates"])
        ids = [feature.get("id")] + [props.get(k) for k in ["object_id", "source_node_id", "node_id", "人手孔編號"]]
        for identity in ids:
            if identity is None:
                continue
            key = str(identity)
            if key in aliases and GEOD.inv(*aliases[key], *point)[2] > 1:
                raise ApiProblem(422, "DRAINAGE_AMBIGUOUS_NODE", "检查井编号对应多个位置，请先核对重复编号")
            aliases[key] = point
    nodes, pipes, matched_nodes = {}, [], set()

    def endpoint(point, source_id):
        # No snapping of unrelated endpoints or inferred connections at crossings.
        key = "id:" + source_id if source_id else "xy:" + ",".join(f"{v:.9f}" for v in point)
        if key in nodes and GEOD.inv(*nodes[key]["coordinate"], *point)[2] > 1:
            raise ApiProblem(422, "DRAINAGE_NODE_MISMATCH", "同一端点编号的管线位置相差超过 1 米，请核对拓扑")
        if source_id in aliases:
            if GEOD.inv(*aliases[source_id], *point)[2] > 1:
                raise ApiProblem(422, "DRAINAGE_NODE_MISMATCH", "管线端点与对应检查井相差超过 1 米，请核对图层")
            matched_nodes.add(key)
        if key not in nodes:
            nodes[key] = {"id": key, "coordinate": point, "source_node_id": source_id, "weight_m": 0.0}
        return key

    for feature, ordinal, part_index, part_count, source_coords in selected:
        properties = feature.get("properties") or {}
        start = first_value(properties, ["start_node_id", "source_start_node_id", "from_node", "起點編號"]) if part_count == 1 else None
        end = first_value(properties, ["end_node_id", "source_end_node_id", "to_node", "終點編號"]) if part_count == 1 else None
        coords = source_coords
        if body.flow_direction == "reverse_order":
            coords, start, end = list(reversed(coords)), end, start
        start_key, end_key = endpoint(coords[0], start), endpoint(coords[-1], end)
        length = sum(GEOD.inv(*a, *b)[2] for a, b in zip(coords, coords[1:]))
        identity = f"uploaded-pipe-{ordinal}-{part_index}"
        pipes.append({"id": identity, "name": str(properties.get("管線編號") or feature.get("id") or identity),
                      "geometry": {"type": "LineString", "coordinates": coords},
                      "source_feature_id": feature.get("id"), "source_object_id": feature.get("source_object_id"),
                      "source_part_index": part_index, "source_geometry": {"type": "LineString", "coordinates": source_coords},
                      "start_node_id": start_key, "end_node_id": end_key,
                      "source_properties": properties, "length_m": length,
                      "capacity_m3_s": properties["capacity_m3_s"] if package else body.pipe_capacity_m3_s, "unit_cost_cny_m": 4300,
                      "catchment_ids": ["uploaded-area"], "direction_basis": body.flow_direction})
        nodes[start_key]["weight_m"] += length / 2
        nodes[end_key]["weight_m"] += length / 2
    outgoing, incoming = defaultdict(list), defaultdict(list)
    for pipe in pipes:
        outgoing[pipe["start_node_id"]].append(pipe)
        incoming[pipe["end_node_id"]].append(pipe)
    outlets = [{"id": "boundary-" + key, "node_id": key, "name": f"演示边界出口 {i + 1}",
                "coordinate": node["coordinate"], "catchment_ids": ["uploaded-area"],
                "capacity_m3_s": body.pipe_capacity_m3_s}
               for i, (key, node) in enumerate((item for item in nodes.items() if not outgoing[item[0]]))]
    if package:
        outlet_properties = {"id:" + row["properties"]["node_id"]: row["properties"] for row in node_features if row["properties"]["kind"] == "outfall"}
        outlets = [{**outlet, "capacity_m3_s": outlet_properties[outlet["node_id"]]["capacity_m3_s"], "name": "包内指定出口"}
                   for outlet in outlets if outlet["node_id"] in outlet_properties]
    center = shape(boundary).representative_point()
    fingerprint = hashlib.sha256(json.dumps({"features": [item[0] for item in selected], "nodes": node_features},
                                           ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    model = {
        "id": MODEL_ID, "version": VERSION, "name": sources[0]["name"] + " · 管网演绎", "synthetic": True,
        "geometry_source": "uploaded", "crs": "EPSG:4326", "height_datum": "二维源几何；高程基准待核验",
        "source": "管线几何来自所选资产版本；方向按文件折线顺序或反向设定，实际上下游待核验；容量、均匀产流与费用为演示假设",
        "anchor": [center.x, center.y], "boundary": boundary, "buildings": [],
        "catchments": [{"id": "uploaded-area", "name": "演示产流范围", "geometry": boundary, "area_m2": area, "center": [center.x, center.y]}],
        "schemes": [{"id": "uploaded", "name": "上传管网", "pipes": pipes, "outlets": outlets}],
        "network": {"nodes": list(nodes.values()), "sources": sources, "snapshot_sha256": fingerprint,
                    "pipe_count": len(pipes), "node_count": len(nodes), "matched_manhole_count": len(matched_nodes),
                    "ignored_non_line_features": ignored, "direction": body.flow_direction,
                    "boundary_rule": "相交完整管段保留；拓扑末端作为演示出口，闭环不虚构出口；非完整汇水边界",
                    "topology_rule": "使用源起终点编号；缺编号时仅按9位小数相同端点连接；不连接折线交叉点"},
        "assumptions": {"step_seconds": STEP, "drain_down_minutes": 120, "depth_limit_m": .15,
                        "ponding_area_fraction": .08, "discount_rate": .03, "annual_maintenance_fraction": .018,
                        "method": "按节点相邻管长分配假设产流，固定容量输送，每5分钟最多跨一条管段；节点暂存守恒；非水力求解",
                        "cost_basis": "全部选中管长×4300元/米的重建费用估算及1.8%维护费；不是已有管网实际造价或优化结论",
                        "flow_direction_basis": "文件坐标顺序的人工情景；反向选项会同时翻转几何与图的边方向；不是实测流向"},
    }
    if package:
        model["network"]["package_id"] = body.package_id
        model["network"]["package_manifest"] = package["manifest"]
        model["network"]["validation"] = package["report"]
        model["network"]["boundary_rule"] = "出口、方向、单管容量和产流范围均读取数据包；框选时完整保留相交管段，不在新切片边缘虚构出口"
        model["source"] = "布局、方向、端点、出口和逐管容量读取标准数据包；" + ("方向为明确声明的假设；" if package["manifest"]["flow_basis"] == "assumed" else "方向由资料提供、待校核；") + "按管长分配产流及离散输送机制为演示假设"
    return model, outgoing, incoming


def calculate_uploaded(body):
    package = None
    if body.package_id:
        from app.services.drainage_packages import get_package
        package = get_package(body.package_id)
        features, node_features = package["pipes"], package["nodes"]
        manifest = package["manifest"]
        sources = [{"name": manifest["name"], "package_id": body.package_id, "version": manifest["version"],
                    "source": manifest["source"], "license": manifest["license"]}]
    else:
        features, pipe_source = source_features(body.pipe_asset)
        node_features, sources = [], [pipe_source]
        if body.node_asset:
            node_features, node_source = source_features(body.node_asset)
            sources.append(node_source)
    model, outgoing, _ = build_network(body, features, node_features, sources, package)
    if body.model_id in ("uploaded-network-planning-v5", "uploaded-network-assessment-v6"):
        from app.services.drainage_planning import calculate_planning
        planned = calculate_planning(body, model)
        if body.model_id == "uploaded-network-assessment-v6":
            from app.services.drainage_assessment import attach_assessment
            return attach_assessment(body, planned)
        return planned
    if body.model_id == "uploaded-network-comparison-v4":
        from app.services.drainage_comparison import calculate_comparison
        return calculate_comparison(body, model)
    geometry = model["schemes"][0]
    pipes, outlets, nodes = geometry["pipes"], geometry["outlets"], model["network"]["nodes"]
    area = model["catchments"][0]["area_m2"]
    total_weight = sum(node["weight_m"] for node in nodes)
    storage = {node["id"]: 0.0 for node in nodes}
    outlet_nodes = {outlet["node_id"]: outlet for outlet in outlets}
    profile = [.1, .2, .35, .55, .8, 1, .9, .7, .5, .35, .2, .1]
    rain_steps = body.rain_duration_min // 5
    weights = [profile[min(11, int(i / rain_steps * 12))] for i in range(rain_steps)]
    frames = []
    runoff_total = outflow_total = max_storage = peak_outflow = surcharge_steps = 0
    for index in range(rain_steps + 24):
        rain = body.peak_rain_mm_h * weights[index] / max(weights) if index < rain_steps else 0
        runoff = rain * body.runoff_coefficient * area / 3600000 * STEP
        available = {node["id"]: storage[node["id"]] + runoff * node["weight_m"] / total_weight for node in nodes}
        arrivals = defaultdict(float)
        sent = defaultdict(float)
        pipe_states, outlet_states, junctions = [], [], []
        overflow = set()
        for node in nodes:
            key = node["id"]
            edges = outgoing[key]
            if edges:
                share = available[key] / len(edges)
                if available[key] > sum(edge["capacity_m3_s"] for edge in edges) * STEP + 1e-8:
                    overflow.add(key)
                for edge in edges:
                    volume = min(share, edge["capacity_m3_s"] * STEP)
                    sent[key] += volume
                    arrivals[edge["end_node_id"]] += volume
                    pipe_states.append({"pipe_id": edge["id"], "outflow_m3_s": volume / STEP,
                                        "over_capacity": share > edge["capacity_m3_s"] * STEP + 1e-8})
            elif key in outlet_nodes:
                outlet = outlet_nodes[key]
                volume = min(available[key], outlet["capacity_m3_s"] * STEP)
                sent[key] = volume
                if available[key] > volume + 1e-8:
                    overflow.add(key)
                outlet_states.append({"outlet_id": outlet["id"], "catchment_ids": ["uploaded-area"],
                                      "inflow_m3_s": (available[key] - storage[key]) / STEP,
                                      "outflow_m3_s": volume / STEP, "storage_m3": 0,
                                      "ponding_depth_m": 0, "over_capacity": key in overflow})
        for node in nodes:
            key = node["id"]
            storage[key] = max(0, available[key] - sent[key] + arrivals[key])
            junctions.append({"node_id": key, "storage_m3": storage[key], "over_capacity": key in overflow})
        for state in outlet_states:
            state["storage_m3"] = storage[next(outlet["node_id"] for outlet in outlets if outlet["id"] == state["outlet_id"])]
        external_outflow = sum(state["outflow_m3_s"] for state in outlet_states)
        runoff_total += runoff
        outflow_total += external_outflow * STEP
        max_storage = max(max_storage, sum(storage.values()))
        peak_outflow = max(peak_outflow, external_outflow)
        surcharge_steps += bool(overflow)
        frames.append({"elapsed_s": (index + 1) * STEP, "rain_mm_h": rain, "outflow_m3_s": external_outflow,
                       "storage_m3": sum(storage.values()), "excess_inflow_m3_s": 0,
                       "nodes": outlet_states, "pipes": pipe_states, "junctions": junctions})
    construction = sum(pipe["length_m"] * pipe["unit_cost_cny_m"] for pipe in pipes)
    maintenance = sum(construction * .018 / 1.03 ** year for year in range(1, body.analysis_years + 1))
    result_scheme = {**geometry, "frames": frames, "metrics": {
        "runoff_volume_m3": runoff_total, "outflow_volume_m3": outflow_total, "max_storage_m3": max_storage,
        "end_storage_m3": sum(storage.values()), "max_ponding_depth_m": 0, "depth_applicable": False,
        "peak_outflow_m3_s": peak_outflow, "over_capacity_minutes": surcharge_steps * 5,
        "construction_cny": construction, "maintenance_npv_cny": maintenance, "lifecycle_cost_cny": construction + maintenance,
        "mass_balance_error_m3": runoff_total - outflow_total - sum(storage.values()), "meets_demo_limit": False}}
    return {"id": str(uuid4()), "status": "succeeded", "created_at": datetime.now(timezone.utc).isoformat(),
            "model_id": MODEL_ID, "model_version": VERSION, "synthetic": True, "input": body.model_dump(),
            "model": model, "catchment_ids": ["uploaded-area"], "area_m2": area, "selection": body.selection,
            "step_seconds": STEP, "schemes": [result_scheme],
            "recommendation": {"scheme_id": None, "text": "沿上传管线的简化输送演示；方向与容量为情景设定，实际上下游和水力性能待核验。",
                               "rule": "单套上传管网，不作集中式/分散式方案优选；不推断积水深度"}}
