from asyncio import CancelledError, gather
from typing import Any, Callable, Coroutine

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
from ggselflow.handlers.cache import Cache, ChatCache
from ggselflow.other.logger.loggers import GLogger, TimeLogger
from ggselflow.other.models import MessageHandlerResult
from ggselflow.other.models.api import ChatData, MessageData

logger = GLogger(__name__)

# Сколько чатов помнят ID последнего доставленного сообщения; самые старые записи вытесняются
MAX_TRACKED_CHATS = 10_000


class ChatHandler(Handler):
    HANDLER_TITLE = "chats"

    def __init__(
            self,
            func_api: Callable,
            args_api_func: dict,
            api_master: Any,
            cache: Cache,
            receive_unread_on_start: bool = False,
    ):
        """
        :param receive_unread_on_start:
            Режим отладки. ``False`` (по умолчанию) — доставляются только сообщения, пришедшие после запуска:
            непрочитанные сообщения из первого снимка чатов запоминаются без уведомлений.
            ``True`` — на первой итерации доставляются все непрочитанные сообщения, чтобы проверить
            бизнес-логику на уже существующих чатах.
        """
        super().__init__(func_api, args_api_func, api_master, cache)

        self._receive_unread_on_start = receive_unread_on_start
        # ID последнего доставленного (или пропущенного при старте) сообщения по ID заказа.
        # `list_messages(newer=True)` возвращает все непрочитанные сообщения чата, а не только новые,
        # поэтому без этой отметки старые непрочитанные приходили бы повторно с каждым новым сообщением.
        self._last_message_ids: dict[int, int] = {}
        # Чаты первого снимка, чьи непрочитанные сообщения пришли до запуска; `None` — снимка ещё не было
        self._startup_invoice_ids: set[int] | None = None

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

    def _remember_startup_chats(self, last_events_invoice_ids: set[int]):
        """
        Запоминает чаты первого снимка: их непрочитанные сообщения пришли до запуска и не доставляются.
        Чат, исчезнувший из непрочитанных, больше не считается стартовым: его старые сообщения прочитаны.
        """
        if self._startup_invoice_ids is None:
            self._startup_invoice_ids = set() if self._receive_unread_on_start else set(last_events_invoice_ids)
        else:
            self._startup_invoice_ids &= last_events_invoice_ids

    def _select_new_messages(
            self,
            invoice_id: int,
            contexts: list[MessageHandlerResult],
    ) -> list[MessageHandlerResult]:
        """
        Оставляет сообщения, которые ещё не доставлялись, и сдвигает отметку последнего сообщения чата.

        Для чата из первого снимка (сообщения до запуска) отметка только запоминается, без уведомлений.
        """
        last_message_id = self._last_message_ids.get(invoice_id)
        new_contexts = sorted(
            (
                context for context in contexts
                if last_message_id is None or context.result_api.id > last_message_id
            ),
            key=lambda context: context.result_api.id,
        )

        if new_contexts:
            # Переставляем ключ в конец словаря, чтобы вытеснялись давно неактивные чаты
            self._last_message_ids.pop(invoice_id, None)
            self._last_message_ids[invoice_id] = new_contexts[-1].result_api.id
            while len(self._last_message_ids) > MAX_TRACKED_CHATS:
                self._last_message_ids.pop(next(iter(self._last_message_ids)))

        if invoice_id in self._startup_invoice_ids:
            self._startup_invoice_ids.discard(invoice_id)
            if new_contexts:
                logger.info(
                    f"Пропущено {len(new_contexts)} непрочитанных сообщений, полученных до запуска [ID заказа: {invoice_id}]"
                )
            return []

        return new_contexts

    async def _process_chat(
            self,
            invoice_id: int,
            chat: ChatData,
            messages_request: Coroutine,
    ) -> bool:
        """
        Получает сообщения одного чата и сразу уведомляет о новых, не дожидаясь остальных чатов.

        :return: ``True``, если сообщения чата получены и разобраны; ``False`` — чат нужно запросить повторно.
        """
        try:
            messages = await messages_request
        except CancelledError:
            raise
        except ProjectException as error:
            logger.warning(
                f"Не удалось получить сообщения чата заказа {invoice_id} [{error.code}], повторим на следующем опросе"
            )
            return False

        contexts, retry_invoice_ids = self._build_message_contexts([invoice_id], [chat], [messages])
        if retry_invoice_ids:
            return False

        self._notify(self._select_new_messages(invoice_id, contexts))
        return True

    async def _dispatch(self, result: ApiResult):
        cache_: ChatCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                last_events_invoice_ids = set()
                new_events_invoice_ids = []
                state_before = cache_.snapshot()

                # Внутри функции меняется `last_events_invoice_ids` и `new_events_invoice_ids`!!!
                chats_info, messages_tasks = self._prepare_new_chat_requests(
                    result,
                    last_events=last_events_invoice_ids,
                    new_events=new_events_invoice_ids,
                )
                self._remember_startup_chats(last_events_invoice_ids)

                # Чаты обрабатываются независимо: сбой одного не отменяет уже полученные сообщения других
                processed = await gather(*(
                    self._process_chat(invoice_id, chat, request)
                    for invoice_id, chat, request in zip(new_events_invoice_ids, chats_info, messages_tasks)
                ))
                retry_invoice_ids = {
                    invoice_id
                    for invoice_id, is_processed in zip(new_events_invoice_ids, processed)
                    if not is_processed
                }

                # Маркер чата откатывается к прежнему значению, чтобы следующий опрос запросил его снова
                for invoice_id in retry_invoice_ids:
                    cache_.rollback_key(invoice_id, state_before)

                cache_.sync_state(last_events_invoice_ids)
        except (ProjectException, AttributeError, KeyError, TypeError, ValueError, ValidationError) as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                logger,
            )
        else:
            self._finish_iteration(increment=0 if retry_invoice_ids else 1)
