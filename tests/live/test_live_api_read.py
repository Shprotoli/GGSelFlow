"""
Живые тесты ``bot.ggsel`` на чтение: глобальные запросы и контексты результата события.

Запуск: ``pytest -q -m live tests/live``. Нужны ключи из `.env.test` (см. `.env.test.example`);
тесты, которым не хватает данных, пропускаются.
"""
import asyncio
from contextlib import asynccontextmanager
from functools import wraps

import pytest

from ggselflow import Bot
from ggselflow.api.contexts import ContextCache
from ggselflow.enums import DeliveryType, OfferStatus
from ggselflow.models import OrderHandlerResult
from ggselflow.models.api.order import FeedbackData
from ggselflow.models.api import (
    BalanceData,
    CategoryData,
    InvoiceData,
    OfferData,
    OfferOptionsData,
    OrderData,
    Page,
    ProductInfoData,
    ReviewsSummaryData,
    StockItemData,
    UniqueCodeData,
)
from tests.live.conftest import Secret, env, last_sale

pytestmark = pytest.mark.live


def live_test(timeout: float = 60):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            async def bounded():
                async with asyncio.timeout(timeout):
                    return await func(*args, **kwargs)
            return asyncio.run(bounded())
        return wrapper
    return decorator


def seller_credentials() -> dict:
    seller_id, secret = env("GGSEL_SELLER_ID"), env("GGSEL_API_SECRET")
    if not (seller_id and secret):
        return {}
    return {"seller_id": int(seller_id), "api_secret": Secret(secret)}


@asynccontextmanager
async def live_bot(api_key: str, token: str | None = None, **options):
    """
    Bot с настоящим клиентом. С `GGSEL_SELLER_ID` + `GGSEL_API_SECRET` токен V1 получает сам Bot
    (проверяется TokenManager), иначе используется готовый токен.
    """
    credentials = seller_credentials()
    if credentials:
        bot = Bot(api_key=api_key, **credentials, **options)
    else:
        bot = Bot(api_key=api_key, token=token, **options)
    try:
        yield bot
    finally:
        await bot.subscribe.api.client._httpx_client.aclose()


@pytest.fixture
def credentials_token(request):
    """Готовый токен нужен, только если Bot не может получить его сам."""
    if seller_credentials():
        return None
    return request.getfixturevalue("token")


@live_test()
async def test_token_manager_gets_token_by_seller_credentials(api_key):
    """
    Что тестирует:
        Получение токена V1 через apilogin по GGSEL_SELLER_ID + GGSEL_API_SECRET.
    Ожидаемый результат:
        ensure() получает токен со сроком; запрос V1 (баланс) проходит с ним.
    """
    if not seller_credentials():
        pytest.skip("не заданы GGSEL_SELLER_ID + GGSEL_API_SECRET (.env.test)")
    async with live_bot(api_key) as bot:
        manager = bot.subscribe.token_manager
        await manager.ensure()
        assert manager.is_fresh
        assert isinstance(await bot.ggsel.account.balance(cached=False), BalanceData)


@live_test()
async def test_account_balance_and_receipts(api_key, credentials_token):
    """
    Что тестирует:
        Баланс и страницу операций по счёту.
    Ожидаемый результат:
        BalanceData; Page[ReceiptData] без ошибок разбора.
    """
    async with live_bot(api_key, credentials_token) as bot:
        balance = await bot.ggsel.account.balance()
        assert isinstance(balance, BalanceData)
        assert await bot.ggsel.account.balance() is balance
        page = await bot.ggsel.account.receipts(count=5)
        assert isinstance(page, Page) and len(page) <= 5


@live_test(timeout=120)
async def test_categories_v1_and_v2(api_key, credentials_token):
    """
    Что тестирует:
        Корневые категории V2, поиск категорий и дерево V1.
    Ожидаемый результат:
        Списки CategoryData и CategoryV1Data разбираются; поиск по «Steam» что-то находит.
    """
    async with live_bot(api_key, credentials_token) as bot:
        roots = await bot.ggsel.categories.children(limit=5)
        assert roots.items and all(isinstance(item, CategoryData) for item in roots)
        assert all(item.has_children for item in roots)
        children = await bot.ggsel.categories.children(roots.items[0].id, limit=5)
        assert children.items
        found = await bot.ggsel.categories.search("Steam", limit=5)
        assert found.items
        v1 = await bot.ggsel.categories.all_v1(count=1)
        assert isinstance(v1, list)


@live_test()
async def test_chats_and_messages(api_key, credentials_token):
    """
    Что тестирует:
        Страницу чатов и сообщения последнего заказа продавца.
    Ожидаемый результат:
        Page[ChatData]; список MessageData.
    """
    async with live_bot(api_key, credentials_token) as bot:
        chats = await bot.ggsel.chats.list(pagesize=5)
        assert isinstance(chats, Page)
        sale = await last_sale(bot)
        messages = await bot.ggsel.chats.messages(sale.invoice_id, count=5)
        assert isinstance(messages, list)


@live_test()
async def test_orders_last_sales_info_and_unique_code(api_key, credentials_token, request):
    """
    Что тестирует:
        Последние продажи, данные заказа и проверку уникального кода.
    Ожидаемый результат:
        InvoiceData, OrderData; UniqueCodeData, если задан GGSEL_LIVE_UNIQUE_CODE.
    """
    async with live_bot(api_key, credentials_token) as bot:
        sales = await bot.ggsel.orders.last_sales(top=5)
        assert all(isinstance(sale, InvoiceData) for sale in sales)
        if not sales:
            pytest.skip("у продавца нет продаж")
        order = await bot.ggsel.orders.info(sales[0].invoice_id)
        assert isinstance(order, OrderData) and order.item_id == sales[0].product.id
        if env("GGSEL_LIVE_UNIQUE_CODE"):
            code = await bot.ggsel.orders.check_code(request.getfixturevalue("unique_code"))
            assert isinstance(code, UniqueCodeData)


@live_test()
async def test_products_info_list_and_seller_goods(api_key, credentials_token):
    """
    Что тестирует:
        Карточку товара, список товаров по ID и товары продавца (товар — из последней продажи).
    Ожидаемый результат:
        ProductInfoData; строка этого товара в списке; товары продавца, если задан GGSEL_SELLER_ID.
    """
    async with live_bot(api_key, credentials_token) as bot:
        product_id = (await last_sale(bot)).product.id
        assert isinstance(await bot.ggsel.products.info(product_id), ProductInfoData)
        page = await bot.ggsel.products.list_v1([product_id])
        assert [row.id_goods for row in page] == [product_id]
        if env("GGSEL_SELLER_ID"):
            goods = await bot.ggsel.products.seller_goods(seller_id=int(env("GGSEL_SELLER_ID")), rows=5)
            assert isinstance(goods, Page)


@live_test()
async def test_reviews_summary_and_page(api_key, credentials_token):
    """
    Что тестирует:
        Сводку отзывов и страницу отзывов товара последней продажи.
    Ожидаемый результат:
        ReviewsSummaryData; Page[ReviewData].
    """
    async with live_bot(api_key, credentials_token) as bot:
        product_id = (await last_sale(bot)).product.id
        assert isinstance(await bot.ggsel.reviews.summary(product_id), ReviewsSummaryData)
        assert isinstance(await bot.ggsel.reviews.list(product_id, count=5), Page)


@live_test(timeout=120)
async def test_offers_options_and_stock(api_key, credentials_token):
    """
    Что тестирует:
        Оффер V2 товара последней продажи, список офферов (оба типа выдачи), опции и склад.
    Ожидаемый результат:
        OfferData с тем же ID, что у товара V1; страницы офферов; OfferOptionsData;
        StockItemData и число товаров в наличии.
    """
    async with live_bot(api_key, credentials_token) as bot:
        product_id = (await last_sale(bot)).product.id
        offer = await bot.ggsel.offers.get(product_id)
        assert isinstance(offer, OfferData) and offer.id == product_id

        page = await bot.ggsel.offers.list(limit=5)
        assert all(isinstance(item, OfferData) for item in page)
        seen = [item async for item in bot.ggsel.offers.iter_offers(max_pages=1, limit=5)]
        assert all(isinstance(item, OfferData) for item in seen)
        paused = await bot.ggsel.offers.list(status=OfferStatus.PAUSED, delivery=DeliveryType.MANUAL, limit=5)
        assert isinstance(paused, Page)

        options = await bot.ggsel.options(product_id).list()
        assert isinstance(options, OfferOptionsData)
        if options.options:
            option = await bot.ggsel.options(product_id).get(options.options[0].id)
            assert option.id == options.options[0].id

        stock = bot.ggsel.stock(product_id)
        items = await stock.list()
        assert all(isinstance(item, StockItemData) for item in items)
        assert await stock.count() >= 0


@live_test()
async def test_result_contexts_on_real_order(api_key, credentials_token):
    """
    Что тестирует:
        Новые контексты результата события на настоящем заказе.
    Порядок действий:
        Берёт последнюю продажу, строит из неё OrderHandlerResult с общим кэшем.
    Ожидаемый результат:
        offer_ctx, options_ctx и review_ctx разбираются (отзыв — FeedbackData или None); ID оффера совпадает с ID товара события.
    """
    async with live_bot(api_key, credentials_token) as bot:
        sales = await bot.ggsel.orders.last_sales(top=1)
        if not sales:
            pytest.skip("у продавца нет продаж")
        result = OrderHandlerResult(result_api=sales[0])
        result.bind(bot.subscribe.api, ContextCache())
        await result.prefetch("offer", "options", "review")
        assert (await result.offer_ctx).id == result.product_id
        chosen, full = await result.options_ctx, await result.options_ctx.all
        assert isinstance(chosen, OfferOptionsData) and isinstance(full, OfferOptionsData)
        # Выбранные опции — подмножество опций заказа, а не все опции товара
        assert len(chosen.options) <= len((await result.order_ctx).options)
        review = await result.review_ctx
        assert review is None or isinstance(review, FeedbackData)
