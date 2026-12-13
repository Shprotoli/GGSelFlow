"""Раздел ``bot.ggsel.jobs``: фоновые задачи GGSel (`async_job_results`)."""
from asyncio import sleep, timeout as time_limit
from math import isfinite

from ggsel_py.schemas.general_objects import UndetectedObject

from ggselflow.api.contexts import response_data
from ggselflow.api.sections.base import ApiSection, parse_model
from ggselflow.enums import AsyncJobStatus, Operation
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ValidationException
from ggselflow.models.api.job import AsyncJobData

# Состояния, после которых задача уже не изменится
FINISHED_STATUSES = frozenset({AsyncJobStatus.COMPLETED, AsyncJobStatus.FAILED})


class Jobs(ApiSection):
    async def get(self, job_id: str) -> AsyncJobData:
        """
        Состояние фоновой задачи (`get_async_job_result`).

        Живой ответ GGSel — ``{"data": {"job_id", "status", "results"}}``, а схема ggsel_py ждёт поля
        на верхнем уровне, поэтому ответ приходит как `UndetectedObject`; разбираются оба варианта.
        """
        response = await self._call(
            Operation.ASYNC_JOB_RESULT,
            self.v2.async_jobs.get_async_job_result(job_id=job_id),
        )
        data = response.data if isinstance(response, UndetectedObject) else response_data(response)
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        return parse_model(Operation.ASYNC_JOB_RESULT, AsyncJobData, data)

    async def wait(
            self,
            job_id: str,
            *,
            timeout: float = 60,
            interval: float = 1,
            max_interval: float = 10,
    ) -> AsyncJobData:
        """
        Ждёт завершения фоновой задачи, увеличивая паузу между проверками вдвое до `max_interval`.

        :raises ExternalServiceException: задача завершилась ошибкой (`ASYNC_JOB_FAILED`)
            либо не завершилась за `timeout` секунд (`ASYNC_JOB_TIMEOUT`).
        """
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0
            for value in (timeout, interval, max_interval)
        ) or max_interval < interval:
            raise ValidationException(
                "timeout и interval должны быть положительными, max_interval — не меньше interval.",
                code=ErrorCode.INVALID_REQUEST_PARAMETER,
                context={"parameter": "timeout"},
            )

        delay = interval
        status = None
        try:
            async with time_limit(timeout):
                while True:
                    job = await self.get(job_id)
                    status = job.status
                    if status in FINISHED_STATUSES:
                        if status != AsyncJobStatus.COMPLETED:
                            raise ExternalServiceException(
                                "Фоновая задача GGSel не выполнена.",
                                code=ErrorCode.ASYNC_JOB_FAILED,
                                context={"job_id": job_id, "status": str(status)},
                            )
                        return job
                    await sleep(delay)
                    delay = min(delay * 2, max_interval)
        except TimeoutError as error:
            raise ExternalServiceException(
                "Фоновая задача GGSel не завершилась за отведённое время.",
                code=ErrorCode.ASYNC_JOB_TIMEOUT,
                context={"job_id": job_id, "status": status, "timeout": timeout},
            ) from error
