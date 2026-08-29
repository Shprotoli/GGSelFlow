from typing import Any
from datetime import datetime

from pydantic import Field
from ggselflow.other.models.api.ggsel import UniqueCodeStateData

from ggselflow.other.models.api.ggsel import BuyerInfoData
from ggselflow.other.models.base import BaseSchema


class ProductData(BaseSchema):
    id: int
    name: str
    price_rub: float
    price_usd: float
    price_eur: float
    price_uah: float | None


class InvoiceData(BaseSchema):
    invoice_id: int
    date: str
    product: ProductData


class FeedbackData(BaseSchema):
    deleted: bool | None = None
    feedback: str | None = None
    positive: bool | None = None
    comment: str | None = None


class OrderData(BaseSchema):
    item_id: int
    content_id: int

    cart_uid: str | None = None
    name: str | None = None

    amount: float | None = None
    currency_type: str | None = None

    invoice_state: int | None = None

    purchase_date: datetime | None = None
    date_pay: datetime | None = None

    agent_id: int | None = None
    agent_percent: float | None = None
    agent_fee: float | None = None

    query_string: str | None = None

    unit_goods: str | None = None
    cnt_goods: float | None = None

    promo_code: str | None = None
    bonus_code: str | None = None

    feedback: FeedbackData | None = None

    unique_code_state: UniqueCodeStateData | None = None

    options: list[dict[str, Any]] = Field(default_factory=list)

    buyer_info: BuyerInfoData | None = None

    owner: int | None = None

    day_lock: int | None = None
    lock_state: str | None = None

    profit: float | None = None

    external_order_id: str | None = None
