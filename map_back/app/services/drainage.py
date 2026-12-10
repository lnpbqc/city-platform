"""Synthetic storage/capacity demonstration, with versioned reproducible results."""
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from pyproj import CRS, Geod, Transformer
from shapely.geometry import box, mapping, shape
from shapely import transform

from app.database import STORAGE_DIR
from app.errors import ApiProblem
from app.schemas.drainage import DrainageInput
from app.services.spatial import area_m2, selection_polygon

MODEL_ID = "gz-drainage-synthetic-v1"
MODEL_VERSION = "storage-capacity-demo/1.0.0"
GEOD = Geod(ellps="WGS84")
ANCHOR = (113.3225, 23.1188)
STEP_SECONDS = 300


def coordinate(east, north):
    longitude, latitude, _ = GEOD.fwd(*ANCHOR, math.degrees(math.atan2(east, north)), math.hypot(east, north))
    return [longitude, latitude]


def polygon(west, south, east, north):
    return {"type": "Polygon", "coordinates": [[coordinate(x, y) for x, y in
            [(west, south), (east, south), (east, north), (west, north), (west, south)]]]}


def pipe(identity, name, points, capacity, unit_cost):
    coordinates = [coordinate(x, y) for x, y in points]
    length = sum(GEOD.inv(*start, *end)[2] for start, end in zip(coordinates, coordinates[1:]))
    return {"id": identity, "name": name, "geometry": {"type": "LineString", "coordinates": coordinates},
            "length_m": length, "capacity_m3_s": capacity, "unit_cost_cny_m": unit_cost}


def demo_model():
    catchments = []
    buildings = []
    center_x = [-240, 0, 240]
    for index, x in enumerate(center_x):
        geometry = polygon(x - 120, -140, x + 120, 220)
        catchments.append({"id": f"catchment-{index + 1}", "name": f"演示汇水区 {chr(65 + index)}",
                           "geometry": geometry, "area_m2": area_m2(geometry), "center": coordinate(x, 40)})
        for row, y in enumerate([-92, -16, 77, 158]):
            for column, east in enumerate([x - 90, x - 42, x + 12, x + 66]):
                height = 16 + (index * 17 + row * 11 + column * 23) % 51
                if row == 2 and column == 2:
                    height += 85
                buildings.append({"id": f"demo-building-{index}-{row}-{column}",
                                  "geometry": polygon(east, y, east + 28, y + 32), "height_m": height})
    central = {
        "id": "centralized", "name": "集中式", "capacity_m3_s": 2.8,
        "outlets": [{"id": "outlet-main", "name": "集中式总排口", "coordinate": coordinate(0, -212),
                     "catchment_ids": [item["id"] for item in catchments], "capacity_m3_s": 2.8}],
        "pipes": [pipe(f"central-branch-{i}", f"汇水支管 {i + 1}", [(x, 35), (x, -154), (0, -154)], 1.4, 3800)
                  for i, x in enumerate(center_x) if x != 0]
                 + [pipe("central-main", "集中式主干管", [(0, 35), (0, -212)], 2.8, 6200)],
    }
    distributed = {
        "id": "distributed", "name": "分散式", "capacity_m3_s": 3.36,
        "outlets": [{"id": f"outlet-{i + 1}", "name": f"分散式排口 {i + 1}", "coordinate": coordinate(x, -212),
                     "catchment_ids": [catchments[i]["id"]], "capacity_m3_s": 1.12} for i, x in enumerate(center_x)],
        "pipes": [pipe(f"distributed-{i + 1}", f"分散式支管 {i + 1}", [(x, 35), (x, -212)], 1.12, 4300)
                  for i, x in enumerate(center_x)],
    }
    for item in central["pipes"]:
        item["catchment_ids"] = [row["id"] for row in catchments]
        if item["id"].startswith("central-branch-"):
            index = int(item["id"].rsplit("-", 1)[1])
            item["catchment_ids"] = [catchments[index]["id"]]
    for index, item in enumerate(distributed["pipes"]):
        item["catchment_ids"] = [catchments[index]["id"]]
    return {
        "id": MODEL_ID, "version": MODEL_VERSION, "name": "珠江新城 · 合成排水演示片区",
        "synthetic": True, "crs": "EPSG:4326", "height_datum": "椭球高 0 米的示意平面",
        "source": "程序构造的演示数据，锚定珠江新城附近；汇水区、建筑与管线均为合成几何",
        "anchor": list(ANCHOR), "boundary": polygon(-360, -140, 360, 220),
        "catchments": catchments, "buildings": buildings, "schemes": [central, distributed],
        "assumptions": {
            "step_seconds": STEP_SECONDS, "drain_down_minutes": 120, "ponding_area_fraction": 0.08,
            "depth_limit_m": 0.15, "cost_price_year": 2026, "currency": "CNY",
            "outlet_construction_cny": 180000, "annual_maintenance_fraction": 0.018,
            "discount_rate": 0.03,
            "method": "径流系数产流、排口恒定容量、集总蓄水收支；示意积存面积占汇水面积 8%",
            "cost_basis": "按合成管线长度乘演示单价，加排口建设费和折现维护费",
        },
    }


def selected_area_model(selection):
    """Construct hypothetical drainage layouts inside the submitted map boundary."""
    boundary = selection_polygon(selection)
    center = boundary.representative_point()
    local_crs = CRS.from_proj4(f"+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m")
    to_local = Transformer.from_crs("EPSG:4326", local_crs, always_xy=True).transform
    to_world = Transformer.from_crs(local_crs, "EPSG:4326", always_xy=True).transform
    region = transform(boundary, to_local, interleaved=False)
    west, south, east, north = region.bounds
    if east - west < 10 or north - south < 10:
        raise ApiProblem(422, "DRAINAGE_AREA_TOO_SMALL", "请框选宽高至少约 10 米的片区")
    if not all(math.isfinite(value) for value in region.bounds) or max(east - west, north - south) > 50000:
        raise ApiProblem(422, "DRAINAGE_AREA_TOO_LARGE", "请放大地图，以街区尺度框选片区开展演示")

    def world(point):
        return list(to_world(point.x, point.y))

    def lower_point(geometry):
        left, bottom, right, top = geometry.bounds
        band = geometry.intersection(box(left - 1, bottom - 1, right + 1, bottom + (top - bottom) * .15))
        return band.representative_point()

    catchments = []
    for index in range(3):
        left = west + (east - west) * index / 3
        right = west + (east - west) * (index + 1) / 3
        part = region.intersection(box(left, south - 1, right, north + 1))
        if part.is_empty or part.area < 1:
            continue
        geometry = mapping(transform(part, to_world, interleaved=False))
        left, bottom, right, top = part.bounds
        ponding = part.intersection(box(left - 1, bottom - 1, right + 1, bottom + (top - bottom) * .08))
        catchments.append({"id": f"catchment-{index + 1}", "name": f"假设分区 {chr(65 + index)}",
                           "geometry": geometry, "area_m2": area_m2(geometry),
                           "ponding_geometry": mapping(transform(ponding, to_world, interleaved=False)),
                           "center": world(part.representative_point()), "outlet": world(lower_point(part))})
    total_area = sum(item["area_m2"] for item in catchments)
    target = world(lower_point(region))

    def layout_pipe(identity, name, start, end, capacity, unit_cost, ids):
        length = GEOD.inv(*start, *end)[2]
        return {"id": identity, "name": name, "geometry": {"type": "LineString", "coordinates": [start, end]},
                "length_m": length, "capacity_m3_s": capacity, "unit_cost_cny_m": unit_cost, "catchment_ids": ids}

    central_capacity = total_area * 2.8 / 259200
    centralized = {"id": "centralized", "name": "集中式", "capacity_m3_s": central_capacity,
                   "outlets": [{"id": "outlet-main", "name": "假设总排口", "coordinate": target,
                                "catchment_ids": [item["id"] for item in catchments], "capacity_m3_s": central_capacity}],
                   "pipes": [layout_pipe("central-" + item["id"], "假设汇流管", item["center"], target,
                                         central_capacity, 6200, [item["id"]]) for item in catchments]}
    distributed = {"id": "distributed", "name": "分散式", "capacity_m3_s": total_area * 1.12 / 86400,
                   "outlets": [{"id": "outlet-" + item["id"].rsplit("-", 1)[1], "name": f"假设排口 {index + 1}",
                                "coordinate": item["outlet"], "catchment_ids": [item["id"]],
                                "capacity_m3_s": item["area_m2"] * 1.12 / 86400} for index, item in enumerate(catchments)],
                   "pipes": [layout_pipe("distributed-" + item["id"].rsplit("-", 1)[1], "假设就近排水管", item["center"], item["outlet"],
                                         item["area_m2"] * 1.12 / 86400, 4300, [item["id"]]) for item in catchments]}
    model = demo_model()
    model.update({"id": "selected-area-drainage-v2", "version": "selected-area-capacity-demo/2.0.0",
                  "name": "地图选区 · 假设排水方案", "anchor": [center.x, center.y], "boundary": selection,
                  "buildings": [], "catchments": catchments, "schemes": [centralized, distributed],
                  "source": "边界来自用户地图框选，分区、管线、排口与排水容量按规则生成；背景由平台图层提供"})
    model["assumptions"]["layout_method"] = "选区在局部等距投影下分成三条带，代表点汇向假设下游排口"
    model["assumptions"]["capacity_basis"] = "集中式每公顷 0.1080 m³/s，分散式每公顷 0.1296 m³/s，均为演示假设"
    return model


def calculate(body: DrainageInput):
    if body.model_id.startswith("uploaded-network"):
        from app.services.drainage_network import calculate_uploaded
        return calculate_uploaded(body)
    model = selected_area_model(body.selection) if body.model_id == "selected-area-drainage-v2" else demo_model()
    selected = selection_polygon(body.selection) if body.selection else shape(model["boundary"])
    catchments = [item for item in model["catchments"] if selected.intersection(shape(item["geometry"])).area > 1e-12]
    if not catchments:
        raise ApiProblem(422, "DRAINAGE_OUTSIDE_MODEL", "选区没有覆盖演示汇水区，请在高亮片区内框选")
    selected_ids = {item["id"] for item in catchments}
    areas = {item["id"]: item["area_m2"] for item in catchments}
    total_area = sum(areas.values())
    profile = [0.1, 0.2, 0.35, 0.55, 0.8, 1.0, 0.9, 0.7, 0.5, 0.35, 0.2, 0.1]
    rain_steps = body.rain_duration_min // 5
    steps = rain_steps + model["assumptions"]["drain_down_minutes"] // 5
    weights = [profile[min(11, int(index / rain_steps * 12))] for index in range(rain_steps)]
    peak_weight = max(weights)
    rainfall = [body.peak_rain_mm_h * weights[index] / peak_weight
                if index < rain_steps else 0.0 for index in range(steps)]
    schemes = []
    for source in model["schemes"]:
        outlets = [{**item, "catchment_ids": [identity for identity in item["catchment_ids"] if identity in selected_ids]}
                   for item in source["outlets"] if selected_ids.intersection(item["catchment_ids"])]
        storage = {item["id"]: 0.0 for item in outlets}
        frames = []
        runoff_total = outflow_total = max_storage = peak_outflow = peak_depth = 0.0
        surcharge_seconds = 0
        for index, intensity in enumerate(rainfall):
            nodes = []
            frame_runoff = frame_outflow = frame_storage = frame_excess = 0.0
            for outlet in outlets:
                area = sum(areas[identity] for identity in outlet["catchment_ids"])
                inflow_rate = intensity * body.runoff_coefficient * area / 3_600_000
                available = storage[outlet["id"]] + inflow_rate * STEP_SECONDS
                discharged = min(outlet["capacity_m3_s"] * STEP_SECONDS, available)
                storage[outlet["id"]] = max(0.0, available - discharged)
                depth = storage[outlet["id"]] / (area * model["assumptions"]["ponding_area_fraction"])
                nodes.append({"outlet_id": outlet["id"], "catchment_ids": outlet["catchment_ids"],
                              "inflow_m3_s": inflow_rate, "outflow_m3_s": discharged / STEP_SECONDS,
                              "storage_m3": storage[outlet["id"]], "ponding_depth_m": depth,
                              "over_capacity": available > outlet["capacity_m3_s"] * STEP_SECONDS + 1e-8})
                frame_runoff += inflow_rate * STEP_SECONDS
                frame_outflow += discharged
                frame_storage += storage[outlet["id"]]
                frame_excess += max(0, inflow_rate - outlet["capacity_m3_s"])
                peak_depth = max(peak_depth, depth)
            runoff_total += frame_runoff
            outflow_total += frame_outflow
            max_storage = max(max_storage, frame_storage)
            peak_outflow = max(peak_outflow, frame_outflow / STEP_SECONDS)
            if any(node["over_capacity"] for node in nodes):
                surcharge_seconds += STEP_SECONDS
            frames.append({"elapsed_s": (index + 1) * STEP_SECONDS, "rain_mm_h": intensity,
                           "outflow_m3_s": frame_outflow / STEP_SECONDS, "storage_m3": frame_storage,
                           "excess_inflow_m3_s": frame_excess, "nodes": nodes})
        pipes = [item for item in source["pipes"] if source["id"] == "centralized"
                 or any(item["id"] == "distributed-" + identity.rsplit("-", 1)[1] for identity in selected_ids)]
        construction = sum(item["length_m"] * item["unit_cost_cny_m"] for item in pipes)
        construction += len(outlets) * model["assumptions"]["outlet_construction_cny"]
        annual = construction * model["assumptions"]["annual_maintenance_fraction"]
        maintenance = sum(annual / (1 + model["assumptions"]["discount_rate"]) ** year
                          for year in range(1, body.analysis_years + 1))
        end_storage = frames[-1]["storage_m3"]
        schemes.append({"id": source["id"], "name": source["name"], "outlets": outlets, "pipes": pipes,
                        "frames": frames, "metrics": {
                            "runoff_volume_m3": runoff_total, "outflow_volume_m3": outflow_total,
                            "max_storage_m3": max_storage, "end_storage_m3": end_storage,
                            "max_ponding_depth_m": peak_depth, "peak_outflow_m3_s": peak_outflow,
                            "over_capacity_minutes": surcharge_seconds / 60,
                            "construction_cny": construction, "maintenance_npv_cny": maintenance,
                            "lifecycle_cost_cny": construction + maintenance,
                            "mass_balance_error_m3": runoff_total - outflow_total - end_storage,
                            "meets_demo_limit": peak_depth <= model["assumptions"]["depth_limit_m"],
                        }})
    eligible = [item for item in schemes if item["metrics"]["meets_demo_limit"]]
    preferred = min(eligible, key=lambda item: item["metrics"]["lifecycle_cost_cny"]) if eligible else None
    recommendation = {"scheme_id": preferred["id"] if preferred else None,
                      "text": f"按本次演示阈值优先选择{preferred['name']}方案" if preferred else "两套方案均超过本次演示积存水深阈值，建议调整设计后重算",
                      "rule": "示意最大积存水深不超过 0.15 米的方案中，选择全寿命费用现值较低者"}
    return {"id": str(uuid4()), "status": "succeeded", "created_at": datetime.now(timezone.utc).isoformat(),
            "model_id": model["id"], "model_version": model["version"], "synthetic": True,
            "input": body.model_dump(), "model": model, "catchment_ids": sorted(selected_ids),
            "area_m2": total_area, "selection": body.selection, "step_seconds": STEP_SECONDS,
            "schemes": schemes, "recommendation": recommendation}


def runs_directory():
    directory = STORAGE_DIR / "drainage"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def create_run(body: DrainageInput):
    result = calculate(body)
    directory = runs_directory()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".tmp", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(result, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / (result["id"] + ".json"))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return result


def get_run(identity):
    try:
        identity = str(UUID(identity))
    except ValueError as error:
        raise ApiProblem(404, "DRAINAGE_RUN_NOT_FOUND", "排水运行记录不存在") from error
    path = runs_directory() / (identity + ".json")
    if not path.is_file():
        raise ApiProblem(404, "DRAINAGE_RUN_NOT_FOUND", "排水运行记录不存在")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if result["id"] != identity or result["status"] != "succeeded":
            raise ValueError("运行标识或状态无效")
        return result
    except (KeyError, ValueError) as error:
        raise ApiProblem(409, "DRAINAGE_RESULT_INVALID", "排水结果文件无效，请重新计算") from error


def list_runs():
    files = sorted(runs_directory().glob("*.json"), key=lambda path: path.stat().st_mtime_ns, reverse=True)[:20]
    records = (get_run(path.stem) for path in files)
    return [{key: result[key] for key in ("id", "created_at", "area_m2", "input", "recommendation")}
            for result in records]
