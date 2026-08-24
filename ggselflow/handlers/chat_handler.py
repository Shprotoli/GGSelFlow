from asyncio import gather
from dataclasses import asdict
from typing import Coroutine

from ggsel_py.schemas.v1.info_order_object import InfoOrderObject
from ggsel_py.schemas.v1.messages_object import MessagesObject
from ggsel_py.schemas.v1.offer_object import OfferObject
from ggsel_py.schemas.v1.unique_code_object import UniqueCodeObject
from ggsel_py.tools.handlers import ApiResult

from ggselflow.other.typing import EmptySet, EmptyList
from ggselflow.handlers.handler import Handler
from ggselflow.handlers.cache import ChatCache
from ggselflow.other.logger.loggers import GLogger, TimeLogger
from ggselflow.other.models.handler.message import (
    MessageContext,
    MessageData,
    OrderData as MessageOrderData,
    ProductData,
    UniqueCodeData,
)
from ggselflow.other.models.api.item import ChatItem

logger = GLogger(__name__)


class ChatHandler(Handler):
    HANDLER_TITLE = "chats"

    async def _fetch_chat_context_data(
            self,
            message_tasks: list[Coroutine],
            order_tasks: list[Coroutine],
            /,
    ) -> tuple[list[MessagesObject], list[InfoOrderObject], list[OfferObject], list[UniqueCodeObject]]:
        """
        Получает данные, необходимые для формирования контекста сообщений.

        Метод выполняет запросы для получения сообщений и информации о заказах,
        после чего получает информацию о продуктах, связанных с заказами.

        :param message_tasks:
            Список корутин запросов для получения сообщений.

        :param order_tasks:
            Список корутин запросов для получения информации о заказах.

        :return:
            Кортеж из трёх списков:
            - messages — полученные сообщения;
            - orders — полученная информация о заказах;
            - order_products — информация о продуктах, связанных с заказами.
        """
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

        check_unique_code = await gather(
            *[
                self.api.api_v1.orders.check_unique_code(order.content['name'])
                for order in orders
            ]
        )

        return messages, orders, order_products, check_unique_code

    def _build_message_contexts(
            self,
            emails: list[str],

            messages: list[MessagesObject],
            orders: list[InfoOrderObject],
            products: list[OfferObject],
            check_unique_code: list[UniqueCodeObject],
    ) -> tuple[list[MessageContext], set[str]]:
        """
        Формирует контексты сообщений на основе полученных данных.

        Метод объединяет сообщения, заказы и информацию о продуктах,
        валидирует полученные данные и создаёт объекты MessageContext.

        :param emails:
            Список email пользователей, соответствующий полученным сообщениям,
            заказам и продуктам.

        :param messages:
            Список объектов с сообщениями пользователей.

        :param orders:
            Список объектов с информацией о заказах.

        :param products:
            Список объектов с информацией о продуктах.

        :return:
            Кортеж из двух значений:
            - contexts — список сформированных контекстов сообщений;
            - retry_emails — множество email пользователей, для которых
              не удалось корректно сформировать контекст.
        """
        contexts: list[MessageContext] = []
        retry_emails = set()

        for email, messages_obj, order_obj, product_obj, unique_code_obj in zip(emails, messages, orders, products,
                                                                                check_unique_code):
            try:
                for message in messages_obj.messages:
                    contexts.append(
                        MessageContext(
                            message=MessageData.model_validate(message),
                            order=MessageOrderData.model_validate(order_obj.content),
                            product=ProductData.model_validate(product_obj.product),
                            unique_code=UniqueCodeData.model_validate(asdict(unique_code_obj))
                        )
                    )
            except (AttributeError, KeyError):
                retry_emails.add(email)
                logger.warning(f"Чат пользователя {email} не был корректно получен от GGSel API, вызвано исключение")

        return contexts, retry_emails

    def _prepare_new_chat_requests(self, result: ApiResult, last_events: EmptySet[str], new_events: EmptyList[str]) \
            -> tuple[list[Coroutine], list[Coroutine]]:
        """
        Подготавливает API-запросы для получения полной информации о новых сообщениях.

        Метод проверяет чаты по состоянию cache, определяет новые сообщения,
        обновляет cache и формирует корутины запросов к GGSel API.

        :param result:
            Ответ от GGSel API в формате объекта, который хранит информацию о непрочитанных чатах

        :param last_events (передается пустым и заполняется в данном методе!):
            Множество email пользователей, чаты которых присутствуют
            среди полученных событий. Заполняется внутри метода.

        :param new_events (передается пустым и заполняется в данном методе!):
            Список email пользователей, для которых обнаружены новые сообщения.
            Заполняется внутри метода.

        :return:
            Кортеж из двух списков корутин:
            - message_tasks — запросы на получение новых сообщений;
            - order_tasks — запросы на получение информации о заказах.
        """
        cache_: ChatCache = self._cache
        chats: list[ChatItem] = result.items

        message_tasks: list[Coroutine] = []
        order_tasks: list[Coroutine] = []

        for chat in chats:
            invoice_id: int = chat['id_i']
            email: str = chat['email']
            last_active: str = chat['last_message']

            last_events.add(email)

            if not cache_.get(email) or not cache_.value_equals(email, last_active):
                logger.info(
                    f"Обнаружено новое сообщение от [email: {email} | ID заказа: {invoice_id}], делаем запросы для получения данных")

                cache_.add(email, last_active)
                new_events.append(email)

                message_tasks.append(
                    self.api.api_v1.chats.list_messages(id_i=invoice_id, newer=True)
                )
                order_tasks.append(
                    self.api.api_v1.orders.order_info(invoice_id=invoice_id)
                )

        logger.debug(
            f"Количество непрочитанный чатов {len(chats)}(+{len(message_tasks)})")

        return message_tasks, order_tasks

    async def _dispatch(self, result: ApiResult):
        cache_: ChatCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                last_events_emails = set()
                new_events_emails = []

                # Внутри функции меняется `last_events_emails` и `new_events_emails`!!!
                message_tasks, order_tasks = self._prepare_new_chat_requests(
                    result,
                    last_events=last_events_emails,
                    new_events=new_events_emails,
                )

                messages, orders, products, check_unique_code = await self._fetch_chat_context_data(message_tasks,
                                                                                                    order_tasks)
                messages_contexts, retry_emails = self._build_message_contexts(
                    new_events_emails, messages, orders, products, check_unique_code,
                )

                for email in retry_emails:
                    cache_.delete(email)

                cache_.sync_state(last_events_emails)

                if self._success_iteration:
                    self._notify(messages_contexts)
        except AttributeError as e:
            logger.exception(f"Возникло исключение <{e}> | Аргумент <{e.name}> | Значение переменной <{e.obj}>", e)

            cache_.recover()
        else:
            self._success_iteration += 1 if not retry_emails else 0
            if not cache_.state_and_backup_equals():
                cache_.backup_state()
