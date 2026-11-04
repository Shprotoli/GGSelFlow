"""
Живые сценарии ggselflow на реальном GGSel API (только чтение).

Проверяется то, что не видно на моках: модели ggselflow принимают настоящие ответы GGSel,
а первая итерация обработчиков проходит без ошибок.
"""
import asyncio
import logging
from datetime import datetime
from contextlib import asynccontextmanager
from functools import wraps

import pytest
from pydantic import ValidationError

from ggsel_py.schemas.v1.chats_object import ChatsObject
from ggsel_py.schemas.v1.last_sales_object import LastSalesObject
from ggsel_py.schemas.v1.messages_object import MessagesObject

from ggselflow import Bot, Date, F
from ggselflow.models import OrderHandlerResult
from ggselflow.api.contexts import ContextName
from ggselflow.models.api import (
    ChatData,
    ChatHistoryData,
    InvoiceData,
    MessageData,
    OrderData,
    ProductInfoData,
    UniqueCodeData,
)
from ggselflow.api.calls import call_ggsel_api
from tests.live.conftest import last_sale

pytestmark = pytest.mark.live


def order_result(order_id: int, product_id: int) -> OrderHandlerResult:
    """Результат заказа только с ID заказа и товара: остальное подгружают контексты."""
    return OrderHandlerResult(result_api=InvoiceData(
        invoice_id=order_id,
        date="",
        product=dict(id=product_id, name="", price_rub=0, price_usd=0, price_eur=0),
    ))


def live_test(func):
    """Запускает корутину теста в своём event loop с ограничением по времени."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        async def bounded():
            async with asyncio.timeout(60):
                return await func(*args, **kwargs)
        return asyncio.run(bounded())
    return wrapper


@asynccontextmanager
async def live_bot(api_key: str, token: str, **options):
    """Bot с настоящим клиентом; соединения закрываются после теста. `options` передаются в Bot."""
    bot = Bot(api_key=api_key, token=token, **options)
    try:
        yield bot
    finally:
        await bot.subscribe.api.client._httpx_client.aclose()


@live_test
async def test_chat_handler_first_iteration(api_key, token):
    """
    Что тестирует:
        Первую итерацию ChatHandler на реальном списке непрочитанных чатов.
    Ожидаемый результат:
        list_chats разбирается в ChatsObject, обработчик прогрет без ошибок и отметил ровно те чаты,
        которые разбираются в ChatData. API присылает и чаты с id_i/email/product = null:
        они пропускаются и не мешают остальным.
    """
    async with live_bot(api_key, token) as bot:
        handler = bot.subscribe._chat_handler

        result = await handler._update()
        assert isinstance(result, ChatsObject)
        valid_ids = set()
        for chat in result.items:
            try:
                valid_ids.add(ChatData.model_validate(chat).id_i)
            except ValidationError:
                pass

        await handler._dispatch_safely(result)
        assert handler.is_warmed_up
        assert set(handler._seen._state) == valid_ids


@live_test
async def test_order_handler_first_iteration(api_key, token):
    """
    Что тестирует:
        Первую итерацию OrderHandler на реальных последних продажах (last_sales, top=25).
    Ожидаемый результат:
        Ответ разбирается в LastSalesObject, каждая продажа — в InvoiceData, обработчик прогрет без ошибок.
    """
    async with live_bot(api_key, token) as bot:
        handler = bot.subscribe._order_handler

        result = await handler._update()
        assert isinstance(result, LastSalesObject)
        for sale in result.sales:
            InvoiceData.model_validate(sale)

        await handler._dispatch_safely(result)
        assert handler.is_warmed_up


@live_test
async def test_messages_of_order_match_message_data(api_key, token):
    """
    Что тестирует:
        Сообщения чата последнего заказа продавца в том виде, в котором их запрашивает ChatHandler.
    Ожидаемый результат:
        Каждое сообщение разбирается в MessageData.
    """
    async with live_bot(api_key, token) as bot:
        sale = await last_sale(bot)
        result = await call_ggsel_api(
            "list_messages",
            bot.subscribe.api.api_v1.chats.list_messages(id_i=sale.invoice_id, count=20),
        )

        assert isinstance(result, MessagesObject)
        for message in result.messages:
            MessageData.model_validate(message)


@live_test
async def test_order_contexts(api_key, token, unique_code):
    """
    Что тестирует:
        Ленивые контексты результата заказа: invoice_ctx, order_ctx и unique_code_ctx.
    Порядок действий:
        Заказ и товар берутся из проверки уникального кода из .env.test; результат строится
        для этого заказа и загружает контексты через реальный API бота.
    Ожидаемый результат:
        order_ctx — тот же товар, unique_code_ctx — тот же заказ и товар.
    """
    async with live_bot(api_key, token) as bot:
        checked = await bot.ggsel.orders.check_code(unique_code)
        assert checked.inv and checked.id_goods, "уникальный код из .env.test не найден у продавца"
        order_id, product_id = checked.inv, checked.id_goods

        result = order_result(order_id, product_id)
        result.bind_api(bot.subscribe.api)

        assert (await result.invoice_ctx).invoice_id == order_id

        order = await result.order_ctx
        assert isinstance(order, OrderData)
        assert order.item_id == product_id

        code = await result.unique_code_ctx
        assert isinstance(code, UniqueCodeData)
        assert code.inv == order_id
        assert code.id_goods == product_id


@live_test
async def test_extended_contexts_and_shared_cache(api_key, token):
    """
    Что тестирует:
        Новые ленивые контексты product_ctx и chat_history_ctx и общий кэш контекстов Bot
        на реальном API (только GET-запросы: order_info, product_info, list_messages).
    Порядок действий:
        Два результата последнего заказа продавца привязываются к одному ContextCache,
        одновременно загружают order_ctx, затем prefetch загружает товар и историю чата.
    Ожидаемый результат:
        Оба результата получают один и тот же объект заказа (запрос выполнен один раз),
        товар совпадает с товаром заказа, история чата разбирается в ChatHistoryData.
    """
    async with live_bot(api_key, token) as bot:
        sale = await last_sale(bot)
        cache = bot.subscribe.context_cache
        results = []
        for _ in range(2):
            result = order_result(sale.invoice_id, sale.product.id)
            result.bind(bot.subscribe.api, cache)
            results.append(result)

        first, second = await asyncio.gather(results[0].order_ctx, results[1].order_ctx)
        assert first is second

        await results[0].prefetch(ContextName.PRODUCT, ContextName.CHAT_HISTORY)
        product = await results[0].product_ctx
        history = await results[0].chat_history_ctx

        assert isinstance(product, ProductInfoData)
        assert product.id == sale.product.id
        assert isinstance(history, ChatHistoryData)
        assert all(isinstance(message, MessageData) for message in history.messages)


@live_test
async def test_field_filters_on_real_sales(api_key, token):
    """
    Что тестирует:
        Фильтры F на реальных продажах (только чтение: last_sales).
    Порядок действий:
        Последние продажи превращаются в OrderHandlerResult; к ним применяются фильтры по товару и дате.
    Ожидаемый результат:
        Фильтр по ID товара совпадает ровно с продажами этого товара, фильтр по дате с Date
        совпадает со всеми продажами не позже текущего момента, противоречивое условие — ни с одной.
    """
    async with live_bot(api_key, token) as bot:
        sales = await bot.subscribe._order_handler._update()
        results = [OrderHandlerResult(result_api=InvoiceData.model_validate(sale)) for sale in sales.sales]
        if not results:
            pytest.skip("у продавца нет продаж")

        product_id = results[0].product_id
        by_product = F.product.id == product_id
        not_in_future = F.date == Date.le(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        assert [result.chat_id for result in results if by_product(result)] == [
            result.chat_id for result in results if result.result_api.product.id == product_id
        ]
        assert all(not_in_future(result) for result in results)
        assert not any((by_product & ~by_product)(result) for result in results)


@live_test
async def test_bot_main_loop_runs_two_iterations_without_errors(api_key, token, caplog, monkeypatch):
    """
    Что тестирует:
        Сквозной основной цикл Bot.run на реальном API (только чтение: list_chats, list_messages,
        last_sales): подписки message и order, producer, worker, dispatch.
    Порядок действий:
        Bot с интервалом опроса 2 с подписывает callback-и, которые только фиксируют вызов;
        отправка сообщений подменена запретом. bot.run() работает в задаче, пока оба обработчика
        не прогреются, и ещё около одной итерации; затем задача отменяется.
    Ожидаемый результат:
        Оба обработчика прогреты, в логах нет записей уровня ERROR, callback-и не вызывались
        на первой (прогревающей) итерации, ни одного сообщения не отправлено.
    """
    delay = 2
    caplog.set_level(logging.INFO)

    async with live_bot(api_key, token, delay=delay) as bot:
        chat_handler, order_handler = bot.subscribe._chat_handler, bot.subscribe._order_handler
        sent = []

        def forbid_send(*args, **kwargs):
            sent.append(args)
            raise AssertionError("живой тест не должен отправлять сообщения")

        monkeypatch.setattr(bot.subscribe.api.api_v1.chats, "create_message_without_file", forbid_send)
        # Номер завершённых итераций обработчика в момент вызова callback: 0 — первая итерация
        calls = []

        @bot.subscribe.message()
        async def on_message(result):
            calls.append(("message", chat_handler._success_iteration))

        @bot.subscribe.order()
        async def on_order(result):
            calls.append(("order", order_handler._success_iteration))

        run = asyncio.create_task(bot.run())
        try:
            while not (chat_handler.is_warmed_up and order_handler.is_warmed_up):
                assert not run.done(), "bot.run() завершился раньше прогрева"
                await asyncio.sleep(0.1)
            # Ещё одна итерация опроса после прогрева
            await asyncio.sleep(delay * 1.5)
            assert not run.done()
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            pending = [*chat_handler._background_tasks, *order_handler._background_tasks]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

        assert chat_handler.is_warmed_up and order_handler.is_warmed_up
        assert [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR] == []
        assert all(iteration >= 1 for _, iteration in calls), calls
        assert sent == []
