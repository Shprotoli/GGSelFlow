"""Отзывы покупателей о товаре (Seller API V1, раздел Reviews)."""
from pydantic import Field

from ggselflow.models.base import BaseSchema


class ReviewData(BaseSchema):
    id: int
    info: str | None = None
    good: int | None = None
    type: str | None = None
    date: str | None = None
    invoice_id: int | None = None
    name: str | None = None
    comment: str | None = None
    owner_id: int | None = None

    @property
    def is_positive(self) -> bool:
        return bool(self.good)


class ReviewsSummaryData(BaseSchema):
    """Первая страница отзывов товара со сводкой рейтинга (`user_reviews`)."""
    total_pages: int | None = Field(default=None, alias="totalPages")
    total_items: int | None = Field(default=None, alias="totalItems")
    total_good: int | None = Field(default=None, alias="totalGood")
    total_bad: int | None = Field(default=None, alias="totalBad")
    reviews: list[ReviewData] = Field(default_factory=list)
