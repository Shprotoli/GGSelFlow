"""Раздел ``bot.ggsel.orders``: продажи, заказы и уникальные коды (V1)."""
from ggselflow.api.sections.base import ApiSection, field, parse_list
from ggselflow.enums import Lang, Operation
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.models.api.invoice import InvoiceData
from ggselflow.models.api.order import OrderData
from ggselflow.models.api.unique_code import UniqueCodeData
from ggselflow.models.handler.contexts import ORDER_CONTEXT, UNIQUE_CODE_CONTEXT


def normalize_unique_code(code: str) -> str:
    """Проверяет уникальный код до запроса: пустой код в API не передаётся."""
    # ggsel_py подставляет код в путь URL без экранирования.
    code = code.strip() if isinstance(code, str) else ""
    if (
        not code
        or code in (".", "..")
        or any(char in code for char in "/\\?#%")
        or not code.isprintable()
    ):
        raise ValidationException(
            "Уникальный код должен быть непустым сегментом пути.",
            code=ErrorCode.INVALID_UNIQUE_CODE,
        )
    return code


class Orders(ApiSection):
    async def last_sales(
            self,
            *,
            top: int = 10,
            group: bool = True,
            locale: Lang | str = Lang.RU,
    ) -> list[InvoiceData]:
        """Последние продажи (`last_sales`), новые первыми."""
        response = await self._fetch(
            Operation.LAST_SALES,
            self.v1.orders.last_sales(top=top, group=group, locale=locale),
        )
        return parse_list(Operation.LAST_SALES, InvoiceData, field(response, "sales"), skip_invalid="invoice_id")

    async def info(self, invoice_id: int) -> OrderData:
        """Полные данные заказа (`order_info`) через общий кэш Bot — тот же, что у `order_ctx`."""
        return await self._context(ORDER_CONTEXT, invoice_id)

    async def check_code(self, unique_code: str) -> UniqueCodeData:
        """Проверка уникального кода (`check_unique_code`), например присланного покупателем в чат."""
        return await self._context(UNIQUE_CODE_CONTEXT, normalize_unique_code(unique_code))
