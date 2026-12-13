"""Регрессии аудита. Реальный клиент используется только поверх MockTransport."""
import asyncio
import logging
import re
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from ggsel_py import ApiLimiter
from ggsel_py.schemas.general_objects import UndetectedObject
from ggsel_py.schemas.v1.error_response_object import ErrorResponseObject

import ggselflow.event_dispatcher as dispatcher
from ggselflow import Bot, F
from ggselflow.api import calls
from ggselflow.api.contexts import ContextCache, ContextName
from ggselflow.api.facade import GGSel
from ggselflow.api.pagination import paginate
from ggselflow.bot import _shared_limits
from ggselflow.enums import Operation
from ggselflow.exceptions import (
    AuthenticationException,
    ConfigurationException,
    ErrorCode,
    ExternalServiceException,
    ProjectException,
    ResponseValidationException,
    ValidationException,
)
from ggselflow.filters.contains import contains
from ggselflow.filters.field import as_filter
from ggselflow.handlers.chat_handler import ChatHandler
from ggselflow.handlers.order_handler import OrderHandler
from ggselflow.handlers.seen_events import SeenChats, SeenSales
from ggselflow.logger.loggers import redact
from ggselflow.models import OrderHandlerResult
from ggselflow.models.api import Page
from ggselflow.models.base import BaseSchema
from ggselflow.models.handler.contexts import ORDER_CONTEXT
from tests.helpers import async_test, chat, invoice, message, snapshots, spin_until

# Сохраняем несвязанный метод до установки fixture isolate. Он привязывается только к клиенту без сети.
_httpx_request = httpx.AsyncClient.request


def test_filter_and_binding_on_deep_cyclic_containers(api):
    """Проверяет ранний выход, глубину, циклы, regex и привязку модели внутри словаря."""
    class Envelope(BaseSchema):
        payload: dict

    leaf = BaseSchema()
    data = {"nested": (leaf,), "value": "ok"}
    for _ in range(2500):
        data = {"items": [data]}
    model = Envelope(payload=data)
    model.payload["self"] = model
    model.bind_api(api)
    assert leaf.api is api
    assert model.contains(match_all=True, value="ok", items={1}) is False
    assert model.contains(value="ok", missing=3)
    assert not contains({"x": "text"}, x=re.compile(b"text"))
    with pytest.raises(ValidationException):
        F.x.regex(re.compile(b"text"))
    assert F.x.in_([([], )])({"x": ([], )})
    with pytest.raises(ValidationException):
        as_filter(lambda _: asyncio.sleep(0))(None)
    assert contains({"x": 1, "deep": data}, x=1, deep={1})


def test_api_responses_and_redaction(caplog, api):
    """Статусы, отказ входа, пропавшее подтверждение и защита данных в логах лимитера и подписок."""
    with pytest.raises(AuthenticationException):
        calls.ensure_successful_api_response(ErrorResponseObject(1, "hidden"), operation=Operation.API_LOGIN)
    for response in (None, {}, False, NS(status_code=202), UndetectedObject(data={})):
        with pytest.raises(ResponseValidationException):
            calls.ensure_successful_api_response(response, operation=Operation.CREATE_MESSAGE)
    for response in ({"retval": 1}, NS(status_code=302), UndetectedObject(data={"success": False})):
        with pytest.raises(ExternalServiceException):
            calls.ensure_successful_api_response(response, operation=Operation.CREATE_MESSAGE)
    caplog.set_level(logging.DEBUG)
    logging.getLogger("ggsel_py.api.client").warning("GET purchases/unique-code/%s", "sensitive")
    handler = OrderHandler(AsyncMock(), {}, api, SeenSales())
    handler.register(AsyncMock(), F.email == "sensitive")
    handler._collect_new_sales(NS(sales=[{"invoice_id": "sensitive"}]), [])
    assert "sensitive" not in caplog.text
    assert "sensitive" not in redact("Authorization: Bearer sensitive ?email=sensitive&token=sensitive")


@async_test
async def test_invalid_messages_duplicates_and_windows(api, caplog):
    """Повреждённые контейнеры не подтверждают чат. Дубли не порождают запросов или уведомлений."""
    handler = ChatHandler(AsyncMock(), {}, api, SeenChats(), receive_unread_on_start=True)
    callback = AsyncMock()
    handler.register(callback)
    request = api.api_v1.chats.list_messages
    first = dict(chat(), cnt_new=2)
    snapshot = NS(items=[first, chat(last_message="older")], cnt_pages=2)
    for container in ({}, "", (), None, [], [message(), {}]):
        request.return_value = NS(messages=container)
        await handler._dispatch_safely(snapshot)
        assert not handler._seen.has_key(1)
    request.return_value = NS(messages=[message(2), message(1), message(2)])
    await handler._dispatch_safely(snapshot)
    await handler._dispatch_safely(snapshot)
    await handler._dispatch_safely(NS(items=[]))
    request.return_value = NS(messages=[message(2)])
    await handler._dispatch_safely(snapshot)
    request.return_value = NS(messages=[message(2), message(3)])
    await handler._dispatch_safely(NS(items=[dict(first, cnt_new=3)]))
    await asyncio.sleep(0)
    assert [call.args[0].result_api.id for call in callback.await_args_list] == [1, 2, 3]
    assert request.await_count == 9
    assert "INCOMPLETE_CHAT_WINDOW" in caplog.text and "INCOMPLETE_MESSAGE_WINDOW" in caplog.text

    orders = OrderHandler(AsyncMock(), {"top": 2}, api, SeenSales())
    received = AsyncMock()
    orders.register(received)
    await orders._dispatch_safely(NS(sales=[invoice()]))
    await orders._dispatch_safely(NS(sales=[invoice(2), invoice(2, "other")]))
    await asyncio.sleep(0)
    received.assert_awaited_once()
    assert "INCOMPLETE_SALES_WINDOW" in caplog.text


@async_test
async def test_failed_chat_drains_sibling_before_release(api):
    """Отмена дочернего запроса не оставляет соседний запрос после отката итерации."""
    finished = asyncio.Event()
    started = asyncio.Event()

    async def request(id_i, newer):
        if id_i == 1:
            await started.wait()
            raise asyncio.CancelledError
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    handler = ChatHandler(AsyncMock(), {}, api, SeenChats())
    api.api_v1.chats.list_messages.side_effect = request
    before = asyncio.all_tasks()
    with pytest.raises(asyncio.CancelledError):
        await handler._dispatch_safely(NS(items=[chat(1), chat(2)]))
    assert finished.is_set() and not handler._seen.snapshot()
    assert asyncio.all_tasks() == before


@async_test
async def test_context_invalidated_during_load_and_queued_waiter(api):
    """Старый ответ виден своему читателю, новый запрос не ждёт старый и сохраняет приоритет."""
    cache = ContextCache()
    result = OrderHandlerResult(result_api=invoice())
    result.bind(api, cache)
    release = asyncio.Event()
    orders = api.api_v1.orders

    async def load(invoice_id):
        if orders.order_info.await_count == 1:
            await release.wait()
            return NS(content={"content_id": 1})
        return {"content": {"content_id": 2}}

    orders.order_info.side_effect = load
    first = asyncio.create_task(result.order_ctx)
    await spin_until(lambda: orders.order_info.await_count == 1)
    queued = asyncio.create_task(result.order_ctx)
    await asyncio.sleep(0)
    result.invalidate("order")
    release.set()
    assert (await first).content_id == 1
    assert (await queued).content_id == 2
    assert (await result.order_ctx).content_id == 2
    assert orders.order_info.await_count == 2
    cache.invalidate(key=3)
    assert len(cache) == 1
    result.invalidate("order")
    release.clear()
    orders.order_info.reset_mock()
    pending = asyncio.create_task(cache.get(ORDER_CONTEXT, api, 1))
    await spin_until(lambda: orders.order_info.await_count == 1)
    cache.invalidate()
    release.set()
    await pending
    assert not cache.keys()


@async_test
async def test_unique_code_cannot_confirm_another_order(api):
    """Отказ, пустой, чужой и непонятный ответ не закрепляются за событием."""
    result = OrderHandlerResult(result_api=invoice())
    cache = ContextCache()
    result.bind(api, cache)
    orders = api.api_v1.orders
    orders.order_info.return_value = NS(content={"content_id": 7, "name": " CODE "})
    orders.check_unique_code.side_effect = [
        NS(), UndetectedObject(data={}), NS(content={"inv": 1, "retval": 2}), NS(inv=2), NS(inv=1),
    ]
    for _ in range(4):
        with pytest.raises(ResponseValidationException):
            await result.unique_code_ctx
        assert (ContextName.UNIQUE_CODE, "CODE") not in cache.keys()
    assert (await result.unique_code_ctx).inv == 1
    for code in ("..", "x/y", "x?y", "x%23", "x\ny"):
        with pytest.raises(ValidationException):
            await result.check_unique_code(code)
    assert orders.check_unique_code.await_count == 5


@async_test
async def test_stale_mismatched_code_cannot_remove_a_fresh_one(api):
    """Запоздалый ответ со старым ID не сбрасывает новую запись того же кода."""
    cache = ContextCache()
    result = OrderHandlerResult(result_api=invoice())
    result.bind(api, cache)
    release = asyncio.Event()
    orders = api.api_v1.orders
    orders.order_info.return_value = NS(content={"content_id": 7, "name": "CODE"})

    async def check(unique_code):
        if orders.check_unique_code.await_count == 1:
            await release.wait()
            return NS(inv=2)
        return NS(inv=1)

    orders.check_unique_code.side_effect = check
    first = asyncio.create_task(result.unique_code_ctx)
    await spin_until(lambda: orders.check_unique_code.await_count == 1)
    result.invalidate("unique_code")
    current = await result.unique_code_ctx
    release.set()
    with pytest.raises(ResponseValidationException):
        await first
    assert await result.unique_code_ctx is current
    assert (ContextName.UNIQUE_CODE, "CODE") in cache.keys()


@async_test
async def test_pagination_rejects_repeated_pages_and_crosses_filtered_page():
    """Пустая после фильтрации страница с известным продолжением не теряет следующую страницу."""
    fetch = AsyncMock(side_effect=[Page([], 1, 2, has_next=True), Page([2], 2)])
    assert [item async for item in paginate(fetch)] == [2]
    repeated = AsyncMock(return_value=Page([1], 1, 2, has_next=True))
    with pytest.raises(ResponseValidationException):
        [item async for item in paginate(repeated)]
    assert repeated.await_count == 2


@async_test
async def test_deadlines_and_invalid_timeouts_before_writes(api, monkeypatch):
    """Проверяет зависший запрос и валидацию сроков до архивации на моках."""
    facade = GGSel(api)
    for target in (facade.stock(1), facade.options(1)):
        with pytest.raises(ValidationException):
            await target.archive_all(timeout=float("nan"))
    with pytest.raises(ValidationException):
        await facade.options(1).archive_all_variants(2, timeout=-1)
    monkeypatch.setattr(facade.jobs, "get", lambda _: asyncio.sleep(10))
    with pytest.raises(ExternalServiceException) as error:
        await facade.jobs.wait("job", timeout=0.01)
    assert error.value.code == ErrorCode.ASYNC_JOB_TIMEOUT
    monkeypatch.setattr(calls, "API_REQUEST_TIMEOUT", 0.01)
    with pytest.raises(ExternalServiceException) as error:
        await calls.call_ggsel_api(Operation.LAST_SALES, asyncio.sleep(10))
    assert isinstance(error.value.cause, TimeoutError)


@async_test
async def test_strict_delivery_reports_callback_or_update(api, monkeypatch):
    """Строгий запуск поднимает ошибку callback и сбой создания запроса. Повторов записи нет."""
    monkeypatch.setattr(dispatcher, "GgselApiMaster", Mock(return_value=api))
    monkeypatch.setattr(dispatcher, "AsyncGClient", Mock())
    api.api_v1.orders.last_sales.side_effect = snapshots(NS(sales=[]), NS(sales=[invoice()]))
    bot = Bot("key", "token", delay=0.005)
    callback = AsyncMock(side_effect=RuntimeError("failed"))
    bot.subscribe.order()(callback)
    with pytest.raises(ProjectException) as caught:
        await bot.run(raise_on_error=True)
    assert caught.value.context["operation"] == Operation.CALLBACK
    callback.assert_awaited_once()
    bot.subscribe._order_handler._func_api = Mock(side_effect=OSError("offline"))
    with pytest.raises(ExternalServiceException):
        await bot.run(raise_on_error=True)


@async_test
async def test_stop_releases_poll_and_queue_before_restart(api):
    """Прерывает незавершённый update и выгружает результат после остановки worker."""
    from ggselflow.event_loop import EventLoop

    handler = OrderHandler(lambda: asyncio.sleep(10), {}, api, SeenSales())
    registry = {"order": handler}
    loop = EventLoop(0.01, registry)
    running = asyncio.create_task(loop.listen())
    await spin_until(lambda: handler.is_running)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert registry == {"order": handler} and not handler.is_running
    assert not handler._background_tasks and not loop._background_tasks
    loop._result_task_queue.put_nowait((None, None, {}))
    loop._background_tasks.add(asyncio.create_task(asyncio.sleep(10)))
    await loop._stop_polling()
    await loop._result_task_queue.join()
    assert loop._result_task_queue.empty()


@async_test
async def test_login_http_400_and_v2_independent_auth(api):
    """Отказ apilogin даёт AuthenticationException. Чтение V2 не запускает V1."""
    manager = Mock(ensure=AsyncMock())
    api._ggselflow_token_manager = manager
    await calls.call_ggsel_api(Operation.LIST_OFFERS, asyncio.sleep(0, NS()), api=api)
    manager.ensure.assert_not_awaited()
    error = calls.api_error_from_status(400, operation=Operation.HTTP_REQUEST)
    with pytest.raises(AuthenticationException):
        await calls.call_ggsel_api(Operation.API_LOGIN, AsyncMock(side_effect=error)())


@async_test
@pytest.mark.filterwarnings("ignore:Use 'content=:DeprecationWarning")
async def test_real_transport_limits_retries_status_and_token(monkeypatch):
    """Настоящие маршруты ggsel_py с изолированным MockTransport. Контролирует интервалы и 503."""
    ApiLimiter.configure(3, 100)
    before = getattr(ApiLimiter, "_cooldown", None)
    if before is not None:
        ApiLimiter._rate.decrease()
    with _shared_limits(3, 100):
        bot = Bot("key", "token")
        with _shared_limits(3, 100):
            if before is not None:
                assert ApiLimiter._rate.rate == 50 and ApiLimiter._cooldown is before
        with pytest.raises(ConfigurationException):
            with _shared_limits(2, 50):
                pytest.fail("лимитер заменён")
        seen = []
        statuses = iter([429, 200, 401, 503, 200])

        def handle(request):
            seen.append((request.method, request.url.path, dict(request.url.params)))
            status = next(statuses)
            if status == 401:
                return httpx.Response(status, json={"errors": [{"code": "INVALID_TOKEN"}]})
            if status == 503:
                return httpx.Response(status, text="unavailable")
            if request.method == "POST":
                return httpx.Response(status)
            return httpx.Response(status, json={"messages": []}, headers={"Retry-After": "0"})

        pool = bot.subscribe.api.client._httpx_client
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle), event_hooks=pool.event_hooks) as fake:
            monkeypatch.setattr(fake, "request", _httpx_request.__get__(fake))
            monkeypatch.setattr(bot.subscribe.api.client_legacy, "_httpx_client", fake)
            assert await bot.ggsel.chats.messages(1) == []
            with pytest.raises(AuthenticationException) as denied:
                await bot.ggsel.chats.messages(2)
            assert denied.value.context["operation"] == Operation.LIST_MESSAGES
            assert denied.value.context["error_codes"] == "INVALID_TOKEN"
            with pytest.raises(ExternalServiceException):
                await bot.ggsel.chats.send(1, "mock")
            assert await bot.ggsel.chats.send(1, "mock") is None
        await pool.aclose()
        assert len(seen) == 5 and seen[0] == seen[1]
        assert seen[0][2]["id_i"] == "1" and seen[0][2]["token"] == "token"
        assert seen[-1][:2] == ("POST", "/api_sellers/api/debates/v2")
        await dispatcher._check_http_status(httpx.Response(503, request=httpx.Request("GET", "https://example.test")))
        monkeypatch.setattr(dispatcher, "_last_request_at", dispatcher.monotonic())
        await dispatcher._pace_request(httpx.Request("GET", "https://example.test"))
    ApiLimiter.configure()


@async_test
async def test_legacy_client_uses_its_own_limiter(monkeypatch):
    """Проверяет интерфейс транспорта из коммита ggsel_py до появления AdaptiveRate."""
    def configure(concurrency, rps):
        ApiLimiter._limiter = NS(max_rate=rps)

    monkeypatch.delattr(ApiLimiter, "_rate", raising=False)
    monkeypatch.delattr(ApiLimiter, "_cooldown", raising=False)
    monkeypatch.setattr(ApiLimiter, "_limiter", None, raising=False)
    monkeypatch.setattr(ApiLimiter, "configure", configure)
    monkeypatch.setattr(dispatcher, "_legacy_resume_at", 0)
    monkeypatch.setattr(dispatcher, "_last_request_at", 0)
    request = httpx.Request("GET", "https://example.test")
    with _shared_limits(3, 10):
        await dispatcher._pace_request(request)
        await dispatcher._check_http_status(httpx.Response(429, request=request, headers={"Retry-After": "3"}))
        assert dispatcher._legacy_resume_at > dispatcher.monotonic() + 2


@async_test
async def test_bad_startup_chat_does_not_suppress_new_chats(api):
    """Постоянно неполный первый чат не мешает доставлять новые события соседнего чата."""
    handler = ChatHandler(AsyncMock(), {}, api, SeenChats())
    received = AsyncMock()
    handler.register(received)
    broken = dict(chat(1), cnt_new=1)
    empty = NS(messages=[])
    api.api_v1.chats.list_messages.side_effect = [
        empty, empty, NS(messages=[message(1)]), empty, NS(messages=[message(1), message(2)]),
    ]
    await handler._dispatch_safely(NS(items=[broken]))
    for count in (1, 2):
        await handler._dispatch_safely(NS(items=[broken, dict(chat(2), cnt_new=count)]))
    await asyncio.sleep(0)
    assert not handler.is_warmed_up
    assert [call.args[0].result_api.id for call in received.await_args_list] == [1, 2]
