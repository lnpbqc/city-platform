"""Optional, explicit planning constraints carried by the existing four-file ZIP.

These are scenario design inputs, not evidence-based repairs or measured outfalls.
"""
import re

from app.errors import ApiProblem

FORMAT = "city-drainage-planning/1.0"


def invalid(message):
    raise ApiProblem(422, "DRAINAGE_PLANNING_PROFILE_INVALID", message)


def validate_profile(profile, nodes, pipe_ids):
    if not isinstance(profile, dict) or profile.get("format") != FORMAT:
        invalid("planning_profile的format须为city-drainage-planning/1.0")
    if profile.get("basis") not in ("image_based_scenario_design", "road_aligned_scenario_design"):
        invalid("planning_profile须明确声明图示或沿道路情景设计basis")
    if not re.fullmatch(r"[a-f0-9]{64}", str(profile.get("source_image_sha256", ""))):
        invalid("图示规划须提供源图SHA-256以便追溯")
    if profile.get("basis") == "road_aligned_scenario_design" and not re.fullmatch(r"[a-f0-9]{64}", str(profile.get("source_road_sha256", ""))):
        invalid("沿道路规划须提供源道路SHA-256以便追溯")
    roots = profile.get("distributed_outfall_node_ids")
    if not isinstance(roots, list) or not 2 <= len(roots) <= 12 or not all(isinstance(key, str) and key in nodes for key in roots):
        invalid("分散式排口须为2至12个已有节点ID")
    if len(set(roots)) != len(roots):
        invalid("规划排口ID不能重复")
    central = profile.get("central_outfall_node_id")
    if central not in roots:
        invalid("集中总排口须包含在已声明的水边候选排口内")
    labels = profile.get("outfall_labels", {})
    if not isinstance(labels, dict) or not all(key in roots and isinstance(value, str) and 1 <= len(value) <= 80 for key, value in labels.items()):
        invalid("outfall_labels须为已有规划排口ID到非空短名称的映射")
    for key in roots:
        properties = nodes[key]["properties"]
        if properties.get("kind") != "outfall" or not properties.get("receiving_water") or properties.get("boundary_basis") != "image_digitized_assumption":
            invalid(f"规划排口{key}须声明outfall、receiving_water及image_digitized_assumption边界依据")
    trunks = profile.get("central_trunk_pipe_ids", [])
    if not isinstance(trunks, list) or not all(isinstance(key, str) and key in pipe_ids for key in trunks) or len(set(trunks)) != len(trunks):
        invalid("集中主干偏好只能引用存在且不重复的管段ID")
    weight = profile.get("central_trunk_weight", 1)
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not .05 <= weight <= 1:
        invalid("集中主干路径权重须在0.05至1之间；仅表示规划偏好")


def resolve_profile(model, nodes, requested_count):
    profile = (model.get("network", {}).get("package_manifest") or {}).get("planning_profile")
    if profile is None:
        return None
    aliases = {node.get("source_node_id"): key for key, node in nodes.items()}
    roots = profile["distributed_outfall_node_ids"]
    if any(key not in aliases for key in roots):
        invalid("框选后的网络未包含图示规划的全部排口；请使用全部管线范围，或另行准备该小区域规划配置")
    if requested_count > len(roots):
        invalid(f"该图示配置只声明了{len(roots)}个水边排口，不能请求{requested_count}个")
    return {"profile": profile, "central": aliases[profile["central_outfall_node_id"]],
            "distributed": [aliases[key] for key in roots[:requested_count]],
            "trunk_ids": set(profile.get("central_trunk_pipe_ids", [])),
            "trunk_weight": profile.get("central_trunk_weight", 1)}
