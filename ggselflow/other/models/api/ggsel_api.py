"""Содержит объекты данных, возвращаемые GGSelApi с использованием модуля ggsel_py, адаптированные под BaseSchema."""
from ggselflow.other.models.base import BaseSchema


class UniqueCodeState(BaseSchema):
    state: int
    date_check: str | None
    date_delivery: str | None
    date_confirmed: str | None
    date_refuted: str | None


class UniqueCodeOption(BaseSchema):
    id: int
    name: str
    value: str
    variant_id: int


class BuyerInfo(BaseSchema):
    payment_method: str | None = None

    account: str | None = None
    email: str | None = None
    phone: str | None = None
    skype: str | None = None
    whatsapp: str | None = None
    ip_address: str | None = None
    payment_aggregator: str | None = None


class ProductImage(BaseSchema):
    url: str | None = None
    width: int | None = None
    height: int | None = None
