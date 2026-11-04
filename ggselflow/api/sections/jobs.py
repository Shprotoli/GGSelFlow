"""Раздел ``bot.ggsel.jobs``: фоновые задачи GGSel (`async_job_results`)."""
from asyncio import sleep
from time import monotonic

from ggselflow.api.sections.base import ApiSection
from ggselflow.enums import AsyncJobStatus, Operation
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ValidationException
from ggselflow.models.api.job import AsyncJobData

# Состояния, после которых задача уже не изменится
FINISHED_STATUSES = frozenset({AsyncJobStatus.COMPLETED, AsyncJobStatus.FAILED})


class Jobs(ApiSection):
    async def get(self, job_id: str) -> AsyncJobData:
        """Состояние фоновой задачи (`get_async_job_result`)."""
        return await self._parse(
            Operation.ASYNC_JOB_RESULT,
            self.v2.async_jobs.get_async_job_result(job_id=job_id),
            AsyncJobData,
        )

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
        if timeout <= 0 or interval <= 0 or max_interval < interval:
            raise ValidationException(
                "timeout и interval должны быть положительными, max_interval — не меньше interval.",
                code=ErrorCode.INVALID_REQUEST_PARAMETER,
                context={"parameter": "timeout"},
            )
        deadline = monotonic() + timeout
        delay = interval
        while True:
            job = await self.get(job_id)
            if job.status in FINISHED_STATUSES:
                if job.status != AsyncJobStatus.COMPLETED:
                    raise ExternalServiceException(
                        "Фоновая задача GGSel не выполнена.",
                        code=ErrorCode.ASYNC_JOB_FAILED,
                        context={"job_id": job_id, "status": str(job.status)},
                    )
                return job
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ExternalServiceException(
                    "Фоновая задача GGSel не завершилась за отведённое время.",
                    code=ErrorCode.ASYNC_JOB_TIMEOUT,
                    context={"job_id": job_id, "status": str(job.status), "timeout": timeout},
                )
            await sleep(min(delay, remaining))
            delay = min(delay * 2, max_interval)
