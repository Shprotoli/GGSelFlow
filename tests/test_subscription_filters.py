"""
Фильтры подписок на реальных моделях результатов.

Существующие тесты проверяют contains и Date изолированно. Здесь проверяется
путь, которым пользуется бот: параметры декоратора → Handler._notify →
HandlerResult.contains → сравнение полей реального ответа GGSel.
"""
import asyncio
import re
from unittest.mock import AsyncMock, Mock

import pytest

import ggselflow.event_dispatcher as dispatcher_module
from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.models import MessageHandlerResult, OrderHandlerResult
from ggselflow.filters import Date
from tests.helpers import async_test, chat, invoice, message


def sale(invoice_id: int, name: str = "Product", date: str = "2026-01-02 10:00:00") -> OrderHandlerResult:
    data = invoice(invoice_id, date)
    data["product"]["name"] = name
    return OrderHandlerResult(result_api=data)


@pytest.fixture
def dispatcher(api, monkeypatch):
    monkeypatch.setattr(dispatcher_module, "AsyncGClient", Mock())
    monkeypatch.setattr(dispatcher_module, "GgselApiMaster", Mock(return_value=api))
    return EventDispatcher("key", "token")


async def notify_orders(dispatcher: EventDispatcher, results: list) -> None:
    dispatcher._order_handler._notify(results)
    await asyncio.sleep(0)


def delivered_ids(callback: AsyncMock) -> list[int]:
    return [call.args[0].chat_id for call in callback.await_args_list]


@async_test
async def test_decorator_match_all_combines_conditions_and_default_is_or(dispatcher):
    """
    Что тестирует:
        Передачу match_all и полей из @subscribe.order в фильтр, включая вложенное поле product.name.
    Порядок действий:
        Регистрирует два callback с одинаковыми условиями invoice_id и name: с match_all=True
        и по умолчанию; передаёт три продажи с разными ID и названиями.
    Ожидаемый результат:
        match_all=True получает только продажу, где совпали оба условия; вариант по умолчанию
        получает каждую продажу, где совпало хотя бы одно условие.
    Что предотвращает:
        Превращение match_all в условие поиска поля с таким именем и незаметную смену
        семантики OR по умолчанию, из-за которой подписчики теряли бы или получали лишние заказы.
    """
    strict, loose = AsyncMock(), AsyncMock()
    dispatcher.order(match_all=True, invoice_id=[2, 3], name="Product")(strict)
    dispatcher.order(invoice_id=[2, 3], name="Product")(loose)
    await notify_orders(dispatcher, [sale(1), sale(2), sale(3, name="Other")])

    assert delivered_ids(strict) == [2]
    assert delivered_ids(loose) == [1, 2, 3]


@async_test
async def test_date_condition_filters_orders_by_sale_date(dispatcher):
    """
    Что тестирует:
        Использование Date как значения условия подписки: поле date строки сравнивается через
        отражённый __eq__ условия внутри contains.
    Порядок действий:
        Регистрирует подписки date=Date.gt(...) и date=Date.ne(...) и передаёт продажи до и после границы.
    Ожидаемый результат:
        gt пропускает только более позднюю продажу, ne — все продажи, кроме совпадающей по дате.
    Что предотвращает:
        Поломку основного сценария Date: str.__eq__ возвращает NotImplemented, и фильтр работает
        только пока contains сравнивает `значение == условие`, а не использует `is` или хеширование.
    """
    after, not_equal = AsyncMock(), AsyncMock()
    dispatcher.order(date=Date.gt("2026-01-02 00:00:00"))(after)
    dispatcher.order(date=Date.ne("2026-01-01 12:00:00"))(not_equal)
    await notify_orders(dispatcher, [sale(1, date="2026-01-01 12:00:00"), sale(2, date="2026-01-03 08:00:00")])

    assert delivered_ids(after) == [2]
    assert delivered_ids(not_equal) == [2]


def test_message_filters_see_chat_and_message_fields():
    """
    Что тестирует:
        Фильтрацию MessageHandlerResult по полям чата и текста сообщения, включая формат даты.
    Порядок действий:
        Проверяет regex по тексту, email покупателя, product чата и date_written с форматом по умолчанию
        и с явным форматом даты.
    Ожидаемый результат:
        Regex и поля чата находятся; дата «YYYY-MM-DD» не подходит под формат по умолчанию,
        но разбирается как ISO 8601 и совпадает и с форматом по умолчанию, и с явным fmt;
        нераспознаваемая дата безопасно возвращает False.
    Что предотвращает:
        Недоступность полей вложенного chat для фильтров сообщений и падение callback-фильтра
        на дате сообщения, формат которой отличается от формата Date по умолчанию.
    """
    result = MessageHandlerResult(
        chat=chat(email="buyer@example.test"),
        result_api=message(text="Где мой КЛЮЧ?"),
    )

    assert result.contains(message=re.compile("ключ", re.IGNORECASE))
    assert result.contains(match_all=True, email="buyer@example.test", product=7)
    assert not result.contains(email="other@example.test")
    assert result.contains(date_written=Date.eq("2026-01-01 00:00:00"))
    assert not result.contains(date_written=Date.eq("2026-01-02 00:00:00"))
    assert result.contains(date_written=Date.eq("2026-01-01", fmt="%Y-%m-%d"))


def test_order_product_filter_uses_nested_product_fields():
    """
    Что тестирует:
        Фильтрацию продажи по вложенному товару InvoiceData.product.
    Порядок действий:
        Проверяет условия product=7 и id=7 на продаже товара с ID 7.
    Ожидаемый результат:
        product=7 не совпадает (поле содержит модель ProductData), id=7 совпадает через вложенную модель.
    Что предотвращает:
        Незаметное изменение контракта фильтров заказов: у сообщений product — число, у заказов — модель,
        и подписки на товар в заказах пишутся через поля ProductData.
    """
    result = sale(1)

    assert not result.contains(product=7)
    assert result.contains(id=7)
