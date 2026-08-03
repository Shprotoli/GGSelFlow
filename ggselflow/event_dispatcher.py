from typing import Callable

from ggsel_py import GgselApiMaster, AsyncGClient

from ggselflow.handlers.chat_handler import Handler, ChatHandler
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

    def _subscribe(
            self,
            handler_title: str,
            handler: Handler,
    ):
        self._subscribed_events[handler_title] = handler

        logger.info(f"Зарегистрировано новое событие `{handler_title}` <class: {handler.__class__.__name__}>")

    def _init_handlers(self):
        func_api_ = self._api_v1.chats.list_chats
        args_func_api = {
            "filter_new": True,
        }
        api_ = self._api_master
        cache = ChatCache()

        self._chat_handler = ChatHandler(func_api_, args_func_api, api_, cache)

    def _init_api(
            self,
            api_key: str,
            token: str,
    ):
        client = AsyncGClient(headers={"Authorization": api_key})

        self._api_master = GgselApiMaster(api_key=api_key, token=token, client=client)
        self._api_v1 = self._api_master.api_v1
        self._api_v2 = self._api_master.api_v2
