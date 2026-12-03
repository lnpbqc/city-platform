"""Compare assumed centralized/distributed detention on one unchanged uploaded graph.

Both scenarios share rainfall, pipes, directions, outlets, total storage and total
controlled-release budget. Facilities attach only to existing graph nodes. This
is a discrete transport experiment, not a calibrated hydraulic/design optimizer.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from math import isclose
from uuid import uuid4

from pyproj import Geod

STEP = 300
MODEL_ID = "uploaded-network-comparison-v4"
VERSION = "uploaded-storage-comparison/4.0.0"
GEOD = Geod(ellps="WGS84")


def graph_context(model):
    geometry = model["schemes"][0]
    nodes = {node["id"]: node for node in model["network"]["nodes"]}
    outgoing, incoming, adjacent = defaultdict(list), defaultdict(list), defaultdict(set)
    for pipe in geometry["pipes"]:
        start, end = pipe["start_node_id"], pipe["end_node_id"]
        outgoing[start].append(pipe)
        incoming[end].append(start)
        adjacent[start].add(end)
        adjacent[end].add(start)
    unseen, components = set(nodes), []
    while unseen:
        seed = min(unseen)
        group, stack = set(), [seed]
        while stack:
            key = stack.pop()
            if key not in group:
                group.add(key)
                stack.extend(adjacent[key] - group)
        unseen -= group
        components.append(sorted(group))
    return geometry, nodes, outgoing, incoming, components


def scenario_facilities(body, model, context):
    geometry, nodes, outgoing, incoming, components = context
    options = body.comparison_options
    area = model["catchments"][0]["area_m2"]
    volume_budget = area * options.storage_depth_mm / 1000
    total_weight = sum(node["weight_m"] for node in nodes.values())
    outlets = {outlet["node_id"]: outlet for outlet in geometry["outlets"]}
    schemes = {"centralized": [], "distributed": []}
    component_info = []

    def contributing_weight(key):
        visited, stack = set(), [key]
        while stack:
            current = stack.pop()
            if current not in visited:
                visited.add(current)
                stack.extend(incoming[current])
        return sum(nodes[current]["weight_m"] for current in visited)

    for index, group in enumerate(components, 1):
        weight = sum(nodes[key]["weight_m"] for key in group)
        volume = volume_budget * weight / total_weight
        release = sum(outlets[key]["capacity_m3_s"] for key in group if key in outlets) * options.release_fraction
        candidates = [key for key in group if key in outlets] or group
        central = max(candidates, key=lambda key: (contributing_weight(key), key))
        internal = [key for key in group if outgoing[key]] or group
        dispersed = [max(internal, key=lambda key: (nodes[key]["weight_m"], key))]
        while len(dispersed) < min(options.distributed_sites_per_component, len(internal)):
            key = max((key for key in internal if key not in dispersed), key=lambda key: (
                min(GEOD.inv(*nodes[key]["coordinate"], *nodes[chosen]["coordinate"])[2] for chosen in dispersed), key))
            dispersed.append(key)
        component_info.append({"id": index, "node_ids": group, "storage_capacity_m3": volume,
                               "release_capacity_m3_s": release, "central_node_id": central,
                               "distributed_node_ids": dispersed})
        if volume <= 0:
            continue
        for scheme_id, chosen in [("centralized", [central]), ("distributed", dispersed)]:
            for ordinal, key in enumerate(chosen, 1):
                schemes[scheme_id].append({"id": f"{scheme_id}-facility-{index}-{ordinal}", "node_id": key,
                    "coordinate": nodes[key]["coordinate"], "component_id": index,
                    "name": ("集中" if scheme_id == "centralized" else "分散") + "调蓄点（假设）",
                    "capacity_m3": volume / len(chosen), "release_capacity_m3_s": release / len(chosen),
                    "basis": "scenario_assumption", "placement_rule": "本连通分量已有出口中，上游可达管长权重最大者" if scheme_id == "centralized" else "内部节点先选相邻管长权重最大者，再按最远点分散布置"})
    return schemes, component_info, volume_budget


def simulate(body, geometry, nodes, outgoing, facilities, inlet_volumes_m3=None):
    """Capture into bounded tanks, release, then use the unchanged graph capacities."""
    area = geometry["area_m2"]
    total_weight = sum(node["weight_m"] for node in nodes.values())
    pending = {key: 0.0 for key in nodes}
    stored = {facility["id"]: 0.0 for facility in facilities}
    at_node = {facility["node_id"]: facility for facility in facilities}
    outlet_nodes = {outlet["node_id"]: outlet for outlet in geometry["outlets"]}
    profile = [.1, .2, .35, .55, .8, 1, .9, .7, .5, .35, .2, .1]
    rain_steps = body.rain_duration_min // 5
    weights = [profile[min(11, int(i / rain_steps * 12))] for i in range(rain_steps)]
    frames = []
    runoff_total = outflow_total = peak_storage = peak_pending = peak_facility = peak_outflow = surcharge_steps = 0.0
    for index in range(rain_steps + 24):
        rain = body.peak_rain_mm_h * weights[index] / max(weights) if index < rain_steps else 0.0
        runoff = rain * body.runoff_coefficient * area / 3600000 * STEP
        if inlet_volumes_m3 is not None:
            runoff = inlet_volumes_m3[index]
        available = {key: pending[key] + runoff * node["weight_m"] / total_weight for key, node in nodes.items()}
        facility_states = []
        for key, facility in at_node.items():
            identity = facility["id"]
            captured = min(available[key], max(0, facility["capacity_m3"] - stored[identity]))
            stored[identity] += captured
            available[key] -= captured
            released = min(stored[identity], facility["release_capacity_m3_s"] * STEP)
            stored[identity] -= released
            available[key] += released
            facility_states.append({"facility_id": identity, "storage_m3": stored[identity],
                "capture_m3_s": captured / STEP, "release_m3_s": released / STEP,
                "fill_fraction": stored[identity] / facility["capacity_m3"] if facility["capacity_m3"] else 0})
        arrivals, sent = defaultdict(float), defaultdict(float)
        pipe_states, outlet_states, junctions, overloaded = [], [], [], set()
        excess = 0.0
        for key in nodes:
            edges = outgoing[key]
            if edges:
                share = available[key] / len(edges)
                excess += max(0, available[key] / STEP - sum(edge["capacity_m3_s"] for edge in edges))
                if available[key] > sum(edge["capacity_m3_s"] for edge in edges) * STEP + 1e-8:
                    overloaded.add(key)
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
                excess += max(0, available[key] / STEP - outlet["capacity_m3_s"])
                if available[key] > volume + 1e-8:
                    overloaded.add(key)
                outlet_states.append({"outlet_id": outlet["id"], "catchment_ids": ["uploaded-area"],
                    "inflow_m3_s": available[key] / STEP, "outflow_m3_s": volume / STEP,
                    "storage_m3": 0.0, "ponding_depth_m": 0.0, "over_capacity": key in overloaded})
        for key in nodes:
            pending[key] = max(0, available[key] - sent[key] + arrivals[key])
            junctions.append({"node_id": key, "storage_m3": pending[key], "over_capacity": key in overloaded})
        for state in outlet_states:
            state["storage_m3"] = pending[next(outlet["node_id"] for outlet in geometry["outlets"] if outlet["id"] == state["outlet_id"])]
        external = sum(state["outflow_m3_s"] for state in outlet_states)
        waiting, retained = sum(pending.values()), sum(stored.values())
        runoff_total += runoff
        outflow_total += external * STEP
        peak_pending, peak_facility = max(peak_pending, waiting), max(peak_facility, retained)
        peak_storage = max(peak_storage, waiting + retained)
        peak_outflow = max(peak_outflow, external)
        surcharge_steps += bool(overloaded)
        frames.append({"elapsed_s": (index + 1) * STEP, "rain_mm_h": rain, "outflow_m3_s": external,
            "storage_m3": waiting + retained, "uncontrolled_storage_m3": waiting, "facility_storage_m3": retained,
            "excess_inflow_m3_s": excess, "nodes": outlet_states, "pipes": pipe_states,
            "junctions": junctions, "facilities": facility_states})
    return frames, {"runoff_volume_m3": runoff_total, "outflow_volume_m3": outflow_total,
        "max_storage_m3": peak_storage, "max_uncontrolled_storage_m3": peak_pending,
        "max_facility_storage_m3": peak_facility, "end_storage_m3": sum(pending.values()) + sum(stored.values()),
        "end_uncontrolled_storage_m3": sum(pending.values()), "end_facility_storage_m3": sum(stored.values()),
        "max_ponding_depth_m": 0, "depth_applicable": False, "peak_outflow_m3_s": peak_outflow,
        "over_capacity_minutes": surcharge_steps * 5,
        "mass_balance_error_m3": runoff_total - outflow_total - sum(pending.values()) - sum(stored.values()), "meets_demo_limit": False}


def calculate_comparison(body, base_model):
    context = graph_context(base_model)
    geometry, nodes, outgoing, _, components = context
    layout, component_info, budget = scenario_facilities(body, base_model, context)
    area = base_model["catchments"][0]["area_m2"]
    model = deepcopy(base_model)
    model.update(id=MODEL_ID, version=VERSION, name=base_model["name"] + " · 集中/分散调蓄比选")
    model["network"]["analysis_kind"] = "comparison"
    model["network"]["component_count"] = len(components)
    model["network"]["comparison"] = {"equal_storage_budget_m3": budget,
        "equal_release_budget_m3_s": sum(row["release_capacity_m3_s"] for row in component_info),
        "components": component_info, "options": body.comparison_options.model_dump(),
        "basis": "existing_graph_with_assumed_detention", "unchanged": ["管线几何", "流向", "逐管容量", "排口及外排容量", "降雨", "产流范围", "径流系数"],
        "placement_note": "按弱连通分量各自布点；集中设施优先选已有下游出口，分散设施选内部节点；设施选址、容量与控制均为演示假设"}
    model["assumptions"].update(
        method="共用源管网与降雨，按节点相邻管长分配产流；调蓄先捕获到容量上限，再按设定释放率回到同一节点；沿原图每5分钟跨一条管段，节点与调蓄水量守恒",
        cost_basis="比较新增调蓄设施的固定费和按m³计建设费及3%折现/1.8%维护费；共用既有管线不重复计建设费；全部单价为演示设定",
        comparison_scope="现有网络上集中与分散调蓄位置的演示；没有新增连接管、泵站、排口或改写现状流向；不能视为论文优化复现或工程设计")
    results = []
    for identity, name in [("centralized", "集中式"), ("distributed", "分散式")]:
        facilities = layout[identity]
        frames, metrics = simulate(body, {**geometry, "area_m2": area}, nodes, outgoing, facilities)
        options = body.comparison_options
        unit = getattr(options, identity + "_unit_cost_cny_m3")
        fixed = getattr(options, identity + "_fixed_cost_cny")
        construction = sum(facility["capacity_m3"] * unit + fixed for facility in facilities)
        maintenance = sum(construction * .018 / 1.03 ** year for year in range(1, body.analysis_years + 1))
        metrics.update(construction_cny=construction, maintenance_npv_cny=maintenance, lifecycle_cost_cny=construction + maintenance,
                       facility_count=len(facilities), added_storage_capacity_m3=sum(item["capacity_m3"] for item in facilities))
        results.append({"id": identity, "name": name, "pipes": geometry["pipes"], "outlets": geometry["outlets"],
                        "facilities": facilities, "frames": frames, "metrics": metrics})
    model["schemes"] = [{key: value for key, value in result.items() if key not in ("frames", "metrics")} for result in results]
    cheaper = min(results, key=lambda result: result["metrics"]["lifecycle_cost_cny"])
    less_waiting = min(results, key=lambda result: result["metrics"]["max_uncontrolled_storage_m3"])
    if budget == 0:
        text = "调蓄总量为0，两方案沿同一现状网络运行；增加调蓄量后比较布点差异。"
    else:
        costs = [result["metrics"]["lifecycle_cost_cny"] for result in results]
        waiting = [result["metrics"]["max_uncontrolled_storage_m3"] for result in results]
        cost_text = "两方案新增设施估算费用相同" if isclose(*costs, abs_tol=1e-6) else f"{cheaper['name']}新增设施估算费用较低"
        waiting_text = "节点待排峰值相同" if isclose(*waiting, abs_tol=1e-6) else f"{less_waiting['name']}节点待排峰值较小"
        text = f"本次假设下：{cost_text}，{waiting_text}。"
    return {"id": str(uuid4()), "status": "succeeded", "created_at": datetime.now(timezone.utc).isoformat(),
        "model_id": MODEL_ID, "model_version": VERSION, "synthetic": True, "input": body.model_dump(), "model": model,
        "catchment_ids": ["uploaded-area"], "area_m2": area, "selection": body.selection, "step_seconds": STEP,
        "schemes": results, "recommendation": {"scheme_id": None, "text": text,
            "rule": "相同调蓄总量、相同总释放预算下对比新增费用与节点待排量；节点待排量不等于真实地表积水，不能据此判定工程最优方案"}}
