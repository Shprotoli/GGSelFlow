"""Раздел ``bot.ggsel.categories``: дерево категорий V1 и категории V2."""
from collections.abc import AsyncIterator

from ggselflow.api.pagination import paginate
from ggselflow.api.sections.base import ApiSection, field, parse_list, v2_page
from ggselflow.enums import Lang, Locale, Operation
from ggselflow.models.api.category import CategoryData, CategoryV1Data
from ggselflow.models.api.page import Page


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
            parent_id: int = 0,
            *,
            page: int = 1,
            limit: int = 10,
            locale: Locale | str = Locale.RU,
    ) -> Page[CategoryData]:
        """Дочерние категории V2 (`list_of_categories`); `parent_id=0` — корневые."""
        response = await self._call(
            Operation.LIST_CATEGORIES,
            self.v2.categories.list_of_categories(parent_id=parent_id, page=page, limit=limit, locale=locale),
        )
        return v2_page(Operation.LIST_CATEGORIES, CategoryData, response)

    def iter_children(self, parent_id: int = 0, *, max_pages: int | None = None, **kw) -> AsyncIterator[CategoryData]:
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
