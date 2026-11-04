"""``result.offer``: действия с оффером события, которые сразу сбрасывают его контексты."""
from typing import TYPE_CHECKING

from ggselflow.api.contexts import ContextName
from ggselflow.api.sections.jobs import Jobs
from ggselflow.api.sections.offers import Offers
from ggselflow.api.sections.options import Options
from ggselflow.api.sections.stock import Stock
from ggselflow.enums import Locale
from ggselflow.models.api.offer import OfferData, OfferPatch

if TYPE_CHECKING:  # pragma: no cover
    from ggselflow.models.handler.result import HandlerResult


class OfferHandle:
    """
    Оффер товара события. ID оффера V2 совпадает с `result.product_id`.

    После изменения сбрасываются `offer_ctx`, `product_ctx` и `options_ctx` этого результата
    и записи общего кэша Bot, поэтому следующее обращение вернёт новые данные.
    """

    def __init__(self, result: "HandlerResult"):
        self._result = result
        self.offer_id = result.product_id

    @property
    def _offers(self) -> Offers:
        return Offers(self._result.api, self._result.context_cache)

    async def patch(self, changes: OfferPatch, *, locale: Locale | str = Locale.RU) -> OfferData:
        offer = await self._offers.patch(self.offer_id, changes, locale=locale)
        self._forget()
        return offer

    async def set_price(self, price: float, *, locale: Locale | str = Locale.RU) -> OfferData:
        return await self.patch(OfferPatch(price=price), locale=locale)

    async def activate(self, *, locale: Locale | str = Locale.RU) -> None:
        await self._offers.activate(self.offer_id, locale=locale)
        self._forget()

    async def pause(self, *, locale: Locale | str = Locale.RU) -> None:
        await self._offers.pause(self.offer_id, locale=locale)
        self._forget()

    def stock(self, variant_id: int | None = None) -> Stock:
        """Товары (коды) оффера или варианта; изменения сбрасывают общий кэш Bot."""
        return Stock(self._result.api, self._result.context_cache, offer_id=self.offer_id, variant_id=variant_id)

    @property
    def options(self) -> Options:
        cache = self._result.context_cache
        return Options(self._result.api, cache, offer_id=self.offer_id, jobs=Jobs(self._result.api, cache))

    def _forget(self) -> None:
        self._result.invalidate(ContextName.OFFER, ContextName.PRODUCT, ContextName.OPTIONS)
