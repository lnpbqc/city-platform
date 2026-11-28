from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(min_length=1, max_length=120)]


class NameInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    name: Name


class PublishInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    group_id: str | None = None
    name: Name | None = None
    expected_version: int = Field(ge=0)
    result_id: str | None = None

    @model_validator(mode='after')
    def target(self):
        if self.group_id and self.name:
            raise ValueError('发布目标由任务确定，不能同时指定目标组和名称')
        return self


class ResultInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model_id: Literal['fasterseg', 'sparsemask'] = 'fasterseg'


class ResultChoiceInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    keep_result_id: str = Field(min_length=1, max_length=36)
    preview_token: str | None = None


class ControlPoint(BaseModel):
    x: float = Field(ge=0, allow_inf_nan=False)
    y: float = Field(ge=0, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    latitude: float = Field(gt=-85, lt=85, allow_inf_nan=False)


class ImagePlacement(BaseModel):
    mode: Literal['embedded', 'control_points'] = 'embedded'
    points: list[ControlPoint] = Field(default_factory=list, max_length=100)
    geometry: dict | None = None
