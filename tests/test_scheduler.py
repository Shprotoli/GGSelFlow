"""
Периодические задачи ``@bot.every`` (ggselflow/scheduler.py).
"""
import asyncio

import pytest

from ggselflow.exceptions import ConfigurationException, ErrorCode, ValidationException
from ggselflow.scheduler import Scheduler, schedule_interval
from tests.helpers import async_test


class FakeTime:
    """Часы и sleep планировщика: sleep сдвигает часы и отдаёт управление циклу."""

    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay
        await asyncio.sleep(0)


def test_schedule_interval_validation():
    """
    Что тестирует:
        Расчёт и проверку интервала.
    Порядок действий:
        Складывает секунды, минуты, часы; передаёт ноль, отрицательное, bool, бесконечность, строку.
    Ожидаемый результат:
        Интервал в секундах; ConfigurationException(INVALID_SCHEDULE) для неверных значений.
    Что предотвращает:
        Бесконечный цикл без пауз при нулевом интервале.
    """
    assert schedule_interval(1, 2, 1) == 1 + 120 + 3600
    for args in ((0, 0, 0), (-1, 0, 0), (True, 0, 0), (float("inf"), 0, 0), ("1", 0, 0)):
        with pytest.raises(ConfigurationException) as caught:
            schedule_interval(*args)
        assert caught.value.code == ErrorCode.INVALID_SCHEDULE


def test_every_requires_async_function():
    """
    Что тестирует:
        Регистрацию не-async функции.
    Порядок действий:
        Оборачивает обычную функцию в every.
    Ожидаемый результат:
        ValidationException(CALLBACK_NOT_ASYNC); задача не добавлена.
    Что предотвращает:
        Ошибку только в момент первого запуска.
    """
    scheduler = Scheduler()
    with pytest.raises(ValidationException) as caught:
        scheduler.every(seconds=1)(lambda: None)
    assert caught.value.code == ErrorCode.CALLBACK_NOT_ASYNC
    assert scheduler.tasks == ()


@async_test
async def test_run_without_tasks_returns_immediately():
    """
    Что тестирует:
        Планировщик без задач.
    Порядок действий:
        Вызывает run().
    Ожидаемый результат:
        Возврат сразу.
    Что предотвращает:
        Зависание Bot.run на пустом планировщике.
    """
    await Scheduler().run()


@async_test
async def test_tasks_run_on_schedule_survive_errors_and_stop_on_cancel():
    """
    Что тестирует:
        Расписание, run_at_start, ошибки и отмену.
    Порядок действий:
        Две задачи: с run_at_start, падающая каждый раз; без run_at_start, долгая (дольше интервала).
        Ждёт несколько запусков и отменяет run().
    Ожидаемый результат:
        Первая задача запускается сразу и продолжает после ошибок; вторая ждёт интервал,
        после долгого запуска следующий начинается без паузы; отмена завершает обе.
    Что предотвращает:
        Остановку расписания из-за ошибки и наслоение запусков.
    """
    time = FakeTime()
    scheduler = Scheduler(clock=time.clock, sleeper=time.sleep)
    calls = {"fail": 0, "slow": 0}

    @scheduler.every(seconds=10, run_at_start=True)
    async def fail():
        calls["fail"] += 1
        raise RuntimeError("сбой")

    @scheduler.every(minutes=1)
    async def slow():
        calls["slow"] += 1
        time.now += 90

    task = asyncio.create_task(scheduler.run())
    while calls["fail"] < 3 or calls["slow"] < 2:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert [entry.name for entry in scheduler.tasks] == [fail.__qualname__, slow.__qualname__]
    # Долгий запуск: следующий сразу (пауза 0)
    assert 0.0 in time.sleeps
    assert 60.0 in time.sleeps


@async_test
async def test_cancel_during_running_task_propagates():
    """
    Что тестирует:
        Отмену планировщика во время выполнения задачи.
    Порядок действий:
        Задача ждёт бесконечно; run() отменяется во время её выполнения.
    Ожидаемый результат:
        CancelledError не логируется как ошибка задачи и завершает run().
    Что предотвращает:
        Продолжение расписания после остановки Bot.
    """
    scheduler = Scheduler()
    started = asyncio.Event()

    @scheduler.every(seconds=1, run_at_start=True)
    async def hang():
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(scheduler.run())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
