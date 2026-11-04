"""Ленивые контексты результатов событий: какой запрос GGSel API стоит за каждым `*_ctx`."""
from ggselflow.api.contexts import NEVER_EXPIRES, Context, ContextName, response_data
from ggselflow.enums import Operation
from ggselflow.models.api import (
    BalanceData,
    ChatHistoryData,
    OfferData,
    OfferOptionsData,
    OrderData,
    ProductInfoData,
    ReviewsSummaryData,
    UniqueCodeData,
)

ORDER_CONTEXT = Context(
    name=ContextName.ORDER,
    model=OrderData,
    operation=Operation.ORDER_INFO,
    request=lambda api, invoice_id: api.api_v1.orders.order_info(invoice_id=invoice_id),
    extract=lambda response: response_data(response, "content"),
    # Меняются только статус оплаты, отзыв, состояние кода и блокировка: редкое обновление
    ttl=120,
)

UNIQUE_CODE_CONTEXT = Context(
    name=ContextName.UNIQUE_CODE,
    model=UniqueCodeData,
    operation=Operation.CHECK_UNIQUE_CODE,
    request=lambda api, unique_code: api.api_v1.orders.check_unique_code(unique_code=unique_code),
    extract=lambda response: response_data(response, "content"),
    # Данные кода постоянны; свежее `unique_code_state` после проверки кода — через invalidate
    ttl=NEVER_EXPIRES,
)

PRODUCT_CONTEXT = Context(
    name=ContextName.PRODUCT,
    model=ProductInfoData,
    operation=Operation.PRODUCT_INFO,
    request=lambda api, product_id: api.api_v1.products.product_info(product_id=product_id),
    extract=lambda response: response_data(response, "product"),
    # Общий для всех заказов и чатов товара; меняются наличие, цена и статистика
    ttl=300,
)

CHAT_HISTORY_CONTEXT = Context(
    name=ContextName.CHAT_HISTORY,
    model=ChatHistoryData,
    operation=Operation.LIST_MESSAGES,
    request=lambda api, invoice_id: api.api_v1.chats.list_messages(id_i=invoice_id, count=100),
    extract=lambda response: {"messages": response.messages},
    # Меняется с каждым сообщением: общий ответ только у событий одного опроса, срок не нужен
    ttl=NEVER_EXPIRES,
    fresh_per_event=True,
    # Запись нужна только событиям своего опроса; лимит лишь ограничивает память под истории прошлых опросов
    max_entries=16,
)

OFFER_CONTEXT = Context(
    name=ContextName.OFFER,
    model=OfferData,
    operation=Operation.GET_OFFER,
    # ID оффера V2 совпадает с ID товара V1 (живой тест ggsel_py), поэтому ключ — product_id события
    request=lambda api, offer_id: api.api_v2.offers.get_offer(id=offer_id),
    extract=lambda response: response_data(response, "data"),
    # Статус, остаток и цена меняются редко; изменения через bot.ggsel сбрасывают запись сразу
    ttl=120,
)

OPTIONS_CONTEXT = Context(
    name=ContextName.OPTIONS,
    model=OfferOptionsData,
    operation=Operation.LIST_OPTIONS,
    request=lambda api, offer_id: api.api_v2.options.list_active_offer_options(offer_id=offer_id),
    extract=lambda response: {"options": response_data(response, "data")},
    ttl=300,
)

REVIEWS_CONTEXT = Context(
    name=ContextName.REVIEWS_SUMMARY,
    model=ReviewsSummaryData,
    operation=Operation.USER_REVIEWS,
    # Первая страница отзывов со сводкой рейтинга товара; только для `bot.ggsel.reviews.summary()`:
    # это все отзывы товара, а не отзыв на заказ события, поэтому контекстом результата не является
    request=lambda api, product_id: api.api_v1.reviews.user_reviews(product_id=product_id),
    extract=lambda response: response_data(response),
    ttl=600,
)

BALANCE_CONTEXT = Context(
    name=ContextName.BALANCE,
    model=BalanceData,
    operation=Operation.SELLER_BALANCE,
    # Баланс один на продавца: ключ не нужен (None)
    request=lambda api, _: api.api_v1.account.seller_balance_info(),
    extract=lambda response: response_data(response, "content"),
    ttl=30,
)
