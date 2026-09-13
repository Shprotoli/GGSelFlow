from ggsel_py.tools.handlers import ApiResult
from pydantic import ValidationError

from ggselflow.exceptions import ProjectException, ResponseValidationException
from ggselflow.other.tool.project.validation import to_project_exception
from ggselflow.other.typing import EmptyList, InvoiceItem
from ggselflow.other.logger.loggers import GLogger, TimeLogger
from ggselflow.handlers.cache import OrderCache
from ggselflow.handlers.handler import Handler
from ggselflow.other.models import OrderHandlerResult
from ggselflow.other.models.api import InvoiceData

logger = GLogger(__name__)


class OrderHandler(Handler):
    HANDLER_TITLE = "order"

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
        if not isinstance(sales, list):
            raise ResponseValidationException(
                "GGSel API вернул список продаж в неверном формате.",
                code="INVALID_SALES_RESPONSE",
            )

        for sale in sales:
            try:
                sale_data = InvoiceData.model_validate(sale)
            except ValidationError as error:
                raise ResponseValidationException(
                    "GGSel API вернул продажу в неверном формате.",
                    code="INVALID_SALE_ITEM",
                    cause=error,
                ) from error

            invoice_id = sale_data.invoice_id
            date_sale = sale_data.date

            if not cache_.has_key(invoice_id) or not cache_.value_equals(invoice_id, date_sale):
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
        except (ProjectException, AttributeError, KeyError, TypeError, ValueError, ValidationError) as error:
            self._recover_after_error(
                to_project_exception(error, operation=self.HANDLER_TITLE),
                logger,
            )
        else:
            self._finish_iteration()
