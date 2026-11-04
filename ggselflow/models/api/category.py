"""Категории каталога GGSel: дерево V1 и категории V2."""
from typing import Any

from pydantic import Field

from ggselflow.models.base import BaseSchema


class CategoryV1Data(BaseSchema):
    """Категория V1 (`all_categories.category`): `sub` — вложенные категории в формате API."""
    id: int
    name: str | None = None
    sub: list[dict[str, Any]] = Field(default_factory=list)
    cnt: int | None = None


class CategoryData(BaseSchema):
    """Категория V2 (`category_object`); `id` совместим с V1."""
    id: int
    title: str | None = None
    content_type: str | None = None
    fee: float | None = None
    payment_fee: float | None = None
    tree: str | None = None
    has_children: bool | None = None
