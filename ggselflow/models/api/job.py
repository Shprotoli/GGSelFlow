"""Результат фоновой задачи GGSel (`async_job_result_object`)."""
from typing import Any

from pydantic import Field

from ggselflow.enums import AsyncJobStatus
from ggselflow.models.base import BaseSchema


class AsyncJobData(BaseSchema):
    job_id: str
    status: AsyncJobStatus | str
    results: dict[str, Any] | None = Field(default_factory=dict)
