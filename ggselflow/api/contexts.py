"""
Ленивые контексты результата события: дополнительные данные, которые загружаются из GGSel API
только при первом обращении (``await result.order_ctx``).

Каждый контекст описан одним объектом :py:class:`Context`: какой запрос выполнить по ключу
(ID заказа, ID товара, уникальный код), как достать данные из ответа ggsel_py и в какую модель
их разобрать. Сами контексты объявлены рядом с моделями в ``ggselflow/models/handler/contexts.py``.
"""
from asyncio import Task, create_task, shield
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass, is_dataclass
from enum import StrEnum
from time import monotonic
from typing import Any, Generic, TypeVar

from ggsel_py import GgselApiMaster

from ggselflow.api.calls import call_ggsel_api, require_api, to_project_exception
from ggselflow.enums import Operation

M = TypeVar("M")

# Сколько записей хранит общий кэш контекстов одного Bot
CONTEXT_CACHE_SIZE = 1024


class ContextName(StrEnum):
    """Имя ленивого контекста; используется в :py:meth:`HandlerResult.invalidate` и :py:meth:`prefetch`."""
    ORDER = "order"
    UNIQUE_CODE = "unique_code"
    PRODUCT = "product"
    CHAT_HISTORY = "chat_history"


def response_data(response: Any, attribute: str | None = None) -> Any:
    """
    Достаёт данные для ``model_validate`` из объекта ggsel_py.

    :param attribute: Поле ответа с полезными данными (``content``, ``product``); ``None`` — весь ответ.
    """
    # Ответ без поля `attribute` (например, уже распакованный словарь) разбирается целиком
    data = getattr(response, attribute, response) if attribute else response
    if not isinstance(data, dict) and (is_dataclass(data) or hasattr(data, "__dict__")):
        return vars(data)
    return data


@dataclass(frozen=True)
class Context(Generic[M]):
    """
    Описание ленивого запроса к GGSel API.

    :ivar request: Строит запрос ggsel_py по API и ключу контекста.
    :ivar extract: Достаёт из ответа данные для :py:attr:`model`.
    :ivar ttl: Сколько секунд результат переиспользуется другими событиями того же Bot.
        Внутри одного результата события контекст загружается один раз, пока его не сбросят
        через :py:meth:`HandlerResult.invalidate`.
    """
    name: ContextName
    operation: Operation
    model: type[M]
    request: Callable[[GgselApiMaster, Hashable], Awaitable[Any]]
    extract: Callable[[Any], Any]
    ttl: float

    async def fetch(self, api: GgselApiMaster | None, key: Hashable) -> M:
        """Выполняет запрос и разбирает ответ; сетевые ошибки и ошибки формата — :py:class:`ProjectException`."""
        response = await call_ggsel_api(self.operation, self.request(require_api(api), key))
        try:
            return self.model.model_validate(self.extract(response))
        except Exception as error:
            raise to_project_exception(error, operation=self.operation) from error


class ContextCache:
    """
    Общий кэш ленивых контекстов одного Bot.

    - Одновременные обращения к одному ключу выполняют один запрос: остальные ждут его результат.
    - Успешный результат переиспользуется :py:attr:`Context.ttl` секунд, ошибки не кэшируются.
    - Хранится не более `max_size` записей, вытесняются самые старые.
    """

    def __init__(self, max_size: int = CONTEXT_CACHE_SIZE, clock: Callable[[], float] = monotonic):
        self._max_size = max_size
        self._clock = clock
        self._entries: OrderedDict[tuple[ContextName, Hashable], tuple[float, Any]] = OrderedDict()
        self._pending: dict[tuple[ContextName, Hashable], Task] = {}

    async def get(self, context: Context[M], api: GgselApiMaster | None, key: Hashable) -> M:
        cache_key = (context.name, key)

        entry = self._entries.get(cache_key)
        if entry is not None:
            expires_at, value = entry
            if self._clock() < expires_at:
                return value
            del self._entries[cache_key]

        task = self._pending.get(cache_key)
        if task is None:
            task = create_task(self._load(context, api, key))
            self._pending[cache_key] = task
            task.add_done_callback(lambda done: self._finish(cache_key, done))
        # Отмена одного ожидающего не должна отменять запрос, который ждут другие события
        return await shield(task)

    def invalidate(self, name: ContextName | None = None, key: Hashable | None = None) -> None:
        """Удаляет записи контекста `name` (все — при ``None``) по ключу `key` (все ключи — при ``None``)."""
        for cache_key in list(self._entries):
            if (name is None or cache_key[0] == name) and (key is None or cache_key[1] == key):
                del self._entries[cache_key]

    async def _load(self, context: Context[M], api: GgselApiMaster | None, key: Hashable) -> M:
        value = await context.fetch(api, key)
        self._entries[(context.name, key)] = (self._clock() + context.ttl, value)
        while len(self._entries) > self._max_size:
            self._entries.popitem(last=False)
        return value

    def _finish(self, cache_key: tuple[ContextName, Hashable], task: Task) -> None:
        self._pending.pop(cache_key, None)
        # Забираем исключение, если все ожидающие были отменены: иначе asyncio пишет предупреждение
        task.cancelled() or task.exception()
