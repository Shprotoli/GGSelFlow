from traceback import extract_tb
from time import perf_counter
from contextlib import ContextDecorator
from logging import getLogger
from enum import StrEnum

from ggselflow.other.logger import config


class LoggerType(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class GLogger:
    def __init__(
        self,
        title: str,
        config_logger: str = "BaseLogger",
        stacklevel: int = 3,
    ):
        self._title = title
        self._stacklevel = stacklevel
        self._logger = getLogger(config_logger)

    def debug(self, message: str, **kwargs):
        self._log_message(LoggerType.DEBUG, message, **kwargs)

    def info(self, message: str, **kwargs):
        self._log_message(LoggerType.INFO, message, **kwargs)

    def warning(self, message: str, **kwargs):
        self._log_message(LoggerType.WARNING, message, **kwargs)

    def error(self, message: str, *, stacklevel: int | None = None, **kwargs):
        self._log_message(
            LoggerType.ERROR,
            message,
            stacklevel=stacklevel,
            **kwargs,
        )

    def critical(self, message: str, **kwargs):
        self._log_message(LoggerType.CRITICAL, message, **kwargs)

    def exception(
        self,
        message: str,
        e: Exception,
        *,
        stacklevel: int | None = None,
        **kwargs,
    ):
        frame = extract_tb(e.__traceback__)[-1]

        if config.FULL_EXCEPTION_LOG:
            self._logger.exception(
                f"{message} | {type(e).__name__} | "
                f"{frame.filename}:{frame.lineno}",
                stacklevel=stacklevel or self._stacklevel,
                **kwargs,
            )
        else:
            self.error(
                message,
                stacklevel=4,
                **kwargs,
            )

    def _log_message(
        self,
        type_log: str,
        message: str,
        *,
        stacklevel: int | None = None,
        **kwargs,
    ) -> str:
        log_func = getattr(self._logger, type_log)

        return log_func(
            f"[{self.__class__.__name__} | {self._title}]: {message}",
            stacklevel=stacklevel or self._stacklevel,
            **kwargs,
        )


"""
class MemoryLogger(GLogger):
    COEFFICIENT_DIVISION = 1024 ** 2

    def __init__(self, title: str, limit_memory: float = float("inf"), memory_margin: float = 0):
        super().__init__(title=title, config_logger="MemoryLogger", stacklevel=4)
        self._limit_memory_mb = limit_memory
        self._memory_margin_mb = memory_margin

    def _get_memory(self):
        if not tracemalloc.is_tracing():
            return 0, 0

        current, peak = tracemalloc.get_traced_memory()
        return (
            current / self.COEFFICIENT_DIVISION,
            peak / self.COEFFICIENT_DIVISION
        )

    def __enter__(self):
        tracemalloc.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            current, peak = self._get_memory()

            self.info(f"Current: {current:.6f} MB / Peak: {peak:.6f} MB")

            if peak > self._limit_memory_mb:
                self.warning(f"Memory limit exceeded: {peak:.6f} MB")
            elif peak + self._memory_margin_mb > self._limit_memory_mb:
                self.warning(f"Memory almost reached limit: {peak:.6f} MB")

            snapshot = tracemalloc.take_snapshot()
            snapshot = snapshot.filter_traces((
                tracemalloc.Filter(False, "<frozen importlib*>"),
                tracemalloc.Filter(False, "*logging*"),
                tracemalloc.Filter(False, "*asyncio*"),
            ))

            for stat in snapshot.statistics("traceback")[:10]:
                trace = " <- ".join(
                    f"{frame.filename}:{frame.lineno}"
                    for frame in stat.traceback
                )

                self.info(
                    f"size={stat.size / self.COEFFICIENT_DIVISION:.6f}MB | "
                    f"count={stat.count} | "
                    f"avg={stat.size / stat.count}B | "
                    f"location_allocate=\"{trace}\"",
                )

        finally:
            tracemalloc.stop()
"""


class TimeLogger(GLogger, ContextDecorator):
    def __init__(
            self,
            title: str,
            limit_time: float = float("inf"),
            time_margin: float = 0
    ):
        super().__init__(title=title, config_logger="TimeLogger", stacklevel=5)
        self._limit_time = limit_time
        self._time_margin = time_margin

        self._start_time = perf_counter()

    def _log_elapsed(self, elapsed: float):
        self.info(f"Execution time: {elapsed:.3f} seconds")

        if elapsed > self._limit_time:
            self.warning(f"Time limit exceeded: {elapsed:.3f} seconds")
        elif elapsed + self._time_margin > self._limit_time:
            self.warning(f"Time is close to limit: {elapsed:.3f} seconds")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if not config.ENABLE_TIME_LOGGER:
            return

        elapsed_ms = perf_counter() - self._start_time
        self._log_elapsed(elapsed_ms)
