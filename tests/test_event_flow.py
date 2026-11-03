"""
Сквозные сценарии Bot → EventLoop → Handler → callback на mock API.

Остальные тесты проверяют части по отдельности; здесь проверяется, что они
вместе дают гарантии для пользователя: каждое событие доставляется один раз,
исторический снимок не рассылается, один handler не опрашивается параллельно.
"""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

import ggselflow.bot as bot_module
import ggselflow.event_dispatcher as dispatcher_module
from ggselflow import Bot
from ggselflow.event_loop import EventLoop
from ggselflow.handlers.seen_events import SeenSales
from ggselflow.handlers.order_handler import OrderHandler
from tests.helpers import async_test, chat, invoice, message, snapshots, spin_until


@pytest.fixture
def bot(api, monkeypatch):
    monkeypatch.setattr(dispatcher_module, "AsyncGClient", Mock())
    monkeypatch.setattr(dispatcher_module, "GgselApiMaster", Mock(return_value=api))
    monkeypatch.setattr(bot_module.ApiLimiter, "configure", Mock())
    return Bot("key", "token", delay=0.001)


async def stop(task: asyncio.Task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@async_test
async def test_bot_delivers_each_new_event_once_and_answers_through_its_api(bot, api):
    """
    Что тестирует:
        Полный цикл Bot.run с реальными EventDispatcher, EventLoop, ChatHandler и OrderHandler.
    Порядок действий:
        Первый снимок API содержит старый чат и старую продажу, следующий — новое сообщение
        и новую продажу; затем снимок не меняется в течение нескольких итераций. Callback-и
        отвечают покупателю через answer.
    Ожидаемый результат:
        Исторические события не доставляются, каждое новое событие доставляется ровно один раз,
        ответы уходят в чат нужного заказа, а API вызывается с исходными параметрами.
    Что предотвращает:
        Регрессии на стыке компонентов, которые не видны unit-тестам: повторную доставку
        при неизменном снимке, рассылку истории при старте и остановку опроса после события.
    """
    chats_api = api.api_v1.chats
    orders_api = api.api_v1.orders
    chats_api.list_chats.side_effect = snapshots(
        NS(items=[chat(1, last_message="old")]),
        NS(items=[chat(1, last_message="new")]),
    )
    # Непрочитанное до запуска сообщение 4 возвращается и вместе с новым: оно не должно доставляться
    chats_api.list_messages.side_effect = snapshots(
        NS(messages=[message(4, "старое")]),
        NS(messages=[message(4, "старое"), message(5, "где мой ключ?")]),
    )
    orders_api.last_sales.side_effect = snapshots(
        NS(sales=[invoice(1)]),
        NS(sales=[invoice(1), invoice(2)]),
    )
    received_messages, received_orders = [], []

    @bot.subscribe.message()
    async def on_message(result):
        received_messages.append((result.chat_id, result.message))
        await result.answer("ответ")

    @bot.subscribe.order()
    async def on_order(result):
        received_orders.append(result.chat_id)
        await result.answer("спасибо")

    running = asyncio.create_task(bot.run())
    try:
        await spin_until(lambda: received_messages and received_orders)
        polls_after_delivery = chats_api.list_chats.await_count, orders_api.last_sales.await_count
        await spin_until(
            lambda: chats_api.list_chats.await_count >= polls_after_delivery[0] + 3
            and orders_api.last_sales.await_count >= polls_after_delivery[1] + 3
        )
    finally:
        await stop(running)

    assert received_messages == [(1, "где мой ключ?")]
    assert received_orders == [2]
    chats_api.create_message_without_file.assert_any_await(1, "ответ")
    chats_api.create_message_without_file.assert_any_await(2, "спасибо")
    assert chats_api.create_message_without_file.await_count == 2
    chats_api.list_chats.assert_awaited_with(filter_new=True)
    chats_api.list_messages.assert_awaited_with(id_i=1, newer=True)
    orders_api.last_sales.assert_awaited_with(top=25)


@async_test
async def test_handler_is_not_polled_again_while_its_request_is_pending(api):
    """
    Что тестирует:
        Инвариант producer: handler отсутствует в реестре, пока его update/dispatch не завершён.
    Порядок действий:
        Запускает EventLoop с задержкой 1 мс и OrderHandler, чей запрос last_sales висит;
        ждёт десятки тиков producer, затем отпускает запрос.
    Ожидаемый результат:
        Пока запрос не завершён, API вызван ровно один раз; после завершения опрос продолжается.
    Что предотвращает:
        Лавину параллельных запросов при медленном API и гонки за общие отметки обработчика,
        из-за которых одно событие может быть доставлено дважды.
    """
    release = asyncio.Event()

    async def slow_sales(**kwargs):
        await release.wait()
        return NS(sales=[])

    func_api = AsyncMock(side_effect=slow_sales)
    handler = OrderHandler(func_api, {}, api, SeenSales())
    loop = EventLoop(0.001, {handler.HANDLER_TITLE: handler})
    listening = asyncio.create_task(loop.listen())
    try:
        await spin_until(lambda: func_api.call_count == 1)
        await asyncio.sleep(0.03)
        assert func_api.call_count == 1

        release.set()
        await spin_until(lambda: func_api.call_count >= 3)
    finally:
        await stop(listening)


@async_test
async def test_slow_callback_does_not_block_polling_or_repeat_delivery(api):
    """
    Что тестирует:
        Независимость опроса от длительности пользовательского callback.
    Порядок действий:
        После прогрева отдаёт новую продажу; callback для неё не завершается,
        пока producer выполняет ещё несколько итераций с тем же снимком.
    Ожидаемый результат:
        Handler возвращается в реестр и продолжает опрос, а зависший callback
        запущен один раз и не получает ту же продажу повторно.
    Что предотвращает:
        Остановку всего бота одним медленным обработчиком пользователя и повторную
        доставку события, реакция на которое ещё выполняется.
    """
    func_api = AsyncMock(side_effect=snapshots(
        NS(sales=[]),
        NS(sales=[invoice(1)]),
    ))
    handler = OrderHandler(func_api, {}, api, SeenSales())
    started = []
    never = asyncio.Event()

    async def slow_callback(result):
        started.append(result.chat_id)
        await never.wait()

    handler.register(slow_callback, {})
    loop = EventLoop(0.001, {handler.HANDLER_TITLE: handler})
    listening = asyncio.create_task(loop.listen())
    try:
        await spin_until(lambda: started)
        polls = func_api.await_count
        await spin_until(lambda: func_api.await_count >= polls + 3)
    finally:
        await stop(listening)

    assert started == [1]


@async_test
async def test_bot_debug_option_delivers_unread_messages_from_start(api, monkeypatch):
    """
    Что тестирует:
        Передачу Bot(receive_unread_on_start=True) до ChatHandler через EventDispatcher.
    Порядок действий:
        Запускает бота, у которого при старте в чате уже есть непрочитанное сообщение.
    Ожидаемый результат:
        Сообщение доставляется один раз, несмотря на то что пришло до запуска.
    Что предотвращает:
        Недоступность режима отладки бизнес-логики на существующих непрочитанных сообщениях.
    """
    monkeypatch.setattr(dispatcher_module, "AsyncGClient", Mock())
    monkeypatch.setattr(dispatcher_module, "GgselApiMaster", Mock(return_value=api))
    monkeypatch.setattr(bot_module.ApiLimiter, "configure", Mock())
    bot = Bot("key", "token", delay=0.001, receive_unread_on_start=True)
    chats_api = api.api_v1.chats
    chats_api.list_chats.return_value = NS(items=[chat(1, last_message="old")])
    chats_api.list_messages.return_value = NS(messages=[message(4, "старое")])
    received = []

    @bot.subscribe.message()
    async def on_message(result):
        received.append(result.message)

    running = asyncio.create_task(bot.run())
    try:
        await spin_until(lambda: received and chats_api.list_chats.await_count >= 4)
    finally:
        await stop(running)

    assert received == ["старое"]


@async_test
async def test_subscription_added_during_iteration_does_not_start_second_poll(api):
    """
    Что тестирует:
        Повторную подписку на событие, пока его обработчик опрашивается (REVIEW #06).
    Порядок действий:
        Producer запускает update с незавершённым запросом; в это время реестр снова получает
        тот же handler, как это делает EventDispatcher._subscribe при новом декораторе.
    Ожидаемый результат:
        Пока итерация не завершена, второй запрос не отправляется; после ответа опрос продолжается.
    Что предотвращает:
        Параллельный опрос одного handler и гонку изменений его отметок.
    """
    release = asyncio.Event()

    async def slow_sales(**kwargs):
        await release.wait()
        return NS(sales=[])

    api.api_v1.orders.last_sales.side_effect = slow_sales
    handler = OrderHandler(api.api_v1.orders.last_sales, {"top": 25}, api, SeenSales())
    registry = {handler.HANDLER_TITLE: handler}
    loop = EventLoop(0.001, registry)
    listen = asyncio.create_task(loop.listen())
    try:
        await spin_until(lambda: api.api_v1.orders.last_sales.await_count == 1)
        registry[handler.HANDLER_TITLE] = handler
        for _ in range(20):
            await asyncio.sleep(0.001)
        assert api.api_v1.orders.last_sales.await_count == 1
        assert handler.is_running

        release.set()
        await spin_until(lambda: api.api_v1.orders.last_sales.await_count >= 2)
    finally:
        await stop(listen)


@async_test
async def test_callback_tasks_are_referenced_until_finished(api):
    """
    Что тестирует:
        Хранение ссылок на задачи callback-функций в Handler.
    Порядок действий:
        Уведомляет о событии callback, который ждёт сигнала, и проверяет набор фоновых задач.
    Ожидаемый результат:
        Пока callback выполняется, его задача есть в Handler._background_tasks; после — удалена.
    Что предотвращает:
        Сборку незавершённой задачи сборщиком мусора: event loop хранит лишь слабые ссылки.
    """
    handler = OrderHandler(api.api_v1.orders.last_sales, {}, api, SeenSales())
    started, release = asyncio.Event(), asyncio.Event()

    async def callback(_):
        started.set()
        await release.wait()

    handler.register(callback, {})
    handler._notify([NS(contains=lambda **_: True)])
    await started.wait()
    assert len(handler._background_tasks) == 1

    release.set()
    await spin_until(lambda: not handler._background_tasks)


@async_test
async def test_result_queue_tasks_are_referenced_until_finished():
    """
    Что тестирует:
        Хранение ссылок на задачи EventLoop._done_callback, ожидающие места в очереди результатов.
    Порядок действий:
        Заполняет очередь результатов, вызывает _done_callback и проверяет набор фоновых задач
        EventLoop; затем освобождает место в очереди.
    Ожидаемый результат:
        Пока результат ждёт места, задача есть в EventLoop._background_tasks; после передачи — удалена,
        а результат попал в очередь.
    Что предотвращает:
        Сборку незавершённой задачи сборщиком мусора и потерю результата опроса
        (тот же класс дефекта, что исправлен в Handler._spawn).
    """
    loop = EventLoop(0.01, {})
    loop._result_task_queue = asyncio.Queue(maxsize=1)
    loop._result_task_queue.put_nowait("busy")
    task = asyncio.create_task(asyncio.sleep(0))
    await task

    loop._done_callback(task, Mock())
    await asyncio.sleep(0)
    assert len(loop._background_tasks) == 1

    assert loop._result_task_queue.get_nowait() == "busy"
    await spin_until(lambda: not loop._background_tasks)
    assert loop._result_task_queue.get_nowait()[0] is task


@async_test
async def test_cancelled_dispatch_restores_seen_events(api):
    """
    Что тестирует:
        Откат отметок при отмене незавершённого dispatch (REVIEW #05).
    Порядок действий:
        Прогревает OrderHandler, затем отменяет dispatch, который успел записать маркер новой продажи.
    Ожидаемый результат:
        CancelledError распространяется, отметки возвращаются к состоянию последней успешной итерации.
    Что предотвращает:
        Потерю события: маркер необработанной продажи остался бы в отметках и подавил бы её навсегда.
    """
    handler = OrderHandler(api.api_v1.orders.last_sales, {}, api, SeenSales())
    await handler._dispatch_safely(NS(sales=[invoice(1)]))
    blocked = asyncio.Event()

    async def blocking_dispatch(result):
        handler._seen.add(2, "new")
        await blocked.wait()

    handler._dispatch = blocking_dispatch
    task = asyncio.create_task(handler._dispatch_safely(NS(sales=[])))
    await spin_until(lambda: handler._seen.has_key(2))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert handler._seen._state == {1: "first"}


def test_order_cache_evicts_oldest_sales_over_limit():
    """
    Что тестирует:
        Ограничение размера SeenSales (REVIEW #20).
    Порядок действий:
        Добавляет в отметки с лимитом 2 три продажи, повторно обновляя первую.
    Ожидаемый результат:
        Вытесняется давно не обновлявшаяся продажа, свежие маркеры сохраняются.
    Что предотвращает:
        Неограниченный рост памяти долго работающего бота.
    """
    seen = SeenSales(max_size=2)
    seen.add(1, "a")
    seen.add(2, "b")
    seen.add(1, "a")
    seen.add(3, "c")

    assert seen._state == {1: "a", 3: "c"}
