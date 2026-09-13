from asyncio import gather
from typing import Coroutine

from pydantic import ValidationError
from ggsel_py.schemas.v1.messages_object import MessagesObject
from ggsel_py.tools.handlers import ApiResult

from ggselflow.exceptions import (
    ProjectException,
    ResponseValidationException,
)
from ggselflow.other.tool.project.validation import call_ggsel_api, to_project_exception
from ggselflow.other.typing import EmptySet, EmptyList, ChatItem
from ggselflow.handlers.handler import Handler
from ggselflow.handlers.cache import ChatCache
from ggselflow.other.logger.loggers import GLogger, TimeLogger
from ggselflow.other.models import MessageHandlerResult
from ggselflow.other.models.api import ChatData, MessageData

logger = GLogger(__name__)


class ChatHandler(Handler):
    HANDLER_TITLE = "chats"

    def _build_message_contexts(
            self,
            invoice_ids: list[int],

            chats: list[ChatData],
            messages: list[MessagesObject],
    ) -> tuple[list[MessageHandlerResult], set[int]]:
        """
        Формирует контексты сообщений на основе полученных данных.

        Метод объединяет сообщения, заказы и информацию о продуктах,
        валидирует полученные данные и создаёт объекты MessageHandlerResult.

        :param invoice_ids:
            Список уникальных ID заказов, соответствующий полученным сообщениям.

        :param messages:
            Список объектов с сообщениями пользователей.

        :return:
            Кортеж из двух значений:
            - contexts — список сформированных контекстов сообщений;
            - retry_invoice_ids — множество ID заказов, для которых
              не удалось корректно сформировать контекст.
        """
        contexts: list[MessageHandlerResult] = []
        retry_invoice_ids = set()

        if len(invoice_ids) != len(chats) or len(chats) != len(messages):
            raise ResponseValidationException(
                "Количество чатов и ответов со списками сообщений не совпадает.",
                code="CHAT_RESPONSE_COUNT_MISMATCH",
            )

        for invoice_id, chat, messages_obj in zip(invoice_ids, chats, messages):
            try:
                chat_contexts: list[MessageHandlerResult] = []
                for message in messages_obj.messages:
                    context = MessageHandlerResult(
                        chat=chat,
                        result_api=MessageData.model_validate(message),
                    )
                    context.bind_api(self.api)
                    chat_contexts.append(context)
                contexts.extend(chat_contexts)
            except (AttributeError, KeyError, TypeError, ValidationError):
                retry_invoice_ids.add(invoice_id)
                logger.warning(
                    f"Чат заказа {invoice_id} не был корректно получен от GGSel API, вызвано исключение"
                )

        return contexts, retry_invoice_ids

    def _prepare_new_chat_requests(self, result: ApiResult, last_events: EmptySet[int], new_events: EmptyList[int]) \
            -> tuple[list[ChatData], list[Coroutine]]:
        """
        Подготавливает API-запросы для получения полной информации о новых сообщениях.

        Метод проверяет чаты по состоянию cache, определяет новые сообщения,
        обновляет cache и формирует корутины запросов к GGSel API.

        :param result:
            Ответ от GGSel API в формате объекта, который хранит информацию о непрочитанных чатах

        :param last_events (передается пустым и заполняется в данном методе!):
            Множество уникальных ID заказов, чаты которых присутствуют
            среди полученных событий. Заполняется внутри метода.

        :param new_events (передается пустым и заполняется в данном методе!):
            Список уникальных ID заказов, для которых обнаружены новые сообщения.
            Заполняется внутри метода.

        :return:
            Кортеж из данных чатов и списка корутин:
            - messages_tasks — запросы на получение новых сообщений;
            - chats_info — данные чатов, соответствующие этим запросам.
        """
        cache_: ChatCache = self._cache
        chats: list[ChatItem] = result.items
        if not isinstance(chats, list):
            raise ResponseValidationException(
                "GGSel API вернул список чатов в неверном формате.",
                code="INVALID_CHATS_RESPONSE",
            )

        chats_info: list[ChatData] = []
        messages_tasks: list[Coroutine] = []

        for chat in chats:
            try:
                chat_data = ChatData.model_validate(chat)
            except ValidationError as error:
                raise ResponseValidationException(
                    "GGSel API вернул чат в неверном формате.",
                    code="INVALID_CHAT_ITEM",
                    cause=error,
                ) from error

            invoice_id = chat_data.id_i
            last_active = chat_data.last_message

            last_events.add(invoice_id)

            if not cache_.has_key(invoice_id) or not cache_.value_equals(invoice_id, last_active):
                logger.info(
                    f"Обнаружено новое сообщение [ID заказа: {invoice_id}], делаем запросы для получения данных")

                cache_.add(invoice_id, last_active)
                new_events.append(invoice_id)

                chats_info.append(chat_data)
                messages_tasks.append(
                    call_ggsel_api(
                        "list_messages",
                        self.api.api_v1.chats.list_messages(id_i=invoice_id, newer=True),
                    )
                )

        logger.debug(
            f"Количество непрочитанный чатов {len(chats)}(+{len(messages_tasks)})")

        return chats_info, messages_tasks

    async def _dispatch(self, result: ApiResult):
        cache_: ChatCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                last_events_invoice_ids = set()
                new_events_invoice_ids = []

                # Внутри функции меняется `last_events_invoice_ids` и `new_events_invoice_ids`!!!
                chats_info, messages_tasks = self._prepare_new_chat_requests(
                    result,
                    last_events=last_events_invoice_ids,
                    new_events=new_events_invoice_ids,
                )

                messages = await gather(*messages_tasks)
                messages_contexts, retry_invoice_ids = self._build_message_contexts(
                    new_events_invoice_ids, chats_info, messages,
                )

                for invoice_id in retry_invoice_ids:
                    cache_.delete(invoice_id)

                cache_.sync_state(last_events_invoice_ids)

                if self.is_warmed_up:
                    self._notify(messages_contexts)
        except (ProjectException, AttributeError, KeyError, TypeError, ValueError, ValidationError) as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                logger,
            )
        else:
            self._finish_iteration(increment=0 if retry_invoice_ids else 1)
