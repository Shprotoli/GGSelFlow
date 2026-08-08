from typing import Callable

from ggsel_py import GgselApiMaster, AsyncGClient

from ggselflow.handlers.handler import Handler, ChatHandler, OrderHandler
from ggselflow.handlers.cache import ChatCache
from ggselflow.other.logger.loggers import GLogger

logger = GLogger(__name__)


class EventDispatcher:
    def __init__(
            self,
            api_key: str,
            token: str,
    ):
        self._init_api(api_key, token)
        self._init_handlers()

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

    def _init_handlers(self):
        self._chat_handler = ChatHandler(
            self._api_v1.chats.list_chats,
            {
                "filter_new": True,
            },
            self._api_master,
            ChatCache()
        )
        self._order_handler = OrderHandler(
            self._api_v1.orders.last_sales,
            {},
            self._api_master,
            ChatCache()
        )

    def _init_api(
            self,
            api_key: str,
            token: str,
    ):
        client = AsyncGClient(headers={"Authorization": api_key})

        self._api_master = GgselApiMaster(api_key=api_key, token=token, client=client)
        self._api_v1 = self._api_master.api_v1
        self._api_v2 = self._api_master.api_v2
