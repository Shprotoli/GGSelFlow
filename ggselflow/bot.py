from typing import Type
from logging.config import dictConfig
from math import isfinite

from ggsel_py import ApiLimiter
from ggsel_py.api.client import LIMIT_REQUESTS_PER_SECOND, LIMIT_ASYNC_REQUESTS

from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.event_loop import EventLoop
from ggselflow.exceptions import ConfigurationException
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
            receive_unread_on_start: bool = False,
    ):
        """
        :param receive_unread_on_start:
            Режим отладки обработчика сообщений. По умолчанию доставляются только сообщения,
            пришедшие после запуска; ``True`` — при запуске доставляются и все уже непрочитанные.
        """
        self._validate_configuration(api_key, token, delay)

        if debug:
            dictConfig(LOGGING_CONFIG)
            logger_config.ENABLE_TIME_LOGGER = True

        self._events_dispatcher = event_dispatcher_instance(
            api_key=api_key,
            token=token,
            receive_unread_on_start=receive_unread_on_start,
        )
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
        self._validate_limit("limit_async_requests", limit_async_requests)
        self._validate_limit("limit_requests_per_second", limit_requests_per_second)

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

    @staticmethod
    def _validate_configuration(api_key: str, token: str, delay: float) -> None:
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
        if (
                isinstance(delay, bool)
                or not isinstance(delay, (int, float))
                or not isfinite(delay)
                or delay <= 0
        ):
            raise ConfigurationException(
                "Интервал опроса должен быть конечным положительным числом.",
                code="INVALID_DELAY",
            )

    @staticmethod
    def _validate_limit(name: str, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigurationException(
                "Лимит должен быть положительным целым числом.",
                code="INVALID_REQUEST_LIMIT",
                context={"parameter": name},
            )
