"""Concept-aligned hypothetical drainage networks for platform validation.

Reference: Wang et al. (2023), DOI 10.1016/j.jclepro.2023.139173, public
abstract/introduction: single-outfall centralized / multiple-outfall decentralized
GREI, with/without LID, lifecycle assessment and costing. Algorithms and numeric
parameters below are explicitly our reproducible demonstration assumptions, not
the paper's unpublished/full-method network design or a Taipei engineering plan.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import heapq
import math
from uuid import uuid4

from pyproj import CRS, Geod, Transformer
from shapely.geometry import MultiPoint, shape

from app.errors import ApiProblem
from app.services.drainage_comparison import graph_context, simulate

MODEL_ID = "uploaded-network-planning-v5"
VERSION = "concept-network-planning/5.2.0"
DOI = "https://doi.org/10.1016/j.jclepro.2023.139173"
GEOD = Geod(ellps="WGS84")
DIAMETERS = [.3, .4, .5, .6, .8, 1, 1.2, 1.5, 1.8, 2, 2.5, 3]


def capacity(diameter, options):
    return math.pi * diameter ** 2 / 4 * (diameter / 4) ** (2 / 3) * math.sqrt(options.assumed_slope) / options.assumed_manning_n


def size_for(area, options):
    target = options.design_rain_mm_h * options.design_runoff_coefficient * area / 3600000 * options.capacity_safety_factor
    diameter = next((value for value in DIAMETERS if capacity(value, options) >= target), DIAMETERS[-1])
    return diameter, capacity(diameter, options), target


def candidate_graph(base):
    """Use reference segments as undirected corridors; explicitly bridge components.

    Prim updates nearest-component-node distances in a local metric projection.
    Bridges are proposed scenario corridors and never written back as data repairs.
    """
    geometry, nodes, _, _, components = graph_context(base)
    if (base.get("network", {}).get("package_manifest") or {}).get("planning_profile") and len(components) != 1:
        raise ApiProblem(422, "DRAINAGE_PLANNING_PROFILE_DISCONNECTED", "图示规划候选图断开，未在原图之外自动补连管；请核对设计连接")
    center = shape(base["boundary"]).representative_point()
    local = CRS.from_proj4(f"+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m")
    transformer = Transformer.from_crs(4326, local, always_xy=True)
    positions = {key: transformer.transform(*node["coordinate"]) for key, node in nodes.items()}
    edges = [{**deepcopy(pipe), "corridor_basis": "reference_geometry", "is_proposed_connector": False} for pipe in geometry["pipes"]]
    road_profile = ((base.get("network", {}).get("package_manifest") or {}).get("planning_profile") or {}).get("basis") == "road_aligned_scenario_design"
    if road_profile:
        for edge in edges:
            basis = edge.get("source_properties", {}).get("geometry_basis")
            if basis not in ("osm_surface_road", "osm_ground_path", "assumed_bank_connection"):
                raise ApiProblem(422, "DRAINAGE_ROAD_CORRIDOR_BASIS", "沿道路包的每段须区分源道路、源步道或岸边连接假设")
            edge["corridor_basis"] = basis
            edge["is_proposed_connector"] = basis == "assumed_bank_connection"
    owner = {key: index for index, group in enumerate(components) for key in group}
    connected = set(components[0])
    remaining = set(nodes) - connected
    nearest = {}
    for key in remaining:
        nearest[key] = min((math.dist(positions[key], positions[other]), other) for other in connected)
    bridges = []
    while remaining:
        key = min(remaining, key=lambda value: (nearest[value][0], value))
        _, other = nearest[key]
        coords = [nodes[other]["coordinate"], nodes[key]["coordinate"]]
        identity = f"proposed-bridge-{len(bridges) + 1}"
        bridge = {"id": identity, "name": "规划连接管（假设）", "start_node_id": other, "end_node_id": key,
                  "geometry": {"type": "LineString", "coordinates": coords},
                  "length_m": GEOD.inv(*coords[0], *coords[1])[2], "is_proposed_connector": True,
                  "corridor_basis": "scenario_assumption", "source_feature_id": None,
                  "design_reason": "参考管段存在断开的分量；按局部等距投影的最近节点对构造最小连接候选，非现场管线或工程选线"}
        bridges.append(bridge)
        edges.append(bridge)
        added = set(components[owner[key]])
        remaining -= added
        connected |= added
        for node in remaining:
            update = min((math.dist(positions[node], positions[new]), new) for new in added)
            nearest[node] = min(nearest[node], update)
    adjacent = defaultdict(list)
    for index, edge in enumerate(edges):
        a, b = edge["start_node_id"], edge["end_node_id"]
        adjacent[a].append((b, edge["length_m"], index))
        adjacent[b].append((a, edge["length_m"], index))
    return nodes, edges, adjacent, bridges, len(components)


def choose_roots(nodes, count):
    hull = MultiPoint([node["coordinate"] for node in nodes.values()]).convex_hull
    coordinates = set(tuple(point) for point in (hull.exterior.coords if hull.geom_type == "Polygon" else hull.coords))
    candidates, seen = [], set()
    for key in sorted(nodes):
        point = tuple(nodes[key]["coordinate"])
        if point in coordinates and point not in seen:
            candidates.append(key)
            seen.add(point)
    if len(candidates) < 2:
        raise ApiProblem(422, "DRAINAGE_PLANNING_BOUNDARY", "至少需要两个位置不同的边界节点，才能演示单排口与多排口方案")
    roots = [min(candidates, key=lambda key: (nodes[key]["coordinate"][1], nodes[key]["coordinate"][0], key))]
    while len(roots) < min(count, len(candidates)):
        roots.append(max((key for key in candidates if key not in roots), key=lambda key: (
            min(GEOD.inv(*nodes[key]["coordinate"], *nodes[chosen]["coordinate"])[2] for chosen in roots), key)))
    return roots


def drainage_forest(nodes, edges, adjacent, roots, options, area, route_weights=None):
    """Multi-source shortest paths form a rooted forest; every node has one outfall."""
    distance = {key: math.inf for key in nodes}
    owner, parent, heap, settled = {}, {}, [], set()
    for root in roots:
        distance[root], owner[root] = 0.0, root
        heapq.heappush(heap, (0.0, root))
    while heap:
        cost, key = heapq.heappop(heap)
        if key in settled:
            continue
        settled.add(key)
        for other, length, edge_index in adjacent[key]:
            if other in settled or other in roots:
                continue
            candidate = cost + length * (route_weights or {}).get(edge_index, 1)
            if candidate < distance[other]:
                distance[other], owner[other] = candidate, owner[key]
                parent[other] = (key, edge_index)
                heapq.heappush(heap, (candidate, other))
    if len(settled) != len(nodes):
        raise ApiProblem(422, "DRAINAGE_PLANNING_DISCONNECTED", "规划候选网络未能连通所有输入节点")
    total_weight = sum(node["weight_m"] for node in nodes.values())
    local_area = {key: area * node["weight_m"] / total_weight for key, node in nodes.items()}
    contributing = dict(local_area)
    # Reverse settlement order is topological even for a zero-length virtual bridge.
    children = defaultdict(list)
    for key, (upstream, _) in parent.items():
        children[upstream].append(key)
    ordered, stack = [], list(roots)
    while stack:
        key = stack.pop()
        ordered.append(key)
        stack.extend(children[key])
    for key in reversed(ordered):
        if key in parent:
            contributing[parent[key][0]] += contributing[key]
    group_ids = {root: f"subnetwork-{index + 1}" for index, root in enumerate(roots)}
    pipes = []
    for key in sorted(parent):
        target, index = parent[key]
        corridor = edges[index]
        coords = deepcopy(corridor["geometry"]["coordinates"])
        if corridor["start_node_id"] != key:
            coords.reverse()
        diameter, limit, required = size_for(contributing[key], options)
        pipes.append({**deepcopy(corridor), "id": "planned-" + corridor["id"], "name": "规划管段（假设流向）",
            "geometry": {"type": "LineString", "coordinates": coords}, "start_node_id": key, "end_node_id": target,
            "capacity_m3_s": limit, "design_diameter_m": diameter, "design_flow_m3_s": required,
            "design_capacity_sufficient": limit >= required, "capacity_basis": "assumed_slope_full_pipe_manning_design",
            "unit_cost_cny_m": options.pipe_cost_300_cny_m * (diameter / .3) ** 1.3 * (1.2 if corridor["is_proposed_connector"] else 1),
            "catchment_ids": ["uploaded-area"], "subnetwork_id": group_ids[owner[key]],
            "contributing_area_m2": contributing[key], "direction_basis": "planned_path_to_scenario_outfall"})
        pipes[-1]["routing_weight_factor"] = (route_weights or {}).get(index, 1)
    outlets, groups = [], []
    for index, root in enumerate(roots, 1):
        diameter, limit, required = size_for(contributing[root], options)
        outlets.append({"id": f"planned-outfall-{index}", "node_id": root,
            "name": "规划总排口（假设）" if len(roots) == 1 else f"分区排口 {index}（假设）",
            "coordinate": nodes[root]["coordinate"], "catchment_ids": ["uploaded-area"],
            "capacity_m3_s": limit, "design_diameter_m": diameter, "design_flow_m3_s": required,
            "design_capacity_sufficient": limit >= required,
            "boundary_basis": "scenario_assumption", "subnetwork_id": group_ids[root]})
        group_nodes = [key for key in nodes if owner[key] == root]
        groups.append({"id": group_ids[root], "outfall_node_id": root, "node_ids": group_nodes,
                       "area_m2": sum(local_area[key] for key in group_nodes),
                       "pipe_ids": [pipe["id"] for pipe in pipes if pipe["subnetwork_id"] == group_ids[root]]})
    return {"pipes": pipes, "outlets": outlets, "subnetworks": groups, "area_m2": area}, local_area


def rainfall_and_lid(body, area):
    steps = body.rain_duration_min // 5
    profile = [.1, .2, .35, .55, .8, 1, .9, .7, .5, .35, .2, .1]
    weights = [profile[min(11, int(i / steps * 12))] for i in range(steps)]
    covered = area * body.planning_options.lid_coverage_fraction
    capacity_m3 = covered * body.planning_options.lid_storage_mm / 1000
    gross, net, states = [], [], []
    storage = 0.0
    for index in range(steps + 24):
        rain = body.peak_rain_mm_h * weights[index] / max(weights) if index < steps else 0
        volume = rain * body.runoff_coefficient * area / 3600000 * 300
        captured = min(volume * body.planning_options.lid_coverage_fraction, max(0, capacity_m3 - storage))
        storage += captured
        infiltrated = min(storage, body.planning_options.lid_infiltration_mm_h * covered / 3600000 * 300)
        storage -= infiltrated
        gross.append(volume)
        net.append(volume - captured)
        states.append({"storage_m3": storage, "captured_m3": captured, "infiltrated_m3": infiltrated})
    return gross, net, states, covered, capacity_m3


def calculate_planning(body, base_model):
    nodes, edges, adjacent, bridges, source_components = candidate_graph(base_model)
    area = base_model["catchments"][0]["area_m2"]
    options = body.planning_options
    from app.services.drainage_profiles import resolve_profile
    resolved = resolve_profile(base_model, nodes, options.distributed_outlet_count)
    all_roots = resolved["distributed"] if resolved else choose_roots(nodes, options.distributed_outlet_count)
    central_roots = [resolved["central"]] if resolved else all_roots[:1]
    trunk_weights = {i: resolved["trunk_weight"] for i, pipe in enumerate(edges)
                     if pipe.get("source_feature_id") in resolved["trunk_ids"]} if resolved else {}
    layouts = {}
    for identity, roots in [("centralized", central_roots), ("distributed", all_roots)]:
        layouts[identity], _ = drainage_forest(nodes, edges, adjacent, roots, options, area,
            trunk_weights if identity == "centralized" else None)
    gross, net, lid_states, covered, lid_capacity = rainfall_and_lid(body, area)
    results = []
    for with_lid in [False, True]:
        for topology, title in [("centralized", "集中式"), ("distributed", "分散式")]:
            layout = layouts[topology]
            outgoing = defaultdict(list)
            for pipe in layout["pipes"]:
                outgoing[pipe["start_node_id"]].append(pipe)
            frames, metrics = simulate(body, layout, nodes, outgoing, [], inlet_volumes_m3=net if with_lid else gross)
            facilities = []
            if with_lid and lid_capacity > 0:
                for group in layout["subnetworks"]:
                    fraction = group["area_m2"] / area
                    center = [sum(nodes[key]["coordinate"][axis] * nodes[key]["weight_m"] for key in group["node_ids"])
                              / sum(nodes[key]["weight_m"] for key in group["node_ids"]) for axis in [0, 1]]
                    representative = min(group["node_ids"], key=lambda key: GEOD.inv(*center, *nodes[key]["coordinate"])[2])
                    facilities.append({"id": "lid-" + group["id"], "node_id": representative,
                        "coordinate": nodes[representative]["coordinate"], "capacity_m3": lid_capacity * fraction,
                        "release_capacity_m3_s": 0, "name": "分区LID示意（假设）", "basis": "scenario_assumption",
                        "role": "distributed_source_control", "area_fraction": fraction})
            infiltrated = 0.0
            for index, frame in enumerate(frames):
                state = lid_states[index] if with_lid else {"storage_m3": 0, "captured_m3": 0, "infiltrated_m3": 0}
                infiltrated += state["infiltrated_m3"]
                frame.update(source_runoff_m3=gross[index], network_inflow_m3=(net if with_lid else gross)[index],
                    infiltration_m3=state["infiltrated_m3"], facility_storage_m3=state["storage_m3"],
                    storage_m3=frame["uncontrolled_storage_m3"] + state["storage_m3"],
                    facilities=[{"facility_id": facility["id"], "storage_m3": state["storage_m3"] * facility["area_fraction"],
                        "fill_fraction": state["storage_m3"] / lid_capacity,
                        "capture_m3_s": state["captured_m3"] * facility["area_fraction"] / 300,
                        "release_m3_s": 0, "infiltration_m3_s": state["infiltrated_m3"] * facility["area_fraction"] / 300} for facility in facilities])
            pipe_cost = sum(pipe["length_m"] * pipe["unit_cost_cny_m"] for pipe in layout["pipes"])
            outfall_cost = len(layout["outlets"]) * options.outfall_cost_cny
            lid_cost = covered * options.lid_unit_cost_cny_m2 if with_lid else 0
            construction = pipe_cost + outfall_cost + lid_cost
            maintenance = sum(construction * options.maintenance_fraction / (1 + options.discount_rate) ** year for year in range(1, body.analysis_years + 1))
            disposal = construction * options.disposal_fraction / (1 + options.discount_rate) ** body.analysis_years
            metrics.update(runoff_volume_m3=sum(gross), network_inflow_volume_m3=sum(net if with_lid else gross),
                infiltrated_volume_m3=infiltrated, max_storage_m3=max(frame["storage_m3"] for frame in frames),
                max_facility_storage_m3=max(frame["facility_storage_m3"] for frame in frames),
                end_storage_m3=frames[-1]["storage_m3"], end_facility_storage_m3=frames[-1]["facility_storage_m3"],
                construction_cny=construction, pipe_construction_cny=pipe_cost, outfall_construction_cny=outfall_cost,
                lid_construction_cny=lid_cost, maintenance_npv_cny=maintenance, disposal_npv_cny=disposal,
                lifecycle_cost_cny=construction + maintenance + disposal,
                planned_pipe_length_m=sum(pipe["length_m"] for pipe in layout["pipes"]),
                proposed_connector_count=sum(pipe["is_proposed_connector"] for pipe in layout["pipes"]),
                planned_outfall_count=len(layout["outlets"]), facility_count=len(facilities),
                added_storage_capacity_m3=lid_capacity if with_lid else 0,
                undersized_element_count=sum(not pipe["design_capacity_sufficient"] for pipe in layout["pipes"] + layout["outlets"]),
                mass_balance_error_m3=sum(gross) - metrics["outflow_volume_m3"] - infiltrated - frames[-1]["storage_m3"])
            results.append({"id": topology + ("_lid" if with_lid else ""), "name": title,
                "topology": topology, "infrastructure": "LID-GREI" if with_lid else "GREI",
                **layout, "facilities": facilities, "frames": frames, "metrics": metrics})
    model = deepcopy(base_model)
    model.update(id=MODEL_ID, version=VERSION, name=base_model["name"] + " · 论文概念规划演示",
        source="上传管线仅作几何参考，来源沿用数据包；按单排口/多排口概念生成规划树网/森林。新连接、排口、流向、管径、坡度、LID与费用均为设计假设，不代表真实流向或论文完整算法复现")
    model["network"].update(analysis_kind="planning", direction="scenario_planned", planning={
        "reference_doi": DOI, "evidence_scope": "2023年论文公开摘要及引言的集中/分散与GREI/LID-GREI概念",
        "not_reproduced": ["论文完整布网算法", "原珠江新城水力模型", "环境LCA与环境成本货币化"],
        "source_component_count": source_components, "candidate_bridge_count": len(bridges),
        "candidate_bridges": bridges, "requested_distributed_outlets": options.distributed_outlet_count,
        "actual_distributed_outlets": len(all_roots), "options": options.model_dump(),
        "root_selection": "几何参考边界凸包上选候选；集中选最南端，分散再以最远点选边界候选，全部是演示边界",
        "network_generation": "将参考管段视作无向候选走廊；分量最近节点对的最小连接候选；单源/多源最短路树和森林，逐节点唯一汇向一个规划排口",
        "sizing": "共同设计雨强及径流系数，按上游分配面积累加设计流量；统一假设坡度/糙率的圆管满流Manning能力，选择0.3至3米标准演示管径",
        "lid": "同面积覆盖、蓄存与恒定入渗的简化源头控制；不计算污染物、蒸发或环境LCA",
        "reference_pipe_count": len(base_model["schemes"][0]["pipes"]), "original_data_unchanged": True})
    if resolved:
        planning = model["network"]["planning"]
        planning.update(layout_basis="package_image_profile", profile=resolved["profile"],
            root_selection="采用包内人工图示设计的水边候选；集中用指定总排口，分散按已记录候选顺序取请求数量；不使用凸包选口",
            network_generation="沿包内图示走廊构建树/森林；集中对声明主干采用较小路径权重，分散按管长最短路径分区；不是水力或施工成本优化",
            central_trunk_weight=resolved["trunk_weight"], active_central_trunk_count=len(trunk_weights))
        # Names/receiving boundaries are kept in the manifest for both new and replayed runs.
        labels = resolved["profile"].get("outfall_labels", {})
        for result in results:
            for outlet in result["outlets"]:
                key = outlet["node_id"].removeprefix("id:")
                outlet["name"] = labels.get(key, key) + "（图示规划）"
                outlet["map_label"] = key + ("·总口（假设）" if result["topology"] == "centralized" else "·规划")
        model["source"] = "用户图示近似配准后人工设计的走廊与水边排口；不是现状实测管网或原论文GIS复原。容量、方向、LID及费用仍为演示假设。"
        if resolved["profile"].get("basis") == "road_aligned_scenario_design":
            planning.update(layout_basis="package_road_profile",
                network_generation="保留OSM源地面道路与排口接入步道的完整折线；共享源节点连接，不在交叉处补连接。集中对指定道路主干作路径偏好，分散按管长最短路分区；岸边短段是独立设计假设。")
            model["source"] = "在用户已确认范围内沿OpenStreetMap源地面道路及必要步道规划，保留道路弯点；紫色虚线为岸边连接假设。不是现状排水管、现场流向或论文GIS复原。来源与ODbL署名保存在数据包。"
    model["assumptions"].update(method="规划流向图上五分钟离散输送，每步跨一条管段；节点暂存含步进传递水量，不等于积涝或真实传播时间；LID先截留再入渗，按源相邻管长分配产流；逐步守恒，不是动态水力求解",
        cost_basis="规划管长×随设计管径变化的演示单价，加排口与LID建设费、折现维护及期末拆除；不含环境LCA或论文实际单价",
        scope="按论文概念的完整平台验证；真实上下游、受纳边界、地形高程和工程造价未经核实")
    model["schemes"] = [{key: value for key, value in result.items() if key not in ("frames", "metrics")} for result in results]
    return {"id": str(uuid4()), "status": "succeeded", "created_at": datetime.now(timezone.utc).isoformat(),
        "model_id": MODEL_ID, "model_version": VERSION, "synthetic": True, "input": body.model_dump(), "model": model,
        "catchment_ids": ["uploaded-area"], "area_m2": area, "selection": body.selection, "step_seconds": 300,
        "schemes": results, "recommendation": {"scheme_id": None,
            "text": "集中式汇向1个规划排口；分散式由多个子网分别外排。选择GREI或LID-GREI后，在相同雨情下比较曲线与全寿命示意费用。",
            "rule": "规划边界与参数均为假设；展示网络结构和绿灰设施的影响，不预设某方案必然优越，不作真实工程最优判定"}}
