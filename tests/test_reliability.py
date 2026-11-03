import asyncio
from datetime import UTC, date, datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from ggsel_py.schemas.v1.error_response_object import ErrorResponseObject

import ggselflow.globals as gg_globals
import ggselflow.bot as bot_module
import ggselflow.event_loop as event_loop_module
import ggselflow.handlers.handler as handler_module
from ggselflow.bot import Bot
from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.event_loop import EventLoop
from ggselflow.exceptions import (
    ConfigurationException,
    ErrorCode,
    ExternalServiceException,
    InvalidStateException,
    NotFoundException,
    ProjectException,
    ResponseValidationException,
    ValidationException,
)
from ggselflow.handlers.seen_events import SeenChats, SeenSales
from ggselflow.handlers.chat_handler import ChatHandler
from ggselflow.handlers.order_handler import OrderHandler
from ggselflow.models import MessageHandlerResult, OrderHandlerResult
from ggselflow.models.api import InvoiceData, OrderData
from ggselflow.models.base import BaseSchema
from ggselflow.models.api.order import ProductData
from ggselflow.models.api.other import UniqueCodeStateData
from ggselflow.api.calls import require_api, api_error_from_status, call_ggsel_api, parse_items, to_project_exception
from ggselflow.filters import Date
from ggselflow.settings import validate_credentials, validate_limit
from tests.helpers import api_mock, async_test, chat, invoice, message, spin_until


@async_test
async def test_call_ggsel_api_hides_v1_error_response_details():
    """
    Что тестирует:
        Преобразование error-объекта V1 API в безопасное исключение проекта.
    Порядок действий:
        Возвращает из асинхронного запроса ErrorResponseObject с техническим описанием API.
    Ожидаемый результат:
        Возникает ExternalServiceException с кодом GGSEL_API_ERROR без текста внешнего ответа.
    Что предотвращает:
        Использование API-ошибки как корректных данных и утечку её содержимого в сообщение исключения.
    """
    async def request():
        return ErrorResponseObject(retval=1, retdesc="private api detail")

    with pytest.raises(ExternalServiceException) as caught:
        await call_ggsel_api("list_chats", request())

    assert caught.value.code == "GGSEL_API_ERROR"
    assert "private api detail" not in str(caught.value)


@async_test
async def test_call_ggsel_api_maps_not_found_status():
    """
    Что тестирует:
        Классификацию HTTP 404 от GGSel как отсутствующего ресурса.
    Порядок действий:
        Возвращает объект ответа с status_code=404 через общий адаптер API.
    Ожидаемый результат:
        Возникает NotFoundException с кодом NOT_FOUND.
    Что предотвращает:
        Смешение отсутствующего заказа с временным сбоем инфраструктуры.
    """
    async def request():
        return NS(status_code=404)

    with pytest.raises(NotFoundException) as caught:
        await call_ggsel_api("order_info", request())

    assert caught.value.code == "NOT_FOUND"


@async_test
async def test_lazy_context_uses_one_request_for_concurrent_reads():
    """
    Что тестирует:
        Блокировку ленивой загрузки order_ctx при одновременных обращениях.
    Порядок действий:
        Одновременно ожидает order_ctx два раза при задержанном mock API.
    Ожидаемый результат:
        Оба вызова получают один объект, а order_info вызывается единожды.
    Что предотвращает:
        Дублирующие запросы к GGSel и гонку при заполнении кэша контекста.
    """
    api = api_mock()
    result = OrderHandlerResult(result_api=invoice())
    result.bind_api(api)

    async def load_order(**kwargs):
        await asyncio.sleep(0)
        return NS(content={"content_id": 7})

    api.api_v1.orders.order_info.side_effect = load_order
    first, second = await asyncio.gather(result.order_ctx, result.order_ctx)

    assert first is second
    api.api_v1.orders.order_info.assert_awaited_once_with(invoice_id=1)


@async_test
async def test_bound_result_does_not_switch_to_another_bot_api(monkeypatch):
    """
    Что тестирует:
        Привязку результата обработчика к API конкретного бота.
    Порядок действий:
        Привязывает результат к первому mock API, меняет глобальный API и отправляет ответ в чат.
    Ожидаемый результат:
        Сообщение отправляется через первый API.
    Что предотвращает:
        Отправку сообщений с учётными данными другого бота при параллельной работе экземпляров.
    """
    first_api = api_mock()
    second_api = api_mock()
    result = MessageHandlerResult(chat=chat(), result_api=message())
    result.bind_api(first_api)
    monkeypatch.setattr(gg_globals, "ggsel_api", second_api)

    await result.answer("ok")

    first_api.api_v1.chats.create_message_without_file.assert_awaited_once_with(1, "ok")
    second_api.api_v1.chats.create_message_without_file.assert_not_awaited()


@async_test
async def test_unique_code_rejects_order_without_code():
    """
    Что тестирует:
        Проверку наличия уникального кода перед вызовом check_unique_code.
    Порядок действий:
        Возвращает заказ без name и запрашивает unique_code_ctx.
    Ожидаемый результат:
        Возникает InvalidStateException, запрос проверки кода не выполняется.
    Что предотвращает:
        Бесполезный запрос GGSel с пустым кодом и неясную ошибку 404.
    """
    api = api_mock()
    api.api_v1.orders.order_info.return_value = NS(content={"content_id": 7, "name": None})
    result = MessageHandlerResult(chat=chat(), result_api=message())
    result.bind_api(api)

    with pytest.raises(InvalidStateException) as caught:
        await result.unique_code_ctx

    assert caught.value.code == "MISSING_UNIQUE_CODE"
    api.api_v1.orders.check_unique_code.assert_not_awaited()


@async_test
async def test_worker_recovers_handler_after_transport_failure():
    """
    Что тестирует:
        Продолжение EventLoop после сетевой ошибки update-задачи.
    Порядок действий:
        Запускает OrderHandler с ConnectError, передаёт его результат worker-у и ждёт возврата handler в реестр.
    Ожидаемый результат:
        Handler снова доступен в очереди, worker остаётся активным.
    Что предотвращает:
        Полную остановку опроса заказов после одного сетевого сбоя.
    """
    handler = OrderHandler(
        AsyncMock(side_effect=httpx.ConnectError("offline")),
        {},
        api_mock(),
        SeenSales(),
    )
    registry = {}
    loop = EventLoop(0.01, registry)
    worker = asyncio.create_task(loop.worker())
    try:
        handler.update(loop._done_callback)
        await spin_until(lambda: registry.get("order") is handler)
        assert not worker.done()
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


@async_test
async def test_order_handler_restores_cache_for_invalid_sales_collection():
    """
    Что тестирует:
        Откат SeenSales при ответе с sales не в виде списка.
    Порядок действий:
        Создаёт резервную копию отметок, меняет значение и передаёт sales=None.
    Ожидаемый результат:
        Кэш возвращается к резервной копии без выброса низкоуровневой ошибки.
    Что предотвращает:
        Пропуск или дублирование заказов после некорректного ответа GGSel.
    """
    handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())
    handler._seen.add(1, "saved")
    handler._seen.backup_state()
    handler._seen.add(1, "changed")

    await handler._dispatch_safely(NS(sales=None))

    assert handler._seen.get(1) == "saved"


@async_test
async def test_chat_handler_keeps_message_responses_matched_to_their_chat():
    """
    Что тестирует:
        Сопоставление каждого ответа list_messages только с соответствующим чатом.
    Порядок действий:
        После прогрева пустым снимком передаёт снимок из двух чатов; list_messages отвечает
        каждому чату своим сообщением.
    Ожидаемый результат:
        Callback получает два события с правильными chat_id и текстами, по одному на чат.
    Что предотвращает:
        Перемешивание сообщений разных заказов и умножение callback-событий.
    """
    api = api_mock()
    texts = {1: "first", 2: "second"}
    api.api_v1.chats.list_messages.side_effect = (
        lambda id_i, newer: NS(messages=[message(id_i, texts[id_i])])
    )
    handler = ChatHandler(AsyncMock(), {}, api, SeenChats())
    delivered = []

    async def callback(result):
        delivered.append((result.chat_id, result.message))

    handler.register(callback)
    await handler._dispatch_safely(NS(items=[]))
    await handler._dispatch_safely(NS(items=[chat(id_i=1), chat(id_i=2)]))
    await spin_until(lambda: len(delivered) == 2)

    assert sorted(delivered) == [(1, "first"), (2, "second")]


def test_handlers_keep_empty_markers_as_cached_values():
    """
    Что тестирует:
        Различение отсутствующего ключа отметок и пустого маркера продажи.
    Порядок действий:
        Дважды передаёт одну продажу с пустой строкой даты.
    Ожидаемый результат:
        Первая продажа добавляется, повторная не считается новой.
    Что предотвращает:
        Бесконечную повторную доставку при допустимом пустом маркере внешней системы.
    """
    handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())
    first, repeated = [], []

    handler._collect_new_sales(NS(sales=[invoice(date="")]), first)
    handler._collect_new_sales(NS(sales=[invoice(date="")]), repeated)

    assert first == [InvoiceData.model_validate(invoice(date=""))]
    assert repeated == []


@async_test
async def test_callback_failure_is_logged_without_stopping_other_work(monkeypatch):
    """
    Что тестирует:
        Изоляцию исключения пользовательского callback в отдельной задаче.
    Порядок действий:
        Регистрирует callback, который выбрасывает RuntimeError, и запускает уведомление.
    Ожидаемый результат:
        Ошибка записывается в логгер, вызывающий код не получает исключение.
    Что предотвращает:
        Незавершённые фоновые задачи и остановку обработки остальных событий.
    """
    logger = Mock()
    monkeypatch.setattr(handler_module, "logger", logger)
    handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())

    async def broken_callback(context):
        raise RuntimeError("broken callback")

    handler.register(broken_callback, {})
    handler._notify([OrderHandlerResult(result_api=invoice())])
    await asyncio.sleep(0)

    logger.exception.assert_called_once()


def test_configuration_and_date_conditions_fail_with_project_exceptions():
    """
    Что тестирует:
        Валидацию конфигурации цикла и недопустимого условия даты.
    Порядок действий:
        Создаёт EventLoop с нулевой задержкой и Date.eq с неподдерживаемым значением.
    Ожидаемый результат:
        В обоих случаях возникает исключение проекта с понятной категорией.
    Что предотвращает:
        Поздние ошибки sleep и низкоуровневый TypeError в фильтрах подписки.
    """
    with pytest.raises(ConfigurationException) as delay_error:
        EventLoop(0, {})
    with pytest.raises(ValidationException) as date_error:
        Date.eq(None)

    assert delay_error.value.code == "INVALID_DELAY"
    assert date_error.value.code == "INVALID_DATE_CONDITION"


def test_models_accept_documented_nullable_fields_and_safe_date_comparison():
    """
    Что тестирует:
        Обработку nullable-полей API и несопоставимых дат в фильтрах.
    Порядок действий:
        Создаёт модели без nullable-полей, сравнивает timezone-aware дату с naive датой
        и datetime с date.
    Ожидаемый результат:
        Модели создаются; aware и naive даты сравниваются в локальном времени,
        а несопоставимое условие (datetime и date) возвращает False.
    Что предотвращает:
        Ошибку десериализации допустимого ответа и падение callback-фильтра на датах.
    """
    assert OrderData(content_id=1).item_id is None
    assert ProductData(id=1, name="product", price_rub=1, price_usd=1, price_eur=1).price_uah is None
    assert UniqueCodeStateData().date_check is None
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert Date.eq(aware) == aware.astimezone().replace(tzinfo=None)
    assert not (Date.lt(date(2026, 1, 1)) == datetime(2026, 1, 1))


def test_bot_and_dispatcher_reject_invalid_configuration(monkeypatch):
    """
    Что тестирует:
        Раннюю валидацию credentials, задержки и лимитов публичных точек входа.
    Порядок действий:
        Передаёт Bot и EventDispatcher пустые значения, нулевую задержку и неверный лимит.
    Ожидаемый результат:
        Для каждого случая возникает ConfigurationException с соответствующим кодом.
    Что предотвращает:
        Запуск цикла с нерабочей конфигурацией и поздние ошибки внешнего клиента.
    """
    dispatcher_factory = Mock()
    loop_factory = Mock()
    monkeypatch.setattr(bot_module, "dictConfig", Mock())

    for kwargs, code in (
            ({"api_key": "", "token": "token"}, "MISSING_API_KEY"),
            ({"api_key": "key", "token": ""}, "MISSING_TOKEN"),
            ({"api_key": "key", "token": "token", "delay": 0}, "INVALID_DELAY"),
    ):
        with pytest.raises(ConfigurationException) as caught:
            Bot(
                **kwargs,
                event_dispatcher_instance=dispatcher_factory,
                event_loop_instance=loop_factory,
                debug=True,
            )
        assert caught.value.code == code

    for api_key, token, code in (("", "token", "MISSING_API_KEY"), ("key", "", "MISSING_TOKEN")):
        with pytest.raises(ConfigurationException) as caught:
            validate_credentials(api_key, token)
        assert caught.value.code == code

    with pytest.raises(ConfigurationException) as caught:
        validate_limit("limit_async_requests", 0)
    assert caught.value.code == "INVALID_REQUEST_LIMIT"

    dispatcher = NS(subscribed={})
    loop = NS(listen=AsyncMock())
    Bot(
        "key",
        "token",
        event_dispatcher_instance=Mock(return_value=dispatcher),
        event_loop_instance=Mock(return_value=loop),
        debug=True,
    )
    bot_module.dictConfig.assert_called_once()


@async_test
async def test_exception_mapping_covers_api_statuses_and_request_failures():
    """
    Что тестирует:
        Все категории статусов и сетевых исключений в едином адаптере ошибок.
    Порядок действий:
        Запрашивает отсутствующий API, преобразует 401/403/500 и выполняет успешный и аварийный mock-запросы.
    Ожидаемый результат:
        Возвращаются исключения проекта с кодами, а успешный ответ проходит без преобразования.
    Что предотвращает:
        Утечку httpx-ошибок и неверную классификацию проблем авторизации GGSel.
    """
    with pytest.raises(InvalidStateException):
        require_api(None)

    assert api_error_from_status(401, operation="test").code == "AUTHENTICATION_ERROR"
    assert api_error_from_status(403, operation="test").code == "AUTHORIZATION_ERROR"
    assert api_error_from_status(500, operation="test").code == "GGSEL_API_ERROR"

    async def successful_request():
        return NS(status_code=200)

    async def failed_request():
        raise RuntimeError("transport failure")

    async def cancelled_request():
        raise asyncio.CancelledError

    assert await call_ggsel_api("test", successful_request()) == NS(status_code=200)
    with pytest.raises(ProjectException):
        await call_ggsel_api("test", failed_request())
    with pytest.raises(asyncio.CancelledError):
        await call_ggsel_api("test", cancelled_request())

    request = httpx.Request("GET", "https://seller.ggsel.com")
    response = httpx.Response(404, request=request)
    assert to_project_exception(
        httpx.HTTPStatusError("missing", request=request, response=response),
        operation="test",
    ).code == "NOT_FOUND"


@async_test
async def test_event_loop_cleans_up_listen_and_handles_cancelled_or_broken_work(monkeypatch):
    """
    Что тестирует:
        Очистку задач listen и устойчивость worker к отменённой update-задаче и ошибке dispatch.
    Порядок действий:
        Завершает короткий listen, отменяет долгий listen, затем передаёт worker отменённую задачу и ошибочный dispatch.
    Ожидаемый результат:
        Все фоновые задачи завершаются, Handler возвращается в реестр, worker продолжает работу и логирует ошибку.
    Что предотвращает:
        Утечки producer/worker, зависание очереди и остановку обработки после нештатной задачи.
    """
    completed_loop = EventLoop(0.01, {})
    completed_loop.worker = AsyncMock()
    completed_loop.producer = AsyncMock()
    await completed_loop.listen()

    running_loop = EventLoop(0.01, {})
    listener = asyncio.create_task(running_loop.listen())
    await asyncio.sleep(0)
    listener.cancel()
    await asyncio.gather(listener, return_exceptions=True)

    failing_loop = EventLoop(0.01, {})
    failing_loop.worker = AsyncMock(side_effect=RuntimeError("worker failed"))
    stop = asyncio.Event()

    async def waiting_producer():
        await stop.wait()

    failing_loop.producer = waiting_producer
    with pytest.raises(RuntimeError):
        await failing_loop.listen()

    logger = Mock()
    monkeypatch.setattr(event_loop_module, "logger", logger)
    registry = {}
    loop = EventLoop(0.01, registry)
    handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())
    worker = asyncio.create_task(loop.worker())
    cancelled = asyncio.create_task(asyncio.sleep(1))
    cancelled.cancel()
    await asyncio.gather(cancelled, return_exceptions=True)
    failed_dispatch = Mock(side_effect=RuntimeError("dispatch failed"))
    successful = asyncio.create_task(asyncio.sleep(0, result=NS(sales=[])))
    await successful
    try:
        await loop._result_task_queue.put((cancelled, handler.dispatch, registry))
        await loop._result_task_queue.put((successful, failed_dispatch, registry))
        await spin_until(lambda: registry.get("order") is handler and failed_dispatch.called)
        assert not worker.done()
        assert logger.warning.called
        assert logger.exception.called
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


def test_event_loop_logs_background_queue_errors_without_unhandled_tasks(monkeypatch):
    """
    Что тестирует:
        Обработку ошибок фоновой задачи передачи результата в очередь.
    Порядок действий:
        Передаёт в callback завершённые и отменённые task-подобные объекты с ошибкой exception().
    Ожидаемый результат:
        Ошибка логируется, отмена игнорируется, Handler извлекается только из связанного dispatch.
    Что предотвращает:
        Предупреждение «Task exception was never retrieved» и повторную регистрацию неподходящего объекта.
    """
    logger = Mock()
    monkeypatch.setattr(event_loop_module, "logger", logger)

    class ErrorTask:
        def cancelled(self):
            return False

        def exception(self):
            return RuntimeError("queue failed")

    class CancelledTask:
        def cancelled(self):
            return False

        def exception(self):
            raise asyncio.CancelledError

    class FinishedCancelledTask:
        def cancelled(self):
            return True

    loop = EventLoop(0.01, {})
    loop._log_background_task_error(ErrorTask())
    loop._log_background_task_error(CancelledTask())
    loop._log_background_task_error(FinishedCancelledTask())
    loop._restore_handler(Mock(), {})

    assert logger.exception.assert_called_once is not None
    logger.exception.assert_called_once()


def test_handlers_reject_invalid_records_and_chat_response_shapes(monkeypatch):
    """
    Что тестирует:
        Изоляцию неверных элементов API и отказ от обработки коллекций неверного типа.
    Порядок действий:
        Передаёт handlers повреждённый элемент, ChatHandler — items не списком.
    Ожидаемый результат:
        Неверный элемент пропускается без отметки, список неверного типа становится
        ResponseValidationException; parse_items без on_invalid по-прежнему отклоняет элемент.
    Что предотвращает:
        Падение всего цикла из-за одной повреждённой продажи или чата.
    """
    chat_logger = Mock()
    order_logger = Mock()
    monkeypatch.setattr("ggselflow.handlers.chat_handler.logger", chat_logger)
    monkeypatch.setattr("ggselflow.handlers.order_handler.logger", order_logger)
    chat_handler = ChatHandler(AsyncMock(), {}, api_mock(), SeenChats())
    order_handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())

    collected = []
    order_handler._collect_new_sales(NS(sales=[{}]), collected)
    assert collected == [] and order_handler._seen._state == {}
    with pytest.raises(ResponseValidationException):
        chat_handler._prepare_new_chat_requests(NS(items=None), set(), [])
    assert chat_handler._prepare_new_chat_requests(NS(items=[{}]), set(), []) == ([], [])
    assert chat_handler._seen._state == {}
    with pytest.raises(ResponseValidationException) as error:
        parse_items([{}], InvoiceData, list_code=ErrorCode.INVALID_SALES_RESPONSE,
                    item_code=ErrorCode.INVALID_SALE_ITEM, subject="продаж")
    assert error.value.code == ErrorCode.INVALID_SALE_ITEM


@async_test
async def test_handler_validation_and_safe_wrapper_paths(monkeypatch):
    """
    Что тестирует:
        Валидацию регистрации callback и безопасные ветви фильтра, dispatch и синхронного callback.
    Порядок действий:
        Регистрирует неверные значения, фильтр с исключением, синхронный callback и аварийный _dispatch.
    Ожидаемый результат:
        Возникают ValidationException либо ошибка только логируется с восстановлением отметок.
    Что предотвращает:
        Необработанные ошибки фоновых callback и повреждённые отметки после сбоя dispatch.
    """
    logger = Mock()
    monkeypatch.setattr(handler_module, "logger", logger)
    handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())

    with pytest.raises(ValidationException):
        handler.register(None, {})
    with pytest.raises(ValidationException):
        handler.register(AsyncMock(), [])

    broken_context = Mock()
    broken_context.contains.side_effect = ValueError("bad filter")
    handler.register(AsyncMock(), {})
    handler._notify([broken_context])
    await handler._run_callback(lambda context: None, broken_context)

    handler._seen.add(1, "saved")
    handler._seen.backup_state()
    handler._seen.add(1, "changed")
    handler._dispatch = AsyncMock(side_effect=RuntimeError("broken dispatch"))
    await handler._dispatch_safely(NS())

    assert handler._seen.get(1) == "saved"
    assert logger.exception.call_count == 3


@async_test
async def test_handler_propagates_cancellation_without_losing_its_contract():
    """
    Что тестирует:
        Прозрачную передачу отмены через update, безопасный dispatch и callback.
    Порядок действий:
        Запускает три ожидающие операции handler, отменяет их и ожидает завершения.
    Ожидаемый результат:
        Каждая операция завершается CancelledError, не преобразуясь в ошибку данных.
    Что предотвращает:
        Неправильное восстановление отметок и ложные ошибки при штатной остановке приложения.
    """
    handler = OrderHandler(AsyncMock(), {}, api_mock(), SeenSales())
    blocker = asyncio.Event()

    async def wait_forever(*args, **kwargs):
        await blocker.wait()

    handler._func_api.side_effect = wait_forever
    update_task = asyncio.create_task(handler._update())
    await asyncio.sleep(0)
    update_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await update_task

    handler._dispatch = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await handler._dispatch_safely(NS())

    callback_task = asyncio.create_task(handler._run_callback(wait_forever, NS()))
    await asyncio.sleep(0)
    callback_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await callback_task


@async_test
async def test_model_binding_validation_and_filters_handle_cycles_and_invalid_input():
    """
    Что тестирует:
        Рекурсивную привязку API, ошибку загрузки контекста, валидацию answer и обход циклических данных в фильтре.
    Порядок действий:
        Привязывает контейнер с вложенной моделью, запрашивает невалидный order_ctx, отправляет нестроковое сообщение и добавляет цикл в options.
    Ожидаемый результат:
        Вложенная модель получает API, ошибки становятся доменными, цикл завершается без RecursionError.
    Что предотвращает:
        Переключение API во вложенных результатах, утечку Pydantic-ошибок и зависание фильтра на циклических данных.
    """
    class CollectionData(BaseSchema):
        items: list[ProductData | str]

    api = api_mock()
    child = ProductData(id=1, name="product", price_rub=1, price_usd=1, price_eur=1)
    second_child = ProductData(id=2, name="second product", price_rub=1, price_usd=1, price_eur=1)
    collection = CollectionData(items=[child, second_child, "ignored"])
    collection.bind_api(api)
    collection._bind_api(api, {id(collection)})
    assert child.api is api
    assert second_child.api is api

    result = OrderHandlerResult(result_api=invoice())
    result.bind_api(api)
    api.api_v1.orders.order_info.return_value = NS(content={})
    with pytest.raises(ResponseValidationException):
        await result.order_ctx

    message_result = MessageHandlerResult(chat=chat(), result_api=message())
    message_result.bind_api(api)
    with pytest.raises(ValidationException):
        await message_result.answer(1)

    model = OrderData(content_id=1)
    cycle = {}
    cycle["self"] = cycle
    model.options.append(cycle)
    assert not model.contains(unknown="value")


def test_date_conditions_cover_all_comparisons_and_invalid_event_values():
    """
    Что тестирует:
        Все публичные сравнения Date и безопасный отказ для пустой или неверной даты события.
    Порядок действий:
        Сравнивает одну дату через eq, ne, lt, le, gt и ge, затем передаёт None и нераспознаваемую строку.
    Ожидаемый результат:
        Корректные сравнения возвращают True, неверные значения возвращают False.
    Что предотвращает:
        Падение фильтра callback из-за единичной испорченной даты в ответе API.
    """
    value = "2026-01-02 00:00:00"

    assert Date.eq(value) == value
    assert Date.ne(value) == "2026-01-03 00:00:00"
    assert Date.lt(value) == "2026-01-01 00:00:00"
    assert Date.le(value) == value
    assert Date.gt(value) == "2026-01-03 00:00:00"
    assert Date.ge(value) == value
    assert not (Date.eq(value) == None)
    assert not (Date.eq(value) == "not a date")


@async_test
async def test_lazy_context_retries_after_failed_load_and_reuses_loaded_order():
    """
    Что тестирует:
        Отсутствие кэширования неудачной загрузки ленивого контекста.
    Порядок действий:
        Первый order_info падает с ConnectError, второй возвращает заказ; затем запрашивается
        unique_code_ctx, которому нужен тот же заказ.
    Ожидаемый результат:
        Первое обращение получает ExternalServiceException, второе загружает заказ,
        а unique_code_ctx использует уже загруженный заказ без третьего order_info.
    Что предотвращает:
        «Отравление» контекста временным сетевым сбоем (callback навсегда получал бы ошибку
        для этого события) и лишние запросы заказа при последовательных обращениях к контекстам.
    """
    api = api_mock()
    api.api_v1.orders.order_info.side_effect = [
        httpx.ConnectError("offline"),
        NS(content={"content_id": 7, "name": "code"}),
    ]
    api.api_v1.orders.check_unique_code.return_value = NS(content={"inv": 1})
    result = OrderHandlerResult(result_api=invoice())
    result.bind_api(api)

    with pytest.raises(ExternalServiceException):
        await result.order_ctx
    order = await result.order_ctx
    code = await result.unique_code_ctx

    assert order.name == "code"
    assert code.inv == 1
    assert api.api_v1.orders.order_info.await_count == 2
    api.api_v1.orders.check_unique_code.assert_awaited_once_with(unique_code="code")
