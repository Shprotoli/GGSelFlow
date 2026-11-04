"""Значения по умолчанию и проверка пользовательской конфигурации Bot и EventLoop."""
from math import isfinite

from ggselflow.exceptions import ConfigurationException, ErrorCode

# Интервал между опросами событий, секунды
DEFAULT_DELAY = 4.0
# Ёмкость очереди результатов EventLoop
RESULT_QUEUE_SIZE = 50
# Сколько последних продаж запрашивает OrderHandler (last_sales(top=...))
LAST_SALES_TOP = 25


def validate_credentials(
        api_key: str,
        token: str,
        seller_id: int | None = None,
        api_secret: str | None = None,
) -> None:
    """
    Проверяет данные доступа: API-ключ V2 обязателен, для V1 нужен готовый `token`
    либо пара `seller_id` + `api_secret`, по которой Bot сам получает и обновляет токен.
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise ConfigurationException(
            "Не задан API-ключ GGSel.",
            code=ErrorCode.MISSING_API_KEY,
        )
    if seller_id is not None and (isinstance(seller_id, bool) or not isinstance(seller_id, int) or seller_id <= 0):
        raise ConfigurationException(
            "ID продавца должен быть положительным целым числом.",
            code=ErrorCode.MISSING_SELLER_CREDENTIALS,
        )
    if api_secret is not None and (not isinstance(api_secret, str) or not api_secret.strip()):
        raise ConfigurationException(
            "Секретный ключ API GGSel должен быть непустой строкой.",
            code=ErrorCode.MISSING_SELLER_CREDENTIALS,
        )
    if api_secret is not None and seller_id is None:
        raise ConfigurationException(
            "Для получения токена по секретному ключу нужен ID продавца.",
            code=ErrorCode.MISSING_SELLER_CREDENTIALS,
        )
    if api_secret is not None:
        return
    if not isinstance(token, str) or not token.strip():
        raise ConfigurationException(
            "Не задан токен GGSel: передайте token либо seller_id и api_secret.",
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
