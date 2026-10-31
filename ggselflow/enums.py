"""Перечисления флагов ggselflow: типы событий и имена операций для диагностики."""
from enum import StrEnum


class EventType(StrEnum):
    """
    Тип события и ключ обработчика в реестре подписок :py:class:`EventLoop`.

    Значения совпадают с прежними строковыми ``HANDLER_TITLE``, поэтому реестр
    по-прежнему можно читать строковыми ключами ``"chats"`` и ``"order"``.
    """
    MESSAGE = "chats"
    ORDER = "order"


class Operation(StrEnum):
    """Имя операции в контексте :py:class:`ProjectException` и в логах."""
    # Запросы к GGSel API
    LIST_CHATS = "list_chats"
    LIST_MESSAGES = "list_messages"
    LAST_SALES = "last_sales"
    ORDER_INFO = "order_info"
    CHECK_UNIQUE_CODE = "check_unique_code"
    PRODUCT_INFO = "product_info"
    CREATE_MESSAGE = "create_message_without_file"

    # Внутренние этапы обработки событий
    EVENT_UPDATE = "event_update"
    EVENT_DISPATCH = "event_dispatch"
    RESULT_QUEUE = "result_queue"
    CALLBACK = "callback"
    CALLBACK_FILTER = "callback_filter"
