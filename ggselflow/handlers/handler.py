from abc import ABC, abstractmethod
from asyncio import CancelledError, create_task, Task
from functools import partial
from inspect import isawaitable
from typing import Callable, Any, Coroutine, Iterable, Mapping, TypeVar

from ggsel_py import GgselApiMaster
from ggsel_py.tools.handlers import ApiResult
from pydantic import ValidationError

from ggselflow.enums import EventType, Operation
from ggselflow.api.contexts import ContextCache
from ggselflow.filters.field import Filter, as_filter, combine
from ggselflow.handlers.cache import Cache
from ggselflow.api.calls import call_ggsel_api, to_project_exception
from ggselflow.exceptions import (
    ErrorCode,
    InvalidStateException,
    ProjectException,
    ValidationException,
)
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)

R = TypeVar("R")

# Ошибки разбора ответа и API, после которых итерация откатывает кэш и опрос продолжается
RECOVERABLE_ERRORS = (ProjectException, AttributeError, KeyError, TypeError, ValueError, ValidationError)


class Handler(ABC):
    HANDLER_TITLE: EventType
    # Запрос GGSel API, которым обработчик получает события
    API_OPERATION: Operation

    def __init__(
            self,
            func_api: Callable,
            args_api_func: dict,
            api_master: GgselApiMaster,
            cache: Cache,
            context_cache: ContextCache | None = None,
    ):
        self._func_api = func_api
        self._args_api_func = args_api_func

        self._success_iteration = 0
        self._register_function = []

        self.api = api_master

        self._cache = cache
        # Общий кэш ленивых контекстов результатов (order_ctx, product_ctx, ...) этого Bot
        self._context_cache = context_cache
        # Начало текущей итерации обработки по часам `_context_cache`: момент обнаружения её событий
        self._detected_at: float | None = None

        # Обработчик опрашивается: от update до возврата в реестр (dispatch или ошибка update)
        self._running = False
        # Сильные ссылки на фоновые задачи: event loop хранит только слабые, и без них
        # незавершённая задача (update, dispatch, callback) может быть собрана сборщиком мусора
        self._background_tasks: set[Task] = set()

    @property
    def is_running(self) -> bool:
        """``True``, пока итерация опроса не завершена и обработчик не возвращён в реестр."""
        return self._running

    def update(self, callback: Callable):
        self._running = True
        task = self._spawn(self._update())
        task.add_done_callback(
            partial(
                callback,
                dispatch_func=self.dispatch,
            )
        )

    def dispatch(self, result_main: ApiResult, task_queue_: dict):
        task = self._spawn(self._dispatch_safely(result_main))
        task.add_done_callback(lambda _: self.release(task_queue_))

    def release(self, task_queue_: dict):
        """Завершает итерацию опроса и возвращает обработчик в реестр подписок."""
        self._running = False
        task_queue_[self.HANDLER_TITLE] = self

    def _bind_result(self, result: R) -> R:
        """
        Привязывает результат события к API и общему кэшу контекстов этого обработчика.

        Все события одной итерации получают один момент обнаружения: контекст, загруженный
        для одного из них, переиспользуется остальными (один запрос на ключ за опрос).
        """
        result.bind(self.api, self._context_cache, detected_at=self._detected_at)
        return result

    def _spawn(self, coroutine: Coroutine) -> Task:
        """Запускает фоновую задачу и хранит ссылку на неё до завершения."""
        task = create_task(coroutine)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def register(self, func: Callable, filter_: Filter | Mapping | Callable | None = None):
        """
        Подписывает callback на события обработчика.

        :param filter_: :py:class:`Filter` (например, ``F.chat.product == 1``), синхронная функция
            ``result -> bool`` или прежний словарь параметров ``contains`` (``{"match_all": True, ...}``).
            ``None`` — получать все события.
        """
        if not callable(func):
            raise ValidationException(
                "Обработчик события должен быть вызываемым объектом.",
                code=ErrorCode.INVALID_CALLBACK,
            )
        if filter_ is not None and not isinstance(filter_, (Filter, Mapping)) and not callable(filter_):
            raise ValidationException(
                "Параметры обработчика должны быть фильтром или словарём.",
                code=ErrorCode.INVALID_CALLBACK_PARAMETERS,
            )
        self._register((func, combine() if filter_ is None else as_filter(filter_)))

    def _register(self, function_call: tuple[Callable, Filter]):
        self._register_function.append(function_call)

        # Фильтр может содержать персональные данные (email, текст), поэтому только debug
        logger.debug(
            f"Функция {getattr(function_call[0], '__qualname__', function_call[0])} с фильтром "
            f"{function_call[1]!r} зарегистрирована в обработчике <class: {self.__class__.__name__}>")

    def _notify(self, context: Iterable[Any]):
        for context in context:
            for func, filter_ in self._register_function:
                try:
                    matches = filter_(context)
                except Exception as error:
                    project_error = to_project_exception(
                        error,
                        operation=Operation.CALLBACK_FILTER,
                    )
                    logger.exception(
                        f"Не удалось применить фильтр callback [{project_error.code}].",
                        project_error,
                    )
                    continue

                if matches:
                    self._spawn(self._run_callback(func, context))

    @property
    def is_warmed_up(self) -> bool:
        """Возвращает ``True`` после первой успешной итерации обработчика."""
        return bool(self._success_iteration)

    def _finish_iteration(self, increment: int = 1):
        """Фиксирует успешную итерацию и сохраняет изменённое состояние кэша."""
        self._success_iteration += increment

        if not self._cache.state_and_backup_equals():
            self._cache.backup_state()

    def _recover_after_attribute_error(
            self,
            error: AttributeError,
            logger_instance: GLogger,
    ):
        """Совместимый адаптер для восстановления после ошибки разбора ответа."""
        self._recover_after_error(
            to_project_exception(error, operation=self.HANDLER_TITLE),
            logger_instance,
        )

    def _recover_after_error(
            self,
            error: ProjectException,
            logger_instance: GLogger,
    ):
        """Логирует безопасную диагностическую информацию и восстанавливает кэш."""
        logger_instance.exception(
            f"Не удалось обработать событие [{error.code}].",
            error,
        )
        self._cache.recover()

    async def _update(self):
        try:
            request = self._func_api(**self._args_api_func)
            return await call_ggsel_api(self.API_OPERATION, request)
        except CancelledError:
            raise
        except Exception as error:
            raise to_project_exception(
                error,
                operation=self.API_OPERATION,
            ) from error

    async def _dispatch_safely(self, result: ApiResult):
        """Обертка над `_dispatch`, которая обернуто в try-except"""
        # Снимок событий уже получен: контексты, загрузка которых начнётся дальше, не старше событий
        self._detected_at = None if self._context_cache is None else self._context_cache.now()
        try:
            await self._dispatch(result)
        except CancelledError:
            # Незавершённая итерация не должна оставить кэш с маркерами необработанных событий
            self._cache.recover()
            raise
        except Exception as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                logger,
            )

    async def _run_callback(self, func: Callable, context: Any) -> None:
        """Обертка над вызовом функции которая была обернута в `@bot.subscribe` с обработкой исключений"""
        try:
            result = func(context)
            if not isawaitable(result):
                raise InvalidStateException(
                    "Callback обработчика должен возвращать awaitable.",
                    code=ErrorCode.CALLBACK_NOT_ASYNC,
                )
            await result
        except CancelledError:
            raise
        except Exception as error:
            project_error = to_project_exception(error, operation=Operation.CALLBACK)
            logger.exception(
                f"Callback обработчика завершился с ошибкой [{project_error.code}].",
                project_error,
            )

    @abstractmethod
    async def _dispatch(self, result: ApiResult):
        pass
