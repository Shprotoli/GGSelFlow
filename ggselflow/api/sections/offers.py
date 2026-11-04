"""Раздел ``bot.ggsel.offers``: офферы Seller API V2 (чтение, создание, изменение, статус)."""
from collections.abc import AsyncIterator, Iterable
from datetime import datetime
from typing import Any

from ggselflow.api.contexts import ContextName
from ggselflow.api.pagination import paginate
from ggselflow.api.sections.base import ApiSection, ensure_success, require_ids, v2_page
from ggselflow.enums import DeliveryType, Locale, OfferStatus, Operation, SortOffer
from ggselflow.exceptions import ErrorCode
from ggselflow.models.api.offer import OfferCreate, OfferData, OfferPatch
from ggselflow.models.api.page import Page
from ggselflow.models.handler.contexts import OFFER_CONTEXT

# GGSel требует `updated_at_from` в списке офферов; дата раньше запуска V2 означает «за всё время»
ALL_TIME = datetime(2020, 1, 1)


class Offers(ApiSection):
    async def get(self, offer_id: int) -> OfferData:
        """Оффер по ID (`get_offer`) через общий кэш Bot — тот же, что у `offer_ctx`."""
        return await self._context(OFFER_CONTEXT, offer_id)

    async def list(
            self,
            *,
            status: OfferStatus | str = OfferStatus.ACTIVE,
            delivery: DeliveryType | str = DeliveryType.AUTO,
            search: str = "",
            updated_at_from: datetime = ALL_TIME,
            sort: SortOffer | str = SortOffer.PRICE_DESC,
            page: int = 1,
            limit: int = 100,
            locale: Locale | str = Locale.RU,
    ) -> Page[OfferData]:
        """
        Офферы продавца (`list_offers`).

        GGSel не отдаёт офферы с разным типом выдачи одним запросом: для всех офферов
        используйте :py:meth:`iter_offers`, он обходит автовыдачу и ручную выдачу по очереди.
        """
        response = await self._call(
            Operation.LIST_OFFERS,
            self.v2.offers.list_offers(
                search=search,
                delivery=delivery,
                updated_at_from=updated_at_from,
                page=page,
                limit=limit,
                sort=sort,
                status=status,
                locale=locale,
            ),
        )
        return v2_page(Operation.LIST_OFFERS, OfferData, response)

    async def iter_offers(
            self,
            *,
            deliveries: Iterable[DeliveryType | str] = tuple(DeliveryType),
            max_pages: int | None = None,
            **filters: Any,
    ) -> AsyncIterator[OfferData]:
        """
        Все офферы по фильтрам: по одному обходу на каждый тип выдачи из `deliveries`.

        :param max_pages: Предел страниц для каждого типа выдачи.
        """
        for delivery in deliveries:
            pages = paginate(
                lambda page, delivery=delivery: self.list(delivery=delivery, page=page, **filters),
                max_pages=max_pages,
            )
            async for offer in pages:
                yield offer

    async def create(self, offer: OfferCreate, *, locale: Locale | str = Locale.RU) -> OfferData:
        """
        Создаёт оффер (`create_offer`).

        Новый оффер GGSel может сразу выставить в продажу: если он ещё не готов,
        поставьте его на паузу через :py:meth:`pause`.
        """
        return await self._parse(
            Operation.CREATE_OFFER,
            self.v2.offers.create_offer(body=offer.payload(), locale=locale),
            OfferData,
            "data",
        )

    async def patch(self, offer_id: int, changes: OfferPatch, *, locale: Locale | str = Locale.RU) -> OfferData:
        """Изменяет поля оффера (`patch_offer`); отправляются только заданные поля."""
        offer = await self._parse(
            Operation.PATCH_OFFER,
            self.v2.offers.patch_offer(id=offer_id, body=changes.payload(), locale=locale),
            OfferData,
            "data",
        )
        self._forget(offer_id)
        return offer

    async def set_price(self, offer_id: int, price: float, *, locale: Locale | str = Locale.RU) -> OfferData:
        """Меняет цену оффера."""
        return await self.patch(offer_id, OfferPatch(price=price), locale=locale)

    async def activate(self, *offer_ids: int, locale: Locale | str = Locale.RU) -> None:
        """Выставляет офферы в продажу (`batch_activate_offers`)."""
        await self._batch(Operation.ACTIVATE_OFFERS, "batch_activate_offers", offer_ids, locale)

    async def pause(self, *offer_ids: int, locale: Locale | str = Locale.RU) -> None:
        """Снимает офферы с продажи (`batch_pause_offers`)."""
        await self._batch(Operation.PAUSE_OFFERS, "batch_pause_offers", offer_ids, locale)

    async def delete(self, *offer_ids: int, locale: Locale | str = Locale.RU) -> None:
        """Удаляет офферы (`batch_delete_offers`). Действие необратимо."""
        await self._batch(Operation.DELETE_OFFERS, "batch_delete_offers", offer_ids, locale)

    async def _batch(self, operation: Operation, method: str, offer_ids: tuple[int, ...], locale) -> None:
        ids = require_ids(offer_ids, ErrorCode.INVALID_OFFER_IDS, "офферы")
        response = await self._fetch(operation, getattr(self.v2.offers, method)(offer_ids=ids, locale=locale))
        ensure_success(operation, response)
        self._forget(*ids)

    def _forget(self, *offer_ids: int) -> None:
        """Сбрасывает кэш оффера и карточки товара V1 с тем же ID."""
        self._invalidate(ContextName.OFFER, *offer_ids)
        self._invalidate(ContextName.PRODUCT, *offer_ids)
