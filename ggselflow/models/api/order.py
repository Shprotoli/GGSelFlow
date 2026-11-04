from typing import Any
from datetime import datetime

from pydantic import Field, model_validator

from ggselflow.enums import FeedbackType, InvoiceState
from ggselflow.models.api.other import BuyerInfoData, UniqueCodeStateData
from ggselflow.models.base import BaseSchema


class ProductData(BaseSchema):
    id: int
    name: str
    price_rub: float
    price_usd: float
    price_eur: float
    price_uah: float | None = None


class FeedbackData(BaseSchema):
    deleted: bool | None = None
    feedback: str | None = None
    # GGSel присылает тип отзыва строкой (`positive`/`negative`); неизвестное значение остаётся строкой
    feedback_type: FeedbackType | str | None = None
    positive: bool | None = None
    comment: str | None = None

    @model_validator(mode="after")
    def _fill_positive(self) -> "FeedbackData":
        """Заполняет совместимое поле `positive` из `feedback_type`, если API не прислал его явно."""
        if self.positive is None and self.feedback_type is not None:
            self.positive = str(self.feedback_type).lower() == FeedbackType.POSITIVE
        return self


class OrderData(BaseSchema):
    item_id: int | None = None
    content_id: int

    cart_uid: str | None = None
    name: str | None = None

    amount: float | None = None
    currency_type: str | None = None

    # Неизвестный код состояния остаётся `int`: новый статус GGSel не должен ломать разбор заказа
    invoice_state: InvoiceState | int | None = None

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

    @property
    def is_paid(self) -> bool:
        """Заказ оплачен: состояние «оплачен» или «выполнен»."""
        return self.invoice_state in (InvoiceState.PAID, InvoiceState.COMPLETED)

    @property
    def is_canceled(self) -> bool:
        return self.invoice_state == InvoiceState.CANCELED

    @property
    def is_refunded(self) -> bool:
        return self.invoice_state == InvoiceState.REFUNDED

    @property
    def review(self) -> FeedbackData | None:
        """
        Отзыв покупателя на этот заказ; ``None`` — отзыва нет или он удалён.

        `order_info` присылает `feedback` и у заказа без отзыва (с пустыми полями),
        поэтому отзыв считается оставленным, только если есть текст или тип.
        """
        feedback = self.feedback
        if feedback is None or feedback.deleted:
            return None
        if not (feedback.feedback or "").strip() and feedback.feedback_type is None:
            return None
        return feedback

    @property
    def unique_code(self) -> str | None:
        """
        Уникальный код заказа. `order_info` возвращает его в поле `name`:
        это подтверждено живым тестом на реальном заказе.
        """
        return self.name
