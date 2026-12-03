"""Deterministic evidence-based preparation; never overwrite uploaded observations.

Repairs modify a deep copy. Every change carries its inputs and rule. Missing
physical evidence is left unresolved for the package validator to explain.
"""
from copy import deepcopy
import hashlib
import json
import math

from pyproj import Geod

VERSION = "evidence-repair/1.0.0"
GEOD = Geod(ellps="WGS84")
DESCRIPTIONS = {
    "existing_identifier_alias": "从现有字段恢复标准编号", "feature_identifier": "采用已有要素编号",
    "logical_identifier": "生成可追溯的平台逻辑ID", "identical_record_deduplication": "移除完全相同的重复记录",
    "consistent_referenced_endpoints": "从一致的管线端点补建拓扑节点",
    "coordinate_order_matches_declared_nodes": "依据已声明起终点纠正折线顶点顺序",
    "surveyed_node_within_declared_precision": "依据测量节点和声明精度对齐微小偏差",
    "explicit_package_default": "采用包内已明确声明的统一容量",
    "full_pipe_manning_estimate": "用圆管满流Manning公式估算理论容量",
    "internal_node_from_connections": "依据已有向外连管补充内部拓扑节点类别",
}


def coordinate(value):
    return (isinstance(value, list) and len(value) == 2 and all(
        not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) for v in value)
        and -180 <= value[0] <= 180 and -90 <= value[1] <= 90)


def positive(value, maximum=100):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and 0 < value <= maximum


def distance(a, b):
    return GEOD.inv(*a, *b)[2]


def prepare(original):
    documents = deepcopy(original)
    changes, notes = [], []
    manifest = documents.get("manifest.json", {})
    if not isinstance(manifest, dict):
        return documents, {"engine": VERSION, "changes": changes, "notes": notes}
    pipes_doc, nodes_doc = documents.get("pipes.geojson", {}), documents.get("nodes.geojson", {})
    if not isinstance(pipes_doc, dict) or not isinstance(nodes_doc, dict):
        return documents, {"engine": VERSION, "changes": changes, "notes": notes}
    pipes, nodes = pipes_doc.get("features"), nodes_doc.get("features")
    if not isinstance(pipes, list) or not isinstance(nodes, list):
        return documents, {"engine": VERSION, "changes": changes, "notes": notes}

    def record(file, object_id, field, before, after, rule, evidence):
        changes.append({"file": file, "object_id": object_id, "field": field, "before": deepcopy(before),
                        "after": deepcopy(after), "rule": rule, "description": DESCRIPTIONS[rule], "evidence": deepcopy(evidence)})

    def aliases(props, key, alternatives, file, label):
        if props.get(key) not in (None, ""):
            return
        choices = [(name, str(props[name])) for name in alternatives if props.get(name) not in (None, "") and isinstance(props[name], (str, int)) and not isinstance(props[name], bool)]
        if choices and len({value for _, value in choices}) == 1:
            value = choices[0][1]
            record(file, label, key, props.get(key), value, "existing_identifier_alias", {"source_fields": dict(choices)})
            props[key] = value
        elif choices:
            notes.append({"object_id": label, "field": key, "reason": "现有编号字段互相冲突，未选择任一值"})

    for i, node in enumerate(nodes):
        if not isinstance(node, dict) or not isinstance(node.get("properties"), dict):
            continue
        props = node["properties"]
        aliases(props, "node_id", ["object_id", "source_node_id", "人手孔編號"], "nodes.geojson", f"feature[{i}]")
        if props.get("node_id") in (None, "") and isinstance(node.get("id"), (str, int)) and not isinstance(node["id"], bool):
            before = props.get("node_id")
            props["node_id"] = str(node["id"])
            record("nodes.geojson", props["node_id"], "node_id", before, props["node_id"], "feature_identifier", {"Feature.id": node["id"]})

    for i, pipe in enumerate(pipes):
        if not isinstance(pipe, dict) or not isinstance(pipe.get("properties"), dict):
            continue
        props = pipe["properties"]
        label = props.get("pipe_id") or pipe.get("id") or f"feature[{i}]"
        aliases(props, "from_node", ["start_node_id", "source_start_node_id", "起點編號"], "pipes.geojson", label)
        aliases(props, "to_node", ["end_node_id", "source_end_node_id", "終點編號"], "pipes.geojson", label)
        if props.get("pipe_id") in (None, ""):
            before = props.get("pipe_id")
            feature_id = pipe.get("id")
            value = str(feature_id) if isinstance(feature_id, (str, int)) and not isinstance(feature_id, bool) else "derived-pipe-" + hashlib.sha256(json.dumps(pipe, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
            props["pipe_id"] = value
            record("pipes.geojson", value, "pipe_id", before, value, "logical_identifier", {"basis": "Feature.id" if feature_id is not None else "原始要素内容的SHA-256前16位；仅为平台逻辑ID"})

    # Remove only fully identical rows. Same-ID rows with any conflicting value stay unresolved.
    for filename, rows, key in [("pipes.geojson", pipes, "pipe_id"), ("nodes.geojson", nodes, "node_id")]:
        unique, seen = [], set()
        for row in rows:
            encoded = json.dumps(row, sort_keys=True, ensure_ascii=False)
            if encoded in seen:
                label = (row.get("properties") or {}).get(key) if isinstance(row, dict) else None
                record(filename, label, "duplicate_feature", row, None, "identical_record_deduplication", {"feature_sha256": hashlib.sha256(encoded.encode()).hexdigest()})
            else:
                unique.append(row)
                seen.add(encoded)
        rows[:] = unique

    node_index = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("properties"), dict):
            continue
        key = node["properties"].get("node_id")
        if isinstance(key, str):
            node_index.setdefault(key, []).append(node)

    # A missing referenced node is reconstructible only when all references agree on one location.
    missing = {}
    for pipe in pipes:
        if not isinstance(pipe, dict) or not isinstance(pipe.get("properties"), dict):
            continue
        props, geometry = pipe["properties"], pipe.get("geometry")
        if not isinstance(geometry, dict):
            continue
        values = geometry.get("coordinates")
        if geometry.get("type") != "LineString" or not isinstance(values, list) or len(values) < 2:
            continue
        for key, point in [(props.get("from_node"), values[0]), (props.get("to_node"), values[-1])]:
            if isinstance(key, str) and key and key not in node_index and coordinate(point):
                missing.setdefault(key, []).append({"pipe_id": props.get("pipe_id"), "coordinate": point})
    for key, references in missing.items():
        if len({tuple(row["coordinate"]) for row in references}) != 1:
            notes.append({"object_id": key, "field": "missing_node", "reason": "相关管段端点位置不一致，缺少可判定的节点位置；未创建"})
            continue
        node = {"type": "Feature", "id": key, "geometry": {"type": "Point", "coordinates": references[0]["coordinate"]},
                "properties": {"node_id": key, "kind": "junction", "position_basis": "derived_from_consistent_pipe_endpoints"}}
        nodes.append(node)
        node_index[key] = [node]
        record("nodes.geojson", key, "feature", None, node, "consistent_referenced_endpoints", {"references": references, "limitation": "仅为推导拓扑节点，不声称实测检查井，也不推断为出口"})

    outgoing_ids = {pipe["properties"].get("from_node") for pipe in pipes if isinstance(pipe, dict)
                    and isinstance(pipe.get("properties"), dict) and isinstance(pipe["properties"].get("from_node"), str)}
    for key, rows in node_index.items():
        if key in outgoing_ids and len(rows) == 1 and rows[0]["properties"].get("kind") in (None, ""):
            before = rows[0]["properties"].get("kind")
            rows[0]["properties"]["kind"] = "junction"
            record("nodes.geojson", key, "kind", before, "junction", "internal_node_from_connections",
                   {"basis": "已有from_node关系明确存在向外连管；本模型outfall不允许向外连管", "limitation": "仅表示模型内部节点，不判定真实设施类别"})

    precision = manifest.get("coordinate_accuracy_m")
    precision_source = manifest.get("coordinate_accuracy_source")
    has_precision = positive(precision, 1) and isinstance(precision_source, str) and bool(precision_source.strip())
    for pipe in pipes:
        if not isinstance(pipe, dict) or not isinstance(pipe.get("properties"), dict):
            continue
        props, geometry = pipe["properties"], pipe.get("geometry")
        if not isinstance(geometry, dict):
            continue
        values = geometry.get("coordinates")
        start_id, end_id = props.get("from_node"), props.get("to_node")
        start = node_index.get(start_id, []) if isinstance(start_id, str) else []
        end = node_index.get(end_id, []) if isinstance(end_id, str) else []
        if geometry.get("type") != "LineString" or not isinstance(values, list) or len(values) < 2 or not coordinate(values[0]) or not coordinate(values[-1]) or len(start) != 1 or len(end) != 1:
            continue
        start_geometry, end_geometry = start[0].get("geometry"), end[0].get("geometry")
        if not isinstance(start_geometry, dict) or not isinstance(end_geometry, dict):
            continue
        a, b = start_geometry.get("coordinates"), end_geometry.get("coordinates")
        if not coordinate(a) or not coordinate(b):
            continue
        direct = [distance(values[0], a), distance(values[-1], b)]
        reverse = [distance(values[-1], a), distance(values[0], b)]
        # Exact swapped endpoints make orientation unambiguous; no near-neighbour guess.
        if max(reverse) < 1e-6 and min(direct) > 1:
            before = deepcopy(values)
            values.reverse()
            record("pipes.geojson", props.get("pipe_id"), "geometry.coordinates", before, values, "coordinate_order_matches_declared_nodes", {"direct_endpoint_offsets_m": direct, "reversed_endpoint_offsets_m": reverse, "basis": "只调整折线顶点顺序，使其遵守既有from_node→to_node；不修改物理流向声明"})
        if has_precision:
            for index, node, point in [(0, start[0], a), (-1, end[0], b)]:
                offset = distance(values[index], point)
                # A surveyed authoritative node and stated source precision are both necessary.
                if 1e-6 < offset <= precision and node["properties"].get("position_basis") == "surveyed":
                    record("pipes.geojson", props.get("pipe_id"), f"geometry.coordinates[{index}]", values[index], point,
                           "surveyed_node_within_declared_precision", {"offset_m": offset, "coordinate_accuracy_m": precision,
                             "coordinate_accuracy_source": precision_source, "node_id": node["properties"]["node_id"], "node_position_basis": "surveyed"})
                    values[index] = deepcopy(point)
        final_offsets = [distance(values[0], a), distance(values[-1], b)]
        if max(final_offsets) > 1:
            notes.append({"object_id": props.get("pipe_id"), "field": "geometry.coordinates",
                          "reason": f"端点偏差为{final_offsets[0]:.3f}/{final_offsets[1]:.3f}米，无法由精确反序或声明测量精度解释；未移动端点"})

    for filename, rows, key, default_key in [("pipes.geojson", pipes, "pipe_id", "default_pipe_capacity_m3_s"),
                                              ("nodes.geojson", nodes, "node_id", "default_outfall_capacity_m3_s")]:
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("properties"), dict):
                continue
            props = row["properties"]
            if filename == "nodes.geojson" and props.get("kind") != "outfall":
                continue
            if props.get("capacity_m3_s") is not None:
                continue
            default, basis = manifest.get(default_key), manifest.get(default_key + "_basis")
            if positive(default) and isinstance(basis, str) and basis.strip():
                previous_basis = props.get("capacity_basis")
                props["capacity_m3_s"], props["capacity_basis"] = default, "manifest_declared_default"
                record(filename, props.get(key), "capacity_m3_s", None, default, "explicit_package_default", {default_key: default, "basis": basis,
                       "related_field_changes": {"capacity_basis": {"before": previous_basis, "after": "manifest_declared_default"}},
                       "limitation": "配置值沿用其声明依据，不视为现场观测"})
                continue
            diameter, slope, roughness = props.get("diameter_m"), props.get("slope_m_m"), props.get("manning_n")
            source = props.get("hydraulic_parameter_source")
            if (filename == "pipes.geojson" and positive(diameter, 10) and positive(slope, 1) and positive(roughness, 1)
                    and props.get("hydraulic_units_confirmed") is True and isinstance(source, str) and source.strip()):
                estimate = math.pi * diameter ** 2 / 4 * (diameter / 4) ** (2 / 3) * math.sqrt(slope) / roughness
                if positive(estimate):
                    previous_basis = props.get("capacity_basis")
                    props["capacity_m3_s"], props["capacity_basis"] = estimate, "estimated_full_pipe_manning"
                    record(filename, props.get(key), "capacity_m3_s", None, estimate, "full_pipe_manning_estimate", {
                        "diameter_m": diameter, "slope_m_m": slope, "manning_n": roughness, "source": source,
                        "related_field_changes": {"capacity_basis": {"before": previous_basis, "after": "estimated_full_pipe_manning"}},
                        "formula": "Q=(1/n)*(pi*D^2/4)*(D/4)^(2/3)*sqrt(S)",
                        "limitations": "圆管均匀满流的理论估计；不含顶托、堵塞、局部损失或动态水力校准，不代表实测排水能力"})
            if props.get("capacity_m3_s") is None:
                notes.append({"object_id": props.get(key), "field": "capacity_m3_s",
                              "reason": "没有可用的显式统一容量配置；也缺少齐全的圆管管径、正坡度、糙率、已确认单位和参数来源，未猜测容量" if filename == "pipes.geojson" else "出口能力不能从相邻管径或管段数量直接推定，缺少明确边界容量依据"})
    return documents, {"engine": VERSION, "changes": changes, "notes": notes}
