"""
Ленивые контексты результатов событий и общий кэш контекстов Bot (ggselflow/api/contexts.py).
"""
import asyncio
import gc
from dataclasses import replace
import warnings
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import httpx
import pytest

from ggselflow.api.contexts import ContextCache, ContextName, response_data
from ggselflow.exceptions import ExternalServiceException, ValidationException
from ggselflow.handlers.seen_events import SeenChats, SeenSales
from ggselflow.handlers.chat_handler import ChatHandler
from ggselflow.handlers.order_handler import OrderHandler
from ggselflow.models import MessageHandlerResult, OrderHandlerResult
from ggselflow.models.api import ChatData, ChatHistoryData, MessageData, OrderData
from ggselflow.models.handler.contexts import CHAT_HISTORY_CONTEXT, ORDER_CONTEXT, PRODUCT_CONTEXT, UNIQUE_CODE_CONTEXT
from tests.helpers import api_mock, async_test, chat, invoice, message, spin_until

PRODUCT = {"id": 7, "name": "Product", "price": 100, "num_in_stock": 3, "statistics": {"sales": 5}}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def order_result(api, cache=None, invoice_id=1):
    result = OrderHandlerResult(result_api=invoice(invoice_id))
    result.bind(api, cache)
    return result


@async_test
async def test_shared_cache_runs_one_request_for_concurrent_and_repeated_access():
    """
    Что тестирует:
        Дедупликацию запросов общего ContextCache.
    Порядок действий:
        Три результата одного заказа обнаружены в один момент (часы кэша стоят): два одновременно
        обращаются к order_ctx, третий — после завершения запроса.
    Ожидаемый результат:
        order_info вызывается один раз, все результаты получают одинаковые данные.
    Что предотвращает:
        Лишние запросы (и 429) при нескольких сообщениях одного заказа за итерацию.
    """
    api = api_mock()
    release = asyncio.Event()

    async def order_info(**kwargs):
        await release.wait()
        return NS(content={"content_id": 1, "name": "code"})

    api.api_v1.orders.order_info.side_effect = order_info
    cache = ContextCache(clock=Clock())
    first, second = order_result(api, cache), order_result(api, cache)

    pending = asyncio.gather(first.order_ctx, second.order_ctx)
    await asyncio.sleep(0)
    release.set()
    orders = await pending
    third = await order_result(api, cache).order_ctx

    assert [order.name for order in (*orders, third)] == ["code"] * 3
    api.api_v1.orders.order_info.assert_awaited_once_with(invoice_id=1)


@async_test
async def test_shared_cache_expires_and_does_not_keep_errors():
    """
    Что тестирует:
        TTL записей ContextCache и отсутствие кэширования ошибок.
    Порядок действий:
        Первый запрос падает, второй успешен; затем время сдвигается за TTL контекста.
    Ожидаемый результат:
        Ошибка не кэшируется, свежая запись переиспользуется, устаревшая загружается заново.
    Что предотвращает:
        «Отравление» кэша временным сбоем и бессрочно устаревшие данные заказа.
    """
    api = api_mock()
    api.api_v1.orders.order_info.side_effect = [
        httpx.ConnectError("offline"),
        NS(content={"content_id": 1}),
        NS(content={"content_id": 2}),
    ]
    clock = Clock()
    cache = ContextCache(clock=clock)

    with pytest.raises(ExternalServiceException):
        await cache.get(ORDER_CONTEXT, api, 1)
    assert (await cache.get(ORDER_CONTEXT, api, 1)).content_id == 1
    clock.now = ORDER_CONTEXT.ttl - 1
    assert (await cache.get(ORDER_CONTEXT, api, 1)).content_id == 1
    clock.now = ORDER_CONTEXT.ttl + 1
    assert (await cache.get(ORDER_CONTEXT, api, 1)).content_id == 2


@async_test
async def test_shared_cache_limits_size_and_invalidates_by_name_and_key():
    """
    Что тестирует:
        Ограничение размера и выборочный сброс ContextCache.
    Порядок действий:
        Загружает три заказа в кэш на две записи каждого контекста, затем товар, затем сбрасывает
        записи по имени и ключу и по одному имени.
    Ожидаемый результат:
        Вытесняется самый старый заказ, товар заказы не вытесняет; invalidate удаляет только указанные записи.
    Что предотвращает:
        Неограниченный рост памяти и сброс чужих записей.
    """
    api = api_mock()
    api.api_v1.orders.order_info.side_effect = lambda invoice_id: NS(content={"content_id": invoice_id})
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    cache = ContextCache(max_size=2)

    for invoice_id in (1, 2, 3):
        await cache.get(ORDER_CONTEXT, api, invoice_id)
    assert cache.keys() == {(ContextName.ORDER, 2), (ContextName.ORDER, 3)}

    await cache.get(PRODUCT_CONTEXT, api, 7)
    cache.invalidate(ContextName.ORDER, 3)
    assert cache.keys() == {(ContextName.ORDER, 2), (ContextName.PRODUCT, 7)}
    cache.invalidate(ContextName.ORDER)
    assert cache.keys() == {(ContextName.PRODUCT, 7)}
    cache.invalidate()
    assert len(cache) == 0

    # Сброс другого контекста не отвязывает идущий запрос заказа
    pending = asyncio.create_task(cache.get(ORDER_CONTEXT, api, 5))
    await asyncio.sleep(0)
    cache.invalidate(ContextName.PRODUCT)
    assert (await pending).content_id == 5
    assert cache.keys() == {(ContextName.ORDER, 5)}


@async_test
async def test_cancelled_waiter_does_not_cancel_shared_request():
    """
    Что тестирует:
        Отмену одного из ожидающих общего запроса.
    Порядок действий:
        Два обращения ждут один order_info; первое отменяется, затем запрос завершается ошибкой.
    Ожидаемый результат:
        Второе обращение получает ошибку запроса, а не CancelledError; запрос удалён из ожидающих.
    Что предотвращает:
        Отмену запроса, который ждут другие callback-и, и «Task exception was never retrieved».
    """
    api = api_mock()
    release = asyncio.Event()

    async def order_info(**kwargs):
        await release.wait()
        raise httpx.ConnectError("offline")

    api.api_v1.orders.order_info.side_effect = order_info
    cache = ContextCache()
    first = asyncio.create_task(cache.get(ORDER_CONTEXT, api, 1))
    second = asyncio.create_task(cache.get(ORDER_CONTEXT, api, 1))
    await asyncio.sleep(0)
    first.cancel()
    release.set()

    with pytest.raises(ExternalServiceException):
        await second
    with pytest.raises(asyncio.CancelledError):
        await first
    assert not cache._pending


@async_test
async def test_product_and_chat_history_contexts_for_both_result_types():
    """
    Что тестирует:
        Новые ленивые контексты product_ctx и chat_history_ctx.
    Порядок действий:
        Результат заказа и результат сообщения запрашивают товар и историю чата.
    Ожидаемый результат:
        product_info вызывается с ID товара (из продажи или чата), list_messages — с ID заказа и count=100;
        модели разобраны и привязаны к API.
    Что предотвращает:
        Ошибки сопоставления ключей контекстов для разных типов событий.
    """
    api = api_mock()
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    api.api_v1.chats.list_messages.return_value = NS(messages=[message(2, "b"), message(1, "a")])
    order = order_result(api)
    chat_message = MessageHandlerResult(
        chat=ChatData.model_validate(chat(5)),
        result_api=MessageData.model_validate(message()),
    )
    chat_message.bind(api)

    product = await order.product_ctx
    history = await chat_message.chat_history_ctx
    await chat_message.product_ctx

    assert (product.id, product.price, product.num_in_stock, product.statistics.sales) == (7, 100, 3, 5)
    assert product.api is api
    assert isinstance(history, ChatHistoryData)
    assert history.last_message.message == "b"
    assert [item.id for item in history.buyer_messages] == [2, 1]
    api.api_v1.products.product_info.assert_awaited_with(product_id=7)
    assert api.api_v1.products.product_info.await_count == 2
    api.api_v1.chats.list_messages.assert_awaited_once_with(id_i=5, count=100)


@async_test
async def test_invalidate_and_prefetch():
    """
    Что тестирует:
        Явное обновление контекстов (invalidate) и параллельную загрузку (prefetch).
    Порядок действий:
        prefetch загружает заказ и товар, invalidate("order") сбрасывает заказ, invalidate() — всё.
    Ожидаемый результат:
        Сброшенный контекст загружается заново, несброшенный берётся из памяти результата.
    Что предотвращает:
        Невозможность получить актуальный статус заказа в долгоживущем callback.
    """
    api = api_mock()
    api.api_v1.orders.order_info.side_effect = [NS(content={"content_id": 1}), NS(content={"content_id": 2})]
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    cache = ContextCache()
    result = order_result(api, cache)

    await result.prefetch(ContextName.ORDER, "product")
    result.invalidate("order")
    order = await result.order_ctx
    await result.product_ctx
    result.invalidate()

    assert order.content_id == 2
    assert api.api_v1.orders.order_info.await_count == 2
    assert api.api_v1.products.product_info.await_count == 1
    assert not result._contexts and len(cache) == 0


@async_test
async def test_order_handler_binds_results_to_bot_context_cache():
    """
    Что тестирует:
        Привязку результатов обработчика к общему кэшу контекстов.
    Порядок действий:
        Прогретый OrderHandler получает две новые продажи одного товара; callback запрашивает product_ctx.
    Ожидаемый результат:
        product_info выполняется один раз на обе продажи, обе получают один объект.
    Что предотвращает:
        Повторные одинаковые запросы данных товара для каждой продажи.
    """
    api = api_mock()
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    handler = OrderHandler(AsyncMock(), {}, api, SeenSales(), context_cache=ContextCache())
    products = []

    async def callback(result):
        products.append(await result.product_ctx)

    handler.register(callback, {})
    await handler._dispatch_safely(NS(sales=[]))
    await handler._dispatch_safely(NS(sales=[invoice(1), invoice(2)]))
    while len(products) < 2:
        await asyncio.sleep(0)

    assert products[0] is products[1]
    api.api_v1.products.product_info.assert_awaited_once_with(product_id=7)


def test_models_expose_unique_code_feedback_type_and_response_data():
    """
    Что тестирует:
        Совместимые поля моделей и разбор ответов ggsel_py.
    Порядок действий:
        Разбирает заказ с feedback_type, сообщение без is_img и объект-ответ.
    Ожидаемый результат:
        unique_code берётся из name, positive заполняется из feedback_type, is_img допускает null,
        response_data превращает объект ответа в словарь.
    Что предотвращает:
        REVIEW #08/#09: потерю типа отзыва и ошибку валидации сообщения с is_img=null.
    """
    order = OrderData.model_validate({
        "content_id": 1, "name": "CODE",
        "feedback": {"feedback": "ok", "feedback_type": "positive"},
    })
    negative = OrderData.model_validate({"content_id": 1, "feedback": {"feedback_type": "negative"}})
    explicit = OrderData.model_validate({"content_id": 1, "feedback": {"feedback_type": "positive", "positive": False}})
    seller_message = MessageData.model_validate(dict(message(), buyer=0, is_img=None))

    assert order.unique_code == "CODE"
    assert order.feedback.positive is True
    assert negative.feedback.positive is False
    assert explicit.feedback.positive is False
    assert seller_message.is_img is None and not seller_message.from_buyer
    assert response_data(NS(product=NS(id=1)), "product") == {"id": 1}
    assert response_data({"id": 1}, "content") == {"id": 1}


@async_test
async def test_context_loaded_before_event_is_not_reused_for_it():
    """
    Что тестирует:
        Правило «данные не старше события» (not_before) для контекста с fresh_per_event (история чата).
    Порядок действий:
        Событие момента 0 начинает долгий запрос истории; в момент 1 событие с not_before=1 обращается
        к той же истории, затем первый запрос завершается; после этого обращаются без not_before
        и с прежним not_before=0.
    Ожидаемый результат:
        Второе событие не присоединяется к начатому раньше запросу и получает новые данные;
        завершившийся позже старый запрос не перезаписывает кэш; обращения без not_before и с более
        ранним моментом берут свежую запись без новых запросов.
    Что предотвращает:
        Историю чата, загруженную до появления сообщения, в callback этого сообщения.
    """
    api = api_mock()
    release = asyncio.Event()
    responses = iter([[message(1)], [message(1), message(2)]])

    async def list_messages(**kwargs):
        messages = next(responses)
        if len(messages) == 1:
            await release.wait()
        return NS(messages=messages)

    api.api_v1.chats.list_messages.side_effect = list_messages
    clock = Clock()
    cache = ContextCache(clock=clock)

    def ids(history):
        return [item.id for item in history.messages]

    early = asyncio.create_task(cache.get(CHAT_HISTORY_CONTEXT, api, 1, not_before=0))
    await asyncio.sleep(0)
    clock.now = 1
    late = await cache.get(CHAT_HISTORY_CONTEXT, api, 1, not_before=1)
    release.set()

    assert ids(await early) == [1]
    assert ids(late) == [1, 2]
    assert ids(await cache.get(CHAT_HISTORY_CONTEXT, api, 1)) == [1, 2]
    assert ids(await cache.get(CHAT_HISTORY_CONTEXT, api, 1, not_before=0)) == [1, 2]
    assert api.api_v1.chats.list_messages.await_count == 2
    assert not cache._pending


@async_test
async def test_stable_contexts_ignore_event_time_and_follow_their_ttl():
    """
    Что тестирует:
        Переиспользование order_ctx, product_ctx и unique_code_ctx событиями следующих опросов.
    Порядок действий:
        Событие момента 0 загружает заказ, товар и уникальный код; затем события моментов 10, 119 и 121
        (not_before равен моменту события) снова обращаются к ним; в конце время уходит далеко вперёд.
    Ожидаемый результат:
        До истечения TTL заказа (120 с) повторных запросов нет; после — один новый order_info;
        товар перезапрашивается после 300 с, уникальный код не перезапрашивается никогда.
    Что предотвращает:
        Повторные запросы неизменных данных на каждом опросе (прежнее правило not_before для всех).
    """
    api = api_mock()
    api.api_v1.orders.order_info.return_value = NS(content={"content_id": 1})
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    api.api_v1.orders.check_unique_code.return_value = NS(content={"inv": 1})
    clock = Clock()
    cache = ContextCache(clock=clock)

    async def load_all():
        now = cache.now()
        await cache.get(ORDER_CONTEXT, api, 1, not_before=now)
        await cache.get(PRODUCT_CONTEXT, api, 7, not_before=now)
        await cache.get(UNIQUE_CODE_CONTEXT, api, "CODE", not_before=now)

    for clock.now in (0, 10, 119):
        await load_all()
    assert api.api_v1.orders.order_info.await_count == 1
    clock.now = 121
    await load_all()
    assert api.api_v1.orders.order_info.await_count == 2
    assert api.api_v1.products.product_info.await_count == 1

    clock.now = 10 ** 6
    await load_all()
    assert api.api_v1.products.product_info.await_count == 2
    api.api_v1.orders.check_unique_code.assert_awaited_once_with(unique_code="CODE")


@async_test
async def test_cache_evicts_least_recently_used_entry_per_context():
    """
    Что тестирует:
        Вытеснение при переполнении: LRU внутри сегмента контекста и независимость сегментов.
    Порядок действий:
        Лимит заказов — 2 (max_entries): загружает заказы 1 и 2 и товар, снова читает заказ 1,
        загружает заказ 3, затем ещё 100 заказов.
    Ожидаемый результат:
        Вытесняется заказ 2 (давно не использованный), а не 1 (раньше записанный); поток заказов
        не вытесняет товар; количество записей заказов не превышает лимит.
    Что предотвращает:
        Вытеснение часто нужного товара лавиной разовых заказов и потерю горячих записей.
    """
    api = api_mock()
    api.api_v1.orders.order_info.side_effect = lambda invoice_id: NS(content={"content_id": invoice_id})
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    order_context = replace(ORDER_CONTEXT, max_entries=2)
    cache = ContextCache()

    await cache.get(order_context, api, 1)
    await cache.get(order_context, api, 2)
    await cache.get(PRODUCT_CONTEXT, api, 7)
    await cache.get(order_context, api, 1)
    await cache.get(order_context, api, 3)
    assert cache.keys() == {(ContextName.ORDER, 1), (ContextName.ORDER, 3), (ContextName.PRODUCT, 7)}

    for invoice_id in range(100, 200):
        await cache.get(order_context, api, invoice_id)
    assert (ContextName.PRODUCT, 7) in cache.keys()
    assert len(cache) == 3
    api.api_v1.products.product_info.assert_awaited_once()


@async_test
async def test_expired_entries_are_removed_on_write_without_access():
    """
    Что тестирует:
        Вытеснение по времени независимо от переполнения и от обращения к ключу.
    Порядок действий:
        Загружает заказы 1 и 2, сдвигает время за TTL заказа и загружает заказ 3, не обращаясь к 1 и 2.
    Ожидаемый результат:
        Записи 1 и 2 удалены при записи 3, хотя кэш не переполнен; записи без срока остаются.
    Что предотвращает:
        Хранение устаревших записей до переполнения кэша, если к ним больше не обращаются.
    """
    api = api_mock()
    api.api_v1.orders.order_info.side_effect = lambda invoice_id: NS(content={"content_id": invoice_id})
    api.api_v1.orders.check_unique_code.return_value = NS(content={"inv": 1})
    clock = Clock()
    cache = ContextCache(clock=clock)

    await cache.get(ORDER_CONTEXT, api, 1)
    await cache.get(UNIQUE_CODE_CONTEXT, api, "CODE")
    clock.now = 60
    await cache.get(ORDER_CONTEXT, api, 2)
    clock.now = ORDER_CONTEXT.ttl + 1
    await cache.get(ORDER_CONTEXT, api, 3)

    assert cache.keys() == {(ContextName.ORDER, 2), (ContextName.ORDER, 3), (ContextName.UNIQUE_CODE, "CODE")}


@async_test
async def test_chat_history_of_later_message_contains_that_message():
    """
    Что тестирует:
        chat_history_ctx для второго, более позднего сообщения чата в пределах TTL истории.
    Порядок действий:
        ChatHandler с общим кэшем (часы теста) доставляет сообщение 1, callback загружает историю;
        через 4 с (интервал опроса меньше TTL 5 с) приходит сообщение 2, callback снова читает историю.
    Ожидаемый результат:
        История второго события содержит сообщение 2; list_messages(count=100) выполнен дважды.
    Что предотвращает:
        Историю, загруженную обработчиком предыдущего сообщения, без самого нового сообщения.
    """
    api = api_mock()
    server_messages = []

    async def list_messages(id_i, newer=False, count=None):
        return NS(messages=list(server_messages))

    api.api_v1.chats.list_messages.side_effect = list_messages
    clock = Clock()
    handler = ChatHandler(AsyncMock(), {}, api, SeenChats(), context_cache=ContextCache(clock=clock))
    histories = []

    async def callback(result):
        histories.append([item.id for item in (await result.chat_history_ctx).messages])

    handler.register(callback)
    await handler._dispatch_safely(NS(items=[]))

    clock.now = 1
    server_messages.append(message(1, "a"))
    await handler._dispatch_safely(NS(items=[chat(1, last_message="a")]))
    await spin_until(lambda: len(histories) == 1)

    clock.now = 5
    server_messages.append(message(2, "b"))
    await handler._dispatch_safely(NS(items=[chat(1, last_message="b")]))
    await spin_until(lambda: len(histories) == 2)

    assert histories == [[1], [1, 2]]
    history_calls = [call for call in api.api_v1.chats.list_messages.await_args_list if "count" in call.kwargs]
    assert len(history_calls) == 2


@async_test
async def test_events_of_one_iteration_share_context_requests():
    """
    Что тестирует:
        Дедупликацию запросов контекстов для событий одной итерации опроса при правиле not_before.
    Порядок действий:
        За один опрос приходят 5 сообщений чата заказа 1 и (позже, после паузы запроса) сообщение
        чата заказа 2 того же товара; каждый callback читает order_ctx и product_ctx. Часы реальные.
    Ожидаемый результат:
        order_info — по одному запросу на заказ, product_info — один запрос на все 6 событий.
    Что предотвращает:
        Лишние запросы (и 429) из-за того, что события одной итерации привязаны в разные моменты.
    """
    api = api_mock()

    async def list_messages(id_i, newer=False):
        if id_i == 2:
            # Чат 2 разбирается после того, как callback-и чата 1 начали загрузку контекстов
            await asyncio.sleep(0.01)
            return NS(messages=[message(10)])
        return NS(messages=[message(message_id) for message_id in range(1, 6)])

    api.api_v1.chats.list_messages.side_effect = list_messages
    api.api_v1.orders.order_info.side_effect = lambda invoice_id: NS(content={"content_id": invoice_id})
    api.api_v1.products.product_info.return_value = NS(product=PRODUCT)
    handler = ChatHandler(AsyncMock(), {}, api, SeenChats(), context_cache=ContextCache())
    seen = []

    async def callback(result):
        seen.append(((await result.order_ctx).content_id, (await result.product_ctx).id))

    handler.register(callback)
    await handler._dispatch_safely(NS(items=[]))
    await handler._dispatch_safely(NS(items=[chat(1, last_message="a"), chat(2, last_message="b")]))
    await spin_until(lambda: len(seen) == 6)

    assert sorted(seen) == [(1, 7)] * 5 + [(2, 7)]
    assert sorted(call.kwargs["invoice_id"] for call in api.api_v1.orders.order_info.await_args_list) == [1, 2]
    api.api_v1.products.product_info.assert_awaited_once_with(product_id=7)


@async_test
async def test_invalidate_detaches_request_in_progress():
    """
    Что тестирует:
        ContextCache.invalidate во время выполняющегося запроса.
    Порядок действий:
        Запрос заказа снимает состояние «сервера» в начале и засыпает; во время него состояние меняется
        и вызывается invalidate; затем новое обращение и завершение старого запроса.
    Ожидаемый результат:
        Ожидавший старый запрос получает его (старые) данные; новое обращение выполняет новый запрос
        и получает новые данные; в кэше остаются новые данные, старый запрос их не перезаписывает.
    Что предотвращает:
        Данные до сброса после invalidate: присоединение к старому запросу и его запись в кэш.
    """
    api = api_mock()
    state = {"content_id": 1}
    started, release = asyncio.Event(), asyncio.Event()

    async def order_info(**kwargs):
        snapshot = dict(state)
        if snapshot["content_id"] == 1:
            started.set()
            await release.wait()
        return NS(content=snapshot)

    api.api_v1.orders.order_info.side_effect = order_info
    cache = ContextCache()

    stale = asyncio.create_task(cache.get(ORDER_CONTEXT, api, 1))
    await started.wait()
    state["content_id"] = 2
    cache.invalidate(ContextName.ORDER, 1)

    fresh = asyncio.create_task(cache.get(ORDER_CONTEXT, api, 1))
    await asyncio.sleep(0)
    release.set()

    assert (await stale).content_id == 1
    assert (await fresh).content_id == 2
    assert (await cache.get(ORDER_CONTEXT, api, 1)).content_id == 2
    assert api.api_v1.orders.order_info.await_count == 2
    assert not cache._pending


@async_test
async def test_unknown_context_name_raises_validation_exception():
    """
    Что тестирует:
        HandlerResult.invalidate и prefetch с неизвестным именем контекста.
    Порядок действий:
        Вызывает invalidate("x") и prefetch("order", "x") у результата заказа, перехватывая предупреждения.
    Ожидаемый результат:
        ValidationException с кодом VALIDATION_ERROR (не сырой ValueError); запросы не выполняются,
        брошенных корутин известных контекстов нет.
    Что предотвращает:
        Исключение неожиданного типа и RuntimeWarning при опечатке в имени контекста.
    """
    api = api_mock()
    result = order_result(api, ContextCache())

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(ValidationException) as invalidated:
            result.invalidate("x")
        with pytest.raises(ValidationException) as prefetched:
            await result.prefetch("order", "x")
        gc.collect()

    assert invalidated.value.code == prefetched.value.code == "VALIDATION_ERROR"
    api.api_v1.orders.order_info.assert_not_awaited()
    assert not [warning for warning in caught if "never awaited" in str(warning.message)]
