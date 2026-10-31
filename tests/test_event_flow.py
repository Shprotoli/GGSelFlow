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
from ggselflow.handlers.cache import OrderCache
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
        Лавину параллельных запросов при медленном API и гонки за общий кэш обработчика,
        из-за которых одно событие может быть доставлено дважды.
    """
    release = asyncio.Event()

    async def slow_sales(**kwargs):
        await release.wait()
        return NS(sales=[])

    func_api = AsyncMock(side_effect=slow_sales)
    handler = OrderHandler(func_api, {}, api, OrderCache())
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
    handler = OrderHandler(func_api, {}, api, OrderCache())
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
