from typing import Callable

from ggsel_py import GgselApiMaster, AsyncGClient

import ggselflow.globals as gg_globals
from ggselflow.handlers import Handler, ChatHandler, OrderHandler
from ggselflow.api.auth import TokenManager
from ggselflow.api.contexts import ContextCache
from ggselflow.api.facade import GGSel
from ggselflow.signals import EventRegistry
from ggselflow.filters.field import Filter, combine
from ggselflow.handlers.seen_events import SeenChats, SeenSales
from ggselflow.settings import LAST_SALES_TOP, validate_credentials
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)


class EventDispatcher:
    api: GgselApiMaster | None = None
    token_manager: TokenManager | None = None

    def __init__(
            self,
            api_key: str,
            token: str = "",
            receive_unread_on_start: bool = False,
            seller_id: int | None = None,
            api_secret: str | None = None,
    ):
        validate_credentials(api_key, token, seller_id, api_secret)
        self._init_api(api_key, token)
        if api_secret is not None:
            # Токен V1 получается и обновляется сам: перед первым запросом и до истечения срока
            self.token_manager = TokenManager(self.api, seller_id, api_secret).attach()
        self._init_handlers(receive_unread_on_start)
        self._init_sections(seller_id)

        self._subscribed_events = {}

    @property
    def subscribed(self) -> dict:
        return self._subscribed_events

    def message(self, *filters: Filter | Callable, match_all: bool = False, **match_field):
        """
        Подписка на новые сообщения в чатах заказов.

        :param filters: Фильтры :py:data:`F` или функции ``result -> bool``; должны выполняться все.
        :param match_field: Прежний формат: поиск полей по имени во всём результате (``contains``).
        """
        return self._decorator(self._chat_handler, combine(*filters, match_all=match_all, **match_field))

    def order(self, *filters: Filter | Callable, match_all: bool = False, **match_field):
        """Подписка на новые продажи; фильтры — как у :py:meth:`message`."""
        return self._decorator(self._order_handler, combine(*filters, match_all=match_all, **match_field))

    def _decorator(self, handler: Handler, filter_: Filter):
        # Фильтр собирается при объявлении: ошибка в нём видна сразу, а не при первом событии
        def decorator(func: Callable):
            self._subscribe(
                handler_title=handler.HANDLER_TITLE,
                handler=handler,
            )
            handler.register(func, filter_)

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
        # Один кэш ленивых контекстов на Bot: события обоих обработчиков переиспользуют ответы API
        self.context_cache = ContextCache()
        self._chat_handler = ChatHandler(
            self._api_v1.chats.list_chats,
            {
                "filter_new": True,
            },
            self.api,
            SeenChats(),
            receive_unread_on_start=receive_unread_on_start,
            context_cache=self.context_cache,
        )
        self._order_handler = OrderHandler(
            self._api_v1.orders.last_sales,
            {
                "top": LAST_SALES_TOP
            },
            self.api,
            SeenSales(),
            context_cache=self.context_cache,
        )

    def _init_sections(self, seller_id: int | None = None):
        """Ручные запросы `bot.ggsel` и пользовательские события `bot.events` делят API и кэш с обработчиками."""
        self.ggsel = GGSel(self.api, self.context_cache, seller_id=seller_id)
        self.events = EventRegistry(api=self.api, context_cache=self.context_cache)
        gg_globals.ggsel = self.ggsel
        gg_globals.events = self.events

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
