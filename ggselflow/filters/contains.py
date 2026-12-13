import re
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel


def _matches(value: Any, expected: Any) -> bool:
    if isinstance(expected, (list, tuple, set, frozenset)):
        try:
            return value in expected
        except TypeError:
            # Например, поле-список и множество допустимых значений.
            return False

    if isinstance(expected, re.Pattern):
        return isinstance(value, str) and isinstance(expected.pattern, str) and expected.search(value) is not None

    return value == expected


def contains(
    data: BaseModel,
    *,
    match_all: bool = False,
    **conditions: Any,
) -> bool:
    """
    Ищет поля в BaseModel, dict, list и tuple без ограничения глубиной стека Python.
    Завершает обход при первом совпадении (OR) или после всех совпадений (AND).
    """
    if not conditions:
        return True

    visited: set[int] = set()

    def search(value: Any) -> Iterator[tuple[str | None, Any]]:
        """Лениво перечисляет поля одного узла. У элементов последовательности нет имени."""
        if isinstance(value, dict):
            return iter(value.items())
        if isinstance(value, BaseModel):
            return ((name, getattr(value, name)) for name in type(value).model_fields)
        return ((None, item) for item in value)

    stack: list[Iterator[tuple[str | None, Any]]] = [iter(((None, data),))]
    while stack:
        for name, value in stack[-1]:
            if name in conditions and _matches(value, conditions[name]):
                if not match_all or len(conditions) == 1:
                    return True
                del conditions[name]

            if isinstance(value, (BaseModel, dict, list, tuple)) and id(value) not in visited:
                visited.add(id(value))
                stack.append(search(value))
                break
        else:
            stack.pop()
    return False
