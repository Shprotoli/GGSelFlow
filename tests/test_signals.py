"""
Пользовательские события ``bot.events`` (ggselflow/signals.py).
"""
import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel

from ggselflow import F
from ggselflow.api.contexts import ContextCache
from ggselflow.exceptions import ErrorCode, InvalidStateException, ValidationException
from ggselflow.signals import MAX_EMIT_DEPTH, AnyPayload, EventRegistry, SignalResult
from tests.helpers import async_test


class StockLow(BaseModel):
    product_id: int
    in_stock: int


class Vip(BaseModel):
    invoice_id: int
    amount: float


def test_register_validates_name_model_and_duplicates():
    """
    Что тестирует:
        Объявление события.
    Порядок действий:
        Регистрирует событие, затем дубликат, неверное имя, не-модель.
    Ожидаемый результат:
        Signal доступен по имени и атрибуту; ошибки с кодами SIGNAL_ALREADY_REGISTERED,
        INVALID_SIGNAL_NAME, INVALID_SIGNAL_PAYLOAD; неизвестное имя — UNKNOWN_SIGNAL.
    Что предотвращает:
        Тихую замену подписчиков при повторной регистрации.
    """
    events = EventRegistry()
    signal = events.register("stock_low", StockLow)
    assert events.stock_low is signal and events.get("stock_low") is signal
    assert "stock_low" in events and len(events) == 1 and list(events) == [signal]
    with pytest.raises(AttributeError):
        events.missing

    for args, code in (
            (("stock_low", StockLow), ErrorCode.SIGNAL_ALREADY_REGISTERED),
            (("bad name",), ErrorCode.INVALID_SIGNAL_NAME),
            ((1,), ErrorCode.INVALID_SIGNAL_NAME),
            (("other", dict), ErrorCode.INVALID_SIGNAL_PAYLOAD),
    ):
        with pytest.raises(ValidationException) as caught:
            events.register(*args)
        assert caught.value.code == code
    with pytest.raises(ValidationException) as caught:
        events.get("missing")
    assert caught.value.code == ErrorCode.UNKNOWN_SIGNAL


@async_test
async def test_emit_filters_once_disconnect_and_wait():
    """
    Что тестирует:
        Доставку подписчикам с фильтрами, once, disconnect и wait.
    Порядок действий:
        Подписывает обработчики с фильтром F, once и по имени; испускает события разными способами.
    Ожидаемый результат:
        emit возвращает число прошедших фильтры; once срабатывает один раз; отписанный не вызывается.
    Что предотвращает:
        Доставку событий не тем подписчикам.
    """
    events = EventRegistry()
    signal = events.register("stock_low", StockLow)
    got: list[tuple[str, int]] = []

    @signal.connect(F.payload.in_stock == 0)
    async def empty(result: SignalResult[StockLow]):
        got.append(("empty", result.payload.product_id))

    @signal.connect(once=True)
    async def first(result):
        got.append(("first", result.payload.product_id))

    @events.on("stock_low")
    async def every(result):
        got.append(("every", result.product_id))

    assert await signal.emit(product_id=1, in_stock=0, wait=True) == 3
    assert await events.emit("stock_low", StockLow(product_id=2, in_stock=5), wait=True) == 1
    assert signal.disconnect(every) and not signal.disconnect(every)
    assert await signal.emit({"product_id": 3, "in_stock": 1}, wait=True) == 0
    assert got == [("empty", 1), ("first", 1), ("every", 1), ("every", 2)]
    assert signal.subscribers == (empty,)


@async_test
async def test_emit_validates_payload_and_callback():
    """
    Что тестирует:
        Проверку данных события и подписчика.
    Порядок действий:
        Испускает с неверными данными, с объектом и полями одновременно; подписывает не-функцию.
    Ожидаемый результат:
        ValidationException с кодами INVALID_SIGNAL_PAYLOAD и INVALID_CALLBACK.
    Что предотвращает:
        Доставку подписчикам данных неверного формата.
    """
    signal = EventRegistry().register("stock_low", StockLow)
    for payload, fields in (({"product_id": "x"}, {}), ({"product_id": 1, "in_stock": 1}, {"in_stock": 2})):
        with pytest.raises(ValidationException) as caught:
            await signal.emit(payload, **fields)
        assert caught.value.code == ErrorCode.INVALID_SIGNAL_PAYLOAD
    with pytest.raises(ValidationException) as caught:
        signal.connect()(1)
    assert caught.value.code == ErrorCode.INVALID_CALLBACK

    free = EventRegistry().register("anything")
    received = []
    free.connect()(AsyncMock(side_effect=lambda result: received.append(result.payload.value)))
    await free.emit(value=5, wait=True)
    assert received == [5] and free.payload_model is AnyPayload


@async_test
async def test_errors_in_callbacks_and_filters_are_logged():
    """
    Что тестирует:
        Ошибки подписчика, синхронный подписчик и ошибку фильтра.
    Порядок действий:
        Подписчик бросает исключение, второй не async, фильтр бросает исключение.
    Ожидаемый результат:
        emit не падает; ошибки логируются; подписчик с ошибочным фильтром не вызывается.
    Что предотвращает:
        Падение кода, испустившего событие, из-за ошибки подписчика.
    """
    signal = EventRegistry().register("stock_low", StockLow)
    called = []

    @signal.connect()
    async def broken(result):
        raise RuntimeError("сбой")

    @signal.connect()
    def not_async(result):
        called.append("sync")

    def bad_filter(result):
        raise RuntimeError("фильтр")

    @signal.connect(bad_filter)
    async def never(result):
        called.append("never")

    assert await signal.emit(product_id=1, in_stock=0, wait=True) == 2
    assert called == ["sync"]


@async_test
async def test_wait_for_returns_matching_result_and_times_out():
    """
    Что тестирует:
        Ожидание события в коде.
    Порядок действий:
        Ждёт событие с фильтром, испускает неподходящее и подходящее; ждёт с таймаутом.
    Ожидаемый результат:
        Возвращается подходящий результат; без события — TimeoutError; ожидающие очищены.
    Что предотвращает:
        Утечку ожидающих Future.
    """
    signal = EventRegistry().register("stock_low", StockLow)
    waiter = asyncio.create_task(signal.wait_for(F.payload.in_stock == 0, timeout=1))
    await asyncio.sleep(0)
    await signal.emit(product_id=1, in_stock=3)
    await signal.emit(product_id=2, in_stock=0)
    assert (await waiter).payload.product_id == 2

    with pytest.raises(TimeoutError):
        await signal.wait_for(timeout=0.01)
    assert signal._waiters == []


@async_test
async def test_recursive_emit_is_stopped():
    """
    Что тестирует:
        Защиту от бесконечной цепочки событий.
    Порядок действий:
        Подписчик события испускает это же событие.
    Ожидаемый результат:
        Цепочка останавливается на MAX_EMIT_DEPTH с ошибкой SIGNAL_RECURSION (в логе).
    Что предотвращает:
        Бесконечное создание задач.
    """
    events = EventRegistry()
    signal = events.register("loop", AnyPayload)
    depth = []

    @signal.connect()
    async def again(result):
        depth.append(result.payload.n)
        await signal.emit(n=result.payload.n + 1, wait=True)

    await signal.emit(n=1, wait=True)
    await events.drain()
    assert len(depth) == MAX_EMIT_DEPTH


@async_test
async def test_signal_result_contexts_and_answer():
    """
    Что тестирует:
        Контексты и answer() результата события по полям payload.
    Порядок действий:
        Испускает события с invoice_id и без product_id в реестре с API.
    Ожидаемый результат:
        answer() пишет в чат invoice_id; product_ctx без product_id — SIGNAL_CONTEXT_UNAVAILABLE.
    Что предотвращает:
        Запросы с ID None.
    """
    api = AsyncMock()
    api._ggselflow_token_manager = None
    events = EventRegistry(api=api, context_cache=ContextCache())
    signal = events.register("vip", Vip)
    results = []
    signal.connect()(AsyncMock(side_effect=results.append))
    await signal.emit(invoice_id=9, amount=10.0, wait=True)
    api.api_v1.chats.create_message_without_file.return_value.status_code = 200
    result = results[0]
    assert result.signal == "vip" and result.chat_id == 9
    await result.answer("Спасибо")
    api.api_v1.chats.create_message_without_file.assert_awaited_once_with(9, "Спасибо")
    with pytest.raises(InvalidStateException) as caught:
        result.product_id
    assert caught.value.code == ErrorCode.SIGNAL_CONTEXT_UNAVAILABLE
    assert caught.value.context == {"signal": "vip", "field": "product_id"}

    unbound = EventRegistry().build_result(signal, Vip(invoice_id=1, amount=1))
    assert unbound.context_cache is None


@async_test
async def test_drain_waits_for_background_handlers_and_cancellation_propagates():
    """
    Что тестирует:
        drain() и отмену обработчика события.
    Порядок действий:
        Испускает событие без ожидания: один обработчик завершается, другой отменяется.
    Ожидаемый результат:
        drain() дожидается обоих; отменённая задача завершается отменой, а не ошибкой в логе.
    Что предотвращает:
        Потерю обработчиков при остановке и подавление отмены.
    """
    events = EventRegistry()
    signal = events.register("tick")
    started = asyncio.Event()
    done = []

    @signal.connect()
    async def quick(result):
        await asyncio.sleep(0)
        done.append("quick")

    @signal.connect()
    async def hanging(result):
        started.set()
        await asyncio.Event().wait()

    assert await signal.emit() == 2
    await started.wait()
    tasks = list(events._background_tasks)
    for task in tasks:
        if not task.done():
            task.cancel()
    await events.drain()
    assert done == ["quick"]
    assert all(task.done() for task in tasks)
    assert sum(task.cancelled() for task in tasks) == 1
