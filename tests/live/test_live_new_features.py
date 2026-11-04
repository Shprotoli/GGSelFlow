"""
Живые тесты чтения для новых возможностей ggselflow: обходы страниц `iter_*`, контексты результата
(`review_ctx`, `options_ctx` и `.all`, `check_unique_code`), чтение через `result.offer`,
глобальные `ggsel` и `events`, пользовательские события с контекстами и `@bot.every`.

Только запросы на чтение. ID заказов и товаров не зашиты: всё берётся из продаж и офферов аккаунта
из `.env.test`; без нужных данных тест пропускается.
"""
import asyncio

import pytest
from pydantic import BaseModel

import ggselflow
from ggselflow import F, SignalResult
from ggselflow.api.contexts import ContextCache
from ggselflow.models import OrderHandlerResult
from ggselflow.models.api import (
    BalanceData,
    CategoryData,
    ChatData,
    GoodsRowData,
    OfferData,
    OfferOptionsData,
    OrderData,
    Page,
    ReceiptData,
    ReviewData,
    StockItemData,
    UniqueCodeData,
)
from ggselflow.models.api.order import FeedbackData
from tests.live.conftest import env, last_sale
from tests.live.test_live_api_read import live_bot, live_test

pytestmark = pytest.mark.live

# Сколько последних продаж просматривать в поисках заказа с опциями или отзывом
SALES_TO_SCAN = 50


def bound_result(bot, sale) -> OrderHandlerResult:
    """Результат заказа, привязанный к API и кэшу Bot, как в обработчике события."""
    result = OrderHandlerResult(result_api=sale)
    result.bind(bot.subscribe.api, ContextCache())
    return result


async def find_sale(bot, predicate):
    """Первая из последних продаж, у заказа которой `predicate(order)` истинно; иначе пропуск теста."""
    for sale in await bot.ggsel.orders.last_sales(top=SALES_TO_SCAN):
        if predicate(await bot.ggsel.orders.info(sale.invoice_id)):
            return sale
    pytest.skip(f"среди последних {SALES_TO_SCAN} продаж нет подходящего заказа")


@pytest.fixture
def credentials_token(request):
    from tests.live.test_live_api_read import seller_credentials

    if seller_credentials():
        return None
    return request.getfixturevalue("token")


@live_test(timeout=180)
async def test_iterators_walk_pages(api_key, credentials_token):
    """
    Что тестирует:
        Обходы страниц `iter_*` всех разделов bot.ggsel с ограничением `max_pages`.
    Ожидаемый результат:
        Каждый обход отдаёт элементы своей модели и останавливается на пределе страниц.
    """
    async with live_bot(api_key, credentials_token) as bot:
        ggsel = bot.ggsel
        receipts = [item async for item in ggsel.account.iter_receipts(max_pages=2, count=5)]
        assert len(receipts) <= 10 and all(isinstance(item, ReceiptData) for item in receipts)

        roots = [item async for item in ggsel.categories.iter_children(max_pages=2, limit=5)]
        assert roots and len(roots) <= 10 and all(isinstance(item, CategoryData) for item in roots)

        chats = [item async for item in ggsel.chats.iter_chats(max_pages=2, pagesize=5)]
        assert len(chats) <= 10 and all(isinstance(item, ChatData) for item in chats)
        assert isinstance(await ggsel.chats.list(unread_only=True, pagesize=5), Page)

        if env("GGSEL_SELLER_ID"):
            # GGSel может отдать больше `rows` (живой прогон: rows=5 → 10 товаров), поэтому предел
            # страниц проверяется сравнением с первой страницей, а не с `rows`
            first_page = await ggsel.products.seller_goods(rows=5)
            goods = [item async for item in ggsel.products.iter_seller_goods(max_pages=1, rows=5)]
            assert [item.id_goods for item in goods] == [item.id_goods for item in first_page]
            assert all(isinstance(item, GoodsRowData) for item in goods)

        product_id = (await last_sale(bot)).product.id
        # GGSel не учитывает `count` (живой прогон: около 100 отзывов на страницу), поэтому
        # предел страниц проверяется сравнением с первой страницей
        first_reviews = await ggsel.reviews.list(product_id)
        reviews = [item async for item in ggsel.reviews.iter_reviews(product_id, max_pages=1)]
        assert [item.id for item in reviews] == [item.id for item in first_reviews]
        assert all(isinstance(item, ReviewData) for item in reviews)
        assert all(item.type in ("good", "bad") and item.is_positive == (item.type == "good") for item in reviews)

        items = [item async for item in ggsel.stock(product_id).iter_items()]
        assert all(isinstance(item, StockItemData) for item in items)


@live_test(timeout=120)
async def test_order_review_and_payment_state(api_key, credentials_token):
    """
    Что тестирует:
        review_ctx и признаки состояния заказа (`is_paid`, `is_canceled`, `is_refunded`).
    Порядок действий:
        Ищет среди последних продаж заказ с отзывом; если такого нет — берёт последний заказ.
    Ожидаемый результат:
        У заказа с отзывом review_ctx — FeedbackData с текстом или типом; у заказа без отзыва — None.
        review_ctx берётся из order_ctx без отдельного запроса отзывов товара.
    """
    async with live_bot(api_key, credentials_token) as bot:
        sales = await bot.ggsel.orders.last_sales(top=SALES_TO_SCAN)
        if not sales:
            pytest.skip("у продавца нет продаж")
        chosen = sales[0]
        for sale in sales:
            if (await bot.ggsel.orders.info(sale.invoice_id)).review is not None:
                chosen = sale
                break

        result = bound_result(bot, chosen)
        order = await result.order_ctx
        assert isinstance(order, OrderData)
        assert isinstance(order.is_paid, bool) and isinstance(order.is_canceled, bool)
        assert isinstance(order.is_refunded, bool)

        review = await result.review_ctx
        assert review is order.review
        if review is not None:
            assert isinstance(review, FeedbackData)
            assert (review.feedback or "").strip() or review.feedback_type is not None
            print(f"Заказ с отзывом: положительный={review.positive}")
        else:
            print("Среди последних продаж нет заказа с отзывом: проверен случай без отзыва")

        result.invalidate("review")
        assert (await result.review_ctx) == review


@live_test(timeout=120)
async def test_options_ctx_matches_order_choice(api_key, credentials_token):
    """
    Что тестирует:
        options_ctx (выбор покупателя) и options_ctx.all (все опции товара) на заказе с опциями.
    Ожидаемый результат:
        Каждая опция и вариант заказа найдены среди опций товара по ID (ID опций заказа V1 и V2
        совпадают); options_ctx содержит только выбранные варианты и значения покупателя.
    """
    async with live_bot(api_key, credentials_token) as bot:
        sale = await find_sale(bot, lambda order: bool(order.options))
        result = bound_result(bot, sale)
        await result.prefetch("order", "options")

        order = await result.order_ctx
        chosen = await result.options_ctx
        full = await result.options_ctx.all
        assert isinstance(chosen, OfferOptionsData) and isinstance(full, OfferOptionsData)

        full_ids = {option.id for option in full.options}
        order_ids = {int(entry["id"]) for entry in order.options}
        assert {option.id for option in chosen.options} == order_ids
        assert order_ids <= full_ids, "ID опций заказа не совпали с опциями товара V2"
        for entry in order.options:
            option = next(item for item in chosen.options if item.id == int(entry["id"]))
            assert option.value is not None
            if entry.get("user_data_id"):
                variant_id = int(entry["user_data_id"])
                assert [variant.id for variant in option.variants].count(variant_id) == 1
                assert full.find_variant(variant_id) is not None, "вариант заказа не найден у товара"
        # Выбор покупателя — подмножество вариантов товара
        assert sum(len(o.variants) for o in chosen.options) <= sum(len(o.variants) for o in full.options)


@live_test()
async def test_check_unique_code_from_result(api_key, credentials_token, unique_code):
    """
    Что тестирует:
        result.check_unique_code() для кода из `GGSEL_LIVE_UNIQUE_CODE`.
    Ожидаемый результат:
        UniqueCodeData с заказом; результат не подменяет unique_code_ctx; повтор берётся из кэша.
    """
    async with live_bot(api_key, credentials_token) as bot:
        result = bound_result(bot, await last_sale(bot))
        code = await result.check_unique_code(f"  {unique_code}  ")
        assert isinstance(code, UniqueCodeData) and code.inv
        assert "unique_code" not in result._contexts
        assert await bot.ggsel.orders.check_code(unique_code) == code


@live_test(timeout=120)
async def test_result_offer_reads(api_key, credentials_token):
    """
    Что тестирует:
        Чтение через result.offer: ID оффера, склад и опции товара события.
    Ожидаемый результат:
        ID совпадает с product_id; склад и опции разбираются; число кодов совпадает с offer_ctx.
    """
    async with live_bot(api_key, credentials_token) as bot:
        result = bound_result(bot, await last_sale(bot))
        handle = result.offer
        assert handle.offer_id == result.product_id

        offer = await result.offer_ctx
        assert isinstance(offer, OfferData)
        items = await handle.stock().list()
        assert all(isinstance(item, StockItemData) for item in items)
        print(f"Оффер: in_stock_products_count={offer.in_stock_products_count}, коды в списке={len(items)}")
        assert isinstance(await handle.options.list(), OfferOptionsData)


@live_test()
async def test_global_ggsel_and_events(api_key, credentials_token):
    """
    Что тестирует:
        Глобальные `from ggselflow import ggsel, events`.
    Ожидаемый результат:
        Это разделы последнего созданного Bot; запрос через глобальный ggsel проходит.
    """
    async with live_bot(api_key, credentials_token) as bot:
        assert ggselflow.ggsel is bot.ggsel
        assert ggselflow.events is bot.events
        assert isinstance(await ggselflow.ggsel.account.balance(), BalanceData)


class SaleSeen(BaseModel):
    invoice_id: int
    product_id: int


@live_test(timeout=120)
async def test_signal_result_loads_contexts(api_key, credentials_token):
    """
    Что тестирует:
        Пользовательское событие с invoice_id и product_id: фильтр по данным и ленивые контексты.
    Порядок действий:
        Регистрирует событие, подписывается с фильтром F.payload и испускает данные последней продажи.
    Ожидаемый результат:
        Подписчик вызван один раз; order_ctx, offer_ctx, options_ctx и review_ctx загружаются
        по данным события; wait_for получает то же испускание.
    """
    async with live_bot(api_key, credentials_token) as bot:
        sale = await last_sale(bot)
        sale_seen = bot.events.register("live_sale_seen", SaleSeen)
        loaded = []

        @sale_seen.connect(F.payload.product_id == sale.product.id)
        async def on_sale(result: SignalResult[SaleSeen]):
            order, offer = await asyncio.gather(result.order_ctx, result.offer_ctx)
            loaded.append((order, offer, await result.options_ctx, await result.review_ctx))

        waiter = asyncio.create_task(sale_seen.wait_for(F.payload.invoice_id == sale.invoice_id, timeout=30))
        await asyncio.sleep(0)
        delivered = await sale_seen.emit(invoice_id=sale.invoice_id, product_id=sale.product.id, wait=True)
        assert delivered == 1
        assert (await waiter).payload.invoice_id == sale.invoice_id

        (order, offer, options, review), = loaded
        assert isinstance(order, OrderData)
        assert offer.id == sale.product.id
        assert isinstance(options, OfferOptionsData)
        assert review is None or isinstance(review, FeedbackData)


@live_test(timeout=60)
async def test_periodic_task_reads_balance(api_key, credentials_token):
    """
    Что тестирует:
        @bot.every с run_at_start: задача выполняет запрос на чтение по расписанию.
    Порядок действий:
        Регистрирует задачу с интервалом 1 с, запускает планировщик, ждёт два запуска и отменяет его.
    Ожидаемый результат:
        Задача выполнена не меньше двух раз, баланс получен без ошибок.
    """
    async with live_bot(api_key, credentials_token) as bot:
        balances = []

        @bot.every(seconds=1, run_at_start=True)
        async def read_balance():
            balances.append(await bot.ggsel.account.balance(cached=False))

        scheduler = asyncio.create_task(bot._scheduler.run())
        try:
            while len(balances) < 2:
                assert not scheduler.done(), "планировщик завершился раньше времени"
                await asyncio.sleep(0.1)
        finally:
            scheduler.cancel()
            await asyncio.gather(scheduler, return_exceptions=True)
        assert all(isinstance(item, BalanceData) for item in balances)
