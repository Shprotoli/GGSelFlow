from asyncio import sleep
from time import monotonic
from typing import Callable

import httpx
from ggsel_py import ApiLimiter, AsyncGClient, GgselApiMaster

import ggselflow.globals as gg_globals
from ggselflow.api.auth import TokenManager
from ggselflow.api.calls import _v2_error_codes, _v2_error_descriptions, api_error_from_status
from ggselflow.api.contexts import ContextCache
from ggselflow.api.facade import GGSel
from ggselflow.enums import Operation
from ggselflow.filters.field import Filter, combine
from ggselflow.handlers import ChatHandler, Handler, OrderHandler
from ggselflow.handlers.seen_events import SeenChats, SeenSales
from ggselflow.logger.loggers import GLogger
from ggselflow.settings import LAST_SALES_TOP, validate_credentials
from ggselflow.signals import EventRegistry

logger = GLogger(__name__)

# Общий для клиентов ggselflow момент фактического старта HTTP-запроса.
_last_request_at = 0.0
_legacy_resume_at = 0.0


async def _pace_request(request: httpx.Request) -> None:
    """Повторно проверяет паузу после ожидания слота в ggsel_py, в том числе для повторов."""
    global _last_request_at
    while True:
        now = monotonic()
        if hasattr(ApiLimiter, "_rate"):
            rate = ApiLimiter._rate.rate
            cooldown = ApiLimiter._cooldown.remaining()
        else:
            # Версия ggsel_py до AdaptiveRate использует aiolimiter.
            rate = ApiLimiter._limiter.max_rate
            cooldown = _legacy_resume_at - now
        remaining = max(cooldown, _last_request_at + 1 / rate - now)
        if remaining <= 0:
            # Между проверкой и занятием слота нет await. Все боты работают в одном event loop.
            _last_request_at = now
            return
        await sleep(remaining)


async def _check_http_status(response: httpx.Response) -> None:
    """Сохраняет статус до распаковки JSON и блокирует повтор неоднозначной записи после 503."""
    request = response.request
    if response.status_code == 503 and (
        request.method == "GET" or request.url.path in ("/api_sellers/api/seller-goods", "/api_sellers/api/apilogin")
    ):
        return
    if response.status_code == 429:
        if not hasattr(ApiLimiter, "_cooldown"):
            global _legacy_resume_at
            seconds = response.headers.get("Retry-After", "")
            delay = min(int(seconds), 300) if seconds.isdecimal() and len(seconds) <= 6 else 1
            _legacy_resume_at = max(_legacy_resume_at, monotonic() + delay)
        return
    if not response.is_success:
        # После разбора ggsel_py теряет статус JSON-ошибки. Оставляем коды и описания V2.
        await response.aread()
        try:
            payload = response.json()
        except ValueError:
            payload = None
        error = api_error_from_status(response.status_code, operation=Operation.HTTP_REQUEST)
        if response.status_code == 422 and isinstance(payload, dict):
            if request.url.path == "/api_sellers/v2/advertising/bids" and isinstance(payload.get("failed"), list):
                error.context["failed"] = [
                    {"offer_id": row["offer_id"], "errors": [s for s in row["errors"] if isinstance(s, str)]}
                    for row in payload["failed"]
                    if isinstance(row, dict) and type(row.get("offer_id")) is int and isinstance(row.get("errors"), list)
                ]
            if request.url.path == "/api_sellers/v2/advertising/bid_cost_calculations" and isinstance(payload.get("data"), dict):
                error.context["bid_costs"] = {
                    key: payload["data"][key] for key in ("currency", "daily_total", "period_total", "days")
                    if type(payload["data"].get(key)) in (str, int, float)
                }
        if isinstance(payload, dict) and isinstance(payload.get("errors"), list):
            error.context.update(
                error_codes=_v2_error_codes(payload["errors"]),
                error_descriptions=_v2_error_descriptions(payload["errors"]),
            )
        raise error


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

        self._subscribed_events: dict[str, Handler] = {}

    @property
    def subscribed(self) -> dict[str, Handler]:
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
            handler.register(func, filter_)
            self._subscribe(
                handler_title=handler.HANDLER_TITLE,
                handler=handler,
            )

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
        # Конструктор локального ggsel_py вызывает configure глобально. Сохраняем уже
        # занятые слоты, адаптивную скорость, Retry-After и политику повторов других ботов.
        state_names = ("_semaphore", "_limiter", "_rate", "_cooldown", "_rate_limit_retries")
        previous = {name: getattr(ApiLimiter, name) for name in state_names if hasattr(ApiLimiter, name)}
        try:
            client = AsyncGClient(headers={"Authorization": api_key})
        finally:
            for name, value in previous.items():
                setattr(ApiLimiter, name, value)

        hooks = client._httpx_client.event_hooks
        hooks.get("request").append(_pace_request)
        hooks.get("response").append(_check_http_status)

        self.api = GgselApiMaster(api_key=api_key, token=token, client=client)
        gg_globals.ggsel_api = self.api
        self._api_v1 = self.api.api_v1
        self._api_v2 = self.api.api_v2
