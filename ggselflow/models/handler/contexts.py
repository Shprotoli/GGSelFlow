"""Ленивые контексты результатов событий: какой запрос GGSel API стоит за каждым `*_ctx`."""
from ggselflow.api.contexts import Context, ContextName, response_data
from ggselflow.enums import Operation
from ggselflow.models.api import ChatHistoryData, OrderData, ProductInfoData, UniqueCodeData

ORDER_CONTEXT = Context(
    name=ContextName.ORDER,
    model=OrderData,
    operation=Operation.ORDER_INFO,
    request=lambda api, invoice_id: api.api_v1.orders.order_info(invoice_id=invoice_id),
    extract=lambda response: response_data(response, "content"),
    ttl=60,
)

UNIQUE_CODE_CONTEXT = Context(
    name=ContextName.UNIQUE_CODE,
    model=UniqueCodeData,
    operation=Operation.CHECK_UNIQUE_CODE,
    request=lambda api, unique_code: api.api_v1.orders.check_unique_code(unique_code=unique_code),
    extract=lambda response: response_data(response, "content"),
    ttl=60,
)

PRODUCT_CONTEXT = Context(
    name=ContextName.PRODUCT,
    model=ProductInfoData,
    operation=Operation.PRODUCT_INFO,
    request=lambda api, product_id: api.api_v1.products.product_info(product_id=product_id),
    extract=lambda response: response_data(response, "product"),
    ttl=300,
)

CHAT_HISTORY_CONTEXT = Context(
    name=ContextName.CHAT_HISTORY,
    model=ChatHistoryData,
    operation=Operation.LIST_MESSAGES,
    request=lambda api, invoice_id: api.api_v1.chats.list_messages(id_i=invoice_id, count=100),
    extract=lambda response: {"messages": response.messages},
    ttl=5,
)
