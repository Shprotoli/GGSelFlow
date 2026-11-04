"""Баланс и операции по счёту продавца (Seller API V1, раздел Account)."""
from pydantic import Field

from ggselflow.models.base import BaseSchema


class BalanceData(BaseSchema):
    """`seller_balance_info.content`: суммы в WMT (в документации — `number`)."""
    amount_t_lock: float | None = None
    amount_t_free: float | None = None
    amount_t_plus: float | None = None


class ReceiptOperationData(BaseSchema):
    id: int | None = None
    # Значения типа операции в документации не перечислены, поэтому строка
    type: str | None = None
    datetime: str | None = None
    percent: float | None = None
    price: float | None = None
    currency: str | None = None
    on_account: float | None = None


class ReceiptProductNameData(BaseSchema):
    locale: str | None = None
    value: str | None = None


class ReceiptProductData(BaseSchema):
    id: int | None = None
    name: list[ReceiptProductNameData] = Field(default_factory=list)
    deleted: bool | None = None


class ReceiptData(BaseSchema):
    """Операция по счёту из `seller_receipts.content.items`."""
    account_operation_id: int
    operation: ReceiptOperationData | None = None
    owner_id: int | None = None
    product: ReceiptProductData | None = None
    code_check_datetime: str | None = None
    date_free: str | None = None
    free_description: str | None = None
    # Документация описывает строку, API присылает число (живой тест: 5)
    response: int | str | None = None
