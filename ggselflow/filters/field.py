"""
Фильтры подписок: какое событие и с какими параметрами получать.

Фильтр — вызываемый объект ``filter(result) -> bool``. Фильтры полей строятся через :data:`F`
по пути атрибутов результата события и объединяются операторами ``&``, ``|`` и ``~``::

    @bot.subscribe.message(F.message.regex(r"(?i)возврат"), F.chat.product.in_([102238375]))
    async def refund(result): ...

    @bot.subscribe.order((F.product.price_rub >= 500) | (F.product.name.contains("Steam")))
    async def big_order(result): ...

Путь сначала ищется в самом результате (``F.message``, ``F.chat``, ``F.chat_id``),
затем в его ``result_api`` (``F.product.id`` у продажи, ``F.date_written`` у сообщения).
Отсутствующее поле не совпадает ни с одним условием, кроме :py:meth:`Field.is_missing`.
Ленивые контексты (``order_ctx`` и другие ``*_ctx``) загружаются асинхронно и в фильтрах недоступны:
их проверяют внутри callback (``if (await result.order_ctx).amount > 0: ...``).
"""
import operator
import re
from inspect import iscoroutine, iscoroutinefunction, isawaitable
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Hashable, Mapping
from typing import Any

from ggselflow.exceptions import ErrorCode, ValidationException

# Значение отсутствующего поля: отличается от `None`, который API присылает явно
MISSING = object()


def _reject_bool(self) -> bool:
    """
    Запрещает проверку истинности фильтра и поля: ``and``, ``or``, ``not`` и цепочки сравнений
    (``500 < F.x < 1000``) приводят объект к bool и молча отбрасывают часть условия.
    """
    raise ValidationException(
        "Фильтры объединяются операторами & (И), | (ИЛИ), ~ (НЕ) со скобками, а не and/or/not "
        "и не цепочкой сравнений: (F.product.price_rub > 500) & (F.product.price_rub < 1000).",
        code=ErrorCode.INVALID_FILTER,
    )


class Filter(ABC):
    """Условие на результат события; поддерживает ``&`` (И), ``|`` (ИЛИ) и ``~`` (НЕ)."""

    @abstractmethod
    def __call__(self, result: Any) -> bool:
        raise NotImplementedError

    __bool__ = _reject_bool

    def __and__(self, other: "Filter | Callable") -> "Filter":
        return AllOf(self, as_filter(other))

    def __rand__(self, other: Callable) -> "Filter":
        return AllOf(as_filter(other), self)

    def __or__(self, other: "Filter | Callable") -> "Filter":
        return AnyOf(self, as_filter(other))

    def __ror__(self, other: Callable) -> "Filter":
        return AnyOf(as_filter(other), self)

    def __invert__(self) -> "Filter":
        return Not(self)


class AllOf(Filter):
    def __init__(self, *filters: Filter):
        self.filters = filters

    def __call__(self, result: Any) -> bool:
        return all(filter_(result) for filter_ in self.filters)

    def __repr__(self) -> str:
        return "(" + " & ".join(map(repr, self.filters)) + ")" if self.filters else "ALL"


class AnyOf(Filter):
    def __init__(self, *filters: Filter):
        self.filters = filters

    def __call__(self, result: Any) -> bool:
        return any(filter_(result) for filter_ in self.filters)

    def __repr__(self) -> str:
        return "(" + " | ".join(map(repr, self.filters)) + ")"


class Not(Filter):
    def __init__(self, filter_: Filter):
        self.filter = filter_

    def __call__(self, result: Any) -> bool:
        return not self.filter(result)

    def __repr__(self) -> str:
        return f"~{self.filter!r}"


class Predicate(Filter):
    """Пользовательская функция ``result -> bool`` в роли фильтра."""

    def __init__(self, func: Callable[[Any], Any]):
        self.func = func

    def __call__(self, result: Any) -> bool:
        return bool(_reject_awaitable(self.func(result), "predicate"))

    def __repr__(self) -> str:
        return f"Predicate({getattr(self.func, '__qualname__', self.func)!r})"


class ContainsFilter(Filter):
    """
    Прежний формат фильтра ``@subscribe.order(match_all=False, invoice_id=1)``:
    рекурсивный поиск полей по имени через ``result.contains``.
    """

    def __init__(self, match_all: bool = False, **conditions: Any):
        self.match_all = match_all
        self.conditions = conditions

    def __call__(self, result: Any) -> bool:
        return result.contains(match_all=self.match_all, **self.conditions)

    def __repr__(self) -> str:
        return f"ContainsFilter(match_all={self.match_all}, fields={sorted(self.conditions)})"


def _get(value: Any, name: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, MISSING)
    return getattr(value, name, MISSING)


def _reject_awaitable(value: Any, name: str) -> Any:
    """
    Не даёт фильтру сравнивать awaitable (async-свойство) с ожидаемым значением: такое условие
    никогда не совпадёт, а неожиданная корутина вызовет RuntimeWarning. Корутина закрывается.
    """
    if isawaitable(value):
        if iscoroutine(value):
            value.close()
        raise ValidationException(
            f"Поле {name} асинхронное и не может проверяться фильтром: проверяйте его внутри callback.",
            code=ErrorCode.INVALID_FILTER,
        )
    return value


def resolve(result: Any, path: tuple[str, ...]) -> Any:
    """
    Возвращает значение по пути атрибутов/ключей или :data:`MISSING`.

    :raises ValidationException: значение на пути — awaitable (код ``INVALID_FILTER``).
    """
    head, *tail = path
    value = _reject_awaitable(_get(result, head), head)
    if value is MISSING:
        # Короткий путь к данным API: F.product.id вместо F.result_api.product.id
        result_api = _get(result, "result_api")
        value = MISSING if result_api is MISSING else _reject_awaitable(_get(result_api, head), head)

    for name in tail:
        if value is MISSING:
            break
        value = _reject_awaitable(_get(value, name), name)
    return value


class FieldCondition(Filter):
    """Сравнение значения поля по пути с ожидаемым значением."""

    def __init__(self, field: "Field", check: Callable[[Any], bool], description: str):
        self.field = field
        self.check = check
        self.description = description

    def __call__(self, result: Any) -> bool:
        value = resolve(result, self.field.path)
        if value is MISSING:
            return False
        try:
            return bool(self.check(value))
        except TypeError:
            # Несравнимые типы (например, None < 5) означают несовпадение, а не сбой фильтра
            return False

    def __repr__(self) -> str:
        return f"{self.field!r} {self.description}"


class Field:
    """
    Путь к полю результата события. ``F.chat.product`` — поле ``product`` объекта ``chat``.

    Сравнения (``==``, ``!=``, ``<``, ``<=``, ``>``, ``>=``) и методы возвращают :py:class:`Filter`.
    Условия :py:class:`ggselflow.filters.Date` работают через ``==``: ``F.date == Date.ge("2026-01-01 00:00:00")``.
    """
    __slots__ = ("path",)

    def __init__(self, path: tuple[str, ...] = ()):
        self.path = path

    def __getattr__(self, name: str) -> "Field":
        if name.startswith("_"):
            raise AttributeError(name)
        return Field((*self.path, name))

    def __repr__(self) -> str:
        return ".".join(("F", *self.path))

    __hash__ = None
    __bool__ = _reject_bool

    def _validated_path(self) -> tuple[str, ...]:
        """Проверяет путь при объявлении фильтра: он не пуст и не проходит через ленивый контекст."""
        if not self.path:
            raise ValidationException(
                "Фильтр поля должен указывать путь, например F.chat.product.",
                code=ErrorCode.INVALID_FILTER,
            )
        for name in self.path:
            if name.endswith("_ctx"):
                raise ValidationException(
                    f"Ленивый контекст {name} загружается асинхронно и недоступен в фильтре: "
                    f"проверяйте его внутри callback, например `(await result.{name})`.",
                    code=ErrorCode.INVALID_FILTER,
                )
        return self.path

    def _condition(self, check: Callable[[Any], bool], description: str) -> FieldCondition:
        self._validated_path()
        return FieldCondition(self, check, description)

    def _compare(self, compare: Callable[[Any, Any], bool], symbol: str, expected: Any) -> FieldCondition:
        return self._condition(lambda value: compare(value, expected), f"{symbol} {expected!r}")

    def __eq__(self, expected: Any) -> FieldCondition:  # type: ignore[override]
        return self._compare(operator.eq, "==", expected)

    def __ne__(self, expected: Any) -> FieldCondition:  # type: ignore[override]
        return self._compare(operator.ne, "!=", expected)

    def __lt__(self, expected: Any) -> FieldCondition:
        return self._compare(operator.lt, "<", expected)

    def __le__(self, expected: Any) -> FieldCondition:
        return self._compare(operator.le, "<=", expected)

    def __gt__(self, expected: Any) -> FieldCondition:
        return self._compare(operator.gt, ">", expected)

    def __ge__(self, expected: Any) -> FieldCondition:
        return self._compare(operator.ge, ">=", expected)

    def in_(self, values: Collection[Hashable]) -> FieldCondition:
        """Значение поля входит в `values`."""
        if isinstance(values, (str, bytes)) or not isinstance(values, Collection):
            raise ValidationException(
                "in_ принимает коллекцию значений.",
                code=ErrorCode.INVALID_FILTER,
            )
        try:
            values = frozenset(values)
        except TypeError:
            values = tuple(values)
        return self._condition(lambda value: value in values, f"in {sorted(values, key=repr)!r}")

    def contains(self, part: Any, *, ignore_case: bool = False) -> FieldCondition:
        """Строка содержит подстроку `part` либо коллекция содержит элемент `part`."""
        if ignore_case:
            if not isinstance(part, str):
                raise ValidationException(
                    "ignore_case поддерживается только для строки.",
                    code=ErrorCode.INVALID_FILTER,
                )
            needle = part.casefold()
            return self._condition(
                lambda value: isinstance(value, str) and needle in value.casefold(),
                f"contains {part!r} (ignore case)",
            )
        return self._condition(lambda value: part in value, f"contains {part!r}")

    def startswith(self, prefix: str) -> FieldCondition:
        return self._condition(
            lambda value: isinstance(value, str) and value.startswith(prefix),
            f"startswith {prefix!r}",
        )

    def regex(self, pattern: str | re.Pattern, flags: int = 0) -> FieldCondition:
        """Строковое поле содержит совпадение с регулярным выражением (``re.search``)."""
        try:
            compiled = re.compile(pattern, flags)
        except (re.error, TypeError, ValueError, OverflowError) as error:
            raise ValidationException(
                "Некорректное регулярное выражение фильтра.",
                code=ErrorCode.INVALID_FILTER,
                cause=error,
            ) from error
        if not isinstance(compiled.pattern, str):
            raise ValidationException(
                "regex принимает строку или re.Pattern.",
                code=ErrorCode.INVALID_FILTER,
            )
        return self._condition(
            lambda value: isinstance(value, str) and compiled.search(value) is not None,
            f"regex {compiled.pattern!r}",
        )

    def is_missing(self) -> Filter:
        """Поле отсутствует в результате или равно ``None``."""
        path = self._validated_path()
        return Predicate(lambda result: resolve(result, path) in (MISSING, None))


F = Field()


def as_filter(value: Any) -> Filter:
    """Приводит фильтр, функцию или прежний словарь параметров к :py:class:`Filter`."""
    if isinstance(value, Filter):
        return value
    if isinstance(value, Mapping):
        conditions = dict(value)
        match_all = conditions.pop("match_all", False)
        return ContainsFilter(match_all, **conditions)
    if callable(value) and not isinstance(value, Field) and not iscoroutinefunction(value):
        return Predicate(value)
    raise ValidationException(
        "Фильтр должен быть объектом Filter, синхронной функцией или словарём параметров.",
        code=ErrorCode.INVALID_FILTER,
    )


def combine(*filters: Any, match_all: bool = False, **conditions: Any) -> Filter:
    """
    Собирает фильтр подписки: все позиционные фильтры (И) и, если переданы,
    прежние именованные условия ``contains`` с ``match_all``.
    """
    parts = [as_filter(filter_) for filter_ in filters]
    if conditions or not parts:
        parts.append(ContainsFilter(match_all, **conditions))
    return parts[0] if len(parts) == 1 else AllOf(*parts)
