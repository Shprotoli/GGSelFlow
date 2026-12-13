"""
``bot.ggsel`` — ручные запросы к GGSel API с общим кэшем контекстов, обновлением токена V1,
обработкой ошибок и разбором ответов в модели ggselflow.

Разделы с состоянием конкретного оффера (склад, опции) создаются вызовом:
``bot.ggsel.stock(offer_id)``, ``bot.ggsel.options(offer_id)``.
"""
from typing import Any

from ggselflow.api.contexts import ContextCache
from ggselflow.api.sections.account import Account
from ggselflow.api.sections.advertising import Advertising
from ggselflow.api.sections.categories import Categories
from ggselflow.api.sections.chats import Chats
from ggselflow.api.sections.jobs import Jobs
from ggselflow.api.sections.offers import Offers
from ggselflow.api.sections.options import Options
from ggselflow.api.sections.orders import Orders
from ggselflow.api.sections.products import Products
from ggselflow.api.sections.reviews import Reviews
from ggselflow.api.sections.stock import Stock


class GGSel:
    """Набор разделов GGSel API одного Bot."""

    def __init__(self, api: Any, cache: ContextCache | None = None, *, seller_id: int | None = None):
        self._api = api
        self._cache = cache
        self.account = Account(api, cache)
        self.advertising = Advertising(api, cache)
        self.categories = Categories(api, cache)
        self.chats = Chats(api, cache)
        self.orders = Orders(api, cache)
        self.products = Products(api, cache, seller_id=seller_id)
        self.reviews = Reviews(api, cache)
        self.offers = Offers(api, cache)
        self.jobs = Jobs(api, cache)

    def stock(self, offer_id: int, variant_id: int | None = None) -> Stock:
        """Товары (коды) оффера; с `variant_id` — разделённые товары варианта опции."""
        return Stock(self._api, self._cache, offer_id=offer_id, variant_id=variant_id)

    def options(self, offer_id: int) -> Options:
        """Опции и варианты оффера."""
        return Options(self._api, self._cache, offer_id=offer_id, jobs=self.jobs)
