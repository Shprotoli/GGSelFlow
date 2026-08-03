from typing import Type
from logging.config import dictConfig

from ggsel_py import ApiLimiter
from ggsel_py.api.client import LIMIT_REQUESTS_PER_SECOND, LIMIT_ASYNC_REQUESTS

from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.event_loop import EventLoop
import ggselflow.other.logger.config as logger_config
from ggselflow.other.logger.loggers import GLogger
from ggselflow.other.logger.config import LOGGING_CONFIG

logger = GLogger(__name__)


class Bot:
    def __init__(
            self,
            api_key: str,
            token: str,
            delay: float = 4.0,

            event_loop_instance: Type[EventLoop] = EventLoop,
            event_dispatcher_instance: Type[EventDispatcher] = EventDispatcher,

            debug: bool = False,
    ):
        if debug:
            dictConfig(LOGGING_CONFIG)
            logger_config.ENABLE_TIME_LOGGER = True

        self._events_dispatcher = event_dispatcher_instance(api_key=api_key, token=token)
        self._init_event_loop(event_loop_instance=event_loop_instance, delay=delay)

    @property
    def subscribe(self) -> EventDispatcher:
        return self._events_dispatcher

    async def run(
            self,
            *,
            limit_async_requests: int = LIMIT_ASYNC_REQUESTS,
            limit_requests_per_second: int = LIMIT_REQUESTS_PER_SECOND,
    ):
        ApiLimiter.configure(limit_async_requests, limit_requests_per_second)

        logger.debug(
            f"Лимит асинхронных запросов: {limit_async_requests} | Лимит RPS: {limit_requests_per_second}"
        )
        logger.info(f"Запуск цикла событий <class: {self._event_loop.__class__.__name__}>")

        await self._event_loop.listen()

    def _init_event_loop(
            self,
            event_loop_instance: Type[EventLoop],
            delay: float,
    ):
        event_loop_instance: Type[EventLoop]

        subscribed_events = self._events_dispatcher.subscribed
        self._event_loop = event_loop_instance(delay, subscribed_events)
