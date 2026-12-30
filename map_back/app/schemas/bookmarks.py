from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class BookmarkRename(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)


class BookmarkInput(BookmarkRename):
    kind: Literal["region", "point"]
    region_id: str | None = Field(default=None, min_length=1, max_length=80)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    state: None = None

    @model_validator(mode="after")
    def location_matches_kind(self):
        if self.kind == "region":
            if self.region_id is None or self.longitude is not None or self.latitude is not None:
                raise ValueError("地区收藏需要地区代码，不能包含点位坐标")
        elif self.region_id is not None or self.longitude is None or self.latitude is None:
            raise ValueError("点位收藏需要经纬度，不能包含地区代码")
        return self


class BookmarkOutput(BookmarkInput):
    model_config = ConfigDict(from_attributes=True)
    id: str
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def utc_created_at(cls, value: datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
