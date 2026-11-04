"""Результат фоновой задачи GGSel (`async_job_result_object`)."""
from json import JSONDecodeError, loads
from typing import Any

from pydantic import Field, field_validator

from ggselflow.enums import AsyncJobStatus
from ggselflow.models.base import BaseSchema


class AsyncJobData(BaseSchema):
    """
    Состояние фоновой задачи. GGSel присылает `results` строкой JSON
    (живой ответ: ``'{"archived_option_variants_count":0}'``); она разбирается в словарь.
    """
    job_id: str
    status: AsyncJobStatus | str
    results: dict[str, Any] | None = Field(default_factory=dict)

    @field_validator("results", mode="before")
    @classmethod
    def _parse_results(cls, value: Any) -> Any:
        if isinstance(value, str):
            try:
                parsed = loads(value) if value.strip() else {}
            except JSONDecodeError:
                return {"value": value}
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        return value
