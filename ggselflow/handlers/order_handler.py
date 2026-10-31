from ggsel_py.tools.handlers import ApiResult

from ggselflow.enums import EventType, Operation
from ggselflow.exceptions import ErrorCode
from ggselflow.api.calls import parse_items, to_project_exception
from ggselflow.typing import EmptyList, InvoiceItem
from ggselflow.logger.loggers import GLogger, TimeLogger
from ggselflow.handlers.cache import OrderCache
from ggselflow.handlers.handler import Handler, RECOVERABLE_ERRORS
from ggselflow.models import OrderHandlerResult
from ggselflow.models.api import InvoiceData

logger = GLogger(__name__)


class OrderHandler(Handler):
    HANDLER_TITLE = EventType.ORDER
    API_OPERATION = Operation.LAST_SALES

    def _collect_new_sales(
            self,
            result: ApiResult,
            results_api: EmptyList[InvoiceItem],
    ) -> None:
        """
        Собирает новые заказы и обновляет кэш их маркеров.

        Метод проверяет продажи по состоянию cache и добавляет новые элементы
        в переданный пустой список. Дополнительные API-запросы не выполняются.

        :param result:
            Результат запроса с информацией о продажах.

        :param results_api:
            Пустой список, который метод заполняет новыми продажами.
        """
        cache_: OrderCache = self._cache
        sales: list[InvoiceItem] = result.sales
        sales_data = parse_items(
            sales,
            InvoiceData,
            list_code=ErrorCode.INVALID_SALES_RESPONSE,
            item_code=ErrorCode.INVALID_SALE_ITEM,
            subject="продаж",
        )

        for sale, sale_data in zip(sales, sales_data):
            invoice_id = sale_data.invoice_id
            date_sale = sale_data.date

            if cache_.is_changed(invoice_id, date_sale):
                logger.info(
                    f"Обнаружен новый заказ [invoice_id: {invoice_id} | Дата: {date_sale}]")

                cache_.add(invoice_id, date_sale)

                results_api.append(sale)

        logger.debug(
            f"Количество новых заказов {len(results_api)}")

    async def _dispatch(self, result: ApiResult):
        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                results_api: list[InvoiceItem] = []

                # Внутри функции меняется `results_api`!!!
                self._collect_new_sales(result, results_api=results_api)

                contexts = []
                for sale in results_api:
                    context = OrderHandlerResult(
                        result_api=InvoiceData.model_validate(sale),
                    )
                    context.bind_api(self.api)
                    contexts.append(context)

                if self.is_warmed_up:
                    self._notify(contexts)
        except RECOVERABLE_ERRORS as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                logger,
            )
        else:
            self._finish_iteration()
