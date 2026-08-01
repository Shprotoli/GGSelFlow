from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BaseSchema(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
    )


class MessageData(BaseSchema):
    text: str = Field(alias="message")
    date_written: str = Field(alias="date_write")


class BuyerInfo(BaseSchema):
    payment_method: str | None = None

    account: str | None = None
    email: str | None = None
    phone: str | None = None
    skype: str | None = None
    whatsapp: str | None = None
    ip_address: str | None = None
    payment_aggregator: str | None = None


class OrderData(BaseSchema):
    product_id: int = Field(alias="item_id")
    unique_code: str = Field(alias="name")

    amount: float
    currency_type: str
    purchase_date: str
    date_pay: str

    options: list[dict[str, Any]] = Field(default_factory=list)
    buyer_info: BuyerInfo


class ProductImage(BaseSchema):
    url: str
    width: int | None = None
    height: int | None = None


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