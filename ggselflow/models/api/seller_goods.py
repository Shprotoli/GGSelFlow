"""Строки списков товаров V1: `all_products` (`rows`) и `all_products_for_seller` (`rows`)."""
from typing import Any

from ggselflow.models.base import BaseSchema


class GoodsRowData(BaseSchema):
    id_goods: int
    name_goods: str | None = None
    info_goods: str | None = None
    price: float | None = None
    currency: str | None = None
    add_info: str | None = None
    cnt_sell: int | None = None
    cnt_return: int | None = None
    cnt_goodresponses: int | None = None
    cnt_badresponses: int | None = None
    price_usd: float | None = None
    price_eur: float | None = None
    price_uah: float | None = None
    price_rur: float | None = None
    in_stock: int | None = None
    num_in_stock: int | None = None
    visible: int | None = None
    commiss_agent: str | None = None
    has_discount: bool | None = None
    num_options: int | None = None
    sale_info: dict[str, Any] | None = None
