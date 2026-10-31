from typing import Callable

from ggsel_py import GgselApiMaster, AsyncGClient

import ggselflow.globals as gg_globals
from ggselflow.handlers import Handler, ChatHandler, OrderHandler
from ggselflow.handlers.cache import ChatCache, OrderCache
from ggselflow.exceptions import ConfigurationException
from ggselflow.other.logger.loggers import GLogger

logger = GLogger(__name__)


class EventDispatcher:
    api: GgselApiMaster | None = None

    def __init__(
            self,
            api_key: str,
            token: str,
            receive_unread_on_start: bool = False,
    ):
        self._validate_credentials(api_key, token)
        self._init_api(api_key, token)
        self._init_handlers(receive_unread_on_start)

        self._subscribed_events = {}

    @property
    def subscribed(self) -> dict:
        return self._subscribed_events

    def message(self, match_all=False, **match_field):
        def decorator(func: Callable):
            self._subscribe(
                handler_title=self._chat_handler.HANDLER_TITLE,
                handler=self._chat_handler,
            )
            self._chat_handler.register(func, {"match_all": match_all, **match_field})

            return func

        return decorator

    def order(self, match_all=False, **match_field):
        def decorator(func: Callable):
            self._subscribe(
                handler_title=self._order_handler.HANDLER_TITLE,
                handler=self._order_handler,
            )
            self._order_handler.register(func, {"match_all": match_all, **match_field})

            return func

        return decorator

    def _subscribe(
            self,
            handler_title: str,
            handler: Handler,
    ):
        self._subscribed_events[handler_title] = handler

        logger.info(f"Зарегистрировано новое событие `{handler_title}` <class: {handler.__class__.__name__}>")

    def _init_handlers(self, receive_unread_on_start: bool = False):
        self._chat_handler = ChatHandler(
            self._api_v1.chats.list_chats,
            {
                "filter_new": True,
            },
            self.api,
            ChatCache(),
            receive_unread_on_start=receive_unread_on_start,
        )
        self._order_handler = OrderHandler(
            self._api_v1.orders.last_sales,
            {
                "top": 25
            },
            self.api,
            OrderCache()
        )

    def _init_api(
            self,
            api_key: str,
            token: str,
    ):
        client = AsyncGClient(headers={"Authorization": api_key})

        self.api = GgselApiMaster(api_key=api_key, token=token, client=client)
        gg_globals.ggsel_api = self.api
        self._api_v1 = self.api.api_v1
        self._api_v2 = self.api.api_v2

    @staticmethod
    def _validate_credentials(api_key: str, token: str) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ConfigurationException(
                "Не задан API-ключ GGSel.",
                code="MISSING_API_KEY",
            )
        if not isinstance(token, str) or not token.strip():
            raise ConfigurationException(
                "Не задан токен GGSel.",
                code="MISSING_TOKEN",
            )
