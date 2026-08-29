from typing import Any
from datetime import datetime

from pydantic import Field

from ggselflow.other.models.base import BaseSchema


class UniqueCodeData(BaseSchema):
    retval: int | None = None
    retdesc: str | None = None
    inv: int | None = None
    id_goods: int | None = None
    amount: float | None = None
    type_curr: str | None = None
    amount_usd: float | None = None
    profit: float | None = None
    date_pay: datetime | None = None
    email: str | None = None
    name_invoice: str | None = None
    lang: str | None = None
    agent_id: int | None = None
    agent_percent: str | None = None
    query_string: str | None = None
    unit_goods: str | None = None
    cnt_goods: str | None = None
    promo_code: str | None = None
    bonus_code: str | None = None
    cart_uid: str | None = None
    unique_code_state: dict[str, Any] | None = None
    options: list[dict[str, Any]] = Field(default_factory=list)
