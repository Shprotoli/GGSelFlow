"""
Ручные запросы ``bot.ggsel``: общие помощники разделов, пагинация, разделы V1 и V2, фасад GGSel.
"""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from ggsel_py.schemas.general_objects import SuccessObject, UndetectedObject
from ggsel_py.schemas.ggsel_object import GgselObject

from ggselflow.api.contexts import ContextCache, ContextName
from ggselflow.api.facade import GGSel
from ggselflow.api.pagination import next_by_total, paginate
from ggselflow.api.sections.base import (
    ApiSection,
    checked_payload,
    ensure_success,
    field,
    parse_list,
    parse_model,
    require_ids,
    v2_page,
)
from ggselflow.api.sections.jobs import Jobs
from ggselflow.api.sections.offers import ALL_TIME, Offers
from ggselflow.api.sections.options import Options, as_list, visibility_items
from ggselflow.api.sections.stock import Stock
from ggselflow.enums import (
    DeliveryType,
    InvoiceState,
    OfferStatus,
    OptionType,
    Operation,
    ProductStatus,
    VisibilityStatus,
)
from ggselflow.exceptions import (
    ErrorCode,
    ExternalServiceException,
    InvalidStateException,
    ResponseValidationException,
    ValidationException,
)
from ggselflow.models.api import (
    BalanceData,
    OfferCreate,
    OfferData,
    OfferOptionsData,
    OfferPatch,
    OptionCreate,
    OrderData,
    Page,
    ReviewData,
    VariantUpsert,
)
from ggselflow.models.api.option import option_payload
from tests.helpers import async_test, chat, invoice

OFFER = {"id": 5, "status": "active", "price": 10, "in_stock_products_count": 2, "in_stock_splitted_products_count": 1}
OPTION = {"id": 3, "type": "radio_button", "variants": [{"id": 31, "price": 1}, {"id": 32, "price": 2}]}


def fake_api():
    """API, у которого каждый метод ggsel_py — AsyncMock; менеджера токена нет."""
    api = AsyncMock()
    api._ggselflow_token_manager = None
    return api


def page_response(items, page=1, total_pages=1, total_count=None):
    return NS(data=items, pagination={"page": page, "total_pages": total_pages, "total_count": total_count})


# --- общие помощники ---------------------------------------------------------------


def test_field_reads_dict_keys_and_attributes():
    """
    Что тестирует:
        Чтение поля ответа ggsel_py как ключа словаря и как атрибута.
    Порядок действий:
        Читает существующее и отсутствующее поле у dict и у объекта.
    Ожидаемый результат:
        Значение либо значение по умолчанию.
    Что предотвращает:
        Ошибки на вложенных объектах, которые ggsel_py оставляет словарями.
    """
    assert field({"a": 1}, "a") == 1
    assert field({}, "a", 2) == 2
    assert field(NS(a=3), "a") == 3
    assert field(NS(), "a", 4) == 4


def test_parse_model_and_list_raise_response_validation_errors():
    """
    Что тестирует:
        Строгий разбор моделей и списков ручных запросов.
    Порядок действий:
        Разбирает верные данные, не-список, повреждённый элемент и повреждённую модель.
    Ожидаемый результат:
        Модели при верных данных; ResponseValidationException с кодом и индексом при ошибках.
    Что предотвращает:
        Молчаливую потерю элементов в ответе ручного запроса.
    """
    assert parse_model(Operation.GET_OFFER, OfferData, OFFER).id == 5
    with pytest.raises(ResponseValidationException):
        parse_model(Operation.GET_OFFER, OfferData, {"status": "active"})

    assert [item.id for item in parse_list(Operation.LIST_OFFERS, OfferData, [OFFER, NS(**OFFER)])] == [5, 5]
    with pytest.raises(ResponseValidationException) as caught:
        parse_list(Operation.LIST_OFFERS, OfferData, None)
    assert caught.value.code == ErrorCode.INVALID_LIST_RESPONSE
    with pytest.raises(ResponseValidationException) as caught:
        parse_list(Operation.LIST_OFFERS, OfferData, [OFFER, {"price": 1}])
    assert caught.value.code == ErrorCode.INVALID_LIST_ITEM
    assert caught.value.context["index"] == 1

    # skip_invalid: повреждённый элемент пропускается (в лог — ID и поля, без значений)
    kept = parse_list(Operation.LIST_OFFERS, OfferData, [{"price": "x"}, OFFER], skip_invalid="id")
    assert [item.id for item in kept] == [5]


def test_checked_payload_rejects_undetected_and_failed_v1_responses():
    """
    Что тестирует:
        Проверку ответа типизированного метода ggsel_py.
    Порядок действий:
        Передаёт UndetectedObject, объект V1 с retval 0, None и 5, обычный объект.
    Ожидаемый результат:
        Ошибка формата для UndetectedObject, ошибка GGSel для retval 5, иначе ответ без изменений.
    Что предотвращает:
        Обработку ответа с ошибкой как данных.
    """
    with pytest.raises(ResponseValidationException):
        checked_payload(Operation.GET_OFFER, UndetectedObject(data={}))
    for retval in (0, None):
        response = GgselObject(retval=retval)
        assert checked_payload(Operation.SELLER_BALANCE, response) is response
    with pytest.raises(ExternalServiceException) as caught:
        checked_payload(Operation.SELLER_BALANCE, GgselObject(retval=5))
    assert caught.value.context["retval"] == 5
    plain = NS(data=1)
    assert checked_payload(Operation.GET_OFFER, plain) is plain


def test_ensure_success_and_require_ids():
    """
    Что тестирует:
        Проверку `success` пакетных операций и списка ID до запроса.
    Порядок действий:
        Передаёт success True/None/False; пустой список, bool, строку и верные ID.
    Ожидаемый результат:
        Ошибка только при success False; ValidationException с переданным кодом для неверных ID.
    Что предотвращает:
        Ложный успех пакетной операции и запросы с пустым списком ID.
    """
    ok = SuccessObject(success=True)
    assert ensure_success(Operation.PAUSE_OFFERS, ok) is ok
    assert ensure_success(Operation.PAUSE_OFFERS, SuccessObject()).success is None
    with pytest.raises(ExternalServiceException):
        ensure_success(Operation.PAUSE_OFFERS, SuccessObject(success=False))

    assert require_ids((1, 2), ErrorCode.INVALID_OFFER_IDS, "офферы") == [1, 2]
    for ids in ((), (True,), ("1",)):
        with pytest.raises(ValidationException) as caught:
            require_ids(ids, ErrorCode.INVALID_OFFER_IDS, "офферы")
        assert caught.value.code == ErrorCode.INVALID_OFFER_IDS


def test_v2_page_reads_pagination():
    """
    Что тестирует:
        Сборку Page из ответа списка V2.
    Порядок действий:
        Разбирает ответ с пагинацией и ответ без неё.
    Ожидаемый результат:
        Номер страницы, всего страниц и признак следующей страницы; без пагинации — одна страница.
    Что предотвращает:
        Бесконечный или оборванный обход списка V2.
    """
    page = v2_page(Operation.LIST_OFFERS, OfferData, page_response([OFFER], page=1, total_pages=2, total_count=3))
    assert (page.page, page.total_pages, page.total_count, page.has_next) == (1, 2, 3, True)
    assert len(page) == 1 and [offer.id for offer in page] == [5]

    single = v2_page(Operation.LIST_OFFERS, OfferData, NS(data=[], pagination=None))
    assert (single.page, single.has_next) == (1, False)


def test_api_section_requires_configured_api():
    """
    Что тестирует:
        Обращение раздела к API до создания Bot.
    Порядок действий:
        Создаёт раздел без API и читает v1.
    Ожидаемый результат:
        InvalidStateException(API_NOT_CONFIGURED).
    Что предотвращает:
        AttributeError у None вместо понятной ошибки.
    """
    with pytest.raises(InvalidStateException) as caught:
        ApiSection(None).v1
    assert caught.value.code == ErrorCode.API_NOT_CONFIGURED


# --- пагинация ---------------------------------------------------------------------


@async_test
async def test_paginate_stops_on_last_empty_or_limited_page():
    """
    Что тестирует:
        Обход страниц paginate.
    Порядок действий:
        Обходит 3 страницы; затем с max_pages=1; затем список с пустой второй страницей.
    Ожидаемый результат:
        Все элементы по порядку; ограничение страниц; остановка на пустой странице.
    Что предотвращает:
        Бесконечный цикл на ответе с неверным признаком следующей страницы.
    """
    pages = {1: Page([1, 2], page=1, has_next=True), 2: Page([3], page=2, has_next=True), 3: Page([4], page=3)}
    fetch = AsyncMock(side_effect=lambda number: pages[number])
    assert [item async for item in paginate(fetch)] == [1, 2, 3, 4]
    assert [item async for item in paginate(fetch, max_pages=1)] == [1, 2]

    empty = AsyncMock(side_effect=[Page([1], has_next=True), Page([], has_next=True)])
    assert [item async for item in paginate(empty)] == [1]
    assert empty.await_count == 2


@async_test
async def test_paginate_rejects_invalid_max_pages():
    """
    Что тестирует:
        Проверку max_pages до первого запроса.
    Порядок действий:
        Передаёт 0, True и строку.
    Ожидаемый результат:
        ValidationException(INVALID_REQUEST_PARAMETER) без запросов.
    Что предотвращает:
        Обход без ограничения при опечатке в параметре.
    """
    fetch = AsyncMock()
    for value in (0, True, "2"):
        with pytest.raises(ValidationException) as caught:
            [item async for item in paginate(fetch, max_pages=value)]
        assert caught.value.code == ErrorCode.INVALID_REQUEST_PARAMETER
    fetch.assert_not_awaited()
    assert next_by_total(1, None) is False and next_by_total(1, 2) is True and next_by_total(2, 2) is False


# --- разделы V1 --------------------------------------------------------------------


@async_test
async def test_account_balance_cached_and_direct_and_receipts():
    """
    Что тестирует:
        Баланс через общий кэш и напрямую, страницу и обход операций по счёту.
    Порядок действий:
        Дважды читает баланс из кэша, один раз без кэша; читает две страницы выписки.
    Ожидаемый результат:
        Один запрос баланса на два чтения из кэша; модели BalanceData и ReceiptData; обход двух страниц.
    Что предотвращает:
        Лишние запросы баланса и потерю страниц выписки.
    """
    api = fake_api()
    api.api_v1.account.seller_balance_info.return_value = GgselObject(retval=0)
    api.api_v1.account.seller_balance_info.return_value.content = {"amount_t_free": 10.5}
    ggsel = GGSel(api, ContextCache())

    first = await ggsel.account.balance()
    second = await ggsel.account.balance()
    assert isinstance(first, BalanceData) and first.amount_t_free == 10.5 and second is first
    assert (await ggsel.account.balance(cached=False)).amount_t_free == 10.5
    assert api.api_v1.account.seller_balance_info.await_count == 2

    receipts = [
        NS(retval=0, content={"items": [{"account_operation_id": 1, "response": 5}], "page": 1, "total_pages": 2,
                              "has_next_page": True}),
        NS(retval=0, content={"items": [{"account_operation_id": 2}], "page": 2, "total_pages": 2, "has_next_page": False}),
    ]
    api.api_v1.account.seller_receipts.side_effect = receipts
    ids = [item.account_operation_id async for item in ggsel.account.iter_receipts(currency="RUB")]
    assert ids == [1, 2]
    assert api.api_v1.account.seller_receipts.await_args.kwargs["page"] == 2
    assert api.api_v1.account.seller_receipts.await_args.kwargs["currency"] == "RUB"


@async_test
async def test_account_receipts_without_content_is_empty_page():
    """
    Что тестирует:
        Ответ выписки без `content`.
    Порядок действий:
        Возвращает объект без content.
    Ожидаемый результат:
        ResponseValidationException(INVALID_LIST_RESPONSE): список отсутствует.
    Что предотвращает:
        Пустую выписку вместо ошибки формата.
    """
    api = fake_api()
    api.api_v1.account.seller_receipts.return_value = NS(content=None)
    with pytest.raises(ResponseValidationException) as caught:
        await GGSel(api).account.receipts()
    assert caught.value.code == ErrorCode.INVALID_LIST_RESPONSE


@async_test
async def test_categories_v1_children_search_and_iteration():
    """
    Что тестирует:
        Категории V1 и V2.
    Порядок действий:
        Вызывает all_v1, children, iter_children и search.
    Ожидаемый результат:
        Модели категорий, аргументы передаются в ggsel_py.
    Что предотвращает:
        Неверные параметры запросов каталога.
    """
    api = fake_api()
    api.api_v1.categories.all_categories.return_value = NS(retval=0, category=[{"id": 1, "name": "Игры"}])
    api.api_v2.categories.list_of_categories.return_value = page_response([{"id": 2, "title": "Steam"}])
    api.api_v2.categories.search_categories.return_value = page_response([{"id": 3, "title": "Ключи"}])
    ggsel = GGSel(api)

    assert (await ggsel.categories.all_v1())[0].name == "Игры"
    assert (await ggsel.categories.children(1)).items[0].title == "Steam"
    assert [item.id async for item in ggsel.categories.iter_children(1)] == [2]
    assert (await ggsel.categories.search("ключ")).items[0].id == 3
    assert api.api_v2.categories.search_categories.await_args.kwargs["q"] == "ключ"
    assert api.api_v2.categories.list_of_categories.await_args.kwargs["parent_id"] == 1


@async_test
async def test_chats_send_messages_list_and_iteration():
    """
    Что тестирует:
        Раздел чатов: отправку, сообщения, страницы чатов.
    Порядок действий:
        Отправляет текст, неверный текст, читает сообщения и обходит две страницы чатов.
    Ожидаемый результат:
        Вызовы ggsel_py с нужными аргументами; ValidationException для не-строки без запроса.
    Что предотвращает:
        Отправку пустого объекта в чат покупателя.
    """
    api = fake_api()
    ggsel = GGSel(api)
    api.api_v1.chats.create_message_without_file.return_value = NS(status_code=200)
    await ggsel.chats.send(7, "Спасибо")
    api.api_v1.chats.create_message_without_file.assert_awaited_once_with(7, "Спасибо")
    with pytest.raises(ValidationException):
        await ggsel.chats.send(7, None)
    api.api_v1.chats.list_messages.return_value = NS(
        messages=[{"id": 1, "message": "hi", "buyer": 1, "seller": 0, "date_written": "2026-01-01"}]
    )
    assert (await ggsel.chats.messages(7, count=5))[0].message == "hi"

    broken = {"id_i": None, "email": None, "product": None, "last_message": "x"}
    api.api_v1.chats.list_chats.side_effect = [
        NS(items=[broken, chat()], cnt_pages=2), NS(items=[chat()], cnt_pages=2),
    ]
    # Чат с null-полями (реальный ответ GGSel) пропускается, остальные возвращаются
    assert len([item async for item in ggsel.chats.iter_chats(unread_only=True)]) == 2
    assert api.api_v1.chats.list_chats.await_args.kwargs["filter_new"] is True


@async_test
async def test_orders_last_sales_info_and_check_code():
    """
    Что тестирует:
        Раздел заказов: последние продажи, данные заказа и проверку кода через кэш.
    Порядок действий:
        Читает продажи, order_info, проверяет код с пробелами и пустой код.
    Ожидаемый результат:
        Модели; код передаётся без пробелов; пустой код — ValidationException без запроса.
    Что предотвращает:
        Запрос check_unique_code с пустым кодом.
    """
    api = fake_api()
    api.api_v1.orders.last_sales.return_value = NS(retval=0, sales=[invoice()])
    api.api_v1.orders.order_info.return_value = NS(retval=0, content={"content_id": 1, "name": "CODE"})
    api.api_v1.orders.check_unique_code.return_value = NS(retval=0, inv=1)
    ggsel = GGSel(api, ContextCache())

    assert (await ggsel.orders.last_sales(top=5))[0].invoice_id == 1
    assert isinstance(await ggsel.orders.info(1), OrderData)
    await ggsel.orders.check_code("  ABC  ")
    assert api.api_v1.orders.check_unique_code.await_args.kwargs == {"unique_code": "ABC"}
    with pytest.raises(ValidationException) as caught:
        await ggsel.orders.check_code("  ")
    assert caught.value.code == ErrorCode.INVALID_UNIQUE_CODE


@async_test
async def test_products_info_list_and_seller_goods():
    """
    Что тестирует:
        Раздел товаров V1.
    Порядок действий:
        Читает карточку, список по ID, товары продавца (по ID Bot и явному), обход страниц;
        вызывает seller_goods без seller_id и list_v1 без ID.
    Ожидаемый результат:
        Модели и аргументы; ValidationException без запроса при отсутствии ID.
    Что предотвращает:
        Запрос товаров продавца с пустым ID.
    """
    api = fake_api()
    api.api_v1.products.product_info.return_value = NS(retval=0, product={"id": 7, "name": "P", "price": 1})
    api.api_v1.products.all_products.return_value = NS(
        retval=0, rows=[{"id_goods": 7}], page=1, total_pages=1, total_count=1, has_next_page=False,
    )
    goods = NS(retval=0, rows=[{"id_goods": 7}], pages=2, page=1, cnt_goods=2)
    goods_last = NS(retval=0, rows=[{"id_goods": 8}], pages=2, page=2, cnt_goods=2)
    api.api_v1.products.all_products_for_seller.side_effect = [goods, goods_last, goods]
    ggsel = GGSel(api, seller_id=99)

    assert (await ggsel.products.info(7)).id == 7
    assert (await ggsel.products.list_v1([7])).items[0].id_goods == 7
    assert [row.id_goods async for row in ggsel.products.iter_seller_goods(show_hidden=True)] == [7, 8]
    assert api.api_v1.products.all_products_for_seller.await_args.kwargs["id_seller"] == 99
    page = await ggsel.products.seller_goods(seller_id=5)
    assert (page.total_count, page.has_next) == (2, True)
    assert api.api_v1.products.all_products_for_seller.await_args.kwargs["id_seller"] == 5

    with pytest.raises(ValidationException) as caught:
        await GGSel(api).products.seller_goods()
    assert caught.value.code == ErrorCode.MISSING_SELLER_CREDENTIALS
    with pytest.raises(ValidationException):
        await ggsel.products.list_v1([])


@async_test
async def test_reviews_summary_list_and_iteration():
    """
    Что тестирует:
        Раздел отзывов.
    Порядок действий:
        Читает сводку через кэш и обходит две страницы отзывов.
    Ожидаемый результат:
        Модели ReviewsSummaryData/ReviewData, псевдонимы totalPages и т. п. разобраны.
    Что предотвращает:
        Потерю сводки рейтинга из-за camelCase-полей ответа.
    """
    api = fake_api()
    first = NS(retval=0, totalPages=2, totalItems=2, totalGood=1, totalBad=1, reviews=[{"id": 1, "good": 7, "type": "good"}])
    second = NS(retval=0, totalPages=2, totalItems=2, totalGood=1, totalBad=1, reviews=[{"id": 2, "good": 7, "type": "bad"}])
    api.api_v1.reviews.user_reviews.side_effect = [first, first, second]
    ggsel = GGSel(api, ContextCache())

    summary = await ggsel.reviews.summary(7)
    assert (summary.total_pages, summary.total_good) == (2, 1)
    reviews = [review async for review in ggsel.reviews.iter_reviews(7)]
    assert [review.is_positive for review in reviews] == [True, False]
    assert isinstance(reviews[0], ReviewData)


# --- разделы V2 --------------------------------------------------------------------


@async_test
async def test_offers_get_list_and_iteration_by_delivery():
    """
    Что тестирует:
        Чтение офферов: get через кэш, list, iter_offers по обоим типам выдачи.
    Порядок действий:
        Дважды читает оффер; читает список; обходит автовыдачу и ручную выдачу.
    Ожидаемый результат:
        Один запрос get_offer на два чтения; iter_offers делает запрос для каждого типа выдачи.
    Что предотвращает:
        Пропуск офферов с ручной выдачей (GGSel не отдаёт оба типа одним запросом).
    """
    api = fake_api()
    api.api_v2.offers.get_offer.return_value = NS(data=OFFER)
    ggsel = GGSel(api, ContextCache())
    offer = await ggsel.offers.get(5)
    assert offer.in_stock == 3 and offer.status == OfferStatus.ACTIVE
    await ggsel.offers.get(5)
    assert api.api_v2.offers.get_offer.await_count == 1

    api.api_v2.offers.list_offers.return_value = page_response([OFFER])
    page = await ggsel.offers.list(search="тест")
    assert page.items[0].id == 5
    kwargs = api.api_v2.offers.list_offers.await_args.kwargs
    assert (kwargs["search"], kwargs["updated_at_from"], kwargs["delivery"]) == ("тест", ALL_TIME, DeliveryType.AUTO)

    api.api_v2.offers.list_offers.reset_mock()
    ids = [item.id async for item in ggsel.offers.iter_offers(status=OfferStatus.PAUSED)]
    assert ids == [5, 5]
    deliveries = [call.kwargs["delivery"] for call in api.api_v2.offers.list_offers.await_args_list]
    assert deliveries == list(DeliveryType)


@async_test
async def test_offers_write_operations_invalidate_cache():
    """
    Что тестирует:
        create, patch, set_price, activate, pause, delete.
    Порядок действий:
        Загружает оффер и карточку в кэш, выполняет изменения, проверяет тела запросов и кэш.
    Ожидаемый результат:
        Тело patch содержит только заданные поля; после изменений кэш оффера и товара пуст;
        пустой список ID — ValidationException без запроса; success False — ошибка.
    Что предотвращает:
        Устаревший offer_ctx после изменения и отправку пустых полей в GGSel.
    """
    api = fake_api()
    api.api_v2.offers.get_offer.return_value = NS(data=OFFER)
    api.api_v2.offers.create_offer.return_value = NS(data=OFFER)
    api.api_v2.offers.patch_offer.return_value = NS(data={**OFFER, "price": 11})
    api.api_v2.offers.batch_activate_offers.return_value = SuccessObject(success=True)
    api.api_v2.offers.batch_pause_offers.return_value = SuccessObject(success=True)
    api.api_v2.offers.batch_delete_offers.return_value = SuccessObject(success=False)
    cache = ContextCache()
    ggsel = GGSel(api, cache)

    created = await ggsel.offers.create(OfferCreate(
        title_ru="Т", title_en="T", description_ru="О", description_en="D", price=1, category_id=2,
    ))
    assert created.id == 5
    assert api.api_v2.offers.create_offer.await_args.kwargs["body"]["category_id"] == 2

    await ggsel.offers.get(5)
    assert (ContextName.OFFER, 5) in cache.keys()
    assert (await ggsel.offers.set_price(5, 11)).price == 11
    assert api.api_v2.offers.patch_offer.await_args.kwargs["body"] == {"price": 11.0}
    assert (ContextName.OFFER, 5) not in cache.keys()

    await ggsel.offers.get(5)
    await ggsel.offers.activate(5, 6)
    assert api.api_v2.offers.batch_activate_offers.await_args.kwargs["offer_ids"] == [5, 6]
    assert (ContextName.OFFER, 5) not in cache.keys()
    await ggsel.offers.pause(5)
    with pytest.raises(ExternalServiceException):
        await ggsel.offers.delete(5)
    with pytest.raises(ValidationException) as caught:
        await ggsel.offers.pause()
    assert caught.value.code == ErrorCode.INVALID_OFFER_IDS
    assert api.api_v2.offers.batch_pause_offers.await_count == 1


def test_offer_payload_models():
    """
    Что тестирует:
        Тела create/patch оффера.
    Порядок действий:
        Собирает patch с одним полем, пустой patch, patch с отрицательной ценой и неполный create.
    Ожидаемый результат:
        Только заданные поля; пустой patch — INVALID_OFFER_PAYLOAD; ошибки pydantic для неверных данных.
    Что предотвращает:
        Затирание полей оффера значениями null.
    """
    assert OfferPatch(is_autoselling=False).payload() == {"is_autoselling": False}
    with pytest.raises(ValidationException) as caught:
        OfferPatch().payload()
    assert caught.value.code == ErrorCode.INVALID_OFFER_PAYLOAD
    with pytest.raises(ValueError):
        OfferPatch(price=-1)
    with pytest.raises(ValueError):
        OfferCreate(title_ru="Т")


@async_test
async def test_stock_offer_and_variant_operations():
    """
    Что тестирует:
        Склад оффера и варианта: list, iter_items, count, add, archive, archive_all.
    Порядок действий:
        Вызывает методы для оффера и для варианта, проверяет выбранные методы ggsel_py и тела.
    Ожидаемый результат:
        Без variant_id — *_products, с ним — *_splitted_products; count берёт total_count или длину.
    Что предотвращает:
        Добавление кодов не в тот вариант и неверный подсчёт остатка.
    """
    api = fake_api()
    products = api.api_v2.products
    item = {"id": 1, "value": "SECRET", "status": "in_stock"}
    products.list_products.return_value = page_response([item], total_count=40)
    products.list_splitted_products.return_value = NS(data=[item, item], pagination=None)
    products.archive_products.return_value = SuccessObject(success=True)
    products.archive_splitted_products.return_value = SuccessObject(success=True)
    products.create_products.return_value = UndetectedObject(data=None)
    products.create_splitted_products.return_value = NS()
    ggsel = GGSel(api, ContextCache())

    stock = ggsel.stock(5)
    items = await stock.list(status=ProductStatus.SOLD)
    assert items[0].value == "SECRET" and "SECRET" not in repr(items[0])
    assert products.list_products.await_args.kwargs["status"] == ProductStatus.SOLD
    assert [entry.id async for entry in stock.iter_items()] == [1]
    # total_count ответа (40) не используется: живой тест вернул 999 при 3 товарах
    assert await stock.count() == 1
    await stock.add(["A", "B"])
    assert products.create_products.await_args.kwargs["body"] == {"products": [{"value": "A"}, {"value": "B"}]}
    await stock.add("C")
    assert products.create_products.await_args.kwargs["body"] == {"products": [{"value": "C"}]}
    await stock.archive(1, 2, wait=False)
    assert products.archive_products.await_args.kwargs["product_ids"] == [1, 2]
    await stock.archive_all(wait=False)
    assert products.archive_products.await_args.kwargs["delete_all"] is True

    variant = ggsel.stock(5, variant_id=9)
    assert await variant.count() == 2
    await variant.add(["X"])
    assert products.create_splitted_products.await_args.kwargs["variant_id"] == 9
    await variant.archive_all(wait=False)
    assert products.archive_splitted_products.await_args.kwargs["delete_all"] is True

    for values in ([], ["ok", " "], [1]):
        with pytest.raises(ValidationException) as caught:
            await stock.add(values)
        assert caught.value.code == ErrorCode.INVALID_STOCK_ITEMS
    with pytest.raises(ValidationException):
        await stock.archive()


@async_test
async def test_options_read_create_and_visibility():
    """
    Что тестирует:
        Опции: list через кэш, get, create, archive, archive_all, set_visibility.
    Порядок действий:
        Вызывает методы и проверяет тела запросов и сброс кэша опций.
    Ожидаемый результат:
        Модели опций; видимость в формате {id, status}; пустые входы — INVALID_OPTION_PAYLOAD.
    Что предотвращает:
        Устаревший options_ctx и запросы с неверным телом.
    """
    api = fake_api()
    options_api = api.api_v2.options
    options_api.list_active_offer_options.return_value = NS(data=[OPTION])
    options_api.view_option.return_value = NS(data=OPTION)
    options_api.create_many.return_value = NS(data=OPTION)
    options_api.archive_options.return_value = SuccessObject(success=True)
    options_api.batch_update_options_visibility.return_value = NS()
    cache = ContextCache()
    options = GGSel(api, cache).options(5)

    listed = await options.list()
    assert isinstance(listed, OfferOptionsData) and listed.find_variant(32).price == 2
    assert listed.find_variant(99) is None
    assert (await options.get(3)).variants[0].id == 31

    created = await options.create(OptionCreate(type=OptionType.RADIO, title_ru="Р", title_en="R",
                                                has_splitted_products=True))
    assert created[0].id == 3
    body = options_api.create_many.await_args.kwargs["body"]
    assert body["options"][0]["type"] == "radio_button"
    assert (ContextName.OPTIONS, 5) not in cache.keys()

    await options.set_visibility({3: VisibilityStatus.HIDDEN})
    assert options_api.batch_update_options_visibility.await_args.kwargs["options"] == [
        {"id": 3, "status": str(VisibilityStatus.HIDDEN)}
    ]

    with pytest.raises(ValidationException):
        await options.create()
    with pytest.raises(ValidationException):
        await options.archive()


@async_test
async def test_options_archive_sends_option_ids_and_waits(monkeypatch):
    """
    Что тестирует:
        Удаление опций: ключ `option_ids` вместо `options_ids` ggsel_py и ожидание удаления.
    Порядок действий:
        Настоящий AsyncOption ggsel_py с подменённым вызовом клиента: archive(3) и archive_all();
        список опций пустеет со второй проверки; затем опция не исчезает.
    Ожидаемый результат:
        Тело archive(3) — {"option_ids": [3], "delete_all": "false"}; archive_all() — как в ggsel_py;
        методы ждут пустого списка; без удаления — ASYNC_JOB_TIMEOUT.
    Что предотвращает:
        Живой баг: GGSel отвечал INVALID_OPERATION на `options_ids`, а удаление шло фоном.
    """
    import json

    from ggsel_py.api import category as ggsel_category
    from ggsel_py.api.v2.options import AsyncOption
    from ggselflow.api.sections import options as options_module

    bodies, lists = [], []

    async def request_and_parse(client, func_api, schema):
        spec = func_api()
        if spec["method"] == "delete":
            bodies.append(json.loads(spec["data"]))
            return SuccessObject(success=True, job_id="j")
        return NS(data=lists.pop(0) if lists else [OPTION])

    async def fast_sleep(delay):
        await asyncio.sleep(0)

    monkeypatch.setattr(options_module.ggsel_handlers, "async_request_and_parse", request_and_parse)
    monkeypatch.setattr(ggsel_category, "async_request_and_parse", request_and_parse)
    monkeypatch.setattr(options_module, "sleep", fast_sleep)
    api = fake_api()
    api.api_v2.options = AsyncOption(client=object())
    options = GGSel(api, ContextCache()).options(5)

    lists.extend([[OPTION], []])
    await options.archive(3)
    lists.extend([[OPTION], []])
    await options.archive_all()
    assert bodies == [
        {"option_ids": [3], "delete_all": "false"},
        {"options_ids": None, "delete_all": "true"},
    ]
    await options.archive(3, wait=False)
    await options.archive_all(wait=False)
    with pytest.raises(ExternalServiceException) as caught:
        await options.archive_all(timeout=0.001)
    assert caught.value.code == ErrorCode.ASYNC_JOB_TIMEOUT


def test_option_models_and_visibility_validation():
    """
    Что тестирует:
        Проверки тел опций и видимости до запроса.
    Порядок действий:
        Создаёт CHECKBOX с has_splitted_products, пустую видимость, неизвестный статус, неверный ID.
    Ожидаемый результат:
        Ошибки pydantic и ValidationException(INVALID_OPTION_PAYLOAD).
    Что предотвращает:
        Ответ 422 GGSel на заведомо неверный запрос.
    """
    with pytest.raises(ValueError):
        OptionCreate(type=OptionType.CHECKBOX, title_ru="Ч", title_en="C", has_splitted_products=True)
    with pytest.raises(ValueError):
        OptionCreate(type=OptionType.RADIO, title_ru="Р", title_en="R", is_required=False)
    assert not OptionCreate(type=OptionType.CHECKBOX, title_ru="Ч", title_en="C", is_required=False).is_required
    for statuses in ({}, {1: "unknown"}, {"1": VisibilityStatus.HIDDEN}):
        with pytest.raises(ValidationException) as caught:
            visibility_items(statuses)
        assert caught.value.code == ErrorCode.INVALID_OPTION_PAYLOAD
    with pytest.raises(ValidationException):
        option_payload((), "variants")
    assert as_list(1) == [1] and as_list([1]) == [1]


@async_test
async def test_options_variants_upsert_visibility_and_archive():
    """
    Что тестирует:
        Варианты: upsert, видимость, удаление с ожиданием фоновой задачи и без него.
    Порядок действий:
        Создаёт вариант, скрывает его, удаляет с wait=True (задача pending → completed),
        с wait=False и все варианты.
    Ожидаемый результат:
        Модели вариантов; wait=True возвращает результат задачи; wait=False — job_id.
    Что предотвращает:
        Возврат до фактического удаления вариантов.
    """
    api = fake_api()
    options_api = api.api_v2.options
    options_api.create_or_update_variants.return_value = NS(data=[{"id": 31, "price": 1}])
    # Живой ответ метода без схемы ggsel_py: UndetectedObject с изменёнными вариантами
    options_api.batch_update_variants_visibility.return_value = UndetectedObject(
        data={"data": [{"id": 32, "status": "hidden"}]}
    )
    options_api.archive_option_variants_asynchronously.return_value = SuccessObject(success=True, job_id="job")
    api.api_v2.async_jobs.get_async_job_result.side_effect = [
        NS(job_id="job", status="pending", results={}),
        NS(job_id="job", status="completed", results={"archived": 1}),
        NS(job_id="job", status="completed", results={}),
    ]
    options = GGSel(api).options(5)
    options._jobs.wait = _fast_wait(options._jobs)

    variants = await options.upsert_variants(3, VariantUpsert(title_ru="В", title_en="V", price=1))
    assert variants[0].id == 31
    sent = options_api.create_or_update_variants.await_args.kwargs["body"]["variants"][0]
    assert sent["id"] is None and sent["discount_type"] == "fixed"
    await options.set_variants_visibility(3, {31: VisibilityStatus.HIDDEN})
    assert options_api.batch_update_variants_visibility.await_args.kwargs["variants"][0]["id"] == 31

    job = await options.archive_variants(3, 31)
    assert job.results == {"archived": 1}
    assert await options.archive_variants(3, 31, wait=False) == "job"
    assert (await options.archive_all_variants(3)).job_id == "job"
    assert options_api.archive_option_variants_asynchronously.await_args.kwargs["delete_all"] is True
    with pytest.raises(ValidationException):
        await options.archive_variants(3)


@async_test
async def test_options_archive_variants_without_job_id():
    """
    Что тестирует:
        Ответ удаления вариантов без job_id.
    Порядок действий:
        GGSel возвращает success без job_id.
    Ожидаемый результат:
        ResponseValidationException: ждать нечего.
    Что предотвращает:
        Бесконечное ожидание задачи с ID None.
    """
    api = fake_api()
    api.api_v2.options.archive_option_variants_asynchronously.return_value = SuccessObject(success=True)
    with pytest.raises(ResponseValidationException):
        await Options(api, offer_id=5).archive_variants(3, 31)


def _fast_wait(jobs: Jobs):
    original = jobs.wait

    async def wait(job_id, **kwargs):
        return await original(job_id, interval=0.001, max_interval=0.002, **kwargs)
    return wait


@async_test
async def test_jobs_wait_success_failure_and_timeout():
    """
    Что тестирует:
        Ожидание фоновой задачи.
    Порядок действий:
        Задача завершается успешно, с ошибкой и не завершается за таймаут; неверные параметры.
    Ожидаемый результат:
        AsyncJobData; ASYNC_JOB_FAILED; ASYNC_JOB_TIMEOUT; INVALID_REQUEST_PARAMETER.
    Что предотвращает:
        Зависание кода пользователя на задаче, которая никогда не завершится.
    """
    api = fake_api()
    jobs = Jobs(api)
    api.api_v2.async_jobs.get_async_job_result.return_value = NS(job_id="j", status="failed", results=None)
    with pytest.raises(ExternalServiceException) as caught:
        await jobs.wait("j")
    assert caught.value.code == ErrorCode.ASYNC_JOB_FAILED

    api.api_v2.async_jobs.get_async_job_result.return_value = NS(job_id="j", status="pending", results={})
    with pytest.raises(ExternalServiceException) as caught:
        await jobs.wait("j", timeout=0.01, interval=0.004, max_interval=0.004)
    assert caught.value.code == ErrorCode.ASYNC_JOB_TIMEOUT

    for kwargs in ({"timeout": 0}, {"interval": 0}, {"interval": 2, "max_interval": 1}):
        with pytest.raises(ValidationException):
            await jobs.wait("j", **kwargs)


def test_facade_builds_sections_for_offer():
    """
    Что тестирует:
        Фасад GGSel: разделы склада и опций для оффера.
    Порядок действий:
        Создаёт stock(offer, variant) и options(offer).
    Ожидаемый результат:
        Разделы знают ID оффера и варианта; опции используют общий раздел jobs.
    Что предотвращает:
        Работу со складом не того оффера.
    """
    ggsel = GGSel(fake_api())
    stock = ggsel.stock(5, 9)
    assert isinstance(stock, Stock) and (stock.offer_id, stock.variant_id) == (5, 9)
    options = ggsel.options(5)
    assert options.offer_id == 5 and options._jobs is ggsel.jobs
    assert isinstance(ggsel.offers, Offers)


def test_order_state_properties():
    """
    Что тестирует:
        Свойства состояния заказа по invoice_state.
    Порядок действий:
        Создаёт OrderData с разными состояниями.
    Ожидаемый результат:
        is_paid для PAID/COMPLETED, is_canceled, is_refunded.
    Что предотвращает:
        Сравнение с «магическими» числами в коде пользователя.
    """
    assert OrderData(content_id=1, invoice_state=InvoiceState.PAID).is_paid
    assert OrderData(content_id=1, invoice_state=4).is_paid
    assert OrderData(content_id=1, invoice_state=InvoiceState.CANCELED).is_canceled
    assert OrderData(content_id=1, invoice_state=InvoiceState.REFUNDED).is_refunded
    assert not OrderData(content_id=1).is_paid


@async_test
async def test_root_categories_request_omits_parent_id(monkeypatch):
    """
    Что тестирует:
        Запрос корневых категорий V2 без `parent_id`.
    Порядок действий:
        Вызывает children() у настоящего AsyncCategories ggsel_py с подменённым вызовом клиента.
    Ожидаемый результат:
        В параметрах нет parent_id, ответ разобран схемой ggsel_py в Page[CategoryData].
    Что предотвращает:
        Пустой список корней: GGSel отдаёт корни только без parent_id (0 и 1 дают []).
    """
    from ggsel_py.api.v2.categories import AsyncCategories
    from ggselflow.api.sections import categories as categories_module

    sent = {}

    async def request_and_parse(client, func_api, schema):
        sent.update(func_api())
        return page_response([{"id": 33627, "title": "Игры", "has_children": True}])

    monkeypatch.setattr(categories_module.ggsel_handlers, "async_request_and_parse", request_and_parse)
    api = fake_api()
    api.api_v2.categories = AsyncCategories(client=object())
    page = await GGSel(api).categories.children(limit=5)
    assert page.items[0].title == "Игры"
    assert sent["params"] == {"page": 1, "limit": 5}
    assert sent["route"] == "categories"


@async_test
async def test_stock_archive_waits_until_items_disappear(monkeypatch):
    """
    Что тестирует:
        Ожидание фактического удаления товаров после archive()/archive_all().
    Порядок действий:
        Список товаров меняется: сначала товар ещё есть, затем его нет; затем товар не исчезает.
    Ожидаемый результат:
        archive() и archive_all() возвращаются после исчезновения товаров; без исчезновения —
        ExternalServiceException(ASYNC_JOB_TIMEOUT).
    Что предотвращает:
        Живой баг: GGSel убирает товары с задержкой, и коды, добавленные сразу после archive_all(),
        удалялись вместе со старыми.
    """
    from ggselflow.api.sections import stock as stock_module

    sleeps = []

    async def fast_sleep(delay):
        await asyncio.sleep(0)
        sleeps.append(delay)

    monkeypatch.setattr(stock_module, "sleep", fast_sleep)
    api = fake_api()
    products = api.api_v2.products
    products.archive_products.return_value = SuccessObject(success=True)
    item, other = {"id": 1, "value": "A"}, {"id": 2, "value": "B"}
    products.list_products.side_effect = [
        NS(data=[item, other]), NS(data=[other]),                # archive(1): товар 1 исчезает со второй проверки
        NS(data=[other]), NS(data=[]),                          # archive_all(): список пустеет
    ]
    stock = GGSel(api).stock(5)
    await stock.archive(1)
    await stock.archive_all()
    assert sleeps == [0.25, 0.25]

    products.list_products.side_effect = None
    products.list_products.return_value = NS(data=[other])
    with pytest.raises(ExternalServiceException) as caught:
        await stock.archive_all(timeout=0.001)
    assert caught.value.code == ErrorCode.ASYNC_JOB_TIMEOUT
    assert caught.value.context["left"] == 1


@async_test
async def test_jobs_get_parses_wrapped_response_and_json_results():
    """
    Что тестирует:
        Разбор живого ответа get_async_job_result.
    Порядок действий:
        Ответ UndetectedObject с `data` и `results` строкой JSON; ответ схемы ggsel_py;
        results — неразбираемая строка, пустая строка и JSON-не-словарь.
    Ожидаемый результат:
        AsyncJobData с results-словарём во всех случаях.
    Что предотвращает:
        Живой баг: ожидание задачи падало с «неожиданным форматом» после успешного удаления вариантов.
    """
    from ggselflow.models.api import AsyncJobData

    api = fake_api()
    api.api_v2.async_jobs.get_async_job_result.return_value = UndetectedObject(data={"data": {
        "job_id": "j", "status": "completed", "results": '{"archived_option_variants_count":1}',
    }})
    job = await Jobs(api).get("j")
    assert job.results == {"archived_option_variants_count": 1}

    api.api_v2.async_jobs.get_async_job_result.return_value = NS(job_id="j", status="pending", results=None)
    assert (await Jobs(api).get("j")).results is None

    assert AsyncJobData(job_id="j", status="failed", results="oops").results == {"value": "oops"}
    assert AsyncJobData(job_id="j", status="failed", results=" ").results == {}
    assert AsyncJobData(job_id="j", status="failed", results="[1]").results == {"value": [1]}
