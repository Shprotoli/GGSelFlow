from abc import ABC, abstractmethod
from asyncio import create_task, Task
from functools import partial
from typing import Callable, Any, Iterable

from ggsel_py import GgselApiMaster
from ggsel_py.tools.handlers import ApiResult

from ggselflow.handlers.cache import Cache
from ggselflow.other.logger.loggers import GLogger

logger = GLogger(__name__)


class Handler(ABC):
    HANDLER_TITLE: str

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
        task = create_task(self._dispatch(result_main))

        def add_in_task_queue(_: Task):
            task_queue_[self.HANDLER_TITLE] = self

        task.add_done_callback(add_in_task_queue)

    def register(self, func: Callable, parameters: dict):
        self._register((func, parameters))

    def _register(self, function_call: tuple[Callable, dict]):
        self._register_function.append(function_call)

        logger.info(
            f"Функция {function_call[0]} с параметрами {function_call[1]} зарегистрирована в обработчике <class: {self.__class__.__name__}>")

    def _notify(self, context: Iterable[Any]):
        for context in context:
            for func, parameters in self._register_function:
                if context.contains(**parameters):
                    create_task(func(context))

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
        """Логирует ошибку разбора ответа и восстанавливает кэш."""
        logger_instance.exception(
            f"Возникло исключение <{error}> | "
            f"Аргумент <{error.name}> | Значение переменной <{error.obj}>",
            error,
        )
        self._cache.recover()

    async def _update(self):
        try:
            return await self._func_api(**self._args_api_func)
        except Exception:
            raise

    @abstractmethod
    async def _dispatch(self, result: ApiResult):
        pass
