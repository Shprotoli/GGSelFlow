import logging
import re
from unittest.mock import Mock

import httpx
import pytest

from ggselflow.logger import config
from ggselflow.api.calls import to_project_exception
from ggselflow.logger.loggers import GLogger, TimeLogger
import ggselflow.logger.loggers as module
from tests.helpers import async_test


@pytest.mark.parametrize("level", ["debug", "info", "warning", "error", "critical"])
def test_logger_levels(level):
    """
    Что тестирует:
        Делегирование каждого публичного уровня GLogger базовому logging.Logger.
    Порядок действий:
        Подменяет внутренний логгер mock-объектом и вызывает выбранный уровень.
    Ожидаемый результат:
        Передаётся форматированное сообщение с исходным stacklevel.
    Что предотвращает:
        Потерю уровня лога или неверное оформление диагностического сообщения.
    """
    logger = GLogger("module")
    logger._logger = Mock()
    getattr(logger, level)("message")
    getattr(logger._logger, level).assert_called_once_with("[GLogger | module]: message", stacklevel=3)


@pytest.mark.parametrize("full", [True, False])
@pytest.mark.parametrize("raised", [True, False])
def test_exception_without_active_except(full, raised, monkeypatch):
    """
    Что тестирует:
        Формирование GLogger.exception внутри и вне активного блока except.
    Порядок действий:
        Создаёт ValueError, настраивает FULL_EXCEPTION_LOG и передаёт исключение логгеру.
    Ожидаемый результат:
        Сохраняется stacklevel; трассировка добавляется в текст только при FULL_EXCEPTION_LOG.
    Что предотвращает:
        Падение логирования, когда у исключения отсутствует traceback.
    """
    logger = GLogger("module")
    logger._logger = Mock()
    error = ValueError("detail")
    if raised:
        try:
            raise error
        except ValueError:
            pass
    monkeypatch.setattr(config, "FULL_EXCEPTION_LOG", full)
    logger.exception("failed", error, stacklevel=8)
    (text,), kwargs = logger._logger.error.call_args
    assert kwargs == {"stacklevel": 8}
    assert text.startswith("[GLogger | module]: failed | ValueError")
    assert ("ValueError: detail" in text) is full


def test_full_exception_log_redacts_token_from_request_url(monkeypatch):
    """
    Что тестирует:
        Скрытие токена GGSel в полной трассировке исключения.
    Порядок действий:
        Преобразует httpx.HTTPStatusError с токеном и подписью в URL в ProjectException
        (как call_ggsel_api, с цепочкой причин) и логирует его при FULL_EXCEPTION_LOG=True.
    Ожидаемый результат:
        В сообщении есть тип ошибки и URL, но нет значений token, sign и заголовка Authorization.
    Что предотвращает:
        Утечку токена V1 в логи: ggsel_py передаёт его параметром URL, а httpx включает URL в текст ошибки.
    """
    request = httpx.Request("GET", "https://seller.ggsel.com/api_sellers/api/debates/v2?token=SECRET123&id_i=1")
    response = httpx.Response(401, request=request)
    cause = httpx.HTTPStatusError(
        "Client error '401' for url 'https://x/?token=SECRET123&sign=SIGN456' {'Authorization': 'KEY789'}",
        request=request,
        response=response,
    )
    try:
        raise to_project_exception(cause, operation="list_messages") from cause
    except Exception as error:
        project_error = error

    logger = GLogger("module")
    logger._logger = Mock()
    monkeypatch.setattr(config, "FULL_EXCEPTION_LOG", True)
    logger.exception("failed", project_error)
    (text,), _ = logger._logger.error.call_args

    assert "HTTPStatusError" in text and "token=***" in text
    assert not {"SECRET123", "SIGN456", "KEY789"} & set(re.findall(r"[A-Z0-9]+", text))
    assert config.FULL_EXCEPTION_LOG is True



@pytest.mark.parametrize("enabled", [True, False])
def test_timer_starts_at_enter_and_can_be_reused(enabled, monkeypatch):
    """
    Что тестирует:
        Измерение TimeLogger при входе в блок и повторное использование экземпляра.
    Порядок действий:
        Подменяет часы, дважды использует один timer и создаёт его клон.
    Ожидаемый результат:
        Время записывается только при включённой конфигурации, клон является новым объектом.
    Что предотвращает:
        Измерение времени до входа в блок и утечку состояния между вызовами.
    """
    clock = Mock(side_effect=[10, 12, 20, 23] if enabled else [10, 20])
    monkeypatch.setattr(module, "perf_counter", clock)
    monkeypatch.setattr(config, "ENABLE_TIME_LOGGER", enabled)
    timer = TimeLogger("work")
    timer._log_elapsed = Mock()
    clock.assert_not_called()
    with timer as active:
        assert active is timer
    with timer:
        pass
    assert timer._log_elapsed.call_count == (2 if enabled else 0)
    if enabled:
        assert [c.args[0] for c in timer._log_elapsed.call_args_list] == [2, 3]
    clone = timer._recreate_cm()
    assert clone is not timer
    assert clone._title == timer._title


@pytest.mark.parametrize("elapsed,warnings", [(1, 0), (9.5, 1), (11, 1)])
def test_timer_thresholds(elapsed, warnings):
    """
    Что тестирует:
        Пороговые предупреждения TimeLogger.
    Порядок действий:
        Передаёт время ниже запаса, в запасе и выше лимита.
    Ожидаемый результат:
        Info создаётся всегда, warning — только при достижении запаса или лимита.
    Что предотвращает:
        Ложные предупреждения и пропуск превышения времени.
    """
    timer = TimeLogger("work", limit_time=10, time_margin=1)
    timer.info, timer.warning = Mock(), Mock()
    timer._log_elapsed(elapsed)
    timer.info.assert_called_once()
    assert timer.warning.call_count == warnings


def test_timer_does_not_suppress_errors():
    """
    Что тестирует:
        Поведение TimeLogger при исключении внутри контекстного блока.
    Порядок действий:
        Вызывает RuntimeError внутри with TimeLogger.
    Ожидаемый результат:
        RuntimeError доходит до вызывающего кода.
    Что предотвращает:
        Скрытие ошибок бизнес-логики диагностическим контекстным менеджером.
    """
    with pytest.raises(RuntimeError):
        with TimeLogger("failure"):
            raise RuntimeError()


@async_test
async def test_timer_decorates_sync_and_async(monkeypatch):
    """
    Что тестирует:
        Декорирование синхронной и асинхронной функций TimeLogger.
    Порядок действий:
        Декорирует две функции, вызывает их и считает обращения к измерению.
    Ожидаемый результат:
        Функции возвращают исходные значения, измерение выполняется для каждого вызова.
    Что предотвращает:
        Поломку результата, имени или ожидания корутины при декорировании.
    """
    monkeypatch.setattr(config, "ENABLE_TIME_LOGGER", True)
    elapsed = Mock()
    monkeypatch.setattr(TimeLogger, "_log_elapsed", elapsed)
    @TimeLogger("sync")
    def sync(value):
        return value + 1
    @TimeLogger("async")
    async def asynchronous(value):
        return value + 2
    assert sync(1) == 2
    assert await asynchronous(1) == 3
    assert elapsed.call_count == 2
    assert asynchronous.__name__ == "asynchronous"


@async_test
async def test_httpx_request_log_does_not_contain_token(caplog):
    """
    Что тестирует:
        Маскирование токена в строке `HTTP Request: ...`, которую httpx пишет на INFO.
    Порядок действий:
        Выполняет запрос httpx.AsyncClient с MockTransport и параметром token, перехватывая
        логгер "httpx" на уровне INFO (как при logging.basicConfig(level=INFO) у пользователя).
    Ожидаемый результат:
        Запись о запросе есть, в ней `token=***`, значения токена нет; повторная установка
        фильтра не добавляет второй экземпляр.
    Что предотвращает:
        Утечку токена V1 при каждом опросе: ggsel_py передаёт его параметром URL.
    """
    caplog.set_level(logging.INFO, logger="httpx")
    module.install_redaction()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))

    async with httpx.AsyncClient(transport=transport) as client:
        # client.request заблокирован fixture-ой isolate; send с MockTransport в сеть не обращается
        request = client.build_request(
            "GET",
            "https://seller.ggsel.com/api_sellers/api/debates/v2",
            params={"token": "SECRET", "id_i": 1},
        )
        await client.send(request)

    text = "\n".join(record.getMessage() for record in caplog.records if record.name == "httpx")
    assert "HTTP Request: GET" in text
    assert "token=***" in text and "id_i=1" in text
    assert "SECRET" not in caplog.text
    assert sum(isinstance(item, module.RedactFilter) for item in logging.getLogger("httpx").filters) == 1


def test_logging_config_raises_http_client_loggers_to_warning():
    """
    Что тестирует:
        Уровень логгеров httpx и httpcore в LOGGING_CONFIG (применяется при Bot(debug=True)).
    Порядок действий:
        Читает конфигурацию логгеров.
    Ожидаемый результат:
        httpx и httpcore — WARNING, хотя корневой логгер — INFO.
    Что предотвращает:
        Печать URL каждого запроса опроса (с токеном V1) в консоль режима отладки.
    """
    assert config.LOGGING_CONFIG["root"]["level"] == "INFO"
    assert config.LOGGING_CONFIG["loggers"]["httpx"]["level"] == "WARNING"
    assert config.LOGGING_CONFIG["loggers"]["httpcore"]["level"] == "WARNING"


def test_log_project_error_converts_and_logs_code():
    """
    Что тестирует:
        Общий помощник log_project_error (приведение к ProjectException и лог с кодом).
    Порядок действий:
        Передаёт низкоуровневую ошибку httpx и mock-логгер.
    Ожидаемый результат:
        Возвращается ExternalServiceException с операцией; в лог — `<сообщение> [<код>].` и сама ошибка проекта.
    Что предотвращает:
        Расхождение формата сообщений об ошибках в Handler и EventLoop.
    """
    from ggselflow.api.calls import log_project_error

    logger = Mock()
    error = log_project_error(logger, "Не удалось получить событие", httpx.ConnectError("x"), operation="event_update")

    assert error.code == "EXTERNAL_SERVICE_ERROR" and error.context == {"operation": "event_update"}
    logger.exception.assert_called_once_with("Не удалось получить событие [EXTERNAL_SERVICE_ERROR].", error)
