"""
Раздел ``bot.ggsel.stock(offer_id)``: товары (коды) оффера или варианта опции Seller API V2.

С `variant_id` раздел работает с разделёнными товарами варианта (`*_splitted_products`),
без него — с товарами самого оффера.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from typing import Any

from ggselflow.api.contexts import ContextName
from ggselflow.api.sections.base import ApiSection, ensure_success, field, parse_list, require_ids
from ggselflow.enums import Locale, Operation, OrderDir, ProductStatus
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.models.api.stock import StockItemData


class Stock(ApiSection):
    def __init__(self, api: Any, cache=None, *, offer_id: int, variant_id: int | None = None):
        super().__init__(api, cache)
        self.offer_id = offer_id
        self.variant_id = variant_id

    async def list(
            self,
            *,
            status: ProductStatus | str = ProductStatus.IN_STOCK,
            sort_column: str = "created_at",
            sort_direction: OrderDir | str = OrderDir.DESC,
            locale: Locale | str = Locale.RU,
    ) -> list[StockItemData]:
        """Товары оффера или варианта (`list_products` / `list_splitted_products`)."""
        items, _ = await self._list(status, sort_column, sort_direction, locale)
        return items

    async def _list(self, status, sort_column, sort_direction, locale) -> tuple[list[StockItemData], int | None]:
        filters = {
            "status": status,
            "sort_column": sort_column,
            "sort_direction": sort_direction,
            "locale": locale,
        }
        if self.variant_id is None:
            request = self.v2.products.list_products(offer_id=self.offer_id, **filters)
        else:
            request = self.v2.products.list_splitted_products(
                offer_id=self.offer_id, variant_id=self.variant_id, **filters
            )
        response = await self._fetch(Operation.LIST_PRODUCTS, request)
        items = parse_list(Operation.LIST_PRODUCTS, StockItemData, field(response, "data"))
        return items, field(field(response, "pagination") or {}, "total_count")

    async def iter_items(self, **filters: Any) -> AsyncIterator[StockItemData]:
        """Товары по одному; GGSel отдаёт список товара одной страницей."""
        for item in await self.list(**filters):
            yield item

    async def count(self, *, status: ProductStatus | str = ProductStatus.IN_STOCK) -> int:
        """Сколько товаров в статусе `status` (по умолчанию — в наличии)."""
        items, total_count = await self._list(status, "created_at", OrderDir.DESC, Locale.RU)
        # `pagination.total_count` учитывает товары за пределами первой страницы ответа
        return total_count if isinstance(total_count, int) else len(items)

    async def add(self, values: Iterable[str], *, locale: Locale | str = Locale.RU) -> None:
        """
        Добавляет товары (`create_products` / `create_splitted_products`).

        :param values: Содержимое товаров (коды, ключи, ссылки) — непустые строки.
        """
        values = list(values) if not isinstance(values, str) else [values]
        if not values or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValidationException(
                "Товары должны быть непустыми строками.",
                code=ErrorCode.INVALID_STOCK_ITEMS,
                context={"count": len(values)},
            )
        body = {"products": [{"value": value} for value in values]}
        if self.variant_id is None:
            request = self.v2.products.create_products(offer_id=self.offer_id, body=body, locale=locale)
        else:
            request = self.v2.products.create_splitted_products(
                offer_id=self.offer_id, variant_id=self.variant_id, body=body, locale=locale
            )
        await self._fetch(Operation.CREATE_PRODUCTS, request)
        self._forget()

    async def archive(self, *product_ids: int, locale: Locale | str = Locale.RU) -> None:
        """Убирает товары по ID (`archive_products` / `archive_splitted_products`)."""
        ids = require_ids(product_ids, ErrorCode.INVALID_STOCK_ITEMS, "товары")
        await self._archive(ids, delete_all=False, locale=locale)

    async def archive_all(self, *, locale: Locale | str = Locale.RU) -> None:
        """Убирает все товары оффера или варианта."""
        await self._archive(None, delete_all=True, locale=locale)

    async def _archive(self, ids: list[int] | None, *, delete_all: bool, locale) -> None:
        if self.variant_id is None:
            request = self.v2.products.archive_products(
                offer_id=self.offer_id, product_ids=ids, locale=locale, delete_all=delete_all
            )
        else:
            request = self.v2.products.archive_splitted_products(
                offer_id=self.offer_id,
                variant_id=self.variant_id,
                product_ids=ids,
                locale=locale,
                delete_all=delete_all,
            )
        ensure_success(Operation.ARCHIVE_PRODUCTS, await self._fetch(Operation.ARCHIVE_PRODUCTS, request))
        self._forget()

    def _forget(self) -> None:
        """Остаток оффера изменился: сбрасываем кэш оффера, опций и карточки товара."""
        self._invalidate(ContextName.OFFER, self.offer_id)
        self._invalidate(ContextName.OPTIONS, self.offer_id)
        self._invalidate(ContextName.PRODUCT, self.offer_id)
