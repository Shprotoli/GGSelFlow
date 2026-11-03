from __future__ import annotations

import operator
from datetime import date, datetime
from typing import Any, Callable

from ggselflow.exceptions import ErrorCode, ValidationException

# Формат дат условий по умолчанию, например `2026-01-31 12:00:00`.
# Даты в ответах GGSel приходят в ISO 8601 с часовым поясом (`2026-10-31T17:13:51+03:00`)
# и разбираются через `datetime.fromisoformat`, если не подходят под `fmt`.
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def _to_comparable(value: date, expected: date) -> tuple[date, date]:
    """
    Приводит дату с часовым поясом и дату без него к локальному времени без пояса:
    условие `Date.ge("2026-01-01 00:00:00")` задаётся в локальном времени, а API присылает дату с поясом.
    """
    if isinstance(value, datetime) and isinstance(expected, datetime):
        if value.tzinfo is not None and expected.tzinfo is None:
            value = value.astimezone().replace(tzinfo=None)
        elif value.tzinfo is None and expected.tzinfo is not None:
            expected = expected.astimezone().replace(tzinfo=None)
    return value, expected


class DateCondition:
    # Сравнение значения поля (слева) с ожидаемой датой (справа)
    OPERATION: Callable[[Any, Any], bool] = operator.eq

    def __init__(
        self,
        expected: str | date | datetime,
        fmt: str = DEFAULT_DATE_FORMAT,
    ):
        try:
            self.expected = self._parse(expected, fmt)
        except ValueError as error:
            # Ошибка условия видна при объявлении подписки, а не как несовпадение на каждом событии
            raise ValidationException(
                f"Дата условия не соответствует формату {fmt!r} и ISO 8601.",
                code=ErrorCode.INVALID_DATE_CONDITION,
                cause=error,
            ) from error
        self.fmt = fmt

    def _parse(
        self,
        value: Any,
        fmt: str,
    ) -> datetime | date:
        if isinstance(value, (datetime, date)):
            return value

        if isinstance(value, str):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                return datetime.fromisoformat(value)

        raise ValidationException(
            "Значение даты должно быть строкой, date или datetime.",
            code=ErrorCode.INVALID_DATE_CONDITION,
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
            return operation(*_to_comparable(value, self.expected))
        except TypeError:
            return False

    def __eq__(self, value: Any) -> bool:
        return self._compare(value, type(self).OPERATION)


class DateEq(DateCondition):
    OPERATION = operator.eq


class DateNe(DateCondition):
    OPERATION = operator.ne


class DateLt(DateCondition):
    OPERATION = operator.lt


class DateLe(DateCondition):
    OPERATION = operator.le


class DateGt(DateCondition):
    OPERATION = operator.gt


class DateGe(DateCondition):
    OPERATION = operator.ge


class Date:
    @staticmethod
    def eq(value, fmt=DEFAULT_DATE_FORMAT):
        return DateEq(value, fmt)

    @staticmethod
    def ne(value, fmt=DEFAULT_DATE_FORMAT):
        return DateNe(value, fmt)

    @staticmethod
    def lt(value, fmt=DEFAULT_DATE_FORMAT):
        return DateLt(value, fmt)

    @staticmethod
    def le(value, fmt=DEFAULT_DATE_FORMAT):
        return DateLe(value, fmt)

    @staticmethod
    def gt(value, fmt=DEFAULT_DATE_FORMAT):
        return DateGt(value, fmt)

    @staticmethod
    def ge(value, fmt=DEFAULT_DATE_FORMAT):
        return DateGe(value, fmt)
