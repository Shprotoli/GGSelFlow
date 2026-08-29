from asyncio import gather
from typing import Coroutine

from ggsel_py.schemas.v1.messages_object import MessagesObject
from ggsel_py.tools.handlers import ApiResult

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
            emails: list[str],

            chats: list[ChatData],
            messages: list[MessagesObject],
    ) -> tuple[list[MessageHandlerResult], set[str]]:
        """
        Формирует контексты сообщений на основе полученных данных.

        Метод объединяет сообщения, заказы и информацию о продуктах,
        валидирует полученные данные и создаёт объекты MessageHandlerResult.

        :param emails:
            Список email пользователей, соответствующий полученным сообщениям,
            заказам и продуктам.

        :param messages:
            Список объектов с сообщениями пользователей.

        :return:
            Кортеж из двух значений:
            - contexts — список сформированных контекстов сообщений;
            - retry_emails — множество email пользователей, для которых
              не удалось корректно сформировать контекст.
        """
        contexts: list[MessageHandlerResult] = []
        retry_emails = set()

        for email, messages_obj in zip(
                emails,
                messages,
        ):
            try:
                for chat, message in zip(chats, messages_obj.messages):
                    contexts.append(
                        MessageHandlerResult(
                            chat=chat,
                            result_api=MessageData.model_validate(message)
                        )
                    )
            except (AttributeError, KeyError):
                retry_emails.add(email)
                logger.warning(f"Чат пользователя {email} не был корректно получен от GGSel API, вызвано исключение")

        return contexts, retry_emails

    def _prepare_new_chat_requests(self, result: ApiResult, last_events: EmptySet[str], new_events: EmptyList[str]) \
            -> tuple[list[ChatData], list[Coroutine]]:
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
            - messages_tasks — запросы на получение новых сообщений;
            - order_tasks — запросы на получение информации о заказах.
        """
        cache_: ChatCache = self._cache
        chats: list[ChatItem] = result.items

        chats_info: list[dict] = []
        messages_tasks: list[Coroutine] = []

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

                chats_info.append(chat)
                messages_tasks.append(
                    self.api.api_v1.chats.list_messages(id_i=invoice_id, newer=True)
                )

        logger.debug(
            f"Количество непрочитанный чатов {len(chats)}(+{len(messages_tasks)})")

        return chats_info, messages_tasks

    async def _dispatch(self, result: ApiResult):
        cache_: ChatCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                last_events_emails = set()
                new_events_emails = []

                # Внутри функции меняется `last_events_emails` и `new_events_emails`!!!
                chats_info, messages_tasks = self._prepare_new_chat_requests(
                    result,
                    last_events=last_events_emails,
                    new_events=new_events_emails,
                )

                messages = await gather(*messages_tasks)
                messages_contexts, retry_emails = self._build_message_contexts(
                    new_events_emails, chats_info, messages,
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
