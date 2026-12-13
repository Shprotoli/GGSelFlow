"""Ответы рекламного API V2. Денежные значения сохраняются как Decimal."""
from dataclasses import dataclass
from datetime import date as Date
from decimal import Decimal
from typing import Literal

from pydantic import Field, StrictBool

from ggselflow.models.api.page import Page
from ggselflow.models.base import BaseSchema


class BidCostsData(BaseSchema):
    currency: str
    daily_total: Decimal
    period_total: Decimal
    days: int


class BidSellerData(BaseSchema):
    id: int
    name: str


class AdvertisingBidData(BaseSchema):
    offer_id: int
    sum: Decimal
    date: Date
    is_own: StrictBool
    seller: BidSellerData


class AdvertisingTemplateData(BaseSchema):
    id: int
    name: str
    status: Literal["active"]
    items_count: int


class TemplateBidData(BaseSchema):
    offer_id: int
    bid: Decimal


class AdvertisingTemplateDetailData(AdvertisingTemplateData):
    items: list[TemplateBidData]


class TemplateItemData(TemplateBidData):
    offer_title: str
    offer_status: str
    kind: Literal["saved"]


class TemplateOfferErrorData(BaseSchema):
    offer_id: int
    message: str


class SkippedOfferData(TemplateOfferErrorData):
    code: str


class AddedOffersData(BaseSchema):
    added_offer_ids: list[int]
    skipped: list[SkippedOfferData]


class UpdatedBidsData(BaseSchema):
    updated_offer_ids: list[int]
    errors_by_offer: list[TemplateOfferErrorData]


class RemovedOffersData(BaseSchema):
    removed_offer_ids: list[int]


class AdvertisingPaginationData(BaseSchema):
    page: int = Field(ge=1)
    limit: int | None = None
    has_next_page: StrictBool | None = None
    has_previous_page: StrictBool | None = None
    total_pages: int | None = None
    total_count: int | None = None
    polling_required: StrictBool | None = None


@dataclass(frozen=True)
class AdvertisingPage[M](Page[M]):
    """Сохраняет признак необходимости повторного чтения без автоматического опроса."""
    limit: int | None = None
    has_previous_page: bool | None = None
    polling_required: bool | None = None
