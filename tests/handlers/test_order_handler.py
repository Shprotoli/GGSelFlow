import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from ggselflow.handlers.cache import OrderCache
from ggselflow.handlers.order_handler import OrderHandler
from tests.helpers import async_test, invoice


@pytest.fixture
def handler(api):
    return OrderHandler(AsyncMock(), {}, api, OrderCache())


def test_collect_new_sales_updates_output_and_cache(handler):
    """
    Что тестирует:
        Отбор новой продажи и запись её даты в OrderCache.
    Порядок действий:
        Передаёт одну продажу, затем повторяет тот же снимок с новым пустым списком.
    Ожидаемый результат:
        Первая продажа добавляется один раз, повторный снимок не добавляет её снова.
    Что предотвращает:
        Дублирование callback-событий для одной и той же продажи.
    """
    collected = []
    handler._collect_new_sales(NS(sales=[invoice()]), collected)

    assert collected == [invoice()]
    assert handler._cache.get(1) == "first"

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
        Продажа снова собирается и кэш получает новую дату.
    Что предотвращает:
        Пропуск изменения заказа, которое API представляет обновлённой датой.
    """
    handler._collect_new_sales(NS(sales=[invoice(1, "first")]), [])
    changed = []

    handler._collect_new_sales(NS(sales=[invoice(1, "changed")]), changed)

    assert changed == [invoice(1, "changed")]
    assert handler._cache.get(1) == "changed"


@async_test
async def test_dispatch_warms_up_and_notifies_only_new_sale(handler):
    """
    Что тестирует:
        Прогрев OrderHandler и уведомление только о продаже, отсутствующей в кэше.
    Порядок действий:
        Регистрирует callback, обрабатывает начальный заказ, новый заказ и его повтор.
    Ожидаемый результат:
        Начальный заказ не отправляется, второй отправляется один раз, повтор не отправляется.
    Что предотвращает:
        Повторную доставку продаж и уведомления об историческом снимке при старте.
    """
    callback = AsyncMock()
    handler.register(callback, {})

    await handler._dispatch(NS(sales=[invoice()]))
    await asyncio.sleep(0)
    callback.assert_not_awaited()

    await handler._dispatch(NS(sales=[invoice(2)]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2
    assert handler._cache.get(1) == "first"

    await handler._dispatch(NS(sales=[invoice(2)]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()


@async_test
async def test_dispatch_recovers_cache_on_invalid_sales_snapshot(handler):
    """
    Что тестирует:
        Восстановление OrderCache при AttributeError из-за ответа без sales.
    Порядок действий:
        Создаёт резервную копию, меняет кэш и передаёт неполный объект API.
    Ожидаемый результат:
        Кэш возвращается к сохранённому состоянию.
    Что предотвращает:
        Нарушение дедупликации после ошибочного ответа last_sales.
    """
    handler._cache.add(1, "saved")
    handler._cache.backup_state()
    handler._cache.add(1, "changed")

    await handler._dispatch(NS())

    assert handler._cache.get(1) == "saved"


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

    await handler._dispatch(NS(sales=[invoice()]))
    await handler._dispatch(NS(sales=[invoice(2), invoice(3)]))
    await asyncio.sleep(0)

    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 3
