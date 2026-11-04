"""
Токен Seller API V1 по `seller_id` + `api_secret` (ggselflow/api/auth.py) и его связь с call_ggsel_api.
"""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from ggsel_py.schemas.general_objects import UndetectedObject
from ggsel_py.schemas.v2.error_with_entity_object import ErrorWithEntityObject

from ggselflow.api import auth
from ggselflow.api.auth import (
    FALLBACK_TOKEN_TTL,
    REFRESH_BEFORE,
    TokenManager,
    parse_valid_thru,
    sign_request,
    token_manager_of,
)
from ggselflow.api.calls import call_ggsel_api, ensure_successful_api_response
from ggselflow.enums import Operation
from ggselflow.exceptions import AuthenticationException, ErrorCode, ExternalServiceException
from tests.helpers import async_test


class Clock:
    def __init__(self, now: float = 1_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def login_api(*responses):
    pending = list(responses)

    async def api_login(*args):
        # Ответ приходит не сразу: параллельные ensure() успевают встать в очередь за Lock
        await asyncio.sleep(0)
        return pending.pop(0)

    return NS(api_v1=NS(api_login=NS(api_login=AsyncMock(side_effect=api_login)), set_token=Mock()))


def test_sign_request_and_parse_valid_thru():
    """
    Что тестирует:
        Подпись apilogin и разбор срока токена.
    Порядок действий:
        Подписывает секрет и timestamp; разбирает ISO-строку с Z, наивную строку (Москва), datetime,
        мусор и число.
    Ожидаемый результат:
        SHA256(секрет + timestamp); Unix-время с учётом пояса; None для неразбираемого.
    Что предотвращает:
        Отказ apilogin из-за неверной подписи и обновление токена каждый запрос из-за неверного пояса.
    """
    assert sign_request("secret", "123") == sha256(b"secret123").hexdigest()
    utc = parse_valid_thru("2026-11-04T12:00:00Z")
    assert utc == datetime(2026, 11, 4, 12, tzinfo=timezone.utc).timestamp()
    # Наивное время — московское (UTC+3)
    assert parse_valid_thru("2026-11-04T15:00:00") == utc
    assert parse_valid_thru(datetime(2026, 11, 4, 12, tzinfo=timezone.utc)) == utc
    assert parse_valid_thru("не дата") is None
    assert parse_valid_thru(123) is None
    assert token_manager_of(None) is None


@async_test
async def test_token_manager_logs_in_once_for_concurrent_callers():
    """
    Что тестирует:
        Получение токена при параллельных ensure().
    Порядок действий:
        Десять задач одновременно вызывают ensure() у нового менеджера.
    Ожидаемый результат:
        apilogin выполняется один раз с подписью; токен установлен; повторный ensure без запроса.
    Что предотвращает:
        Лавину apilogin при старте Bot с несколькими обработчиками.
    """
    clock = Clock()
    valid_thru = datetime.fromtimestamp(clock.now + 3600, tz=timezone.utc).isoformat()
    api = login_api(NS(retval=0, token="T1", valid_thru=valid_thru))
    manager = TokenManager(api, 42, "secret", clock=clock).attach()
    assert token_manager_of(api) is manager and not manager.is_fresh

    await asyncio.gather(*(manager.ensure() for _ in range(10)))
    api.api_v1.api_login.api_login.assert_awaited_once()
    seller_id, timestamp, sign = api.api_v1.api_login.api_login.await_args.args
    assert (seller_id, timestamp) == (42, str(int(clock.now * 1000)))
    assert sign == sign_request("secret", timestamp)
    api.api_v1.set_token.assert_called_once_with("T1")
    assert manager.is_fresh

    await manager.ensure()
    assert api.api_v1.api_login.api_login.await_count == 1


@async_test
async def test_token_manager_refreshes_before_expiry_and_after_expire():
    """
    Что тестирует:
        Обновление токена до истечения срока и после expire().
    Порядок действий:
        Получает токен, сдвигает часы в окно REFRESH_BEFORE, затем вызывает expire().
    Ожидаемый результат:
        Каждый раз новый apilogin.
    Что предотвращает:
        Запросы с истёкшим токеном.
    """
    clock = Clock()
    stamp = lambda offset: datetime.fromtimestamp(clock.now + offset, tz=timezone.utc).isoformat()
    api = login_api(
        NS(retval=0, token="T1", valid_thru=stamp(3600)),
        NS(retval=0, token="T2", valid_thru=stamp(3600 + 3600)),
        NS(retval=0, token="T3", valid_thru=stamp(3600 + 3600)),
    )
    manager = TokenManager(api, 1, "s", clock=clock)
    await manager.ensure()
    clock.now += 3600 - REFRESH_BEFORE + 1
    await manager.ensure()
    manager.expire()
    await manager.ensure()
    assert [call.args[0] for call in api.api_v1.set_token.call_args_list] == ["T1", "T2", "T3"]


@async_test
async def test_token_manager_uses_fallback_ttl_and_rejects_missing_token():
    """
    Что тестирует:
        Неразбираемый срок токена и ответ без токена.
    Порядок действий:
        apilogin возвращает токен без valid_thru, затем ответ без токена.
    Ожидаемый результат:
        Срок FALLBACK_TOKEN_TTL; без токена — AuthenticationException(TOKEN_NOT_ISSUED).
    Что предотвращает:
        apilogin перед каждым запросом и работу с пустым токеном.
    """
    clock = Clock()
    api = login_api(NS(retval=0, token="T1", valid_thru=None), NS(retval=0, token=""))
    manager = TokenManager(api, 1, "s", clock=clock)
    await manager.ensure()
    clock.now += FALLBACK_TOKEN_TTL - REFRESH_BEFORE - 1
    assert manager.is_fresh

    manager.expire()
    with pytest.raises(AuthenticationException) as caught:
        await manager.ensure()
    assert caught.value.code == ErrorCode.TOKEN_NOT_ISSUED


@async_test
async def test_call_ggsel_api_expires_token_after_authentication_failure():
    """
    Что тестирует:
        Связь call_ggsel_api с TokenManager.
    Порядок действий:
        Запрос с менеджером: успешный; ответ 401; исключение 401 из запроса.
    Ожидаемый результат:
        Перед запросом ensure(); после 401 токен помечен устаревшим.
    Что предотвращает:
        Повтор запросов с отозванным токеном до истечения его срока.
    """
    manager = Mock(ensure=AsyncMock(), expire=Mock())
    api = NS(**{auth._MANAGER_ATTRIBUTE: manager})

    async def respond(value):
        return value

    assert await call_ggsel_api(Operation.SELLER_BALANCE, respond(NS(status_code=200)), api=api)
    manager.ensure.assert_awaited_once()

    with pytest.raises(AuthenticationException):
        await call_ggsel_api(Operation.SELLER_BALANCE, respond(NS(status_code=401)), api=api)
    assert manager.expire.call_count == 1

    async def fail():
        raise AuthenticationException("отказ")

    with pytest.raises(AuthenticationException):
        await call_ggsel_api(Operation.SELLER_BALANCE, fail(), api=api)
    assert manager.expire.call_count == 2

    # Без менеджера отказ просто пробрасывается
    with pytest.raises(AuthenticationException):
        await call_ggsel_api(Operation.SELLER_BALANCE, respond(NS(status_code=401)))


@async_test
async def test_call_ggsel_api_closes_request_when_login_fails():
    """
    Что тестирует:
        Ошибку получения токена до запроса.
    Порядок действий:
        ensure() бросает AuthenticationException; запрос — корутина.
    Ожидаемый результат:
        Ошибка пробрасывается, корутина закрыта без предупреждения «never awaited».
    Что предотвращает:
        RuntimeWarning и утечку незапущенной корутины.
    """
    manager = Mock(ensure=AsyncMock(side_effect=AuthenticationException("нет токена")))
    api = NS(**{auth._MANAGER_ATTRIBUTE: manager})
    started = Mock()

    async def request():
        started()

    coroutine = request()
    with pytest.raises(AuthenticationException):
        await call_ggsel_api(Operation.SELLER_BALANCE, coroutine, api=api)
    started.assert_not_called()
    assert coroutine.cr_frame is None

    future = asyncio.get_running_loop().create_future()
    future.set_result(None)
    with pytest.raises(AuthenticationException):
        await call_ggsel_api(Operation.SELLER_BALANCE, future, api=api)


def test_v2_error_with_entity_is_external_service_error():
    """
    Что тестирует:
        Ответ V2 ErrorWithEntityObject.
    Порядок действий:
        Передаёт ошибку с кодами в словарях, атрибутах и без кода.
    Ожидаемый результат:
        ExternalServiceException(GGSEL_API_ERROR) с кодами ошибок без текстов.
    Что предотвращает:
        Обработку ошибки V2 как данных и утечку описаний в лог.
    """
    response = ErrorWithEntityObject(errors=[{"code": "invalid", "description": "секрет"}, NS(code="taken"), {}])
    with pytest.raises(ExternalServiceException) as caught:
        ensure_successful_api_response(response, operation=Operation.PATCH_OFFER)
    assert caught.value.context["error_codes"] == "invalid,taken"
    with pytest.raises(ExternalServiceException) as caught:
        ensure_successful_api_response(ErrorWithEntityObject(), operation=Operation.PATCH_OFFER)
    assert caught.value.context["error_codes"] == ""

    # Ошибка без полей схемы ggsel_py приходит как UndetectedObject (живой ответ create_many)
    undetected = UndetectedObject(data={"errors": [
        {"code": "FAILED_TO_SAVE", "entity": {"id": None, "description": "Радио-кнопка должна быть обязательной"}},
        {"code": "X", "entity": NS(description="Атрибут")},
        {"code": "Y"},
    ]})
    with pytest.raises(ExternalServiceException) as caught:
        ensure_successful_api_response(undetected, operation=Operation.CREATE_OPTIONS)
    assert caught.value.context["error_codes"] == "FAILED_TO_SAVE,X,Y"
    assert caught.value.context["error_descriptions"] == ["Радио-кнопка должна быть обязательной", "Атрибут"]
    for data in ({"errors": []}, {"data": 1}, [1]):
        response = UndetectedObject(data=data)
        assert ensure_successful_api_response(response, operation=Operation.CREATE_OPTIONS) is response
