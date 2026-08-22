from typing import Any

from pydantic import Field

from ggselflow.other.models.handler.context_interaction import InteractionMessage
from ggselflow.other.models.api.ggsel_api import UniqueCodeState, UniqueCodeOption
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

    preview_imgs: list[ProductImage] | None = Field(default_factory=list)

    category_id: int | None = None

    breadcrumbs: list[dict[str, Any]] = Field(default_factory=list)
    options: list[dict[str, Any]] = Field(default_factory=list)
    statistics: dict[str, Any] = Field(default_factory=dict)

    num_in_stock: int | None = None


class UniqueCodeData(BaseSchema):
    invoice_id: int = Field(alias="inv")
    product_id: int = Field(alias="id_goods")

    amount: float
    currency_type: str = Field(alias="type_curr")
    amount_usd: float
    profit: float

    date_pay: str
    email: str

    invoice_name: str = Field(alias="name_invoice")
    lang: str

    query_string: str | None = None
    unit_goods: str | None = None
    count_goods: str | None = Field(default=None, alias="cnt_goods")

    promo_code: str | None = None
    bonus_code: str | None = None
    cart_uid: str | None = None

    agent_id: int | None = None
    agent_percent: float | None = None

    unique_code_state: UniqueCodeState
    options: list[UniqueCodeOption] = Field(default_factory=list)


class MessageContext(BaseSchema, InteractionMessage):
    message: MessageData
    order: OrderData
    product: ProductData
    unique_code: UniqueCodeData

    @property
    def chat_id(self) -> int: return self.unique_code.invoice_id

    @property
    def product_id(self) -> int: return self.unique_code.product_id

    @property
    def text(self) -> str: return self.message.text
