"""Раздел ``bot.ggsel.categories``: дерево категорий V1 и категории V2."""
from collections.abc import AsyncIterator
from typing import Any

from ggsel_py.tools import handlers as ggsel_handlers

from ggselflow.api.pagination import paginate
from ggselflow.api.sections.base import ApiSection, field, parse_list, v2_page
from ggselflow.enums import Lang, Locale, Operation
from ggselflow.models.api.category import CategoryData, CategoryV1Data
from ggselflow.models.api.page import Page


def root_categories_request(categories: Any, *, page: int, limit: int, locale: Locale | str):
    """
    Запрос корневых категорий V2: `GET categories` без `parent_id`.

    GGSel отдаёт корни, только если `parent_id` не передан вовсе (`parent_id=0` и `1` — пустой список,
    проверено на живом API), а `list_of_categories` ggsel_py всегда добавляет его в параметры.
    Поэтому запрос собирается тем же описанием метода ggsel_py, из параметров убирается `parent_id`,
    и ответ разбирается схемой этого метода через общий клиент (лимиты и повторы ggsel_py сохраняются).
    """
    endpoint = type(categories).list_of_categories
    spec = endpoint.build(categories, 0, page=page, limit=limit, locale=locale)
    spec["params"].pop("parent_id", None)
    return ggsel_handlers.async_request_and_parse(categories.client, lambda: spec, endpoint.schema)


class Categories(ApiSection):
    async def all_v1(
            self,
            *,
            category_id: str = "",
            page: int = 1,
            count: int = 10,
            lang: Lang | str = Lang.RU,
    ) -> list[CategoryV1Data]:
        """
        Категории V1 (`all_categories`).

        GGSel отвечает на этот запрос около 20 секунд: не вызывайте его в обработчиках событий,
        для поиска категории используйте :py:meth:`search`.
        """
        response = await self._fetch(
            Operation.ALL_CATEGORIES,
            self.v1.categories.all_categories(page=page, count=count, category_id=category_id, lang=lang),
        )
        return parse_list(Operation.ALL_CATEGORIES, CategoryV1Data, field(response, "category"))

    async def children(
            self,
            parent_id: int | None = None,
            *,
            page: int = 1,
            limit: int = 10,
            locale: Locale | str = Locale.RU,
    ) -> Page[CategoryData]:
        """
        Дочерние категории V2 (`list_of_categories`); без `parent_id` (или с 0) — корневые.

        Родителя в ответе нет: путь категории — строка `tree` («Игры > ... > Steam»),
        а `has_children` показывает, есть ли у неё дочерние.
        """
        if parent_id:
            request = self.v2.categories.list_of_categories(parent_id=parent_id, page=page, limit=limit, locale=locale)
        else:
            request = root_categories_request(self.v2.categories, page=page, limit=limit, locale=locale)
        response = await self._call(Operation.LIST_CATEGORIES, request)
        return v2_page(Operation.LIST_CATEGORIES, CategoryData, response)

    def iter_children(self, parent_id: int | None = None, *, max_pages: int | None = None, **kw) -> AsyncIterator[CategoryData]:
        return paginate(lambda page: self.children(parent_id, page=page, **kw), max_pages=max_pages)

    async def search(
            self,
            q: str,
            *,
            page: int = 1,
            limit: int = 10,
            locale: Locale | str = Locale.RU,
    ) -> Page[CategoryData]:
        """Поиск категорий V2 по названию (`search_categories`)."""
        response = await self._call(
            Operation.SEARCH_CATEGORIES,
            self.v2.categories.search_categories(q=q, page=page, limit=limit, locale=locale),
        )
        return v2_page(Operation.SEARCH_CATEGORIES, CategoryData, response)
