"""Auditable lifecycle screening layered over v5, not a ReCiPe/paper reproduction.

Physical carbon is never discounted. Money is discounted at the common planning
rate. Benefits use infiltrated volume only; pending/transit water and remaining
LID stock receive no flood-damage or annual-reduction credit. All factors are
explicit scenario inputs, and repeated events are an annualization assumption.
"""
from copy import deepcopy

MODEL_ID = "uploaded-network-assessment-v6"
VERSION = "lifecycle-screening/6.2.0"
REFERENCE = "https://doi.org/10.1016/j.jclepro.2023.139173"


def carbon_inventory(body, scheme, area):
    options = body.assessment_options
    # Equivalent metres at D=0.3m: an assumed scaling proxy, not measured material mass.
    equiv_m = sum(pipe["length_m"] * (pipe["design_diameter_m"] / .3) ** 2 for pipe in scheme["pipes"])
    lid_area = area * body.planning_options.lid_coverage_fraction if scheme["infrastructure"] == "LID-GREI" else 0
    inventories = [
        {"id": "pipes", "name": "管线材料代理量", "quantity": equiv_m, "unit": "300mm等效米",
         "factor": options.pipe_material_kgco2e_equiv_m, "annual_factor": options.pipe_maintenance_kgco2e_equiv_m_year},
        {"id": "outfalls", "name": "规划排口", "quantity": len(scheme["outlets"]), "unit": "处",
         "factor": options.outfall_material_kgco2e_each, "annual_factor": options.outfall_maintenance_kgco2e_each_year},
        {"id": "lid", "name": "LID覆盖面积", "quantity": lid_area, "unit": "m²",
         "factor": options.lid_material_kgco2e_m2, "annual_factor": options.lid_maintenance_kgco2e_m2_year},
    ]
    for row in inventories:
        row["material_kgco2e"] = row["quantity"] * row["factor"]
        row["annual_maintenance_kgco2e"] = row["quantity"] * row["annual_factor"]
        row["basis"] = "scenario_assumption"
    material = sum(row["material_kgco2e"] for row in inventories)
    annual = sum(row["annual_maintenance_kgco2e"] for row in inventories)
    stages = {"materials": material, "transport_construction": material * options.transport_construction_fraction,
              "operation_maintenance": annual * body.analysis_years,
              "disposal": material * options.end_of_life_fraction}
    return {"unit": "kgCO2e", "inventory": inventories, "stages_kgco2e": stages,
            "total_kgco2e": sum(stages.values()), "annual_maintenance_kgco2e": annual,
            "construction_kgco2e": stages["materials"] + stages["transport_construction"],
            "method": "单指标碳足迹筛查；管线按长度×(D/0.3)^2折算代理量，非完整ReCiPe LCA"}


def discounted_cashflow(construction, annual_cost, benefit, disposal, rate, years):
    cumulative = -construction
    rows = [{"year": 0, "cost_cny": construction, "benefit_cny": 0,
             "discounted_net_cny": -construction, "cumulative_npv_cny": cumulative}]
    for year in range(1, years + 1):
        cost = annual_cost + (disposal if year == years else 0)
        discounted = (benefit - cost) / (1 + rate) ** year
        cumulative += discounted
        rows.append({"year": year, "cost_cny": cost, "benefit_cny": benefit,
                     "discounted_net_cny": discounted, "cumulative_npv_cny": cumulative})
    return rows


def payback(rows):
    """First sustained recovery, including terminal disposal within the horizon.

    Avoid calling a temporary crossing a payback if the final disposal bill sends
    the balance negative again. Zero investment/zero benefit is not '0 years'.
    """
    if rows[0]["cost_cny"] <= 1e-9:
        return {"status": "no_additional_investment", "years": None}
    if rows[-1]["cumulative_npv_cny"] < -1e-8:
        return {"status": "not_recovered_within_horizon", "years": None}
    suffix_min = float("inf")
    first = None
    for index in range(len(rows) - 1, 0, -1):
        suffix_min = min(suffix_min, rows[index]["cumulative_npv_cny"])
        if suffix_min >= -1e-8:
            first = index
    if first is None:
        return {"status": "not_recovered_within_horizon", "years": None}
    prior, current = rows[first - 1]["cumulative_npv_cny"], rows[first]["cumulative_npv_cny"]
    fraction = -prior / (current - prior) if current > prior else 1
    return {"status": "recovered", "years": first - 1 + min(1, max(0, fraction))}


def attach_assessment(body, planning_result):
    result = deepcopy(planning_result)
    options, design, years = body.assessment_options, body.planning_options, body.analysis_years
    rate = design.discount_rate
    discount_sum = sum(1 / (1 + rate) ** year for year in range(1, years + 1))
    carbon_price = options.carbon_value_cny_tonne / 1000
    by_id = {scheme["id"]: scheme for scheme in result["schemes"]}
    for scheme in result["schemes"]:
        metrics = scheme["metrics"]
        carbon = carbon_inventory(body, scheme, result["area_m2"])
        initial_external = carbon["construction_kgco2e"] * carbon_price
        annual_external = carbon["annual_maintenance_kgco2e"] * carbon_price
        end_external = carbon["stages_kgco2e"]["disposal"] * carbon_price
        external_npv = initial_external + annual_external * discount_sum + end_external / (1 + rate) ** years
        baseline = by_id[scheme["topology"]]
        reduced_inflow = max(0, baseline["metrics"]["network_inflow_volume_m3"] - metrics["network_inflow_volume_m3"])
        credited = min(reduced_inflow, metrics["infiltrated_volume_m3"])
        annual_volume = credited * options.annual_event_count
        annual_benefit = annual_volume * options.infiltration_value_cny_m3
        scheme["assessment"] = {"carbon": carbon, "internal_lcc_cny": metrics["lifecycle_cost_cny"],
            "external_carbon_npv_cny": external_npv, "gross_lifecycle_cost_cny": metrics["lifecycle_cost_cny"] + external_npv,
            "benefit": {"reference_scheme_id": baseline["id"], "event_reduced_network_inflow_m3": reduced_inflow,
                "event_credited_infiltration_m3": credited, "annual_credited_volume_m3": annual_volume,
                "annual_cny": annual_benefit, "npv_cny": annual_benefit * discount_sum,
                "excluded_lid_end_storage_m3": metrics["end_facility_storage_m3"],
                "basis": "同结构GREI为参照，只计当前窗口内已入渗且减少管网入流的体积；不将暂存当积涝损失减免"},
            "net_lifecycle_cost_cny": metrics["lifecycle_cost_cny"] + external_npv - annual_benefit * discount_sum,
            "initial_external_cny": initial_external, "annual_external_cny": annual_external,
            "terminal_external_cny": end_external}
    comparisons = []
    for topology, title in [("centralized", "集中式"), ("distributed", "分散式")]:
        grey, green = by_id[topology], by_id[topology + "_lid"]
        a, b = grey["assessment"], green["assessment"]
        construction = green["metrics"]["construction_cny"] - grey["metrics"]["construction_cny"] + b["initial_external_cny"] - a["initial_external_cny"]
        annual_cost = (green["metrics"]["construction_cny"] - grey["metrics"]["construction_cny"]) * design.maintenance_fraction + b["annual_external_cny"] - a["annual_external_cny"]
        disposal = (green["metrics"]["construction_cny"] - grey["metrics"]["construction_cny"]) * design.disposal_fraction + b["terminal_external_cny"] - a["terminal_external_cny"]
        annual_benefit = b["benefit"]["annual_cny"]
        rows = discounted_cashflow(construction, annual_cost, annual_benefit, disposal, rate, years)
        sensitivity = []
        delta = options.sensitivity_fraction
        for identity, label, cost_factor, benefit_factor in [
            ("conservative", "保守", 1 + delta, 1 - delta), ("base", "基准", 1, 1), ("optimistic", "乐观", 1 - delta, 1 + delta)]:
            case = discounted_cashflow(construction * cost_factor, annual_cost * cost_factor,
                annual_benefit * benefit_factor, disposal * cost_factor, rate, years)
            sensitivity.append({"id": identity, "name": label, "cost_multiplier": cost_factor,
                "benefit_multiplier": benefit_factor, "npv_cny": case[-1]["cumulative_npv_cny"], "payback": payback(case)})
        comparisons.append({"id": topology, "name": title + "：灰绿相对灰色", "reference_scheme_id": grey["id"],
            "scheme_id": green["id"], "incremental_initial_cny": construction, "incremental_annual_cost_cny": annual_cost,
            "annual_benefit_cny": annual_benefit, "incremental_terminal_cny": disposal,
            "incremental_npv_cny": rows[-1]["cumulative_npv_cny"], "payback": payback(rows),
            "cashflow": rows, "sensitivity": sensitivity})
    result.update(model_id=MODEL_ID, model_version=VERSION)
    result["model"].update(id=MODEL_ID, version=VERSION, name=planning_result["model"]["name"] + " · 全寿命评价")
    result["model"]["network"]["planning"]["not_reproduced"] = ["论文完整布网算法", "原珠江新城水力模型", "完整ReCiPe环境LCA及其货币化"]
    result["assessment"] = {"version": VERSION, "horizon_years": years, "discount_rate": rate,
        "functional_unit": {"area_m2": result["area_m2"], "years": years, "scope": "同一区域、同场降雨、统一设计与评价条件的四情景"},
        "factor_basis": "illustrative_unverified", "options": options.model_dump(), "comparisons": comparisons,
        "reference": {"doi": REFERENCE, "verified_scope": "出版社公开摘要、引言和方法/结果章节摘要",
            "concepts": ["四情景比较", "环境生命周期与全寿命成本", "水文收益货币化和回收期"],
            "not_reproduced": ["完整ReCiPe中点/终点LCA", "论文原始清单和单价", "论文水力模型", "论文回收期公式和55/70年结果"]},
        "annualization": "所选事件独立重复，假设每次事件前设施恢复；年次数为用户情景，不是年降雨序列或重现期。只计计算窗口内已入渗量，余水不计年收益。",
        "service_life_assumption": "评价期内管网与LID持续服务、年维护比例及因子恒定；未模拟资产更换、性能退化、残值、价格上涨或设备泵送。",
        "payback_method": "同结构GREI为基准的增量折现现金流，含新增建设、维护、碳外部费用和期末拆除；年末现值跨零时线性插值，且后续累计现值保持非负才标回收，越界返回未回收，不外推。",
        "sensitivity_method": "成本和收益系数上下扰动的三种假设情景，不是概率区间或模型精度。",
        "exclusions": ["非完整环境LCA，未计酸化、富营养化、毒性等影响类别", "未将节点暂存货币化为积涝损失", "未计未实测的污染削减、雨水回用和绿地碳汇收益"],
        "ranking": [scheme["id"] for scheme in sorted(result["schemes"], key=lambda scheme: scheme["assessment"]["net_lifecycle_cost_cny"])]}
    result["model"]["assumptions"]["assessment_scope"] = "全寿命评价框架演示，环境仅碳单指标，全部新增数值因子为可追溯假设，非论文复现或工程投资结论"
    result["recommendation"] = {"scheme_id": None, "text": "已生成四情景的内部成本、碳足迹、外部费用、入渗收益与增量折现回收期。",
        "rule": "按示意参数比较；回收期以同结构灰色方案为基准，未回收如实显示；不将某次降雨、暂存量或论文55/70年直接当成本项目的年收益或结论。"}
    return result
