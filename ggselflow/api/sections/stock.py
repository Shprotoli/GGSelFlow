"""
Раздел ``bot.ggsel.stock(offer_id)``: товары (коды) оффера или варианта опции Seller API V2.

С `variant_id` раздел работает с разделёнными товарами варианта (`*_splitted_products`),
без него — с товарами самого оффера.
"""
from __future__ import annotations

from asyncio import sleep, timeout as time_limit
from collections.abc import AsyncIterator, Iterable
from typing import Any

from ggselflow.api.contexts import ContextName
from ggselflow.api.sections.base import (
    ApiSection, ensure_success, field, parse_list, require_ids, validate_archive_timeout,
)
from ggselflow.enums import Locale, Operation, OrderDir, ProductStatus
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ValidationException
from ggselflow.models.api.stock import StockItemData

# Сколько секунд archive()/archive_all() по умолчанию ждут, пока GGSel уберёт товары
ARCHIVE_TIMEOUT = 30.0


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
        return parse_list(Operation.LIST_PRODUCTS, StockItemData, field(response, "data"))

    async def iter_items(self, **filters: Any) -> AsyncIterator[StockItemData]:
        """Товары по одному; GGSel отдаёт список товара одной страницей."""
        for item in await self.list(**filters):
            yield item

    async def count(self, *, status: ProductStatus | str = ProductStatus.IN_STOCK) -> int:
        """Сколько товаров в статусе `status` (по умолчанию — в наличии)."""
        # `pagination.total_count` для числа товаров не годится: живой тест вернул 999 при 3 товарах
        return len(await self.list(status=status))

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
        # Метод ggsel_py без схемы ответа (`@endpoint(None)`): ошибки GGSel распознаёт call_ggsel_api
        await self._call(Operation.CREATE_PRODUCTS, request)
        self._forget()

    async def archive(
            self,
            *product_ids: int,
            wait: bool = True,
            timeout: float = ARCHIVE_TIMEOUT,
            locale: Locale | str = Locale.RU,
    ) -> None:
        """
        Убирает товары по ID (`archive_products` / `archive_splitted_products`).

        GGSel убирает товары не сразу после ответа: с `wait=True` метод ждёт, пока их не будет
        в списке товаров в наличии (не дольше `timeout` секунд).
        """
        ids = require_ids(product_ids, ErrorCode.INVALID_STOCK_ITEMS, "товары")
        if wait:
            validate_archive_timeout(timeout)
        await self._archive(ids, delete_all=False, locale=locale)
        if wait:
            await self._wait_archived(set(ids), timeout)

    async def archive_all(
            self,
            *,
            wait: bool = True,
            timeout: float = ARCHIVE_TIMEOUT,
            locale: Locale | str = Locale.RU,
    ) -> None:
        """
        Убирает все товары оффера или варианта.

        С `wait=True` ждёт, пока список товаров в наличии не опустеет. Иначе товары, добавленные
        сразу после вызова, GGSel может убрать вместе со старыми (живой тест).
        """
        if wait:
            validate_archive_timeout(timeout)
        await self._archive(None, delete_all=True, locale=locale)
        if wait:
            await self._wait_archived(None, timeout)

    async def _wait_archived(self, ids: set[int] | None, timeout: float) -> None:
        """Ждёт, пока товаров `ids` (``None`` — всех) не будет в наличии; пауза растёт вдвое до 2 с."""
        delay = 0.25
        left = None
        try:
            async with time_limit(timeout):
                while True:
                    items = await self.list()
                    left = len(items) if ids is None else sum(item.id in ids for item in items)
                    if not left:
                        return
                    await sleep(delay)
                    delay = min(delay * 2, 2.0)
        except TimeoutError as error:
            raise ExternalServiceException(
                "GGSel не убрал товары за отведённое время.",
                code=ErrorCode.ASYNC_JOB_TIMEOUT,
                context={"operation": Operation.ARCHIVE_PRODUCTS, "left": left, "timeout": timeout},
            ) from error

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
