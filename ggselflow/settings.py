"""Значения по умолчанию и проверка пользовательской конфигурации Bot и EventLoop."""
from math import isfinite

from ggselflow.exceptions import ConfigurationException, ErrorCode

# Интервал между опросами событий, секунды
DEFAULT_DELAY = 4.0
# Ёмкость очереди результатов EventLoop
RESULT_QUEUE_SIZE = 50
# Сколько последних продаж запрашивает OrderHandler (last_sales(top=...))
LAST_SALES_TOP = 25


def validate_credentials(api_key: str, token: str) -> None:
    if not isinstance(api_key, str) or not api_key.strip():
        raise ConfigurationException(
            "Не задан API-ключ GGSel.",
            code=ErrorCode.MISSING_API_KEY,
        )
    if not isinstance(token, str) or not token.strip():
        raise ConfigurationException(
            "Не задан токен GGSel.",
            code=ErrorCode.MISSING_TOKEN,
        )


def validate_delay(delay: float) -> None:
    if (
            isinstance(delay, bool)
            or not isinstance(delay, (int, float))
            or not isfinite(delay)
            or delay <= 0
    ):
        raise ConfigurationException(
            "Интервал опроса должен быть конечным положительным числом.",
            code=ErrorCode.INVALID_DELAY,
        )


def validate_limit(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigurationException(
            "Лимит должен быть положительным целым числом.",
            code=ErrorCode.INVALID_REQUEST_LIMIT,
            context={"parameter": name},
        )
