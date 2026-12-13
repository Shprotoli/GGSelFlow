from asyncio import create_task, gather
from contextlib import contextmanager
from logging.config import dictConfig

from ggsel_py import ApiLimiter
from ggsel_py.api.client import LIMIT_REQUESTS_PER_SECOND, LIMIT_ASYNC_REQUESTS

import ggselflow.logger.config as logger_config
from ggselflow.api.facade import GGSel
from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.event_loop import EventLoop
from ggselflow.exceptions import ConfigurationException, ErrorCode
from ggselflow.logger.config import LOGGING_CONFIG
from ggselflow.logger.loggers import GLogger
from ggselflow.scheduler import Scheduler
from ggselflow.settings import DEFAULT_DELAY, validate_credentials, validate_delay, validate_limit
from ggselflow.signals import EventRegistry

logger = GLogger(__name__)

_active_limits: tuple[int, int] | None = None
_active_runs = 0


@contextmanager
def _shared_limits(concurrency: int, rps: int):
    """Одновременно запущенные Bot делят один лимитер ggsel_py с одинаковыми настройками."""
    global _active_limits, _active_runs
    limits = (concurrency, rps)
    if _active_runs == 0:
        cooldown = getattr(ApiLimiter, "_cooldown", None)
        rate = getattr(ApiLimiter, "_rate", None)
        ApiLimiter.configure(concurrency, rps)
        if cooldown is not None:
            ApiLimiter._cooldown = cooldown
        if rate is not None and rate.rate < rate.max_rate:
            ApiLimiter._rate.rate = min(rate.rate, rps)
        _active_limits = limits
    elif limits != _active_limits:
        raise ConfigurationException(
            "Одновременно работающие боты должны использовать одинаковые лимиты ggsel_py.",
            code=ErrorCode.INVALID_REQUEST_LIMIT,
        )
    _active_runs += 1
    try:
        yield
    finally:
        _active_runs -= 1


class Bot:
    def __init__(
            self,
            api_key: str,
            token: str = "",
            delay: float = DEFAULT_DELAY,

            event_loop_instance: type[EventLoop] = EventLoop,
            event_dispatcher_instance: type[EventDispatcher] = EventDispatcher,

            debug: bool = False,
            receive_unread_on_start: bool = False,
            *,
            seller_id: int | None = None,
            api_secret: str | None = None,
    ):
        """
        :param token: Готовый токен Seller API V1. Не нужен, если переданы `seller_id` и `api_secret`.
        :param receive_unread_on_start:
            Режим отладки обработчика сообщений. По умолчанию доставляются только сообщения,
            пришедшие после запуска; ``True`` — при запуске доставляются и все уже непрочитанные.
        :param seller_id: ID продавца: для `bot.ggsel.products.seller_goods()` и получения токена V1.
        :param api_secret: Секретный ключ API (кабинет GGSel → API). С ним Bot сам получает токен V1
            через `apilogin` и обновляет его до истечения срока.
        """
        validate_credentials(api_key, token, seller_id, api_secret)
        validate_delay(delay)

        if debug:
            dictConfig(LOGGING_CONFIG)
            logger_config.ENABLE_TIME_LOGGER = True

        credentials = {}
        if seller_id is not None:
            credentials["seller_id"] = seller_id
        if api_secret is not None:
            credentials["api_secret"] = api_secret
        self._events_dispatcher = event_dispatcher_instance(
            api_key=api_key,
            token=token,
            receive_unread_on_start=receive_unread_on_start,
            **credentials,
        )
        self._scheduler = Scheduler()
        self._init_event_loop(event_loop_instance=event_loop_instance, delay=delay)

    @property
    def subscribe(self) -> EventDispatcher:
        return self._events_dispatcher

    @property
    def ggsel(self) -> GGSel:
        """Ручные запросы к GGSel API: ``await bot.ggsel.offers.pause(offer_id)``."""
        return self._events_dispatcher.ggsel

    @property
    def events(self) -> EventRegistry:
        """Пользовательские события (сигналы): ``bot.events.register("stock_low", StockLow)``."""
        return self._events_dispatcher.events

    @property
    def every(self):
        """Периодическая задача: ``@bot.every(minutes=5)``; см. :py:meth:`Scheduler.every`."""
        return self._scheduler.every

    async def run(
            self,
            *,
            limit_async_requests: int = LIMIT_ASYNC_REQUESTS,
            limit_requests_per_second: int = LIMIT_REQUESTS_PER_SECOND,
            raise_on_error: bool = False,
    ) -> None:
        """В строгом режиме передаёт вызывающему коду первый сбой опроса или доставки."""
        validate_limit("limit_async_requests", limit_async_requests)
        validate_limit("limit_requests_per_second", limit_requests_per_second)

        with _shared_limits(limit_async_requests, limit_requests_per_second):
            await self._listen(limit_async_requests, limit_requests_per_second, raise_on_error)

    async def _listen(
            self,
            limit_async_requests: int,
            limit_requests_per_second: int,
            raise_on_error: bool,
    ) -> None:
        """Проверяет доступ и запускает опрос вместе с планировщиком."""
        logger.debug(
            f"Лимит асинхронных запросов: {limit_async_requests} | Лимит RPS: {limit_requests_per_second}"
        )
        token_manager = getattr(self._events_dispatcher, "token_manager", None)
        if token_manager is not None:
            # Неверный секрет или ID продавца обнаруживается при запуске, а не в первом событии
            await token_manager.ensure()

        logger.info(f"Запуск цикла событий <class: {self._event_loop.__class__.__name__}>")

        listen = self._event_loop.listen
        listen_task = create_task(listen(raise_on_error=True) if raise_on_error else listen())
        scheduler_task = create_task(self._scheduler.run())
        try:
            # Планировщик без задач завершается сразу; бот работает, пока слушает события
            await gather(listen_task, scheduler_task)
        finally:
            for task in (listen_task, scheduler_task):
                if not task.done():
                    task.cancel()
            await gather(listen_task, scheduler_task, return_exceptions=True)

    def _init_event_loop(
            self,
            event_loop_instance: type[EventLoop],
            delay: float,
    ):
        subscribed_events = self._events_dispatcher.subscribed
        self._event_loop = event_loop_instance(delay, subscribed_events)
