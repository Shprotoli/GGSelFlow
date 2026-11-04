"""
Пользовательские события (сигналы): объявляются в :py:attr:`Bot.events`, испускаются кодом
пользователя и доставляются подписчикам с фильтрами :py:data:`F`, как встроенные события.

Пример::

    class StockLow(BaseModel):
        product_id: int
        in_stock: int

    stock_low = bot.events.register("stock_low", StockLow)

    @stock_low.connect(F.payload.in_stock == 0)
    async def out_of_stock(result: SignalResult[StockLow]):
        await result.offer.pause()

    await stock_low.emit(product_id=1, in_stock=0)
"""
from asyncio import CancelledError, Future, Task, create_task, gather, get_running_loop, wait_for
from collections.abc import Callable, Coroutine, Iterator
from contextvars import ContextVar
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

from ggselflow.api.calls import log_project_error
from ggselflow.api.contexts import ContextCache
from ggselflow.enums import Operation
from ggselflow.exceptions import ErrorCode, InvalidStateException, ValidationException
from ggselflow.filters.field import Filter, combine
from ggselflow.logger.loggers import GLogger
from ggselflow.models.handler.context_interaction import InteractionChat
from ggselflow.models.handler.result import HandlerResult

logger = GLogger(__name__)

P = TypeVar("P", bound=BaseModel)

# Защита от бесконечной цепочки: сигнал A испускает B, B испускает A, ...
MAX_EMIT_DEPTH = 16
_emit_depth: ContextVar[int] = ContextVar("ggselflow_emit_depth", default=0)


class AnyPayload(BaseModel):
    """Модель данных по умолчанию: принимает любые именованные поля."""
    model_config = ConfigDict(extra="allow")


class SignalResult(HandlerResult, InteractionChat, Generic[P]):
    """
    Результат пользовательского события.

    `payload` — данные, переданные в `emit`. Если в них есть `invoice_id` / `product_id`,
    работают ленивые контексты (`order_ctx`, `product_ctx`, `offer_ctx`, ...), `answer()`
    и `result.offer`; иначе обращение к ним — :py:class:`InvalidStateException`
    с кодом `SIGNAL_CONTEXT_UNAVAILABLE`.
    """
    signal: str
    payload: P
    result_api: Any = None

    def _payload_id(self, name: str) -> int:
        value = getattr(self.payload, name, None)
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidStateException(
                f"В данных события `{self.signal}` нет целого поля `{name}`.",
                code=ErrorCode.SIGNAL_CONTEXT_UNAVAILABLE,
                context={"signal": self.signal, "field": name},
            )
        return value

    @property
    def chat_id(self) -> int:
        return self._payload_id("invoice_id")

    @property
    def product_id(self) -> int:
        return self._payload_id("product_id")


class Signal(Generic[P]):
    """Одно пользовательское событие: модель данных и подписчики."""

    def __init__(self, name: str, payload_model: type[P], registry: "EventRegistry"):
        self.name = name
        self.payload_model = payload_model
        self._registry = registry
        # (callback, фильтр, одноразовая подписка)
        self._subscribers: list[tuple[Callable, Filter, bool]] = []
        # Ожидающие `wait_for`
        self._waiters: list[tuple[Filter, Future]] = []

    @property
    def subscribers(self) -> tuple[Callable, ...]:
        return tuple(func for func, _, _ in self._subscribers)

    def connect(self, *filters: Filter | Callable, once: bool = False, match_all: bool = False, **match_field):
        """
        Подписка декоратором; фильтры — как у ``@bot.subscribe.order(...)``.

        :param once: Отписаться после первого события, прошедшего фильтры.
        """
        # Фильтр собирается при объявлении: ошибка в нём видна сразу
        filter_ = combine(*filters, match_all=match_all, **match_field)

        def decorator(func: Callable) -> Callable:
            if not callable(func):
                raise ValidationException(
                    "Обработчик события должен быть вызываемым объектом.",
                    code=ErrorCode.INVALID_CALLBACK,
                )
            self._subscribers.append((func, filter_, once))
            logger.debug(f"Подписка на событие `{self.name}`: {getattr(func, '__qualname__', func)}")
            return func

        return decorator

    def disconnect(self, func: Callable) -> bool:
        """Отписывает функцию; ``False`` — она не была подписана."""
        before = len(self._subscribers)
        self._subscribers = [entry for entry in self._subscribers if entry[0] is not func]
        return len(self._subscribers) != before

    async def wait_for(self, *filters: Filter | Callable, timeout: float | None = None) -> SignalResult[P]:
        """
        Ждёт следующее испускание, прошедшее фильтры.

        :raises TimeoutError: событие не пришло за `timeout` секунд.
        """
        future: Future = get_running_loop().create_future()
        waiter = (combine(*filters), future)
        self._waiters.append(waiter)
        try:
            return await wait_for(future, timeout)
        finally:
            self._waiters.remove(waiter)

    async def emit(self, payload: P | dict | None = None, /, *, wait: bool = False, **fields: Any) -> int:
        """
        Испускает событие. Данные — экземпляр модели, словарь или именованные аргументы.

        :param wait: ``True`` — дождаться завершения всех подписчиков (их ошибки только логируются).
        :return: Сколько подписчиков прошли фильтры.
        """
        depth = _emit_depth.get()
        if depth >= MAX_EMIT_DEPTH:
            raise InvalidStateException(
                f"Слишком глубокая цепочка событий (больше {MAX_EMIT_DEPTH}), вероятно, цикл.",
                code=ErrorCode.SIGNAL_RECURSION,
                context={"signal": self.name},
            )

        result = self._registry.build_result(self, self._validate(payload, fields))

        tasks: list[Task] = []
        for func, filter_, once in list(self._subscribers):
            if not self._matches(filter_, result):
                continue
            if once:
                self.disconnect(func)
            tasks.append(self._registry.spawn(self._run(func, result, depth + 1)))

        for filter_, future in list(self._waiters):
            if not future.done() and self._matches(filter_, result):
                future.set_result(result)

        if wait and tasks:
            await gather(*tasks)
        return len(tasks)

    def _validate(self, payload: Any, fields: dict[str, Any]) -> P:
        if payload is not None and fields:
            raise ValidationException(
                f"Данные события `{self.name}` передаются либо объектом, либо именованными аргументами.",
                code=ErrorCode.INVALID_SIGNAL_PAYLOAD,
                context={"signal": self.name},
            )
        if isinstance(payload, self.payload_model):
            return payload
        try:
            return self.payload_model.model_validate(payload if payload is not None else fields)
        except ValidationError as error:
            raise ValidationException(
                f"Неверные данные события `{self.name}`.",
                code=ErrorCode.INVALID_SIGNAL_PAYLOAD,
                cause=error,
                context={"signal": self.name},
            ) from error

    @staticmethod
    def _matches(filter_: Filter, result: SignalResult) -> bool:
        try:
            return bool(filter_(result))
        except Exception as error:
            log_project_error(logger, "Не удалось применить фильтр события", error,
                              operation=Operation.CALLBACK_FILTER)
            return False

    async def _run(self, func: Callable, result: SignalResult, depth: int) -> None:
        # У задачи своя копия контекста: глубина считается по цепочке испусканий
        _emit_depth.set(depth)
        try:
            awaitable = func(result)
            if not hasattr(awaitable, "__await__"):
                raise InvalidStateException(
                    "Обработчик события должен возвращать awaitable.",
                    code=ErrorCode.CALLBACK_NOT_ASYNC,
                )
            await awaitable
        except CancelledError:
            raise
        except Exception as error:
            log_project_error(logger, f"Обработчик события `{self.name}` завершился с ошибкой", error,
                              operation=Operation.SIGNAL)


class EventRegistry:
    """Реестр пользовательских событий одного Bot (``bot.events``, глобально — ``ggselflow.events``)."""

    def __init__(self, api: Any = None, context_cache: ContextCache | None = None):
        self._api = api
        self._context_cache = context_cache
        self._signals: dict[str, Signal] = {}
        self._background_tasks: set[Task] = set()

    def register(self, name: str, payload_model: type[P] = AnyPayload) -> Signal[P]:
        """Объявляет событие `name` с моделью данных `payload_model` (pydantic проверяет данные при emit)."""
        if not isinstance(name, str) or not name.isidentifier():
            raise ValidationException(
                "Имя события должно быть идентификатором Python.",
                code=ErrorCode.INVALID_SIGNAL_NAME,
            )
        if name in self._signals:
            raise ValidationException(
                f"Событие `{name}` уже зарегистрировано.",
                code=ErrorCode.SIGNAL_ALREADY_REGISTERED,
            )
        if not isinstance(payload_model, type) or not issubclass(payload_model, BaseModel):
            raise ValidationException(
                "Модель данных события должна быть классом pydantic BaseModel.",
                code=ErrorCode.INVALID_SIGNAL_PAYLOAD,
                context={"signal": name},
            )
        signal = Signal(name, payload_model, self)
        self._signals[name] = signal
        logger.info(f"Зарегистрировано пользовательское событие `{name}`")
        return signal

    def __getattr__(self, name: str) -> Signal:
        # bot.events.stock_low — доступ как к атрибуту
        signals = self.__dict__.get("_signals", {})
        if name in signals:
            return signals[name]
        raise AttributeError(name)

    def get(self, name: str) -> Signal:
        try:
            return self._signals[name]
        except KeyError as error:
            raise ValidationException(
                f"Событие `{name}` не зарегистрировано. Доступные: {', '.join(self._signals) or 'нет'}.",
                code=ErrorCode.UNKNOWN_SIGNAL,
                cause=error,
            ) from error

    def on(self, name: str, *filters: Filter | Callable, **kwargs: Any):
        """Подписка по имени: ``@bot.events.on("stock_low", F.payload.in_stock == 0)``."""
        return self.get(name).connect(*filters, **kwargs)

    async def emit(self, name: str, payload: Any = None, /, **kwargs: Any) -> int:
        """Испускание по имени: ``await events.emit("stock_low", product_id=1, in_stock=0)``."""
        return await self.get(name).emit(payload, **kwargs)

    def __iter__(self) -> Iterator[Signal]:
        return iter(self._signals.values())

    def __contains__(self, name: object) -> bool:
        return name in self._signals

    def __len__(self) -> int:
        return len(self._signals)

    def build_result(self, signal: Signal, payload: BaseModel) -> SignalResult:
        result = SignalResult(signal=signal.name, payload=payload)
        if self._api is not None:
            # Тот же API и общий ContextCache, что у встроенных событий: order_ctx не дублирует запросы
            result.bind(self._api, self._context_cache)
        return result

    def spawn(self, coroutine: Coroutine) -> Task:
        task = create_task(coroutine)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def drain(self) -> None:
        """Дожидается всех запущенных обработчиков событий."""
        while self._background_tasks:
            await gather(*self._background_tasks, return_exceptions=True)
