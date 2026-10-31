from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable

from ggselflow.exceptions import ValidationException


class DateCondition:
    def __init__(
        self,
        expected: str | date | datetime,
        fmt: str = "%Y-%m-%d %H:%M:%S",
    ):
        self.expected = self._parse(expected, fmt)
        self.fmt = fmt

    def _parse(
        self,
        value: Any,
        fmt: str,
    ) -> datetime | date:
        if isinstance(value, (datetime, date)):
            return value

        if isinstance(value, str):
            return datetime.strptime(value, fmt)

        raise ValidationException(
            "Значение даты должно быть строкой, date или datetime.",
            code="INVALID_DATE_CONDITION",
        )

    def _get(self, value: Any) -> datetime | date | None:
        try:
            return self._parse(value, self.fmt)
        except (ValidationException, ValueError):
            return None

    def _compare(
        self,
        value: Any,
        operation: Callable[[Any, Any], bool],
    ) -> bool:
        value = self._get(value)

        if value is None:
            return False

        try:
            return operation(value, self.expected)
        except TypeError:
            return False

    def __eq__(self, value: Any) -> bool:
        return self._compare(
            value,
            lambda value, expected: value == expected,
        )


class DateEq(DateCondition):
    pass


class DateNe(DateCondition):
    def __eq__(self, value: Any) -> bool:
        return self._compare(
            value,
            lambda value, expected: value != expected,
        )


class DateLt(DateCondition):
    def __eq__(self, value: Any) -> bool:
        return self._compare(
            value,
            lambda value, expected: value < expected,
        )


class DateLe(DateCondition):
    def __eq__(self, value: Any) -> bool:
        return self._compare(
            value,
            lambda value, expected: value <= expected,
        )


class DateGt(DateCondition):
    def __eq__(self, value: Any) -> bool:
        return self._compare(
            value,
            lambda value, expected: value > expected,
        )


class DateGe(DateCondition):
    def __eq__(self, value: Any) -> bool:
        return self._compare(
            value,
            lambda value, expected: value >= expected,
        )


class Date:
    @staticmethod
    def eq(value, fmt="%Y-%m-%d %H:%M:%S"):
        return DateEq(value, fmt)

    @staticmethod
    def ne(value, fmt="%Y-%m-%d %H:%M:%S"):
        return DateNe(value, fmt)

    @staticmethod
    def lt(value, fmt="%Y-%m-%d %H:%M:%S"):
        return DateLt(value, fmt)

    @staticmethod
    def le(value, fmt="%Y-%m-%d %H:%M:%S"):
        return DateLe(value, fmt)

    @staticmethod
    def gt(value, fmt="%Y-%m-%d %H:%M:%S"):
        return DateGt(value, fmt)

    @staticmethod
    def ge(value, fmt="%Y-%m-%d %H:%M:%S"):
        return DateGe(value, fmt)
