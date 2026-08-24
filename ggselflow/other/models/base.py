from typing import Any

from pydantic import BaseModel, ConfigDict
from ggsel_py import GgselApiMaster

import ggselflow.globals as gg_globals
from ggselflow.other.tool.models.compare.contains import contains


class BaseSchema(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
    )

    @property
    def ctx_api(self) -> GgselApiMaster: return gg_globals.ggsel_api

    def contains(
            self,
            *,
            match_all: bool = False,
            **conditions: Any,
    ) -> bool: return contains(self, match_all=match_all, **conditions)
