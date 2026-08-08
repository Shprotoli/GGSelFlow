from abc import ABC, abstractmethod
from asyncio import create_task, gather, Task
from functools import partial
from typing import Callable

from ggsel_py import GgselApiMaster
from ggsel_py.schemas.v1.info_order_object import InfoOrderObject
from ggsel_py.schemas.v1.messages_object import MessagesObject
from ggsel_py.schemas.v1.offer_object import OfferObject
from ggsel_py.tools.handlers import ApiResult

from ggselflow.handlers.cache import Cache, ChatCache, OrderCache
from ggselflow.other.logger.loggers import GLogger, TimeLogger
from ggselflow.other.models.handler.message import MessageContext, MessageData, OrderData as MessageOrderData, \
    ProductData
from ggselflow.other.models.handler.order import OrderContext, OrderData
from ggselflow.other.models.api.item import ChatItem, InvoiceItem, ProductItem

logger = GLogger(__name__)


class Handler(ABC):
    HANDLER_TITLE: str

    def __init__(
            self,
            func_api: Callable,
            args_api_func: dict,
            api_master: GgselApiMaster,
            cache: Cache,
    ):
        self._func_api = func_api
        self._args_api_func = args_api_func

        self._register_function = []

        self.api = api_master

        self._cache = cache

    def update(self, callback: Callable):
        task = create_task(self._update())
        task.add_done_callback(
            partial(
                callback,
                dispatch_func=self.dispatch,
            )
        )

    def dispatch(self, result_main: ApiResult, task_queue_: dict):
        task = create_task(self._dispatch(result_main))

        def add_in_task_queue(_: Task):
            task_queue_[self.HANDLER_TITLE] = self

        task.add_done_callback(add_in_task_queue)

    def register(self, func: Callable, parameters: dict):
        self._register((func, parameters))

    def _register(self, function_call: tuple[Callable, dict]):
        self._register_function.append(function_call)

        logger.info(
            f"Функция {function_call[0]} с параметрами {function_call[1]} зарегистрирована в обработчике <class: {self.__class__.__name__}>")

    async def _update(self):
        try:
            return await self._func_api(**self._args_api_func)
        except Exception:
            raise

    @abstractmethod
    async def _dispatch(self, result: ApiResult):
        pass


class OrderHandler(Handler):
    HANDLER_TITLE = "order"

    async def _dispatch(self, result: ApiResult):
        cache_: OrderCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                sales: list[InvoiceItem] = result.sales

                invoice_orders = []
                tasks_orders = []

                for sale in sales:
                    id_i: int = sale['invoice_id']
                    date_sale: str = sale['date']

                    invoice_orders.append(sale['product'])

                    if not cache_.get(id_i) or not cache_.value_equals(id_i, date_sale):
                        logger.info(
                            f"Обнаружен новый заказ [invoice_id: {id_i} | Дата: {date_sale}]")

                        cache_.add(id_i, date_sale)

                        tasks_orders.append(
                            self.api.api_v1.orders.order_info(invoice_id=id_i)
                        )

                logger.debug(
                    f"Количество новых заказов {len(tasks_orders)}")

                orders = await gather(*tasks_orders)

                order_contexts = (
                    OrderContext(order=OrderData.model_validate(order.content),
                                 product=ProductItem.model_validate(invoice))
                    for order, invoice in zip(orders, invoice_orders)
                )

                for context in order_contexts:
                    for func, parameters in self._register_function:
                        if context.contains(**parameters):
                            func(context)
        except AttributeError as e:
            logger.exception(f"Возникло исключение <{e}> | Аргумент <{e.name}> | Значение переменной <{e.obj}>", e)

            cache_.recover()
        else:
            if not cache_.state_and_backup_equals():
                cache_.backup_state()


class ChatHandler(Handler):
    HANDLER_TITLE = "chats"

    async def _fetch_chat_context_data(
            self,
            message_tasks: list,
            order_tasks: list,
            /,
    ) -> tuple[list[MessagesObject], list[InfoOrderObject], list[OfferObject]]:
        messages_info: list[MessagesObject]
        orders_info: list[InfoOrderObject]
        products_info: list[OfferObject]

        messages, orders = await gather(
            gather(*message_tasks),
            gather(*order_tasks),
        )

        product_ids = {order.content['item_id'] for order in orders}

        products = await gather(
            *[
                self.api.api_v1.products.product_info(product_id)
                for product_id in product_ids
            ]
        )

        products_by_id = {
            product.product['id']: product
            for product in products
        }

        order_products = [
            products_by_id[order.content['item_id']]
            for order in orders
        ]

        return messages, orders, order_products

    def _build_message_contexts(
            self,
            messages: list[MessagesObject],
            orders: list[InfoOrderObject],
            products: list[OfferObject],
    ) -> list[MessageContext]:
        contexts: list[MessageContext] = []

        for messages_obj, order_obj, product_obj in zip(messages, orders, products):
            for message in messages_obj.messages:
                contexts.append(
                    MessageContext(
                        message=MessageData.model_validate(message),
                        order=MessageOrderData.model_validate(order_obj.content),
                        product=ProductData.model_validate(product_obj.product),
                    )
                )

        return contexts

    async def _dispatch(self, result: ApiResult):
        cache_: ChatCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                chats: list[ChatItem] = result.items
                tasks_messages = []
                tasks_orders = []
                last_events_keys = set()

                for chat in chats:
                    id_i: int = chat['id_i']
                    email: str = chat['email']
                    last_active: str = chat['last_message']

                    last_events_keys.add(email)

                    if not cache_.get(email) or not cache_.value_equals(email, last_active):
                        logger.info(
                            f"Обнаружено новое сообщение от [email: {email} | ID заказа: {id_i}], делаем запросы для получения данных")

                        cache_.add(email, last_active)

                        tasks_messages.append(
                            self.api.api_v1.chats.list_messages(id_i=id_i, newer=True)
                        )
                        tasks_orders.append(
                            self.api.api_v1.orders.order_info(invoice_id=id_i)
                        )

                logger.debug(
                    f"Количество непрочитанный чатов {len(chats)}(+{len(tasks_messages)})")

                messages, orders, products = await self._fetch_chat_context_data(tasks_messages, tasks_orders)
                messages_contexts = self._build_message_contexts(messages, orders, products)

                cache_.sync_state(last_events_keys)

                for context in messages_contexts:
                    for func, parameters in self._register_function:
                        if context.contains(**parameters):
                            func(context)
        except AttributeError as e:
            logger.exception(f"Возникло исключение <{e}> | Аргумент <{e.name}> | Значение переменной <{e.obj}>", e)

            cache_.recover()
        else:
            if not cache_.state_and_backup_equals():
                cache_.backup_state()
