from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RunCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_package_id: str = Field(min_length=1, max_length=64)
    data_package_id: str = Field(min_length=1, max_length=64)
    mode: Literal["infer", "evaluate"]
