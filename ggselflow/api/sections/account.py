"""Раздел ``bot.ggsel.account``: баланс и операции по счёту продавца (V1)."""
from collections.abc import AsyncIterator
from datetime import datetime

from ggselflow.api.pagination import paginate
from ggselflow.api.sections.base import ApiSection, checked_payload, field, parse_list
from ggselflow.enums import CodeFilter, Operation, ReceiptType
from ggselflow.models.api.account import BalanceData, ReceiptData
from ggselflow.models.api.page import Page
from ggselflow.models.handler.contexts import BALANCE_CONTEXT


class Account(ApiSection):
    async def balance(self, *, cached: bool = True) -> BalanceData:
        """
        Баланс продавца (`seller_balance_info`).

        :param cached: ``True`` — общий кэш Bot (срок 30 с, один запрос на всех одновременных);
            ``False`` — всегда новый запрос.
        """
        if cached:
            return await self._context(BALANCE_CONTEXT, None)
        return await self._parse(
            Operation.SELLER_BALANCE,
            self.v1.account.seller_balance_info(),
            BalanceData,
            "content",
        )

    async def receipts(
            self,
            *,
            page: int = 1,
            count: int = 100,
            type: ReceiptType | str = "",
            allow_type: ReceiptType | str = "",
            code_filter: CodeFilter | str = "",
            start: datetime | str = "",
            finish: datetime | str = "",
            currency: str = "",
    ) -> Page[ReceiptData]:
        """Страница операций по счёту (`seller_receipts`); пустые фильтры не применяются."""
        response = await self._fetch(
            Operation.SELLER_RECEIPTS,
            self.v1.account.seller_receipts(
                page=page,
                count=count,
                currency=currency,
                type=type,
                code_filter=code_filter,
                allow_type=allow_type,
                start=start,
                finish=finish,
            ),
        )
        content = field(response, "content") or {}
        return Page(
            items=parse_list(Operation.SELLER_RECEIPTS, ReceiptData, field(content, "items")),
            page=field(content, "page", page) or page,
            total_pages=field(content, "total_pages"),
            total_count=field(content, "total_count"),
            has_next=bool(field(content, "has_next_page")),
        )

    def iter_receipts(self, *, max_pages: int | None = None, **filters) -> AsyncIterator[ReceiptData]:
        """Все операции по счёту с фильтрами :py:meth:`receipts`."""
        return paginate(lambda page: self.receipts(page=page, **filters), max_pages=max_pages)
