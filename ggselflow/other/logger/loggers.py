from time import perf_counter
from contextlib import ContextDecorator
from logging import getLogger
from enum import StrEnum
from functools import wraps
from inspect import iscoroutinefunction

from ggselflow.other.logger import config


class LoggerType(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class GLogger:
    def __init__(self, title: str, config_logger: str = "BaseLogger", stacklevel: int = 3):
        self._title = title
        self._stacklevel = stacklevel
        self._logger = getLogger(config_logger)

    def debug(self, message: str, **kwargs) -> None:
        self._log_message(LoggerType.DEBUG, message, **kwargs)

    def info(self, message: str, **kwargs) -> None:
        self._log_message(LoggerType.INFO, message, **kwargs)

    def warning(self, message: str, **kwargs) -> None:
        self._log_message(LoggerType.WARNING, message, **kwargs)

    def error(self, message: str, *, stacklevel: int | None = None, **kwargs) -> None:
        self._log_message(LoggerType.ERROR, message, stacklevel=stacklevel, **kwargs)

    def critical(self, message: str, **kwargs) -> None:
        self._log_message(LoggerType.CRITICAL, message, **kwargs)

    def exception(self, message: str, e: Exception, *, stacklevel: int | None = None, **kwargs) -> None:
        """Работает и вне except, включая исключения без traceback."""
        self.error(
            f"{message} | {type(e).__name__}",
            stacklevel=stacklevel,
            exc_info=(type(e), e, e.__traceback__) if config.FULL_EXCEPTION_LOG else None,
            **kwargs,
        )

    def _log_message(self, type_log: str, message: str, *, stacklevel: int | None = None, **kwargs) -> None:
        getattr(self._logger, type_log)(
            f"[{self.__class__.__name__} | {self._title}]: {message}",
            stacklevel=stacklevel if stacklevel is not None else self._stacklevel,
            **kwargs,
        )


class TimeLogger(GLogger, ContextDecorator):
    def __init__(self, title: str, limit_time: float = float("inf"), time_margin: float = 0):
        super().__init__(title=title, config_logger="TimeLogger", stacklevel=5)
        self._limit_time = limit_time
        self._time_margin = time_margin
        self._start_time = None

    def _recreate_cm(self):
        return type(self)(self._title, self._limit_time, self._time_margin)

    def __call__(self, func):
        if not iscoroutinefunction(func):
            return super().__call__(func)

        @wraps(func)
        async def wrapper(*args, **kwargs):
            with self._recreate_cm():
                return await func(*args, **kwargs)
        return wrapper

    def _log_elapsed(self, elapsed: float) -> None:
        self.info(f"Execution time: {elapsed:.3f} seconds")
        if elapsed > self._limit_time:
            self.warning(f"Time limit exceeded: {elapsed:.3f} seconds")
        elif elapsed + self._time_margin > self._limit_time:
            self.warning(f"Time is close to limit: {elapsed:.3f} seconds")

    def __enter__(self):
        self._start_time = perf_counter()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if config.ENABLE_TIME_LOGGER:
            self._log_elapsed(perf_counter() - self._start_time)
