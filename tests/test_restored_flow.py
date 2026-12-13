import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
import re

import pytest

import ggselflow.globals as gg_globals
import ggselflow.bot as bot_module
import ggselflow.event_dispatcher as dispatcher_module
from ggselflow import Bot
from ggselflow.event_loop import EventLoop
from ggselflow.handlers.seen_events import SeenChats, SeenSales
from ggselflow.handlers.chat_handler import ChatHandler
from ggselflow.handlers.order_handler import OrderHandler
from ggselflow.models import MessageHandlerResult, OrderHandlerResult
from ggselflow.models.base import BaseSchema
from ggselflow.models.api import OrderData
from ggselflow.filters import Date
from tests.helpers import async_test, api_mock, chat, invoice, message, spin_until


@pytest.fixture
def chat_handler(api):
    return ChatHandler(AsyncMock(), {}, api, SeenChats())


@pytest.fixture
def order_handler(api):
    return OrderHandler(AsyncMock(), {}, api, SeenSales())


@async_test
async def test_shared_iteration_helpers_preserve_warmup_and_seen_events(order_handler):
    """
    Что тестирует:
        Общий финал успешной итерации Handler.
    Порядок действий:
        Изменяет отметки, завершает итерацию, затем повторяет её без инкремента.
    Ожидаемый результат:
        Кэш резервируется, счётчик сохраняет ожидаемое значение, ненулевой счётчик означает прогрев.
    Что предотвращает:
        Расхождение правил прогрева и резервирования отметок между ChatHandler и OrderHandler.
    """
    order_handler._seen.add(1, "first")
    order_handler._finish_iteration()
    assert order_handler.is_warmed_up
    assert order_handler._seen.state_and_backup_equals()

    order_handler._seen.add(1, "second")
    order_handler._finish_iteration(increment=0)
    assert order_handler._success_iteration == 1
    assert order_handler._seen.state_and_backup_equals()

    order_handler._success_iteration = -1
    assert order_handler.is_warmed_up


def test_shared_attribute_error_recovery_uses_supplied_logger(order_handler):
    """
    Что тестирует:
        Общий откат отметок при AttributeError.
    Порядок действий:
        Создаёт резервную копию, меняет отметки и передаёт ошибку с mock-логгером.
    Ожидаемый результат:
        Логгер вызывается, а отметки возвращаются к резервной копии.
    Что предотвращает:
        Потерю состояния после ошибки разбора API-ответа и смену логгера конкретного обработчика.
    """
    order_handler._seen.add(1, "first")
    order_handler._seen.backup_state()
    order_handler._seen.add(1, "second")
    logger = Mock()
    error = AttributeError("missing")
    order_handler._recover_after_attribute_error(error, logger)
    logger.exception.assert_called_once()
    assert order_handler._seen.get(1) == "first"


@pytest.mark.parametrize("seen_type", [SeenChats, SeenSales])
def test_original_seen_events_backup_and_recovery(seen_type):
    """
    Что тестирует:
        Базовый lifecycle SeenEvents для отметок чатов и продаж.
    Порядок действий:
        Сохраняет состояние, меняет его, восстанавливает и удаляет ключи.
    Ожидаемый результат:
        Восстановление возвращает сохранённые значения, удаление отсутствующего ключа безопасно.
    Что предотвращает:
        Непредсказуемую дедупликацию после ошибки обработчика.
    """
    seen = seen_type()
    key = 1 if seen_type is SeenChats else "key"
    other_key = 2 if seen_type is SeenChats else "other"
    seen.add(key, "before")
    seen.backup_state()
    seen.add(key, "after")
    seen.add(other_key, "new")
    assert not seen.state_and_backup_equals()
    seen.recover()
    assert seen.get(key) == "before"
    assert seen.get("other") is None
    assert seen.state_and_backup_equals()
    seen.delete_keys([key, "absent"])
    assert seen.get(key) is None


@async_test
async def test_callbacks_are_started_concurrently(order_handler):
    """
    Что тестирует:
        Исходный неблокирующий запуск пользовательских callback-функций.
    Порядок действий:
        Регистрирует ожидающую callback-функцию и передаёт ей два контекста.
    Ожидаемый результат:
        Обе callback-функции начаты до снятия общей блокировки.
    Что предотвращает:
        Случайную замену create_task на последовательное ожидание реакций.
    """
    started = []
    release = asyncio.Event()
    finished = []
    async def callback(ctx):
        started.append(ctx.chat_id)
        await release.wait()
        finished.append(ctx.chat_id)
    order_handler.register(callback, {})
    contexts = [OrderHandlerResult(result_api=invoice(i)) for i in (1, 2)]
    assert order_handler._notify(contexts) is None
    await spin_until(lambda: len(started) == 2)
    assert finished == []
    release.set()
    await spin_until(lambda: len(finished) == 2)


@async_test
async def test_callback_filters_use_original_contains(order_handler):
    """
    Что тестирует:
        Применение параметров подписки перед запуском callback-функции.
    Порядок действий:
        Регистрирует фильтр invoice_id и передаёт два заказа.
    Ожидаемый результат:
        Callback получает только совпавший заказ.
    Что предотвращает:
        Доставку нерелевантных событий подписчику.
    """
    callback = AsyncMock()
    order_handler.register(callback, {"invoice_id": 2})
    order_handler._notify([OrderHandlerResult(result_api=invoice(i)) for i in (1, 2)])
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2


@async_test
async def test_update_and_dispatch_use_original_callbacks(order_handler):
    """
    Что тестирует:
        Связку Handler.update, callback завершения и Handler.dispatch.
    Порядок действий:
        Завершает mock-запрос, передаёт его результат в dispatch и ждёт callback задачи.
    Ожидаемый результат:
        Обработчик возвращается в общий реестр.
    Что предотвращает:
        Остановку опроса события после одной успешной итерации.
    """
    order_handler._func_api.return_value = NS(sales=[])
    completed = asyncio.Event()
    registry = {}
    def on_update(task, dispatch_func):
        assert dispatch_func(task.result(), registry) is None
        completed.set()
    assert order_handler.update(on_update) is None
    await completed.wait()
    await spin_until(lambda: "order" in registry)
    assert registry["order"] is order_handler


@async_test
async def test_producer_removes_handler_until_dispatch_returns_it():
    """
    Что тестирует:
        Исходное исключение handler из реестра producer-ом на время выполнения.
    Порядок действий:
        Запускает producer с mock-обработчиком и ждёт вызова update.
    Ожидаемый результат:
        Handler удалён из реестра и update получил callback EventLoop.
    Что предотвращает:
        Параллельный повторный опрос одного события.
    """
    handler = Mock(is_running=False)
    registry = {"order": handler}
    loop = EventLoop(0.01, registry)
    producer = asyncio.create_task(loop.producer())
    try:
        await spin_until(lambda: handler.update.called)
        assert registry == {}
        handler.update.assert_called_once_with(loop._done_callback)
    finally:
        producer.cancel()
        await asyncio.gather(producer, return_exceptions=True)


@async_test
async def test_worker_passes_api_result_and_original_registry():
    """
    Что тестирует:
        Передачу результата API и исходного реестра из worker в dispatch.
    Порядок действий:
        Помещает завершённую задачу в очередь EventLoop и запускает worker.
    Ожидаемый результат:
        Dispatch вызван с task.result() и тем же словарём реестра.
    Что предотвращает:
        Потерю результата запроса или возврат handler в копию реестра.
    """
    registry = {}
    loop = EventLoop(0.01, registry)
    result = NS(sales=[])
    task = asyncio.create_task(asyncio.sleep(0, result=result))
    await task
    dispatch = Mock()
    loop._done_callback(task, dispatch)
    worker = asyncio.create_task(loop.worker())
    try:
        await spin_until(lambda: dispatch.called)
        dispatch.assert_called_once_with(result, registry)
        await loop._result_task_queue.join()
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


@async_test
async def test_api_is_resolved_from_global_at_access_time(api, monkeypatch):
    """
    Что тестирует:
        Исходное получение API через глобальный контекст при обращении к модели.
    Порядок действий:
        Создаёт контекст при первом API, затем заменяет глобальный API и вызывает answer.
    Ожидаемый результат:
        Ответ отправляется через второй API.
    Что предотвращает:
        Незаметное изменение текущего контракта моделей с глобальным API.
    """
    monkeypatch.setattr(gg_globals, "ggsel_api", api)
    result = MessageHandlerResult(chat=chat(), result_api=message())
    other = api_mock()
    monkeypatch.setattr(gg_globals, "ggsel_api", other)
    assert result.api is other
    await result.answer("")
    other.api_v1.chats.create_message_without_file.assert_awaited_once_with(1, "")
    api.api_v1.chats.create_message_without_file.assert_not_awaited()


@pytest.mark.parametrize("wrap", [lambda x: x, lambda x: NS(content=x), lambda x: NS(**x)])
@async_test
async def test_original_context_response_adaptation(api, monkeypatch, wrap):
    """
    Что тестирует:
        Преобразование ответа OrderContext в OrderData и его ленивый кэш.
    Порядок действий:
        Возвращает ответ как словарь, объект с content или объект с атрибутами; дважды запрашивает order_ctx.
    Ожидаемый результат:
        Получается OrderData, а API запрашивается один раз.
    Что предотвращает:
        Поломку совместимости с разными формами ответов ggsel_py и повторные запросы контекста.
    """
    monkeypatch.setattr(gg_globals, "ggsel_api", api)
    result = OrderHandlerResult(result_api=invoice())
    api.api_v1.orders.order_info.return_value = wrap({"item_id": 7, "content_id": 8, "name": "old-code"})
    order = await result.order_ctx
    assert order.item_id == 7
    assert await result.order_ctx is order
    assert await result.invoice_ctx is result.result_api
    api.api_v1.orders.order_info.assert_awaited_once_with(invoice_id=1)


@async_test
async def test_unique_code_uses_original_api_for_same_order(api, monkeypatch):
    """
    Что тестирует:
        Исходную цепочку загрузки заказа и уникального кода.
    Порядок действий:
        Возвращает заказ с кодом, затем ответ проверки кода и дважды запрашивает unique_code_ctx.
    Ожидаемый результат:
        Проверка получает код заказа, результат кэшируется в контексте.
    Что предотвращает:
        Изменение исходных параметров API или повторный запрос при повторном доступе.
    """
    monkeypatch.setattr(gg_globals, "ggsel_api", api)
    result = MessageHandlerResult(chat=chat(), result_api=message())
    api.api_v1.orders.order_info.return_value = NS(content={"item_id": 7, "content_id": 8, "name": "old-code"})
    api.api_v1.orders.check_unique_code.return_value = NS(inv=result.chat_id, name_invoice="old-code")
    code = await result.unique_code_ctx
    assert code.inv == result.chat_id
    assert await result.unique_code_ctx is code
    assert await result.message_ctx is result.result_api
    api.api_v1.orders.check_unique_code.assert_awaited_once_with(unique_code="old-code")


def test_original_model_configuration_and_filters():
    """
    Что тестирует:
        Базовую конфигурацию Pydantic-модели и прежние правила contains/Date.
    Порядок действий:
        Создаёт OrderData с вложенным полем и применяет regex, AND-фильтр и условие даты.
    Ожидаемый результат:
        Совпадения находятся по вложенным данным, несовпадение возвращает False.
    Что предотвращает:
        Незаметное изменение публичных условий подписки.
    """
    assert BaseSchema.model_config == {"extra": "ignore", "populate_by_name": True, "validate_by_alias": True, "validate_by_name": True}
    model = OrderData(item_id=7, content_id=8, options=[{"name": "hello"}])
    assert model.contains(name=re.compile("ell"))
    assert model.contains(match_all=True, item_id=[7, 8], content_id=8)
    assert not model.contains(item_id=9)
    assert Date.eq("2026-01-01 00:00:00") == "2026-01-01 00:00:00"


@async_test
async def test_original_dispatcher_requests_and_bot_run(api, monkeypatch):
    """
    Что тестирует:
        Исходную инициализацию dispatcher, подписки и повторный запуск Bot.
    Порядок действий:
        Подменяет API-клиент и loop, регистрирует message/order, дважды вызывает run.
    Ожидаемый результат:
        Применяются исходные параметры API, оба обработчика подписаны, loop запускается дважды.
    Что предотвращает:
        Возврат отменённых ограничений запуска и изменение конфигурации запросов.
    """
    client = Mock(__aexit__=AsyncMock())
    monkeypatch.setattr(dispatcher_module, "AsyncGClient", Mock(return_value=client))
    monkeypatch.setattr(dispatcher_module, "GgselApiMaster", Mock(return_value=api))
    configure = Mock()
    monkeypatch.setattr(bot_module.ApiLimiter, "configure", configure)
    loop = NS(listen=AsyncMock())
    loop_factory = Mock(return_value=loop)
    bot = Bot("key", "token", event_loop_instance=loop_factory)
    cb = AsyncMock()
    assert bot.subscribe.message()(cb) is cb
    assert bot.subscribe.order()(cb) is cb
    assert set(bot.subscribe.subscribed) == {"chats", "order"}
    loop_factory.assert_called_once_with(4.0, bot.subscribe.subscribed)
    assert bot.subscribe._chat_handler._args_api_func == {"filter_new": True}
    assert bot.subscribe._order_handler._args_api_func == {"top": 25}
    await bot.run(limit_async_requests=2, limit_requests_per_second=3)
    await bot.run(limit_async_requests=2, limit_requests_per_second=3)
    assert loop.listen.await_count == 2
    configure.assert_called_with(2, 3)
    client.__aexit__.assert_not_called()
