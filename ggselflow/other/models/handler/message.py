from typing import Any

from pydantic import Field

from ggselflow.other.models.api.ggsel_api import BuyerInfo, ProductImage
from ggselflow.other.models.base import BaseSchema


class MessageData(BaseSchema):
    text: str = Field(alias="message")
    date_written: str = Field(alias="date_write")


class OrderData(BaseSchema):
    product_id: int = Field(alias="item_id")
    unique_code: str = Field(alias="name")

    amount: float
    currency_type: str
    purchase_date: str
    date_pay: str

    options: list[dict[str, Any]] = Field(default_factory=list)
    buyer_info: BuyerInfo


class ProductData(BaseSchema):
    id: int

    title: str | None = None
    url: str | None = None
    commission: str | None = None

    prices: dict[str, Any] = Field(default_factory=dict)

    preview_imgs: list[ProductImage] = Field(default_factory=list)

    category_id: int | None = None

    breadcrumbs: list[dict[str, Any]] = Field(default_factory=list)
    options: list[dict[str, Any]] = Field(default_factory=list)
    statistics: dict[str, Any] = Field(default_factory=dict)

    num_in_stock: int | None = None


class MessageContext(BaseSchema):
    message: MessageData
    order: OrderData
    product: ProductData
