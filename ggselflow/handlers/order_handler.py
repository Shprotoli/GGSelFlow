from asyncio import gather

from ggsel_py.tools.handlers import ApiResult

from ggselflow.other.typing import EmptyList, InvoiceItem
from ggselflow.other.logger.loggers import GLogger, TimeLogger
from ggselflow.handlers.cache import OrderCache
from ggselflow.handlers.handler import Handler
from ggselflow.other.models.handler.order import OrderData, ProductData
from ggselflow.other.models import OrderHandlerResult
from ggselflow.other.models.handler.order import InvoiceData

logger = GLogger(__name__)


class OrderHandler(Handler):
    HANDLER_TITLE = "order"

    def _prepare_new_order_requests(
            self,
            result: ApiResult,
            results_api: EmptyList[InvoiceItem],
    ) -> None:
        """
        Подготавливает API-запросы для получения полной информации о новых заказах.

        Метод проверяет заказы по состоянию cache, определяет новые заказы,
        обновляет cache и формирует корутины запросов к GGSel API.

        :param result:
            Результат запроса с информацией о продажах.

        :param products (передается пустым и заполняется в данном методе!):
            Список ID продуктов, связанных с полученными заказами.
            Заполняется внутри метода.

        :param order_tasks (передается пустым и заполняется в данном методе!):
            Список корутин запросов для получения информации о новых заказах.
            Заполняется внутри метода.

        :return:
            Кортеж из двух списков:
            - products — ID продуктов полученных заказов;
            - order_tasks — запросы на получение информации о новых заказах.
        """
        cache_: OrderCache = self._cache
        sales: list[InvoiceItem] = result.sales

        for sale in sales:
            invoice_id: int = sale['invoice_id']
            date_sale: str = sale['date']

            # products.append(sale['product']) # Перенесено в скоп условия

            if not cache_.get(invoice_id) or not cache_.value_equals(invoice_id, date_sale):
                logger.info(
                    f"Обнаружен новый заказ [invoice_id: {invoice_id} | Дата: {date_sale}]")

                cache_.add(invoice_id, date_sale)

                results_api.append(sale)

        logger.debug(
            f"Количество новых заказов {len(results_api)}")

    async def _dispatch(self, result: ApiResult):
        cache_: OrderCache = self._cache

        try:
            with TimeLogger(f"{self.__class__.__name__} <func: _dispatch>"):
                # TODO: Сделать обработку корректно полученных ответов и исключение из кэша ответов с ошибкой.
                #  Т.е так же как реализовано в `ChatHandler`
                results_api: list[InvoiceItem] = []

                # Внутри функции меняется `results_api`!!!
                self._prepare_new_order_requests(result, results_api=results_api)

                contexts = [
                    OrderHandlerResult(
                        result_api=InvoiceData.model_validate(result),
                    )
                    for result in results_api
                ]

                self._notify(contexts)
        except AttributeError as e:
            logger.exception(f"Возникло исключение <{e}> | Аргумент <{e.name}> | Значение переменной <{e.obj}>", e)

            cache_.recover()
        else:
            self._success_iteration += 1
            if not cache_.state_and_backup_equals():
                cache_.backup_state()
