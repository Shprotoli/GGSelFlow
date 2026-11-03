"""
Фильтры подписок через F (ggselflow/filters/field.py) на реальных моделях результатов.
"""
import asyncio
import gc
import re
import warnings
from unittest.mock import AsyncMock, Mock

import pytest

import ggselflow.event_dispatcher as dispatcher_module
from ggselflow import Date, F
from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.exceptions import ValidationException
from ggselflow.filters.field import ContainsFilter, Predicate, as_filter, combine
from ggselflow.models import MessageHandlerResult, OrderHandlerResult
from ggselflow.models.api import ChatData, MessageData
from tests.helpers import async_test, chat, invoice, message


def sale(invoice_id=1, name="Product", price=100, date="2026-01-02 10:00:00"):
    data = invoice(invoice_id, date)
    data["product"].update(name=name, price_rub=price)
    return OrderHandlerResult(result_api=data)


def chat_message(text="hello", product=7, email="buyer@example.test"):
    return MessageHandlerResult(
        chat=ChatData.model_validate(dict(chat(1, email=email), product=product)),
        result_api=MessageData.model_validate(message(1, text)),
    )


@pytest.fixture
def dispatcher(api, monkeypatch):
    monkeypatch.setattr(dispatcher_module, "AsyncGClient", Mock())
    monkeypatch.setattr(dispatcher_module, "GgselApiMaster", Mock(return_value=api))
    return EventDispatcher("key", "token")


def test_field_paths_resolve_on_result_then_on_result_api():
    """
    Что тестирует:
        Разрешение пути F сначала в результате, затем в result_api.
    Порядок действий:
        Проверяет поля результата (message, chat, chat_id), данные API (product.id, date_written)
        и отсутствующее поле.
    Ожидаемый результат:
        Короткие пути работают для обоих типов событий; отсутствующее поле не совпадает.
    Что предотвращает:
        Неоднозначность прежнего contains, где `id` находил ID и сообщения, и товара.
    """
    order, msg = sale(), chat_message("Нужен возврат")

    assert (F.product.id == 7)(order)
    assert (F.chat_id == 1)(order)
    assert (F.message == "Нужен возврат")(msg)
    assert (F.chat.product == 7)(msg)
    assert (F.date_written == "2026-01-01")(msg)
    assert not (F.product.unknown == 1)(order)
    assert not (F.unknown.deeper == 1)(order)
    assert (F.options.color == "red")({"options": {"color": "red"}})
    assert not (F.missing == 1)({"options": {}})
    assert not (F.unknown == None)(order)  # noqa: E711
    assert F.unknown.is_missing()(order)
    assert F.product.price_uah.is_missing()(order)
    assert not F.product.id.is_missing()(order)


def test_comparisons_methods_and_combinators():
    """
    Что тестирует:
        Операторы сравнения, методы in_/contains/startswith/regex и комбинации &, |, ~.
    Порядок действий:
        Применяет условия к продажам с разной ценой и названием и к сообщению.
    Ожидаемый результат:
        Каждое условие и их комбинации дают ожидаемый результат; несравнимые типы — False.
    Что предотвращает:
        Ошибки семантики фильтров, из-за которых callback получал бы лишние или терял нужные события.
    """
    cheap, steam = sale(price=50, name="Gift card"), sale(price=900, name="Steam key")
    msg = chat_message("Где мой КОД?")

    assert (F.product.price_rub < 100)(cheap) and (F.product.price_rub <= 50)(cheap)
    assert (F.product.price_rub > 500)(steam) and (F.product.price_rub >= 900)(steam)
    assert (F.product.price_rub != 50)(steam)
    assert F.invoice_id.in_([1, 2])(cheap) and not F.invoice_id.in_({5})(cheap)
    assert F.options.in_([[]]) is not None
    assert F.product.name.contains("Steam")(steam)
    assert F.message.contains("код", ignore_case=True)(msg)
    assert not F.chat_id.contains("код", ignore_case=True)(msg)
    assert F.product.name.startswith("Gift")(cheap) and not F.product.id.startswith("1")(cheap)
    assert F.message.regex(r"(?i)\bкод\b")(msg)
    assert F.message.regex(re.compile("КОД"))(msg) and not F.chat_id.regex("1")(msg)

    big_or_steam = (F.product.price_rub > 500) | F.product.name.contains("Steam")
    assert big_or_steam(steam) and not big_or_steam(cheap)
    assert ((F.product.price_rub < 100) & ~F.product.name.contains("Steam"))(cheap)
    assert ((lambda result: result.chat_id == 1) & (F.product.id == 7))(cheap)
    assert ((lambda result: False) | (F.product.id == 7))(cheap)
    assert not (F.product.name < 5)(cheap)
    assert (F.date == Date.ge("2026-01-01 00:00:00"))(cheap)

    assert repr(big_or_steam) == "(F.product.price_rub > 500 | F.product.name contains 'Steam')"
    assert repr(~(F.chat_id == 1)) == "~F.chat_id == 1"
    assert repr(combine(F.chat_id == 1, F.product.id == 7)).startswith("(F.chat_id == 1 & ")
    assert "Predicate" in repr(as_filter(lambda result: True))
    assert "ContainsFilter" in repr(combine())
    assert F.unknown.in_([[1]])(cheap) is False


def test_invalid_filters_fail_at_declaration():
    """
    Что тестирует:
        Проверку фильтров при объявлении подписки.
    Порядок действий:
        Передаёт пустой путь, неверное регулярное выражение, строку в in_, async-функцию и число.
    Ожидаемый результат:
        ValidationException с кодом INVALID_FILTER сразу при создании фильтра.
    Что предотвращает:
        Ошибку фильтра, которая проявилась бы только на первом событии и молча блокировала доставку.
    """
    async def async_predicate(result):
        return True

    for build in (
            lambda: F == 1,
            lambda: F.message.regex("("),
            lambda: F.message.regex(123),
            lambda: F.chat_id.in_("123"),
            lambda: F.message.contains(1, ignore_case=True),
            lambda: as_filter(async_predicate),
            lambda: as_filter(42),
            lambda: as_filter(F.chat_id),
    ):
        with pytest.raises(ValidationException) as caught:
            build()
        assert caught.value.code == "INVALID_FILTER"

    with pytest.raises(AttributeError):
        F._private


@pytest.mark.parametrize("build", [
    lambda: (F.product.price_rub > 500) and (F.product.id == 5),
    lambda: (F.product.price_rub > 500) or (F.product.id == 5),
    lambda: not (F.product.price_rub > 500),
    lambda: 500 < F.product.price_rub < 1000,
    lambda: F.product.price_rub and F.product.id,
    lambda: bool(F.product.is_missing()),
], ids=["and", "or", "not", "chained-comparison", "field-and", "bool"])
def test_boolean_operators_on_filters_fail_at_declaration(build):
    """
    Что тестирует:
        Запрет and/or/not и цепочек сравнений для фильтров и полей F.
    Порядок действий:
        Объявляет фильтр через and, or, not, цепочку 500 < F.x < 1000, and полей и bool().
    Ожидаемый результат:
        ValidationException с кодом INVALID_FILTER и подсказкой про &, |, ~ при объявлении.
    Что предотвращает:
        Молчаливую потерю части условия: Filter всегда истинен, и `a and b` превращался в `b`.
    """
    with pytest.raises(ValidationException) as caught:
        build()
    assert caught.value.code == "INVALID_FILTER"
    assert "&" in str(caught.value) and "|" in str(caught.value) and "~" in str(caught.value)


def test_operator_combinations_still_work_with_registration(dispatcher):
    """
    Что тестирует:
        Отсутствие приведения Filter к bool во внутреннем коде (combine, as_filter, register, _notify).
    Порядок действий:
        Регистрирует подписку с фильтром (a > 500) & (a < 1000) и kwargs, вызывает фильтр на продажах.
    Ожидаемый результат:
        Регистрация проходит без ошибок, фильтр совпадает только с продажей в диапазоне.
    Что предотвращает:
        Поломку штатного пути подписки из-за запрета bool.
    """
    in_range = (F.product.price_rub > 500) & (F.product.price_rub < 1000)
    dispatcher.order(in_range, ~F.product.name.is_missing(), invoice_id=[1, 2])(AsyncMock())
    (_, registered), = dispatcher._order_handler._register_function

    assert [registered(sale(1, price=price)) for price in (100, 700, 1500)] == [False, True, False]


@pytest.mark.parametrize("build", [
    lambda: F.order_ctx.amount > 0,
    lambda: F.product_ctx == 1,
    lambda: F.chat_history_ctx.messages.contains(1),
    lambda: F.unique_code_ctx.is_missing(),
    lambda: F.is_missing(),
], ids=["order_ctx", "product_ctx", "chat_history_ctx", "is_missing", "empty-is_missing"])
def test_lazy_context_paths_fail_at_declaration(build):
    """
    Что тестирует:
        Запрет путей фильтра через ленивые контексты (*_ctx) и пустого пути is_missing.
    Порядок действий:
        Объявляет фильтры по order_ctx, product_ctx, chat_history_ctx, unique_code_ctx и F.is_missing().
    Ожидаемый результат:
        ValidationException с кодом INVALID_FILTER при объявлении.
    Что предотвращает:
        Фильтр, который никогда не совпадает и оставляет неожиданную корутину async-свойства.
    """
    with pytest.raises(ValidationException) as caught:
        build()
    assert caught.value.code == "INVALID_FILTER"


@async_test
async def test_async_property_in_filter_path_is_closed_and_logged(dispatcher, monkeypatch):
    """
    Что тестирует:
        Значение-awaitable на пути фильтра во время проверки события (async-свойство без суффикса _ctx).
    Порядок действий:
        Подписывает callback с фильтром по async-свойству, уведомляет обработчик результатом,
        собирает мусор и перехватывает предупреждения; is_missing по тому же пути и условие по полю
        с Future (awaitable, но не корутина) вызываются напрямую.
    Ожидаемый результат:
        Callback не вызывается, ошибка фильтра логируется с кодом INVALID_FILTER, корутина закрыта:
        RuntimeWarning «coroutine ... was never awaited» нет.
    Что предотвращает:
        Молчаливое несовпадение фильтра и шум RuntimeWarning из-за брошенной корутины.
    """
    class LazyResult(OrderHandlerResult):
        @property
        async def lazy(self):
            return 1

    logger = Mock()
    monkeypatch.setattr("ggselflow.handlers.handler.logger", logger)
    callback = AsyncMock()
    dispatcher.order(F.lazy > 0)(callback)
    result = LazyResult(result_api=invoice())

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        dispatcher._order_handler._notify([result])
        with pytest.raises(ValidationException) as error:
            F.lazy.is_missing()(result)
        with pytest.raises(ValidationException):
            (F.pending == 1)({"pending": asyncio.get_running_loop().create_future()})
        gc.collect()
    await asyncio.sleep(0)

    callback.assert_not_awaited()
    assert error.value.code == "INVALID_FILTER"
    assert "[INVALID_FILTER]" in logger.exception.call_args.args[0]
    assert not [warning for warning in caught if "never awaited" in str(warning.message)]


def test_legacy_mapping_and_kwargs_are_kept():
    """
    Что тестирует:
        Совместимость прежних фильтров: kwargs декоратора и словарь Handler.register.
    Порядок действий:
        Собирает фильтры из словаря с match_all и из kwargs вместе с F.
    Ожидаемый результат:
        Словарь превращается в ContainsFilter, kwargs объединяются с F через И.
    Что предотвращает:
        Поломку существующих подписок вида @subscribe.order(invoice_id=[1, 2]).
    """
    legacy = as_filter({"match_all": True, "invoice_id": 1, "name": "Product"})
    mixed = combine(F.product.price_rub > 10, invoice_id=[1])

    assert isinstance(legacy, ContainsFilter) and legacy.match_all
    assert legacy(sale()) and not legacy(sale(name="Other"))
    assert mixed(sale()) and not mixed(sale(invoice_id=2))
    assert isinstance(as_filter(Predicate(bool)), Predicate)


@async_test
async def test_decorator_delivers_only_matching_events(dispatcher):
    """
    Что тестирует:
        Путь фильтров F от декоратора @subscribe до callback.
    Порядок действий:
        Регистрирует подписки на сообщения о возврате по товару 7 и на дорогие продажи,
        уведомляет обработчики подходящими и неподходящими событиями.
    Ожидаемый результат:
        Каждый callback получает только события, удовлетворяющие всем его фильтрам.
    Что предотвращает:
        Потерю позиционных фильтров по пути декоратор → Handler._notify.
    """
    refunds, expensive = AsyncMock(), AsyncMock()
    dispatcher.message(F.message.contains("возврат", ignore_case=True), F.chat.product == 7)(refunds)
    dispatcher.order(F.product.price_rub >= 500)(expensive)

    dispatcher._chat_handler._notify([
        chat_message("Хочу ВОЗВРАТ"), chat_message("Хочу возврат", product=8), chat_message("Спасибо"),
    ])
    dispatcher._order_handler._notify([sale(1, price=100), sale(2, price=700)])
    await asyncio.sleep(0)

    assert [call.args[0].message for call in refunds.await_args_list] == ["Хочу ВОЗВРАТ"]
    assert [call.args[0].chat_id for call in expensive.await_args_list] == [2]


def test_date_conditions_accept_ggsel_iso_dates():
    """
    Что тестирует:
        Сравнение условий Date с датами в формате реального GGSel API.
    Порядок действий:
        Сравнивает ISO-даты с часовым поясом (как в last_sales, list_messages, list_chats)
        с условиями в формате по умолчанию, ISO-условиями и datetime с поясом.
    Ожидаемый результат:
        Даты разбираются; дата с поясом и условие без пояса сравниваются в локальном времени.
    Что предотвращает:
        Найденный живым тестом дефект: строки API не подходили под формат "%Y-%m-%d %H:%M:%S",
        и любой фильтр Date по полю API молча не совпадал никогда.
    """
    from datetime import UTC, datetime

    api_date = "2026-10-31T17:13:51+03:00"
    local = datetime.fromisoformat(api_date).astimezone().replace(tzinfo=None)

    assert Date.eq(local.strftime("%Y-%m-%d %H:%M:%S")) == api_date
    assert Date.lt("2026-10-31T17:13:52+03:00") == api_date
    assert Date.gt(datetime(2026, 10, 31, 14, 13, 50, tzinfo=UTC)) == api_date
    assert Date.ge("2026-10-26T19:03:20.825+03:00") == "2026-10-26T19:03:20.825+03:00"
    assert Date.le(api_date) == local.strftime("%Y-%m-%d %H:%M:%S")
    assert (F.date == Date.ge("2000-01-01 00:00:00"))(sale(date=api_date))


@pytest.mark.parametrize("method", ["eq", "ne", "lt", "le", "gt", "ge"])
def test_unparseable_date_condition_fails_at_declaration(method):
    """
    Что тестирует:
        Объявление условия Date со строкой, которая не разбирается ни по fmt, ни как ISO 8601.
    Порядок действий:
        Вызывает Date.<method>("31.10.2026"); затем корректное условие сравнивается с неразбираемым
        значением поля.
    Ожидаемый результат:
        ValidationException с кодом INVALID_DATE_CONDITION при объявлении (не сырой ValueError);
        неразбираемое значение поля по-прежнему просто не совпадает.
    Что предотвращает:
        Ошибку подписки неожиданного типа вместо исключения проекта.
    """
    with pytest.raises(ValidationException) as caught:
        getattr(Date, method)("31.10.2026")
    assert caught.value.code == "INVALID_DATE_CONDITION"
    assert (getattr(Date, method)("2026-10-31 00:00:00") == "31.10.2026") is False
