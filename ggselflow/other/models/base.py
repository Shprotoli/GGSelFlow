from typing import Any

from pydantic import BaseModel, ConfigDict

from ggselflow.other.tool.models.contains import contains


class BaseSchema(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
    )

    def contains(
            self,
            *,
            match_all: bool = False,
            **conditions: Any,
    ) -> bool: return contains(self, match_all=match_all, **conditions)
