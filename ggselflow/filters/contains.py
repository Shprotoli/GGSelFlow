import re
from typing import Any

from pydantic import BaseModel


def _matches(value: Any, expected: Any) -> bool:
    if isinstance(expected, (list, tuple, set, frozenset)):
        return value in expected

    if isinstance(expected, re.Pattern):
        return isinstance(value, str) and expected.search(value) is not None

    return value == expected


def contains(
    data: BaseModel,
    *,
    match_all: bool = False,
    **conditions: Any,
) -> bool:
    """
    Рекурсивно ищет условия во всех вложенных BaseModel, dict и list.

    match_all=False:
        Достаточно совпадения любого условия (OR).

    match_all=True:
        Все условия должны быть найдены (AND).
    """

    if not conditions:
        return True

    found: set[str] = set()
    visited: set[int] = set()

    def search(value: Any) -> None:
        if len(found) == len(conditions):
            return

        if isinstance(value, (BaseModel, dict, list, tuple)):
            value_id = id(value)
            if value_id in visited:
                return
            visited.add(value_id)

        if isinstance(value, BaseModel):
            for field_name in type(value).model_fields:
                field_value = getattr(value, field_name)

                if (
                    field_name in conditions
                    and _matches(
                        field_value,
                        conditions[field_name],
                    )
                ):
                    found.add(field_name)

                search(field_value)

        elif isinstance(value, dict):
            for field_name, field_value in value.items():
                if (
                    field_name in conditions
                    and _matches(
                        field_value,
                        conditions[field_name],
                    )
                ):
                    found.add(field_name)

                search(field_value)

        elif isinstance(value, (list, tuple)):
            for item in value:
                search(item)

    search(data)

    return (
        len(found) == len(conditions)
        if match_all
        else bool(found)
    )
