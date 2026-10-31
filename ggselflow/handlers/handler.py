from abc import ABC, abstractmethod
from asyncio import CancelledError, create_task, Task
from functools import partial
from inspect import isawaitable
from typing import Callable, Any, Iterable, Mapping

from ggsel_py import GgselApiMaster
from ggsel_py.tools.handlers import ApiResult
from pydantic import ValidationError

from ggselflow.enums import EventType, Operation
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
    ):
        self._func_api = func_api
        self._args_api_func = args_api_func

        self._success_iteration = 0
        self._register_function = []

        self.api = api_master

        self._cache = cache

    def update(self, callback: Callable):
        task = create_task(self._update())
        task.add_done_callback(
            partial(
                callback,
                dispatch_func=self.dispatch,
            )
        )

    def dispatch(self, result_main: ApiResult, task_queue_: dict):
        task = create_task(self._dispatch_safely(result_main))

        def add_in_task_queue(_: Task):
            task_queue_[self.HANDLER_TITLE] = self

        task.add_done_callback(add_in_task_queue)

    def register(self, func: Callable, parameters: dict):
        if not callable(func):
            raise ValidationException(
                "Обработчик события должен быть вызываемым объектом.",
                code=ErrorCode.INVALID_CALLBACK,
            )
        if not isinstance(parameters, Mapping):
            raise ValidationException(
                "Параметры обработчика должны быть словарём.",
                code=ErrorCode.INVALID_CALLBACK_PARAMETERS,
            )
        self._register((func, parameters))

    def _register(self, function_call: tuple[Callable, dict]):
        self._register_function.append(function_call)

        logger.info(
            f"Функция {function_call[0]} с параметрами {function_call[1]} зарегистрирована в обработчике <class: {self.__class__.__name__}>")

    def _notify(self, context: Iterable[Any]):
        for context in context:
            for func, parameters in self._register_function:
                try:
                    matches = context.contains(**parameters)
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
                    create_task(self._run_callback(func, context))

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
        try:
            await self._dispatch(result)
        except CancelledError:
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
