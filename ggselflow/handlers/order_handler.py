from ggsel_py.tools.handlers import ApiResult

from ggselflow.enums import EventType, Operation
from ggselflow.exceptions import ErrorCode
from ggselflow.settings import LAST_SALES_TOP
from ggselflow.typing import EmptyList, InvoiceItem
from ggselflow.logger.loggers import GLogger, TimeLogger
from ggselflow.handlers.seen_events import SeenSales
from ggselflow.handlers.handler import Handler
from ggselflow.models import OrderHandlerResult
from ggselflow.models.api import InvoiceData

logger = GLogger(__name__)


class OrderHandler(Handler):
    HANDLER_TITLE = EventType.ORDER
    API_OPERATION = Operation.LAST_SALES

    def _collect_new_sales(
            self,
            result: ApiResult,
            results_api: EmptyList[InvoiceData],
    ) -> None:
        """
        Собирает новые заказы и обновляет отметки о просмотре.

        Метод проверяет продажи по отметкам просмотренных продаж и добавляет новые элементы
        в переданный пустой список. Дополнительные API-запросы не выполняются.

        :param result:
            Результат запроса с информацией о продажах.

        :param results_api:
            Пустой список, который метод заполняет новыми продажами (уже разобранными в InvoiceData).
        """
        seen: SeenSales = self._seen
        sales: list[InvoiceItem] = result.sales
        sales_data = self._parse_snapshot(
            sales,
            InvoiceData,
            list_code=ErrorCode.INVALID_SALES_RESPONSE,
            item_code=ErrorCode.INVALID_SALE_ITEM,
            subject="продаж",
            id_field="invoice_id",
        )

        if self.is_warmed_up and len(sales) >= self._args_api_func.get("top", LAST_SALES_TOP) and not any(
                seen.has_key(sale.invoice_id) for sale in sales_data
        ):
            self._warn_response(ErrorCode.INCOMPLETE_SALES_WINDOW, "Окно продаж полностью сменилось, возможен пропуск")

        snapshot_ids: set[int] = set()
        for sale_data in sales_data:
            invoice_id = sale_data.invoice_id
            if invoice_id in snapshot_ids:
                continue
            snapshot_ids.add(invoice_id)
            date_sale = sale_data.date

            if seen.is_changed(invoice_id, date_sale):
                logger.info(f"Обнаружен новый заказ [invoice_id: {invoice_id}]")
                seen.add(invoice_id, date_sale)

                results_api.append(sale_data)

        logger.debug(
            f"Количество новых заказов {len(results_api)}")

    async def _dispatch(self, result: ApiResult) -> int:
        with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
            results_api: list[InvoiceData] = []

            self._collect_new_sales(result, results_api=results_api)
            if self.is_warmed_up:
                self._notify([
                    self._bind_result(OrderHandlerResult(result_api=sale))
                    for sale in results_api
                ])
        return 1
