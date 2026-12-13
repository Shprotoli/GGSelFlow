from asyncio import CancelledError, create_task, gather
from typing import Any, Awaitable, Callable, Coroutine

from pydantic import ValidationError
from ggsel_py.schemas.v1.messages_object import MessagesObject
from ggsel_py.tools.handlers import ApiResult

from ggselflow.enums import EventType, Operation
from ggselflow.exceptions import ErrorCode, ProjectException, ResponseValidationException
from ggselflow.api.contexts import ContextCache
from ggselflow.api.calls import call_ggsel_api, parse_items
from ggselflow.typing import EmptySet, EmptyList, ChatItem
from ggselflow.handlers.handler import Handler
from ggselflow.handlers.seen_events import SeenEvents, SeenChats
from ggselflow.logger.loggers import GLogger, TimeLogger
from ggselflow.models import MessageHandlerResult
from ggselflow.models.api import ChatData, MessageData

logger = GLogger(__name__)

# Сколько чатов помнят ID последнего доставленного сообщения; самые старые записи вытесняются
MAX_TRACKED_CHATS = 10_000


class ChatHandler(Handler):
    HANDLER_TITLE = EventType.MESSAGE
    API_OPERATION = Operation.LIST_CHATS

    def __init__(
            self,
            func_api: Callable,
            args_api_func: dict,
            api_master: Any,
            seen: SeenEvents,
            receive_unread_on_start: bool = False,
            context_cache: ContextCache | None = None,
    ):
        """
        :param receive_unread_on_start:
            Режим отладки. ``False`` (по умолчанию) — доставляются только сообщения, пришедшие после запуска:
            непрочитанные сообщения из первого снимка чатов запоминаются без уведомлений.
            ``True`` — на первой итерации доставляются все непрочитанные сообщения, чтобы проверить
            бизнес-логику на уже существующих чатах.
        """
        super().__init__(func_api, args_api_func, api_master, seen, context_cache)

        self._receive_unread_on_start = receive_unread_on_start
        # ID последнего доставленного (или пропущенного при старте) сообщения по ID заказа.
        # `list_messages(newer=True)` возвращает все непрочитанные сообщения чата, а не только новые,
        # поэтому без этой отметки старые непрочитанные приходили бы повторно с каждым новым сообщением.
        self._last_message_ids: dict[int, int] = {}
        # Чаты первого снимка, чьи непрочитанные сообщения пришли до запуска; `None` — снимка ещё не было
        self._startup_invoice_ids: set[int] | None = None
        self._unread_counts: dict[int, int | None] = {}

    def _build_message_contexts(
            self,
            chat: ChatData,
            messages: MessagesObject,
    ) -> list[MessageHandlerResult] | None:
        """
        Формирует контексты сообщений одного чата из ответа `list_messages`.

        :param chat: Данные чата из снимка `list_chats`.
        :param messages: Ответ `list_messages` этого чата.

        :return: Контексты сообщений либо ``None``, если ответ не удалось разобрать
            и чат нужно запросить повторно.
        """
        try:
            items = parse_items(
                getattr(messages, "messages", None),
                MessageData,
                list_code=ErrorCode.INVALID_MESSAGES_RESPONSE,
                item_code=ErrorCode.INVALID_MESSAGES_RESPONSE,
                subject="сообщений",
            )
        except ResponseValidationException:
            self._warn_response(ErrorCode.INVALID_MESSAGES_RESPONSE, f"Неверный ответ сообщений заказа {chat.id_i}")
            return None

        # Сначала проверяем весь ответ. Модели событий нужны только для новых ID.
        last_id = self._last_message_ids.get(chat.id_i)
        unique = {item.id: item for item in items if last_id is None or item.id > last_id}
        return [
            self._bind_result(MessageHandlerResult(chat=chat, result_api=item))
            for item in unique.values()
        ]

    async def _request_messages(self, invoice_id: int) -> MessagesObject:
        """Создаёт запрос только внутри запущенной задачи чата."""
        return await call_ggsel_api(
            Operation.LIST_MESSAGES,
            self.api.api_v1.chats.list_messages(id_i=invoice_id, newer=True),
            api=self.api,
        )

    def _prepare_new_chat_requests(
            self,
            result: ApiResult,
            last_events: EmptySet[int],
            new_events: EmptyList[int],
    ) -> tuple[list[ChatData], list[Coroutine]]:
        """Заполняет ID снимка и новых чатов. Возвращает данные чатов и корутины в том же порядке."""
        seen: SeenChats = self._seen
        chats: list[ChatItem] = result.items
        # Весь снимок разбирается до создания запросов; повреждённый чат пропускается, не блокируя остальные
        chats_data = self._parse_snapshot(
            chats,
            ChatData,
            list_code=ErrorCode.INVALID_CHATS_RESPONSE,
            item_code=ErrorCode.INVALID_CHAT_ITEM,
            subject="чатов",
            id_field="id_i",
        )

        chats_info: list[ChatData] = []
        requests: list[Coroutine] = []

        if (getattr(result, "cnt_pages", None) or 0) > 1:
            self._warn_response(ErrorCode.INCOMPLETE_CHAT_WINDOW, "Есть непрочитанные чаты за первой страницей")

        for chat_data in chats_data:
            invoice_id = chat_data.id_i
            last_active = chat_data.last_message

            if invoice_id in last_events:
                continue
            last_events.add(invoice_id)
            count_changed = chat_data.cnt_new != self._unread_counts.get(invoice_id)
            if seen.is_changed(invoice_id, last_active) or count_changed:
                logger.info(
                    f"Обнаружено новое сообщение [ID заказа: {invoice_id}], делаем запросы для получения данных")

                seen.add(invoice_id, last_active)
                new_events.append(invoice_id)

                chats_info.append(chat_data)
                requests.append(self._request_messages(invoice_id))

        logger.debug(f"Непрочитанных чатов {len(last_events)}, запросов сообщений {len(requests)}")
        return chats_info, requests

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
        new_contexts = sorted(contexts, key=lambda context: context.result_api.id)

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
            messages_request: Awaitable[MessagesObject],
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
            self._report_error(error)
            logger.warning(
                f"Не удалось получить сообщения чата заказа {invoice_id} [{error.code}], повторим на следующем опросе"
            )
            return False

        contexts = self._build_message_contexts(chat, messages)
        if contexts is None:
            return False

        if chat.cnt_new is not None and chat.cnt_new > len(messages.messages):
            self._warn_response(
                ErrorCode.INCOMPLETE_MESSAGE_WINDOW,
                f"Число сообщений заказа {invoice_id} меньше счётчика непрочитанных",
            )
            if not messages.messages:
                # Пустой ответ при положительном счётчике может быть гонкой с записью сообщения.
                return False
        self._notify(self._select_new_messages(invoice_id, contexts))
        return True

    async def _dispatch(self, result: ApiResult) -> int:
        seen: SeenChats = self._seen

        with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
            last_events_invoice_ids = set()
            new_events_invoice_ids = []
            state_before = seen.snapshot()

            chats_info, requests = self._prepare_new_chat_requests(
                result,
                last_events=last_events_invoice_ids,
                new_events=new_events_invoice_ids,
            )
            self._remember_startup_chats(last_events_invoice_ids)

            # Чаты обрабатываются независимо: сбой одного не отменяет уже полученные сообщения других
            message_tasks = [create_task(request) for request in requests]
            tasks = [
                create_task(self._process_chat(chat.id_i, chat, request))
                for chat, request in zip(chats_info, message_tasks, strict=True)
            ]
            try:
                processed = await gather(*tasks)
            except BaseException:
                # gather сам не отменяет соседей при ошибке или отмене одной дочерней задачи.
                for task in (*tasks, *message_tasks):
                    task.cancel()
                await gather(*tasks, *message_tasks, return_exceptions=True)
                raise

            retry_invoice_ids = set()
            for chat, success in zip(chats_info, processed, strict=True):
                if success:
                    self._unread_counts[chat.id_i] = chat.cnt_new
                else:
                    retry_invoice_ids.add(chat.id_i)

            # Маркер чата откатывается к прежнему значению, чтобы следующий опрос запросил его снова
            for invoice_id in retry_invoice_ids:
                seen.rollback_key(invoice_id, state_before)

            seen.sync_state(last_events_invoice_ids)
            for invoice_id in self._unread_counts.keys() - last_events_invoice_ids:
                del self._unread_counts[invoice_id]

        # Итерация с чатами для повторного запроса не считается успешным прогревом
        return 0 if retry_invoice_ids else 1
