"""Товары (коды) оффера или варианта опции: `product_object` Seller API V2."""
from pydantic import Field

from ggselflow.enums import ProductStatus
from ggselflow.models.base import BaseSchema


class StockItemData(BaseSchema):
    """Единица товара на складе. `value` выдаётся покупателю, поэтому скрыт в repr и логах."""
    id: int
    value: str | None = Field(default=None, repr=False)
    status: ProductStatus | str | None = None
    created_at: str | None = None
