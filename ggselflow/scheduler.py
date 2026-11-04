"""
Периодические задачи Bot: ``@bot.every(minutes=5)``.

Каждая задача выполняется в своём цикле, поэтому следующий запуск не начнётся, пока не закончился
предыдущий. Интервал отсчитывается от начала запуска; если запуск длиннее интервала, следующий
начинается сразу после него. Ошибка запуска логируется и не останавливает расписание.
"""
from asyncio import CancelledError, gather, sleep
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from inspect import iscoroutinefunction
from math import isfinite
from time import monotonic

from ggselflow.api.calls import log_project_error
from ggselflow.enums import Operation
from ggselflow.exceptions import ConfigurationException, ErrorCode, ValidationException
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)


@dataclass(frozen=True)
class PeriodicTask:
    func: Callable[[], Awaitable[None]]
    interval: float
    run_at_start: bool
    name: str


def schedule_interval(seconds: float, minutes: float, hours: float) -> float:
    """Интервал в секундах; не число, бесконечность или интервал не больше нуля — ConfigurationException."""
    parts = (seconds, minutes, hours)
    if any(isinstance(part, bool) or not isinstance(part, (int, float)) or not isfinite(part) or part < 0
           for part in parts):
        raise ConfigurationException(
            "Интервал периодической задачи должен состоять из конечных неотрицательных чисел.",
            code=ErrorCode.INVALID_SCHEDULE,
        )
    interval = seconds + minutes * 60 + hours * 3600
    if interval <= 0:
        raise ConfigurationException(
            "Интервал периодической задачи должен быть больше нуля.",
            code=ErrorCode.INVALID_SCHEDULE,
        )
    return float(interval)


class Scheduler:
    def __init__(
            self,
            *,
            clock: Callable[[], float] = monotonic,
            sleeper: Callable[[float], Awaitable[None]] = sleep,
    ):
        self._tasks: list[PeriodicTask] = []
        self._clock = clock
        self._sleep = sleeper

    @property
    def tasks(self) -> tuple[PeriodicTask, ...]:
        return tuple(self._tasks)

    def every(
            self,
            *,
            seconds: float = 0,
            minutes: float = 0,
            hours: float = 0,
            run_at_start: bool = False,
    ) -> Callable[[Callable], Callable]:
        """
        Регистрирует async-функцию без аргументов, которая выполняется каждые `seconds + minutes + hours`.

        :param run_at_start: Первый запуск сразу при ``bot.run()``; иначе — через один интервал.
        """
        interval = schedule_interval(seconds, minutes, hours)

        def decorator(func: Callable) -> Callable:
            if not iscoroutinefunction(func):
                raise ValidationException(
                    "Периодическая задача должна быть async-функцией.",
                    code=ErrorCode.CALLBACK_NOT_ASYNC,
                )
            name = getattr(func, "__qualname__", repr(func))
            self._tasks.append(PeriodicTask(func, interval, bool(run_at_start), name))
            logger.info(f"Зарегистрирована периодическая задача `{name}` [интервал: {interval:g} с]")
            return func

        return decorator

    async def run(self) -> None:
        """Запускает все задачи; без задач завершается сразу. Отмена останавливает все задачи."""
        if not self._tasks:
            return
        await gather(*(self._loop(task) for task in self._tasks))

    async def _loop(self, task: PeriodicTask) -> None:
        if not task.run_at_start:
            await self._sleep(task.interval)
        while True:
            started = self._clock()
            try:
                await task.func()
            except CancelledError:
                raise
            except Exception as error:
                log_project_error(
                    logger,
                    f"Периодическая задача `{task.name}` завершилась с ошибкой",
                    error,
                    operation=Operation.PERIODIC_TASK,
                )
            await self._sleep(max(0.0, task.interval - (self._clock() - started)))
