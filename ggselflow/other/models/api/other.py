"""Содержит объекты данных, возвращаемые GGSelApi с использованием модуля ggsel_py, адаптированные под BaseSchema."""
from ggselflow.other.models.base import BaseSchema


class UniqueCodeStateData(BaseSchema):
    state: int | None = None
    date_check: str | None = None
    date_delivery: str | None = None
    date_confirmed: str | None = None
    date_refuted: str | None = None


class BuyerInfoData(BaseSchema):
    payment_method: str | None = None

    account: str | None = None
    email: str | None = None
    phone: str | None = None
    skype: str | None = None
    whatsapp: str | None = None
    ip_address: str | None = None
    payment_aggregator: str | None = None


class ProductImageData(BaseSchema):
    url: str | None = None
    width: int | None = None
    height: int | None = None
