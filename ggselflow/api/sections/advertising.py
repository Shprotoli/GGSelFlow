"""Ручные запросы bot.ggsel.advertising к Seller API V2."""
from collections.abc import AsyncIterator
from datetime import date as Date
from typing import Any, Literal

from ggsel_py.api.v2.advertising import TemplateItem

from ggselflow.api.contexts import ContextName
from ggselflow.api.pagination import next_by_total, paginate
from ggselflow.api.sections.base import ApiSection, field, parse_list, parse_model
from ggselflow.enums import Locale, Operation
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ResponseValidationException
from ggselflow.models.api.advertising import (
    AddedOffersData, AdvertisingBidData, AdvertisingPage, AdvertisingPaginationData, AdvertisingTemplateData,
    AdvertisingTemplateDetailData, BidCostsData, RemovedOffersData, TemplateItemData, UpdatedBidsData,
)


def _page[M](operation: Operation, model: type[M], response: Any) -> AdvertisingPage[M]:
    meta = parse_model(operation, AdvertisingPaginationData, field(response, "pagination"))
    more = meta.has_next_page
    if more is None:
        more = next_by_total(meta.page, meta.total_pages)
    return AdvertisingPage(
        items=parse_list(operation, model, field(response, "data")),
        page=meta.page, limit=meta.limit, total_pages=meta.total_pages, total_count=meta.total_count,
        has_next=more, has_previous_page=meta.has_previous_page, polling_required=meta.polling_required,
    )


def _confirmed(operation: Operation, response: Any) -> None:
    if field(response, "success") is not True:
        raise ResponseValidationException("GGSel не подтвердил запись.", context={"operation": operation})


class Advertising(ApiSection):
    """Расчёт и размещение ставок, шаблоны и их позиции. Запросы не кэшируются."""

    async def calculate_bid_costs(
            self,
            date_from: Date | str,
            date_to: Date | str,
            *,
            offer_ids: list[int] | None = None,
            daily_total: float | None = None,
            template_id: int | None = None,
            locale: Locale | str = "en",
    ) -> BidCostsData:
        """Стоимость за период без размещения. daily_total на входе относится к одному офферу."""
        op = Operation.CALCULATE_BID_COSTS
        response = await self._fetch(op, self.v2.advertising.calculate_bid_costs(
            date_from, date_to, offer_ids=offer_ids, daily_total=daily_total, template_id=template_id, locale=locale,
        ))
        if field(response, "errors"):
            # Клиент без HTTPX-хука тоже может вернуть расчёт с INSUFFICIENT_BALANCE.
            raise ExternalServiceException(
                "GGSel отклонил расчёт.", code=ErrorCode.GGSEL_API_ERROR, context={"operation": op},
            )
        return parse_model(op, BidCostsData, field(response, "data"))

    async def list_bids(
            self,
            *,
            date: Date | str | None = None,
            category_id: int | None = None,
            page: int = 1,
            limit: int = 100,
            locale: Locale | str = Locale.RU,
    ) -> AdvertisingPage[AdvertisingBidData]:
        """Одна страница ставок с признаком polling_required от сервера."""
        op = Operation.LIST_BIDS
        response = await self._fetch(op, self.v2.advertising.list_bids(
            date=date, category_id=category_id, page=page, limit=limit, locale=locale,
        ))
        return _page(op, AdvertisingBidData, response)

    def iter_bids(self, *, max_pages: int | None = None, **filters: Any) -> AsyncIterator[AdvertisingBidData]:
        return paginate(lambda page: self.list_bids(page=page, **filters), max_pages=max_pages)

    async def create_bids(
            self,
            date_from: Date | str,
            date_to: Date | str,
            *,
            offer_ids: list[int] | None = None,
            sum: float | None = None,
            template_id: int | None = None,
            locale: Locale | str = Locale.RU,
    ) -> None:
        """Платное размещение. Передайте либо offer_ids и sum, либо template_id."""
        op = Operation.CREATE_BIDS
        try:
            response = await self._fetch(op, self.v2.advertising.create_bids(
                date_from, date_to, offer_ids=offer_ids, sum=sum, template_id=template_id, locale=locale,
            ))
            _confirmed(op, response)
        finally:
            # При таймауте или частичном отказе баланс тоже мог измениться.
            self._invalidate(ContextName.BALANCE, None)

    async def list_templates(
            self, *, page: int = 1, limit: int = 100, locale: Locale | str = Locale.RU,
    ) -> AdvertisingPage[AdvertisingTemplateData]:
        op = Operation.LIST_TEMPLATES
        response = await self._fetch(op, self.v2.advertising.list_templates(page=page, limit=limit, locale=locale))
        return _page(op, AdvertisingTemplateData, response)

    def iter_templates(self, *, max_pages: int | None = None, **filters: Any) -> AsyncIterator[AdvertisingTemplateData]:
        return paginate(lambda page: self.list_templates(page=page, **filters), max_pages=max_pages)

    async def create_template(
            self, name: str, items: list[TemplateItem], *, locale: Locale | str = Locale.RU,
    ) -> AdvertisingTemplateData:
        return await self._parse(
            Operation.CREATE_TEMPLATE, self.v2.advertising.create_template(name, items, locale=locale),
            AdvertisingTemplateData, "data",
        )

    async def delete_templates(self, ids: list[int], *, locale: Locale | str = Locale.RU) -> None:
        op = Operation.DELETE_TEMPLATES
        _confirmed(op, await self._fetch(op, self.v2.advertising.delete_templates(ids, locale=locale)))

    async def get_template(
            self, template_id: int, *, locale: Locale | str = Locale.RU,
    ) -> AdvertisingTemplateDetailData:
        return await self._parse(
            Operation.GET_TEMPLATE, self.v2.advertising.get_template(template_id, locale=locale),
            AdvertisingTemplateDetailData, "data",
        )

    async def rename_template(
            self, template_id: int, name: str, *, locale: Locale | str = Locale.RU,
    ) -> AdvertisingTemplateData:
        return await self._parse(
            Operation.RENAME_TEMPLATE, self.v2.advertising.rename_template(template_id, name, locale=locale),
            AdvertisingTemplateData, "data",
        )

    async def list_template_items(
            self,
            template_id: int,
            *,
            page: int = 1,
            limit: int = 100,
            kind: Literal["saved"] | None = None,
            locale: Locale | str = Locale.RU,
    ) -> AdvertisingPage[TemplateItemData]:
        op = Operation.LIST_TEMPLATE_ITEMS
        response = await self._fetch(op, self.v2.advertising.list_template_items(
            template_id, page=page, limit=limit, kind=kind, locale=locale,
        ))
        return _page(op, TemplateItemData, response)

    def iter_template_items(
            self, template_id: int, *, max_pages: int | None = None, **filters: Any,
    ) -> AsyncIterator[TemplateItemData]:
        return paginate(lambda page: self.list_template_items(template_id, page=page, **filters), max_pages=max_pages)

    async def add_template_offers(
            self, template_id: int, offer_ids: list[int], *, locale: Locale | str = Locale.RU,
    ) -> AddedOffersData:
        """Результат включает skipped с кодами и причинами пропусков."""
        return await self._parse(
            Operation.ADD_TEMPLATE_OFFERS, self.v2.advertising.add_template_offers(template_id, offer_ids, locale=locale),
            AddedOffersData, "data",
        )

    async def update_template_bids(
            self, template_id: int, items: list[TemplateItem], *, locale: Locale | str = Locale.RU,
    ) -> UpdatedBidsData:
        """Проверяйте errors_by_offer даже при HTTP 200."""
        return await self._parse(
            Operation.UPDATE_TEMPLATE_BIDS, self.v2.advertising.update_template_bids(template_id, items, locale=locale),
            UpdatedBidsData, "data",
        )

    async def remove_template_offers(
            self, template_id: int, offer_ids: list[int], *, locale: Locale | str = Locale.RU,
    ) -> RemovedOffersData:
        return await self._parse(
            Operation.REMOVE_TEMPLATE_OFFERS,
            self.v2.advertising.remove_template_offers(template_id, offer_ids, locale=locale), RemovedOffersData, "data",
        )
