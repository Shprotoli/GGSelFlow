"""
Ленивые контексты результата события: дополнительные данные, которые загружаются из GGSel API
только при первом обращении (``await result.order_ctx``).

Каждый контекст описан одним объектом :py:class:`Context`: какой запрос выполнить по ключу
(ID заказа, ID товара, уникальный код), как достать данные из ответа ggsel_py и в какую модель
их разобрать. Сами контексты объявлены рядом с моделями в ``ggselflow/models/handler/contexts.py``.
"""
from asyncio import Task, create_task, current_task, shield
from collections import OrderedDict, defaultdict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass, is_dataclass
from enum import StrEnum
from time import monotonic
from typing import Any, Generic, TypeVar

from ggsel_py import GgselApiMaster

from ggselflow.api.calls import call_ggsel_api, require_api, to_project_exception
from ggselflow.enums import Operation
from ggselflow.exceptions import ErrorCode, ResponseValidationException

M = TypeVar("M")

# Сколько записей одного контекста хранит общий кэш Bot по умолчанию
CONTEXT_CACHE_SIZE = 256
# `Context.ttl`: запись не устаревает по времени и вытесняется только при переполнении
NEVER_EXPIRES = None


class ContextName(StrEnum):
    """Имя ленивого контекста; используется в :py:meth:`HandlerResult.invalidate` и :py:meth:`prefetch`."""
    ORDER = "order"
    UNIQUE_CODE = "unique_code"
    PRODUCT = "product"
    CHAT_HISTORY = "chat_history"
    OFFER = "offer"
    OPTIONS = "options"
    # Отзыв покупателя на заказ события: берётся из `order_ctx`, отдельного запроса нет
    REVIEW = "review"
    # Кэш `bot.ggsel.reviews.summary()`: отзывы товара в целом, не контекст результата
    REVIEWS_SUMMARY = "reviews_summary"
    BALANCE = "balance"


def response_data(response: Any, attribute: str | None = None) -> Any:
    """
    Достаёт данные для ``model_validate`` из объекта ggsel_py.

    :param attribute: Поле ответа с полезными данными (``content``, ``product``); ``None`` — весь ответ.
    """
    # Ответ без поля `attribute` (например, уже распакованный словарь) разбирается целиком
    data = response
    if attribute:
        data = response.get(attribute, response) if isinstance(response, dict) else getattr(response, attribute, response)
    if not isinstance(data, dict) and (is_dataclass(data) or hasattr(data, "__dict__")):
        return vars(data)
    return data


@dataclass(frozen=True)
class Context(Generic[M]):
    """
    Описание ленивого запроса к GGSel API.

    :ivar request: Строит запрос ggsel_py по API и ключу контекста.
    :ivar extract: Достаёт из ответа данные для :py:attr:`model`.
    :ivar ttl: Сколько секунд результат переиспользуется другими событиями того же Bot;
        :data:`NEVER_EXPIRES` — пока запись не вытеснят при переполнении.
        Внутри одного результата события контекст загружается один раз, пока его не сбросят
        через :py:meth:`HandlerResult.invalidate`.
    :ivar fresh_per_event: Данные меняются с каждым событием (история чата): событию отдаётся
        только ответ, загрузка которого началась после его обнаружения. Так события одного опроса
        делят один запрос, а событие следующего опроса получает новый.
    :ivar max_entries: Сколько записей этого контекста хранит общий кэш. У каждого контекста свой
        лимит: поток заказов не вытесняет товары, которые нужны почти каждому событию.
    """
    name: ContextName
    operation: Operation
    model: type[M]
    request: Callable[[GgselApiMaster, Hashable], Awaitable[Any]]
    extract: Callable[[Any], Any]
    ttl: float | None
    fresh_per_event: bool = False
    max_entries: int = CONTEXT_CACHE_SIZE

    async def fetch(self, api: GgselApiMaster | None, key: Hashable) -> M:
        """Выполняет запрос и разбирает ответ; сетевые ошибки и ошибки формата — :py:class:`ProjectException`."""
        api = require_api(api)
        from ggselflow.api.sections.base import checked_payload

        try:
            response = await call_ggsel_api(self.operation, self.request(api, key), api=api)
            checked_payload(self.operation, response)
            value = self.model.model_validate(self.extract(response))
        except Exception as error:
            project_error = to_project_exception(error, operation=self.operation)
            if project_error is error:
                raise
            raise project_error from error
        if self.name == ContextName.UNIQUE_CODE and (
            value.inv is None or value.inv <= 0 or value.retval not in (0, None)
        ):
            raise ResponseValidationException(
                "Проверка кода не подтвердила заказ.",
                code=ErrorCode.INVALID_UNIQUE_CODE,
            )
        return value


@dataclass
class _Entry:
    started_at: float
    expires_at: float | None
    value: Any


class _Segment:
    """
    Записи одного контекста: порядок последнего обращения (LRU) и порядок истечения срока.

    Срок у всех записей сегмента одинаковый (`Context.ttl`), поэтому порядок записи совпадает
    с порядком истечения, и устаревшие записи снимаются с начала очереди за O(1) на запись.
    """

    def __init__(self):
        # Ключ -> запись; в конце — последние использованные
        self.lru: OrderedDict[Hashable, _Entry] = OrderedDict()
        # Ключ -> срок годности; в начале — самые ранние сроки (только для записей со сроком)
        self.expiry: OrderedDict[Hashable, float] = OrderedDict()

    def get(self, key: Hashable, now: float) -> _Entry | None:
        entry = self.lru.get(key)
        if entry is None:
            return None
        if entry.expires_at is not None and now >= entry.expires_at:
            self.remove(key)
            return None
        self.lru.move_to_end(key)
        return entry

    def put(self, key: Hashable, entry: _Entry, max_entries: int, now: float) -> None:
        self.remove(key)
        self.lru[key] = entry
        if entry.expires_at is not None:
            self.expiry[key] = entry.expires_at
        self.purge_expired(now)
        while len(self.lru) > max_entries:
            self.remove(next(iter(self.lru)))

    def purge_expired(self, now: float) -> None:
        while self.expiry:
            key, expires_at = next(iter(self.expiry.items()))
            if now < expires_at:
                break
            self.remove(key)

    def remove(self, key: Hashable) -> None:
        self.lru.pop(key, None)
        self.expiry.pop(key, None)


class ContextCache:
    """
    Общий кэш ленивых контекстов одного Bot.

    - Одновременные обращения к одному ключу выполняют один запрос: остальные ждут его результат.
    - Ошибки не кэшируются.
    - У каждого контекста свой сегмент со своим лимитом (:py:attr:`Context.max_entries`).
      Записи вытесняются двумя независимыми способами: по сроку (:py:attr:`Context.ttl`) — при
      обращении к ключу и при каждой записи в сегмент; по переполнению — самая давно
      использованная запись сегмента (LRU).
    - Для контекстов с :py:attr:`Context.fresh_per_event` действует правило «не старше события»:
      обращение с `not_before` (момент обнаружения события по часам кэша) получает запись или
      присоединяется к запросу, только если загрузка началась не раньше этого момента.
      Для остальных контекстов `not_before` не учитывается: данные переиспользуются в пределах срока.
    """

    def __init__(self, max_size: int | None = None, clock: Callable[[], float] = monotonic):
        """
        :param max_size: Общий лимит записей на каждый контекст вместо :py:attr:`Context.max_entries`.
        """
        self._max_size = max_size
        self._clock = clock
        self._segments: dict[ContextName, _Segment] = defaultdict(_Segment)
        # Ключ -> (начало загрузки, задача запроса)
        self._pending: dict[tuple[ContextName, Hashable], tuple[float, Task]] = {}

    def now(self) -> float:
        """Текущее время по часам кэша: с ним сравнивается `not_before` в :py:meth:`get`."""
        return self._clock()

    def __len__(self) -> int:
        return sum(len(segment.lru) for segment in self._segments.values())

    def keys(self) -> set[tuple[ContextName, Hashable]]:
        """Ключи записей всех контекстов: пары ``(имя контекста, ключ)``."""
        return {(name, key) for name, segment in self._segments.items() for key in segment.lru}

    async def get(
            self,
            context: Context[M],
            api: GgselApiMaster | None,
            key: Hashable,
            not_before: float | None = None,
    ) -> M:
        """
        Возвращает контекст по ключу из кэша, из уже идущего запроса или новым запросом.

        :param not_before: Момент обнаружения события (:py:meth:`now`). Учитывается только для
            :py:attr:`Context.fresh_per_event`: данные, загрузка которых началась раньше, событию не отдаются.
        """
        cache_key = (context.name, key)
        now = self._clock()
        if not context.fresh_per_event:
            not_before = None

        entry = self._segment(context.name).get(key, now)
        if entry is not None and (not_before is None or entry.started_at >= not_before):
            return entry.value

        pending = self._pending.get(cache_key)
        if pending is None or (not_before is not None and pending[0] < not_before):
            task = create_task(self._load(context, api, key))
            pending = (now, task)
            self._pending[cache_key] = pending
            task.add_done_callback(lambda done: self._finish(cache_key, done))
        # Отмена одного ожидающего не должна отменять запрос, который ждут другие события
        return await shield(pending[1])

    def invalidate(self, name: ContextName | None = None, key: Hashable | None = None) -> None:
        """
        Удаляет записи контекста `name` (все — при ``None``) по ключу `key` (все ключи — при ``None``).

        Идущие запросы по этим ключам отвязываются: следующее обращение выполнит новый запрос,
        а результат отвязанного получат только те, кто уже его ждал; в кэш он не записывается.
        """
        if name is not None and key is not None:
            self._segment(name).remove(key)
            self._pending.pop((name, key), None)
            return
        for segment_name, segment in self._segments.items():
            if name is None or segment_name == name:
                for entry_key in list(segment.lru):
                    if key is None or entry_key == key:
                        segment.remove(entry_key)
        for cache_key in list(self._pending):
            if (name is None or cache_key[0] == name) and (key is None or cache_key[1] == key):
                del self._pending[cache_key]

    def _segment(self, name: ContextName) -> _Segment:
        return self._segments[name]

    def _is_current(self, cache_key: tuple[ContextName, Hashable], task: Task | None) -> bool:
        pending = self._pending.get(cache_key)
        return pending is not None and pending[1] is task

    async def _load(self, context: Context[M], api: GgselApiMaster | None, key: Hashable) -> M:
        cache_key = (context.name, key)
        value = await context.fetch(api, key)
        # Запрос, заменённый более свежим или отвязанный invalidate, не записывает в кэш устаревшие данные
        if self._is_current(cache_key, current_task()):
            now = self._clock()
            expires_at = None if context.ttl is NEVER_EXPIRES else now + context.ttl
            self._segment(context.name).put(
                key,
                _Entry(self._pending[cache_key][0], expires_at, value),
                context.max_entries if self._max_size is None else self._max_size,
                now,
            )
        return value

    def _finish(self, cache_key: tuple[ContextName, Hashable], task: Task) -> None:
        if self._is_current(cache_key, task):
            del self._pending[cache_key]
        # Забираем исключение, если все ожидающие были отменены: иначе asyncio пишет предупреждение
        task.cancelled() or task.exception()
