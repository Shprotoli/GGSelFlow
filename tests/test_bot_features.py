"""
Встраивание новых возможностей в Bot: данные доступа V1, bot.ggsel, bot.events, @bot.every
и глобальные ``ggselflow.ggsel`` / ``ggselflow.events``.
"""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

import ggselflow
import ggselflow.bot as bot_module
from ggselflow import Bot
from ggselflow.api.auth import TokenManager, token_manager_of
from ggselflow.api.facade import GGSel
from ggselflow.event_dispatcher import EventDispatcher
from ggselflow.exceptions import ConfigurationException, ErrorCode, InvalidStateException
from ggselflow.models.api import Page
from ggselflow.settings import validate_credentials
from ggselflow.signals import EventRegistry
from tests.helpers import async_test


def test_validate_credentials_accepts_token_or_seller_secret():
    """
    Что тестирует:
        Проверку данных доступа V1.
    Порядок действий:
        Передаёт токен; seller_id + api_secret без токена; неполные и неверные пары.
    Ожидаемый результат:
        Токен или полная пара принимаются; иначе ConfigurationException с кодом
        MISSING_TOKEN или MISSING_SELLER_CREDENTIALS.
    Что предотвращает:
        Запуск Bot, который не сможет получить токен V1.
    """
    validate_credentials("key", "token")
    validate_credentials("key", "token", seller_id=1)
    validate_credentials("key", "", seller_id=1, api_secret="secret")

    for kwargs, code in (
            ({"token": ""}, ErrorCode.MISSING_TOKEN),
            ({"token": "", "seller_id": 1}, ErrorCode.MISSING_TOKEN),
            ({"token": "", "api_secret": "secret"}, ErrorCode.MISSING_SELLER_CREDENTIALS),
            ({"token": "", "seller_id": 0, "api_secret": "secret"}, ErrorCode.MISSING_SELLER_CREDENTIALS),
            ({"token": "", "seller_id": True, "api_secret": "secret"}, ErrorCode.MISSING_SELLER_CREDENTIALS),
            ({"token": "", "seller_id": 1, "api_secret": " "}, ErrorCode.MISSING_SELLER_CREDENTIALS),
    ):
        with pytest.raises(ConfigurationException) as caught:
            validate_credentials("key", **kwargs)
        assert caught.value.code == code


def test_dispatcher_creates_token_manager_sections_and_globals():
    """
    Что тестирует:
        Создание TokenManager, GGSel и EventRegistry в EventDispatcher.
    Порядок действий:
        Создаёт Bot с токеном и Bot с seller_id + api_secret.
    Ожидаемый результат:
        Менеджер токена только во втором случае; bot.ggsel и bot.events совпадают с глобальными.
    Что предотвращает:
        Ручные запросы без автообновления токена и глобальные объекты другого Bot.
    """
    with_token = Bot("key", "token")
    assert with_token.subscribe.token_manager is None
    assert token_manager_of(with_token.subscribe.api) is None

    bot = Bot("key", seller_id=42, api_secret="secret")
    manager = bot.subscribe.token_manager
    assert isinstance(manager, TokenManager) and manager.seller_id == 42
    assert token_manager_of(bot.subscribe.api) is manager
    assert isinstance(bot.ggsel, GGSel) and isinstance(bot.events, EventRegistry)
    assert ggselflow.ggsel is bot.ggsel and ggselflow.events is bot.events
    assert bot.ggsel.products._seller_id == 42


def test_global_access_before_bot_and_unknown_attribute():
    """
    Что тестирует:
        Ленивый доступ ggselflow.ggsel / ggselflow.events до создания Bot.
    Порядок действий:
        Обращается к глобальным объектам без Bot и к неизвестному атрибуту пакета.
    Ожидаемый результат:
        InvalidStateException(API_NOT_CONFIGURED) и AttributeError.
    Что предотвращает:
        Работу с None вместо понятной ошибки.
    """
    for name in ("ggsel", "events"):
        with pytest.raises(InvalidStateException) as caught:
            getattr(ggselflow, name)
        assert caught.value.code == ErrorCode.API_NOT_CONFIGURED
    with pytest.raises(AttributeError):
        ggselflow.missing


@async_test
async def test_run_checks_token_and_runs_scheduler_with_event_loop(monkeypatch):
    """
    Что тестирует:
        Bot.run: получение токена при запуске, параллельный запуск планировщика и цикла событий.
    Порядок действий:
        Подменяет dispatcher (с менеджером токена) и цикл событий; регистрирует задачу every;
        запускает run, дожидается задачи и отменяет run.
    Ожидаемый результат:
        ensure() вызван до цикла; задача выполнилась; отмена run останавливает цикл событий.
    Что предотвращает:
        Ошибку неверного секрета только в первом событии и висящий планировщик после остановки.
    """
    manager = Mock(ensure=AsyncMock())
    listening = asyncio.Event()

    async def listen():
        listening.set()
        await asyncio.Event().wait()

    loop = NS(listen=listen)
    dispatcher = NS(subscribed={}, token_manager=manager, ggsel="ggsel", events="events")
    bot = Bot(
        "key",
        seller_id=1,
        api_secret="secret",
        event_dispatcher_instance=Mock(return_value=dispatcher),
        event_loop_instance=Mock(return_value=loop),
    )
    assert (bot.ggsel, bot.events) == ("ggsel", "events")
    ran = asyncio.Event()

    @bot.every(seconds=60, run_at_start=True)
    async def tick():
        ran.set()

    task = asyncio.create_task(bot.run())
    await ran.wait()
    await listening.wait()
    manager.ensure.assert_awaited_once()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@async_test
async def test_run_without_token_manager_finishes_with_event_loop():
    """
    Что тестирует:
        Bot.run с готовым токеном и без периодических задач.
    Порядок действий:
        Цикл событий завершается сам.
    Ожидаемый результат:
        run завершается; токен не запрашивается.
    Что предотвращает:
        Зависание run на пустом планировщике.
    """
    loop = NS(listen=AsyncMock())
    bot = Bot(
        "key",
        "token",
        event_dispatcher_instance=Mock(return_value=NS(subscribed={})),
        event_loop_instance=Mock(return_value=loop),
    )
    await bot.run()
    loop.listen.assert_awaited_once()


def test_dispatcher_passes_optional_credentials_only_when_given():
    """
    Что тестирует:
        Совместимость Bot с пользовательским EventDispatcher без новых параметров.
    Порядок действий:
        Создаёт Bot с токеном и фабрикой dispatcher.
    Ожидаемый результат:
        seller_id и api_secret не передаются, если не заданы.
    Что предотвращает:
        TypeError в существующих подклассах EventDispatcher.
    """
    factory = Mock(return_value=NS(subscribed={}))
    Bot("key", "token", event_dispatcher_instance=factory, event_loop_instance=Mock())
    assert set(factory.call_args.kwargs) == {"api_key", "token", "receive_unread_on_start"}
    assert issubclass(EventDispatcher, object)


def test_page_iterates_items():
    """
    Что тестирует:
        Итерацию и длину Page.
    Порядок действий:
        Создаёт страницу из двух элементов.
    Ожидаемый результат:
        list(page) и len(page) по элементам.
    Что предотвращает:
        Необходимость обращаться к page.items в простом коде.
    """
    page = Page([1, 2])
    assert list(page) == [1, 2] and len(page) == 2 and not page.has_next
