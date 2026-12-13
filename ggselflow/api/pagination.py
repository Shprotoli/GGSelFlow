"""Обход всех страниц списков GGSel API."""
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TypeVar

from ggselflow.exceptions import ErrorCode, ResponseValidationException, ValidationException
from ggselflow.models.api.page import Page

M = TypeVar("M")


async def paginate(
        fetch_page: Callable[[int], Awaitable[Page[M]]],
        *,
        start: int = 1,
        max_pages: int | None = None,
) -> AsyncIterator[M]:
    """
    Возвращает элементы страниц по очереди, пока у страницы есть следующая.

    Запросы идут последовательно через общий `ApiLimiter` ggsel_py, поэтому обход большого
    списка не превышает лимит запросов.

    :param fetch_page: Загружает страницу по её номеру.
    :param max_pages: Сколько страниц загрузить не более; ``None`` — все.
    """
    if max_pages is not None and (isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages <= 0):
        raise ValidationException(
            "max_pages должен быть положительным целым числом.",
            code=ErrorCode.INVALID_REQUEST_PARAMETER,
            context={"parameter": "max_pages"},
        )

    page_number = start
    loaded = 0
    while True:
        page = await fetch_page(page_number)
        if page.page != page_number and (page.items or page.total_pages is not None):
            raise ResponseValidationException(
                "Сервер вернул другую страницу списка.",
                code=ErrorCode.INVALID_LIST_RESPONSE,
                context={"requested_page": page_number, "page": page.page},
            )
        loaded += 1
        for item in page.items:
            yield item
        if not page.has_next or (not page.items and page.total_pages is None) or (max_pages is not None and loaded >= max_pages):
            return
        page_number += 1


def next_by_total(page: int, total_pages: int | None) -> bool:
    """Есть ли страница после `page`, если ответ сообщает общее число страниц."""
    return total_pages is not None and page < total_pages
