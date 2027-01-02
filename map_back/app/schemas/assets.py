from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import Bounds, TilesGroundAnchor

class AssetVersionRef(BaseModel):
    asset_id: str = Field(min_length=1)
    version: str = Field(min_length=1)


class AssetRegisterInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: Literal["geojson", "3dtiles"]
    location: str = Field(min_length=1, max_length=2048)
    source: str = Field(default="", max_length=500)
    coordinate_description: str = Field(default="", max_length=1000)


class TilesCalibrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_version: str = Field(min_length=1, max_length=32)
    base_revision: int = Field(ge=0, strict=True)
    matrix: list[Annotated[float, Field(strict=True, allow_inf_nan=False)]] | None = Field(default=None, min_length=16, max_length=16)
    mode: Literal["update", "copy"]
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    terrain_anchor: TilesGroundAnchor | None = None
    brightness_percent: int | None = Field(default=None, ge=50, le=200, strict=True)

    @model_validator(mode="after")
    def validate_changes(self):
        if self.mode == "copy" and not (self.name and self.name.strip()):
            raise ValueError("请为新资产填写名称")
        if (self.matrix is None) != (self.terrain_anchor is None):
            raise ValueError("调整位置时必须同时提供变换矩阵和地形锚点")
        if self.matrix is None and self.brightness_percent is None:
            raise ValueError("请调整模型位置、旋转或亮度")
        return self


class AssetFile(BaseModel):
    path: str
    size: int


class AssetVersionOutput(AssetVersionRef):
    display_summary: dict[str, int] | None = None
    render: dict | None = None
    name: str
    type: Literal["geojson", "3dtiles", "network", "raster", "unknown"]
    source_kind: Literal["default", "upload", "external", "generated"]
    protected: bool
    source: str
    coordinate_description: str
    entry_url: str | None
    byte_size: int | None = Field(ge=0)
    file_count: int | None = Field(ge=0)
    files: list[AssetFile] = Field(default_factory=list)
    bounds: Bounds | None
    tiles_calibrated: bool = False
    revision: int = 0
    tiles_terrain_anchor: TilesGroundAnchor | None = None
    status: Literal["ready", "missing", "unsafe"]
    created_at: datetime


class StatsOverview(BaseModel):
    asset_count: int = Field(ge=0)
    object_count: int = Field(ge=0)
    run_count: int = Field(ge=0)
    total_byte_size: int = Field(ge=0)
    assets_by_type: dict[str, int]
    assets_added_last_7_days: int = Field(ge=0)


class AssetReference(BaseModel):
    id: str
    name: str


class SceneAssetReferenceInfo(AssetReference):
    type: Literal["scene"]
    version: int
    asset_version: str


class RunAssetReferenceInfo(SceneAssetReferenceInfo):
    type: Literal["run"]


class OemAssetReferenceInfo(AssetReference):
    type: Literal['oem_batch', 'oem_result', 'oem_publication']
    task_id: str


class AssetOutput(BaseModel):
    origin: Literal['ordinary', 'simulation'] = 'ordinary'
    oem_task_id: str | None = None
    oem_task_name: str | None = None
    oem_batch_id: str | None = None
    oem_result_id: str | None = None
    oem_role: str | None = None
    display_summary: dict[str, int] | None = None
    render: dict | None = None
    id: str
    original_name: str | None
    type: Literal["geojson", "3dtiles", "network", "raster", "unknown"]
    entry_url: str | None
    byte_size: int | None
    file_count: int | None
    uploaded_at: datetime | None
    discovered_at: datetime
    status: Literal["active", "deleting", "delete_error", "missing", "unsafe"]
    error: str
    references: list[OemAssetReferenceInfo | RunAssetReferenceInfo | SceneAssetReferenceInfo | AssetReference]
    reference_count: int
    current_version: str
    source_kind: Literal["default", "upload", "external", "generated"]
    protected: bool
    name: str
    source: str
    coordinate_description: str
    bounds: Bounds | None
    tiles_calibrated: bool = False
    revision: int = 0
    tiles_terrain_anchor: TilesGroundAnchor | None = None

    @field_validator("uploaded_at", "discovered_at")
    @classmethod
    def utc_times(cls, value: datetime | None):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class AssetDetail(AssetOutput):
    files: list[AssetFile]


class ReconcileOutput(BaseModel):
    assets: list[AssetOutput]
    discovered: int
