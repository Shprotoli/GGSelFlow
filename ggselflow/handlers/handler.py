from abc import ABC, abstractmethod
from asyncio import CancelledError, create_task, Task
from collections.abc import Hashable
from functools import partial
from inspect import isawaitable
from typing import Callable, Any, Coroutine, Iterable, Mapping, TypeVar

from ggsel_py import GgselApiMaster
from ggsel_py.tools.handlers import ApiResult
from pydantic import ValidationError

from ggselflow.enums import EventType, Operation
from ggselflow.api.contexts import ContextCache
from ggselflow.filters.field import Filter, as_filter, combine
from ggselflow.handlers.seen_events import SeenEvents
from ggselflow.api.calls import M, call_ggsel_api, log_project_error, parse_items, to_project_exception
from ggselflow.exceptions import (
    ErrorCode,
    InvalidStateException,
    ProjectException,
    ResponseValidationException,
    ValidationException,
)
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)

R = TypeVar("R")

# Ошибки разбора ответа и API, после которых итерация откатывает отметки и опрос продолжается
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
            seen: SeenEvents,
            context_cache: ContextCache | None = None,
    ):
        self._func_api = func_api
        self._args_api_func = args_api_func

        self._success_iteration = 0
        self._register_function: list[tuple[Callable, Filter]] = []

        self.api = api_master

        self._seen = seen
        # Логгер модуля конкретного обработчика: от его имени пишутся ошибки разбора ответа итерации
        self._logger = GLogger(type(self).__module__)
        # Общий кэш ленивых контекстов результатов (order_ctx, product_ctx, ...) этого Bot
        self._context_cache = context_cache
        # Начало текущей итерации обработки по часам `_context_cache`: момент обнаружения её событий
        self._detected_at: float | None = None
        # Пропущенные повреждённые элементы последнего снимка: о каждом предупреждаем один раз, пока он повреждён
        self._reported_invalid: set[Hashable] = set()

        # Обработчик опрашивается: от update до возврата в реестр (dispatch или ошибка update)
        self._running = False
        self._poll_task: Task | None = None
        self._on_error: Callable[[ProjectException], None] | None = None
        # Сильные ссылки на фоновые задачи: event loop хранит только слабые, и без них
        # незавершённая задача (update, dispatch, callback) может быть собрана сборщиком мусора
        self._background_tasks: set[Task] = set()

    @property
    def is_running(self) -> bool:
        """``True``, пока итерация опроса не завершена и обработчик не возвращён в реестр."""
        return self._running

    def update(self, callback: Callable):
        self._running = True
        task = self._poll_task = self._spawn(self._update())
        task.add_done_callback(
            partial(
                callback,
                dispatch_func=self.dispatch,
            )
        )

    def dispatch(self, result_main: ApiResult, task_queue_: dict):
        task = self._poll_task = self._spawn(self._dispatch_safely(result_main))
        task.add_done_callback(lambda _: self.release(task_queue_))

    def release(self, task_queue_: dict):
        """Завершает итерацию опроса и возвращает обработчик в реестр подписок."""
        self._running = False
        self._poll_task = None
        task_queue_[self.HANDLER_TITLE] = self

    def _report_error(self, error: ProjectException) -> None:
        """Передаёт сбой активному циклу в строгом режиме."""
        if self._on_error is not None:
            self._on_error(error)

    def _warn_response(self, code: ErrorCode, message: str) -> None:
        """Сообщает о неполных данных, не прерывая доставку остальных элементов снимка."""
        self._logger.warning(f"{message} [{code}].")
        self._report_error(ResponseValidationException(message, code=code))

    def _parse_snapshot(
            self,
            items: Any,
            model: type[M],
            *,
            list_code: ErrorCode,
            item_code: ErrorCode,
            subject: str,
            id_field: str,
    ) -> list[M]:
        """
        Разбирает список событий из ответа опроса, пропуская повреждённые элементы.

        Список не того типа — :py:class:`ResponseValidationException` (итерация откатывается).
        Элемент, не прошедший валидацию (например, чат с ``id_i: null``), пропускается: отметка
        для него не ставится, поэтому на следующем опросе он проверяется снова, а остальные
        события снимка доставляются. Предупреждение с кодом `item_code`, ID элемента и именами
        неверных полей (без значений) пишется один раз, пока элемент остаётся повреждённым.

        :param id_field: Поле элемента с его ID для лога (``id_i``, ``invoice_id``).
        """
        reported: set[Hashable] = set()

        def report(item: Any, error: ValidationError) -> None:
            item_id = item.get(id_field) if isinstance(item, Mapping) else getattr(item, id_field, None)
            fields = tuple(sorted({".".join(map(str, issue["loc"])) for issue in error.errors()}))
            item_id = item_id if isinstance(item_id, int) else None
            self._report_error(ResponseValidationException("Повреждён элемент снимка.", code=item_code))
            key = (item_id, fields)
            reported.add(key)
            log = self._logger.debug if key in self._reported_invalid else self._logger.warning
            log(
                f"[{item_code}] GGSel API вернул элемент списка {subject} в неверном формате, "
                f"элемент пропущен [{id_field}: {item_id} | неверные поля: {', '.join(fields)}]"
            )

        parsed = parse_items(
            items,
            model,
            list_code=list_code,
            item_code=item_code,
            subject=subject,
            on_invalid=report,
        )
        self._reported_invalid = reported
        return parsed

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

        # Значения фильтра могут содержать адрес, текст сообщения или код заказа.
        logger.debug(f"Подписка зарегистрирована в {type(self).__name__} ({type(function_call[1]).__name__})")

    def _notify(self, contexts: Iterable[Any]) -> None:
        for context in contexts:
            for func, filter_ in self._register_function:
                try:
                    matches = bool(filter_(context))
                except Exception as error:
                    failure = log_project_error(
                        logger,
                        "Не удалось применить фильтр callback",
                        error,
                        operation=Operation.CALLBACK_FILTER,
                    )
                    self._report_error(failure)
                    continue

                if matches:
                    self._spawn(self._run_callback(func, context))

    @property
    def is_warmed_up(self) -> bool:
        """Возвращает ``True`` после первой успешной итерации обработчика."""
        return bool(self._success_iteration)

    def _finish_iteration(self, increment: int = 1):
        """Фиксирует успешную итерацию и сохраняет изменённое состояние отметок."""
        self._success_iteration += increment

        if not self._seen.state_and_backup_equals():
            self._seen.backup_state()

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
        """Логирует безопасную диагностическую информацию и восстанавливает отметки."""
        log_project_error(
            logger_instance,
            "Не удалось обработать событие",
            error,
            operation=self.HANDLER_TITLE,
        )
        self._seen.recover()
        self._report_error(error)

    async def _update(self):
        try:
            request = self._func_api(**self._args_api_func)
            return await call_ggsel_api(self.API_OPERATION, request, api=self.api)
        except (CancelledError, ProjectException):
            raise
        except Exception as error:
            raise to_project_exception(
                error,
                operation=self.API_OPERATION,
            ) from error

    async def _dispatch_safely(self, result: ApiResult):
        """
        Выполняет итерацию `_dispatch` и фиксирует её исход.

        - Успех: :py:meth:`_finish_iteration` с приращением, которое вернул `_dispatch`.
        - Ошибка: лог с кодом и восстановление отметок; опрос продолжается.
        - Отмена: восстановление отметок и проброс ``CancelledError``.
        """
        # Снимок событий уже получен: контексты, загрузка которых начнётся дальше, не старше событий
        self._detected_at = None if self._context_cache is None else self._context_cache.now()
        try:
            increment = await self._dispatch(result)
        except CancelledError:
            # Незавершённая итерация не должна оставить отметки с маркерами необработанных событий
            self._seen.recover()
            raise
        except RECOVERABLE_ERRORS as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                self._logger,
            )
        except Exception as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                logger,
            )
        else:
            self._finish_iteration(increment)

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
            failure = log_project_error(
                logger,
                "Callback обработчика завершился с ошибкой",
                error,
                operation=Operation.CALLBACK,
            )
            self._report_error(failure)

    @abstractmethod
    async def _dispatch(self, result: ApiResult) -> int:
        """
        Обрабатывает снимок событий одной итерации опроса.

        Ошибки не перехватываются: их обрабатывает :py:meth:`_dispatch_safely`.

        :return: Приращение счётчика успешных итераций (``0`` — итерация не считается прогревом).
        """
        raise NotImplementedError
