from datetime import datetime

from ggselflow.other.models.base import BaseSchema


class BuyerInfo(BaseSchema):
    payment_method: str | None = None

    account: str | None = None
    email: str | None = None
    phone: str | None = None
    skype: str | None = None
    whatsapp: str | None = None
    ip_address: str | None = None
    payment_aggregator: str | None = None


class UniqueCodeState(BaseSchema):
    state: int | None = None
    date_check: datetime | None = None
    date_delivery: datetime | None = None
    date_confirmed: datetime | None = None
    date_refuted: datetime | None = None


class ProductImage(BaseSchema):
    url: str
    width: int | None = None
    height: int | None = None
