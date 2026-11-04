"""Раздел ``bot.ggsel.reviews``: отзывы о товаре (V1)."""
from collections.abc import AsyncIterator

from ggselflow.api.pagination import next_by_total, paginate
from ggselflow.api.sections.base import ApiSection
from ggselflow.enums import Lang, Operation, ReviewType
from ggselflow.models.api.page import Page
from ggselflow.models.api.review import ReviewData, ReviewsSummaryData
from ggselflow.models.handler.contexts import REVIEWS_CONTEXT


class Reviews(ApiSection):
    async def summary(self, product_id: int) -> ReviewsSummaryData:
        """Первая страница отзывов и рейтинг товара через общий кэш. Отзыв на конкретный заказ — `result.review_ctx`."""
        return await self._context(REVIEWS_CONTEXT, product_id)

    async def list(
            self,
            product_id: int,
            *,
            type: ReviewType | str = ReviewType.ALL,
            page: int = 1,
            count: int = 10,
            locale: Lang | str = Lang.RU,
    ) -> Page[ReviewData]:
        """Страница отзывов о товаре (`user_reviews`). GGSel не учитывает `count` (живой тест: около 100 на страницу)."""
        summary = await self._parse(
            Operation.USER_REVIEWS,
            self.v1.reviews.user_reviews(product_id=product_id, type=type, page=page, count=count, locale=locale),
            ReviewsSummaryData,
        )
        return Page(
            items=summary.reviews,
            page=page,
            total_pages=summary.total_pages,
            total_count=summary.total_items,
            has_next=next_by_total(page, summary.total_pages),
        )

    def iter_reviews(self, product_id: int, *, max_pages: int | None = None, **filters) -> AsyncIterator[ReviewData]:
        return paginate(lambda page: self.list(product_id, page=page, **filters), max_pages=max_pages)
