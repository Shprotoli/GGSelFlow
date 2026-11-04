"""Офферы Seller API V2 (`offer_object`) и тела запросов создания и изменения."""
from typing import Any

from pydantic import Field

from ggselflow.enums import DeliveryType, NotificationMethod, NotificationType, OfferStatus
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.models.api.category import CategoryData
from ggselflow.models.base import BaseSchema


class PrePaymentSettingsData(BaseSchema):
    is_enabled: bool | None = None
    url: str | None = None
    allow_payment: bool | None = None


class NotificationSettingsData(BaseSchema):
    type: NotificationType | str | None = None
    url: str | None = None
    email: str | None = None
    http_method: NotificationMethod | str | None = None
    is_disabled: bool | None = None
    is_default: bool | None = None


class OfferData(BaseSchema):
    """
    Оффер V2. `id` оффера совпадает с ID товара V1 (подтверждено живым тестом ggsel_py),
    поэтому `result.product_id` события подходит для запросов V2.

    Даты оставлены строками: в документации указано только «MSK» без формата.
    """
    id: int
    status: OfferStatus | str | None = None
    title_ru: str | None = None
    title_en: str | None = None
    description_ru: str | None = None
    description_en: str | None = None
    instructions_ru: str | None = None
    instructions_en: str | None = None
    price: float | None = None
    currency: str | None = None
    is_autoselling: bool | None = None
    delivery: DeliveryType | str | None = None
    category: CategoryData | None = None
    quantity: int | None = None
    is_unlimited_quantity: bool | None = None
    min_quantity: int | None = None
    max_quantity: int | None = None
    sold_products_count: int | None = None
    sold_splitted_products_count: int | None = None
    in_stock_products_count: int | None = None
    in_stock_splitted_products_count: int | None = None
    has_options: bool | None = None
    has_products: bool | None = None
    has_splitted_products: bool | None = None
    cover_image_ru_url: str | None = None
    cover_image_en_url: str | None = None
    post_payment_url: str | None = None
    pre_payment_settings: PrePaymentSettingsData | None = None
    notification_settings: NotificationSettingsData | None = None
    created_at: str | None = None
    updated_at: str | None = None

    @property
    def in_stock(self) -> int:
        """Товаров в наличии: обычные и разделённые по вариантам."""
        return (self.in_stock_products_count or 0) + (self.in_stock_splitted_products_count or 0)


class PrePaymentSettingsPatch(BaseSchema):
    is_enabled: bool | None = None
    url: str | None = None
    allow_payment: bool | None = None


class NotificationSettingsPatch(BaseSchema):
    type: NotificationType | None = None
    url: str | None = None
    email: str | None = None
    http_method: NotificationMethod | None = None
    is_disabled: bool | None = None
    is_default: bool | None = None


class OfferPatch(BaseSchema):
    """
    Тело `patch_offer`: поля со значением ``None`` не отправляются
    (так же, как `generate_offer` в ggsel_py).
    """
    title_ru: str | None = None
    title_en: str | None = None
    description_ru: str | None = None
    description_en: str | None = None
    instructions_ru: str | None = None
    instructions_en: str | None = None
    cover_image_ru: str | None = None
    cover_image_en: str | None = None
    price: float | None = Field(default=None, ge=0)
    currency: str | None = None
    is_autoselling: bool | None = None
    category_id: int | None = None
    min_quantity: int | None = Field(default=None, ge=0)
    max_quantity: int | None = Field(default=None, ge=0)
    quantity: int | None = Field(default=None, ge=0)
    is_unlimited_quantity: bool | None = None
    post_payment_url: str | None = None
    delivery: DeliveryType | None = None
    pre_payment_settings: PrePaymentSettingsPatch | None = None
    notification_settings: NotificationSettingsPatch | None = None

    def payload(self) -> dict[str, Any]:
        data = self.model_dump(exclude_none=True, mode="json")
        if not data:
            raise ValidationException(
                "Нет полей для отправки в оффер.",
                code=ErrorCode.INVALID_OFFER_PAYLOAD,
            )
        return data


class OfferCreate(OfferPatch):
    """Тело `create_offer`: обязательные поля нового оффера."""
    title_ru: str
    title_en: str
    description_ru: str
    description_en: str
    price: float = Field(ge=0)
    category_id: int
