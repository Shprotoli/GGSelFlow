from typing import Any

from pydantic import Field

from ggselflow.models.base import BaseSchema


class ProductSellerData(BaseSchema):
    id: int | None = None
    name: str | None = None


class ProductStatisticsData(BaseSchema):
    sales: int | None = None
    refunds: int | None = None
    good_reviews: int | None = None
    bad_reviews: int | None = None


class ProductInfoData(BaseSchema):
    """Подробные данные товара продавца (`product_info`): цена, наличие, описание, статистика."""
    id: int
    name: str
    price: float | None = None
    currency: str | None = None
    url: str | None = None
    info: str | None = None
    add_info: str | None = None
    type: str | None = None
    category_id: int | str | None = None
    is_available: int | None = None
    num_in_stock: int | None = None
    num_in_lock: int | None = None
    prices: dict[str, Any] | None = None
    options: list[dict[str, Any]] = Field(default_factory=list)
    statistics: ProductStatisticsData | None = None
    seller: ProductSellerData | None = None
