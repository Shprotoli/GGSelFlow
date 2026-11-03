import asyncio
import logging
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from ggselflow.exceptions import ResponseValidationException
from ggselflow.handlers.seen_events import SeenSales
from ggselflow.handlers.order_handler import OrderHandler
from ggselflow.models.api import InvoiceData
from tests.helpers import async_test, invoice


@pytest.fixture
def handler(api):
    return OrderHandler(AsyncMock(), {}, api, SeenSales())


def test_collect_new_sales_updates_output_and_seen_sales(handler):
    """
    Что тестирует:
        Отбор новой продажи и запись её даты в SeenSales.
    Порядок действий:
        Передаёт одну продажу, затем повторяет тот же снимок с новым пустым списком.
    Ожидаемый результат:
        Первая продажа добавляется один раз, повторный снимок не добавляет её снова.
    Что предотвращает:
        Дублирование callback-событий для одной и той же продажи.
    """
    collected = []
    handler._collect_new_sales(NS(sales=[invoice()]), collected)

    assert collected == [InvoiceData.model_validate(invoice())]
    assert handler._seen.get(1) == "first"

    repeated = []
    handler._collect_new_sales(NS(sales=[invoice()]), repeated)
    assert repeated == []


def test_collect_new_sales_accepts_changed_date_as_new_event(handler):
    """
    Что тестирует:
        Проверку даты как части маркера заказа.
    Порядок действий:
        Кэширует продажу, затем передаёт такую же invoice_id с другой датой.
    Ожидаемый результат:
        Продажа снова собирается и отметки получают новую дату.
    Что предотвращает:
        Пропуск изменения заказа, которое API представляет обновлённой датой.
    """
    handler._collect_new_sales(NS(sales=[invoice(1, "first")]), [])
    changed = []

    handler._collect_new_sales(NS(sales=[invoice(1, "changed")]), changed)

    assert changed == [InvoiceData.model_validate(invoice(1, "changed"))]
    assert handler._seen.get(1) == "changed"


@async_test
async def test_dispatch_warms_up_and_notifies_only_new_sale(handler):
    """
    Что тестирует:
        Прогрев OrderHandler и уведомление только о продаже, отсутствующей в отметках.
    Порядок действий:
        Регистрирует callback, обрабатывает начальный заказ, новый заказ и его повтор.
    Ожидаемый результат:
        Начальный заказ не отправляется, второй отправляется один раз, повтор не отправляется.
    Что предотвращает:
        Повторную доставку продаж и уведомления об историческом снимке при старте.
    """
    callback = AsyncMock()
    handler.register(callback, {})

    await handler._dispatch_safely(NS(sales=[invoice()]))
    await asyncio.sleep(0)
    callback.assert_not_awaited()

    await handler._dispatch_safely(NS(sales=[invoice(2)]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2
    assert handler._seen.get(1) == "first"

    await handler._dispatch_safely(NS(sales=[invoice(2)]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()


@async_test
async def test_dispatch_recovers_cache_on_invalid_sales_snapshot(handler):
    """
    Что тестирует:
        Восстановление SeenSales при AttributeError из-за ответа без sales.
    Порядок действий:
        Создаёт резервную копию, меняет отметки и передаёт неполный объект API.
    Ожидаемый результат:
        Кэш возвращается к сохранённому состоянию.
    Что предотвращает:
        Нарушение дедупликации после ошибочного ответа last_sales.
    """
    handler._seen.add(1, "saved")
    handler._seen.backup_state()
    handler._seen.add(1, "changed")

    await handler._dispatch_safely(NS())

    assert handler._seen.get(1) == "saved"


@async_test
async def test_dispatch_reuses_context_filter_for_orders(handler):
    """
    Что тестирует:
        Создание OrderHandlerResult и фильтрацию callback по полю invoice_id.
    Порядок действий:
        Выполняет прогрев, регистрирует фильтр и передаёт две новые продажи.
    Ожидаемый результат:
        Callback получает только продажу с совпавшим invoice_id.
    Что предотвращает:
        Обход условий подписки при обработке заказов.
    """
    callback = AsyncMock()
    handler.register(callback, {"invoice_id": 3})

    await handler._dispatch_safely(NS(sales=[invoice()]))
    await handler._dispatch_safely(NS(sales=[invoice(2), invoice(3)]))
    await asyncio.sleep(0)

    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 3


@async_test
async def test_invalid_sale_in_first_snapshot_is_skipped_and_delivered_once_fixed(handler):
    """
    Что тестирует:
        Прогрев на снимке с повреждённой продажей: она пропускается, остальные запоминаются.
    Порядок действий:
        Первый снимок содержит корректную продажу 1 и повреждённую продажу 2; второй — продажу 1
        и уже корректную продажу 2; третий — тот же.
    Ожидаемый результат:
        Первая итерация засчитывается прогревом и отмечает только продажу 1; продажа 2 без отметки
        доставляется, когда API присылает её корректной, и ровно один раз.
    Что предотвращает:
        Рассылку исторических продаж при старте и потерю продажи, пришедшей повреждённой.
    """
    callback = AsyncMock()
    handler.register(callback, {})

    await handler._dispatch_safely(NS(sales=[invoice(1), {"invoice_id": 2}]))
    assert handler.is_warmed_up
    assert handler._seen._state == {1: "first"}

    await handler._dispatch_safely(NS(sales=[invoice(1), invoice(2)]))
    await handler._dispatch_safely(NS(sales=[invoice(1), invoice(2)]))
    await asyncio.sleep(0)

    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2


@async_test
async def test_invalid_sale_after_warm_up_does_not_block_new_sales(handler):
    """
    Что тестирует:
        Пропуск повреждённой продажи без отката новой корректной продажи того же снимка.
    Порядок действий:
        Прогревает отметки продажей 1, передаёт снимок с новой продажей 2 и повреждённым элементом,
        затем дважды — корректный снимок с продажами 1 и 2.
    Ожидаемый результат:
        Продажа 2 доставляется сразу и ровно один раз; повреждённый элемент отметки не получает.
    Что предотвращает:
        Остановку доставки всех продаж, пока API присылает одну повреждённую.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    await handler._dispatch_safely(NS(sales=[invoice(1)]))

    await handler._dispatch_safely(NS(sales=[invoice(2), {"invoice_id": "broken"}]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert handler._seen._state == {1: "first", 2: "first"}

    await handler._dispatch_safely(NS(sales=[invoice(1), invoice(2)]))
    await handler._dispatch_safely(NS(sales=[invoice(1), invoice(2)]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2


@async_test
async def test_dispatch_safely_owns_iteration_outcome_and_keeps_log_text(handler, caplog):
    """
    Что тестирует:
        Общую обвязку итерации в Handler._dispatch_safely: _dispatch только обрабатывает снимок.
    Порядок действий:
        Вызывает OrderHandler._dispatch на корректном и повреждённом снимке, затем _dispatch_safely
        на повреждённом снимке после прогрева, перехватывая лог.
    Ожидаемый результат:
        _dispatch возвращает приращение 1 и сам не прогревает обработчик, ошибку не перехватывает;
        _dispatch_safely восстанавливает отметки и пишет прежний текст от имени модуля order_handler.
    Что предотвращает:
        Расхождение копий try/except/_finish_iteration в обработчиках и изменение текста логов.
    """
    caplog.set_level(logging.ERROR, logger="BaseLogger")

    assert await handler._dispatch(NS(sales=[invoice(1)])) == 1
    assert not handler.is_warmed_up
    with pytest.raises(ResponseValidationException):
        await handler._dispatch(NS(sales=None))

    handler._seen.recover()
    await handler._dispatch_safely(NS(sales=[invoice(1)]))
    await handler._dispatch_safely(NS(sales=None))

    assert handler._success_iteration == 1
    assert handler._seen._state == {1: "first"}
    assert [record.getMessage() for record in caplog.records] == [
        "[GLogger | ggselflow.handlers.order_handler]: Не удалось обработать событие "
        "[INVALID_SALES_RESPONSE]. | ResponseValidationException",
    ]
