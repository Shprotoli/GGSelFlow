"""Раздел ``bot.ggsel.products``: списки и карточки товаров V1."""
from collections.abc import AsyncIterator, Iterable

from ggselflow.api.pagination import next_by_total, paginate
from ggselflow.api.sections.base import ApiSection, field, parse_list, require_ids
from ggselflow.enums import Currency, Lang, Operation, OrderDir
from ggselflow.exceptions import ErrorCode
from ggselflow.models.api.page import Page
from ggselflow.models.api.product import ProductInfoData
from ggselflow.models.api.seller_goods import GoodsRowData
from ggselflow.models.handler.contexts import PRODUCT_CONTEXT


class Products(ApiSection):
    def __init__(self, api, cache=None, seller_id: int | None = None):
        super().__init__(api, cache)
        self._seller_id = seller_id

    async def info(self, product_id: int) -> ProductInfoData:
        """Карточка товара (`product_info`) через общий кэш Bot — тот же, что у `product_ctx`."""
        return await self._context(PRODUCT_CONTEXT, product_id)

    async def list_v1(
            self,
            ids: Iterable[int],
            *,
            page: int = 1,
            count: int = 10,
            lang: Lang | str = Lang.RU,
            locale: Lang | str = Lang.RU,
    ) -> Page[GoodsRowData]:
        """Товары по списку ID (`all_products`)."""
        ids = require_ids(tuple(ids), ErrorCode.INVALID_REQUEST_PARAMETER, "товары")
        response = await self._fetch(
            Operation.ALL_PRODUCTS,
            self.v1.products.all_products(ids, page=page, count=count, lang=lang, locale=locale),
        )
        return Page(
            items=parse_list(Operation.ALL_PRODUCTS, GoodsRowData, field(response, "rows")),
            page=field(response, "page", page) or page,
            total_pages=field(response, "total_pages"),
            total_count=field(response, "total_count"),
            has_next=bool(field(response, "has_next_page")),
        )

    async def seller_goods(
            self,
            *,
            seller_id: int | None = None,
            page: int = 1,
            rows: int = 100,
            order_dir: OrderDir | str = OrderDir.ASC,
            currency: Currency | str = Currency.RUB,
            lang: Lang | str = Lang.RU,
            show_hidden: bool = False,
    ) -> Page[GoodsRowData]:
        """
        Товары продавца (`all_products_for_seller`).

        :param seller_id: ID продавца; по умолчанию — `seller_id`, с которым создан Bot.
        :param rows: Желаемый размер страницы. GGSel может вернуть больше (живой тест: при `rows=5` — 10).
        """
        seller_id = seller_id if seller_id is not None else self._seller_id
        require_ids((seller_id,) if seller_id is not None else (), ErrorCode.MISSING_SELLER_CREDENTIALS, "seller_id")
        response = await self._fetch(
            Operation.SELLER_GOODS,
            self.v1.products.all_products_for_seller(
                id_seller=seller_id,
                order_dir=order_dir,
                rows=rows,
                page=page,
                currency=currency,
                lang=lang,
                show_hidden=show_hidden,
            ),
        )
        total_pages = field(response, "pages")
        current = field(response, "page", page) or page
        return Page(
            items=parse_list(Operation.SELLER_GOODS, GoodsRowData, field(response, "rows")),
            page=current,
            total_pages=total_pages,
            total_count=field(response, "cnt_goods"),
            has_next=next_by_total(current, total_pages),
        )

    def iter_seller_goods(self, *, max_pages: int | None = None, **filters) -> AsyncIterator[GoodsRowData]:
        return paginate(lambda page: self.seller_goods(page=page, **filters), max_pages=max_pages)
