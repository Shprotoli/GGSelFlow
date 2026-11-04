"""Опции и варианты оффера Seller API V2 и тела запросов их создания."""
from typing import Any

from pydantic import Field, model_validator

from ggselflow.enums import DiscountType, ImpactType, OptionType, VariantStatus
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.models.base import BaseSchema


class OptionVariantData(BaseSchema):
    id: int
    title_ru: str | None = None
    title_en: str | None = None
    price: float | None = None
    discount_type: DiscountType | str | None = None
    impact_type: ImpactType | str | None = None
    is_default: bool | None = None
    status: VariantStatus | str | None = None
    position: int | None = None
    in_stock_products_count: int | None = None
    sold_products_count: int | None = None


class OptionData(BaseSchema):
    id: int
    type: OptionType | str | None = None
    status: str | None = None
    title_ru: str | None = None
    title_en: str | None = None
    comment_ru: str | None = None
    comment_en: str | None = None
    is_required: bool | None = None
    is_price_modifier_hidden: bool | None = None
    position: int | None = None
    has_splitted_products: bool | None = None
    variants: list[OptionVariantData] = Field(default_factory=list)
    # Выбор покупателя из заказа (`user_data`): текст варианта или введённое значение.
    # Заполняется только в `options_ctx` результата события; в ответах GGSel по офферу — None
    value: str | None = None


class OfferOptionsData(BaseSchema):
    """Активные опции оффера (`list_active_offer_options`) с поиском варианта по ID."""
    options: list[OptionData] = Field(default_factory=list)

    def find_variant(self, variant_id: int) -> OptionVariantData | None:
        """Вариант по ID, например `order_ctx.options[].user_data_id`."""
        for option in self.options:
            for variant in option.variants:
                if variant.id == variant_id:
                    return variant
        return None


class OptionCreate(BaseSchema):
    """
    Опция для `create_many`; значения по умолчанию — как у `generate_option` ggsel_py.

    Правила GGSel (живой тест): radio_button всегда обязательна, а обязательную опцию нельзя
    скрыть через `set_visibility`. Скрываемая опция — необязательный check_box или текст.
    """
    type: OptionType
    has_splitted_products: bool = False
    title_ru: str
    title_en: str
    comment_ru: str = ""
    comment_en: str = ""
    is_required: bool = True
    position: int = 0

    @model_validator(mode="after")
    def _check_splitted(self) -> "OptionCreate":
        # В ggsel_py разделённые товары есть только у варианта RADIO_SPLITTED (radio_button)
        if self.has_splitted_products and self.type != OptionType.RADIO:
            raise ValueError("has_splitted_products допустим только для radio_button")
        # Ответ GGSel на необязательную радио-кнопку: «Радио-кнопка должна быть обязательной» (живой тест)
        if self.type == OptionType.RADIO and not self.is_required:
            raise ValueError("radio_button всегда обязательна (is_required=True)")
        return self


class VariantUpsert(BaseSchema):
    """Вариант для `create_or_update_variants`: без `id` — создать, с `id` — изменить."""
    id: int | None = None
    title_ru: str
    title_en: str
    price: float
    discount_type: DiscountType = DiscountType.FIXED
    impact_type: ImpactType = ImpactType.DECREASE
    is_default: bool = False
    status: VariantStatus = VariantStatus.ACTIVE
    position: int = 0


def option_payload(items: tuple[BaseSchema, ...], field: str) -> dict[str, list[dict[str, Any]]]:
    """Тело `{field: [...]}` для опций и вариантов; пустой список — ошибка до запроса."""
    if not items:
        raise ValidationException(
            "Не переданы опции или варианты.",
            code=ErrorCode.INVALID_OPTION_PAYLOAD,
        )
    return {field: [item.model_dump(mode="json") for item in items]}
