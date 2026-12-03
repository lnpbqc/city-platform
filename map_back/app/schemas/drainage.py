from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.spatial import selection_polygon


class DrainageAssetRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    version: str = Field(min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9._-]+$")


class DrainageComparisonOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    storage_depth_mm: float = Field(default=20, ge=0, le=100, allow_inf_nan=False)
    distributed_sites_per_component: int = Field(default=3, ge=1, le=6)
    release_fraction: float = Field(default=.35, ge=0, le=1, allow_inf_nan=False)
    centralized_unit_cost_cny_m3: float = Field(default=1400, ge=0, le=100000, allow_inf_nan=False)
    distributed_unit_cost_cny_m3: float = Field(default=1900, ge=0, le=100000, allow_inf_nan=False)
    centralized_fixed_cost_cny: float = Field(default=150000, ge=0, le=10000000, allow_inf_nan=False)
    distributed_fixed_cost_cny: float = Field(default=30000, ge=0, le=10000000, allow_inf_nan=False)


class DrainagePlanningOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    distributed_outlet_count: int = Field(default=3, ge=2, le=12)
    design_rain_mm_h: float = Field(default=100, ge=10, le=300, allow_inf_nan=False)
    design_runoff_coefficient: float = Field(default=.75, ge=.1, le=1, allow_inf_nan=False)
    capacity_safety_factor: float = Field(default=1.15, ge=1, le=2, allow_inf_nan=False)
    assumed_slope: float = Field(default=.003, ge=.0001, le=.1, allow_inf_nan=False)
    assumed_manning_n: float = Field(default=.013, ge=.005, le=.1, allow_inf_nan=False)
    pipe_cost_300_cny_m: float = Field(default=1200, ge=0, le=100000, allow_inf_nan=False)
    outfall_cost_cny: float = Field(default=180000, ge=0, le=10000000, allow_inf_nan=False)
    maintenance_fraction: float = Field(default=.018, ge=0, le=.2, allow_inf_nan=False)
    discount_rate: float = Field(default=.03, ge=0, le=.2, allow_inf_nan=False)
    disposal_fraction: float = Field(default=.05, ge=0, le=1, allow_inf_nan=False)
    lid_coverage_fraction: float = Field(default=.3, ge=0, le=1, allow_inf_nan=False)
    lid_storage_mm: float = Field(default=20, ge=0, le=100, allow_inf_nan=False)
    lid_infiltration_mm_h: float = Field(default=5, ge=0, le=100, allow_inf_nan=False)
    lid_unit_cost_cny_m2: float = Field(default=250, ge=0, le=10000, allow_inf_nan=False)


class DrainageAssessmentOptions(BaseModel):
    """Illustrative factors, never asserted as the paper's inventory or ReCiPe data."""
    model_config = ConfigDict(extra="forbid")
    annual_event_count: float = Field(default=12, ge=0, le=365, allow_inf_nan=False)
    infiltration_value_cny_m3: float = Field(default=8, ge=0, le=1000, allow_inf_nan=False)
    carbon_value_cny_tonne: float = Field(default=100, ge=0, le=10000, allow_inf_nan=False)
    pipe_material_kgco2e_equiv_m: float = Field(default=80, ge=0, le=100000, allow_inf_nan=False)
    pipe_maintenance_kgco2e_equiv_m_year: float = Field(default=1.2, ge=0, le=10000, allow_inf_nan=False)
    outfall_material_kgco2e_each: float = Field(default=3000, ge=0, le=10000000, allow_inf_nan=False)
    outfall_maintenance_kgco2e_each_year: float = Field(default=50, ge=0, le=1000000, allow_inf_nan=False)
    lid_material_kgco2e_m2: float = Field(default=20, ge=0, le=100000, allow_inf_nan=False)
    lid_maintenance_kgco2e_m2_year: float = Field(default=.3, ge=0, le=10000, allow_inf_nan=False)
    transport_construction_fraction: float = Field(default=.2, ge=0, le=2, allow_inf_nan=False)
    end_of_life_fraction: float = Field(default=.05, ge=0, le=2, allow_inf_nan=False)
    sensitivity_fraction: float = Field(default=.2, ge=0, le=.8, allow_inf_nan=False)
    factor_source: str = Field(default="平台示意因子；非论文清单、实测数据或EPD", min_length=1, max_length=500)


class DrainageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: Literal["gz-drainage-synthetic-v1", "selected-area-drainage-v2", "uploaded-network-drainage-v3", "uploaded-network-comparison-v4", "uploaded-network-planning-v5", "uploaded-network-assessment-v6"] = "gz-drainage-synthetic-v1"
    comparison_options: DrainageComparisonOptions = Field(default_factory=DrainageComparisonOptions)
    planning_options: DrainagePlanningOptions = Field(default_factory=DrainagePlanningOptions)
    assessment_options: DrainageAssessmentOptions = Field(default_factory=DrainageAssessmentOptions)
    pipe_asset: DrainageAssetRef | None = None
    node_asset: DrainageAssetRef | None = None
    package_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    flow_direction: Literal["source_order", "reverse_order"] = "source_order"
    pipe_capacity_m3_s: float = Field(default=0.08, gt=0, le=100, allow_inf_nan=False)
    selection: dict | None = None
    peak_rain_mm_h: float = Field(default=100, ge=0, le=200, allow_inf_nan=False)
    rain_duration_min: int = Field(default=60, ge=15, le=180, multiple_of=5)
    runoff_coefficient: float = Field(default=0.75, ge=0.1, le=1, allow_inf_nan=False)
    analysis_years: int = Field(default=20, ge=1, le=100)

    @field_validator("selection")
    @classmethod
    def validate_selection(cls, value):
        if value is not None:
            geometry = selection_polygon(value)
            rings = value.get("coordinates", [])
            if sum(len(ring) for ring in rings if isinstance(ring, list)) > 256:
                raise ValueError("框选范围最多支持 256 个顶点")
            if len(geometry.interiors) > 0:
                raise ValueError("框选范围应为不含内孔的单一多边形")
        return value

    @model_validator(mode="after")
    def require_selected_area(self):
        if self.model_id != "uploaded-network-assessment-v6" and self.analysis_years > 50:
            raise ValueError("旧模型费用年限最多50年；100年评价区间仅用于v6假设情景")
        if self.model_id == "selected-area-drainage-v2" and self.selection is None:
            raise ValueError("请先在地图影像上框选演示范围")
        if self.model_id.startswith("uploaded-network") and not (self.pipe_asset or self.package_id):
            raise ValueError("请先导入排水数据包，或选择已有雨水管线图层")
        if self.package_id and (self.pipe_asset or self.node_asset):
            raise ValueError("数据包与旧图层引用不能混用")
        if self.package_id and self.flow_direction != "source_order":
            raise ValueError("标准数据包按from_node→to_node运行，修改流向请修改包后导入新版本")
        if not self.model_id.startswith("uploaded-network") and (self.pipe_asset or self.node_asset or self.package_id):
            raise ValueError("上传管网引用需要使用上传管网模式")
        return self
