"""Исключения и безопасные границы взаимодействия с GGSel API."""
from typing import TypeVar

T = TypeVar("T")


class ProjectException(Exception):
    """Базовое исключение ggselflow с безопасным контекстом диагностики."""

    default_code = "PROJECT_ERROR"

    def __init__(
            self,
            message: str,
            *,
            code: str | None = None,
            cause: Exception | None = None,
            context: dict[str, str | int | float | bool | None] | None = None,
    ):
        self.code = code or self.default_code
        self.cause = cause
        self.context = context or {}
        super().__init__(message)


class ConfigurationException(ProjectException):
    """Некорректная конфигурация бота или лимитов запросов."""

    default_code = "CONFIGURATION_ERROR"


class ValidationException(ProjectException):
    """Некорректный входной параметр публичного API библиотеки."""

    default_code = "VALIDATION_ERROR"


class ResponseValidationException(ProjectException):
    """Ответ GGSel не соответствует ожидаемому контракту."""

    default_code = "RESPONSE_VALIDATION_ERROR"


class InvalidStateException(ProjectException):
    """Операция вызвана в состоянии, в котором она невозможна."""

    default_code = "INVALID_STATE"


class ExternalServiceException(ProjectException):
    """Сетевая ошибка либо ошибка ответа внешнего сервиса."""

    default_code = "EXTERNAL_SERVICE_ERROR"


class NotFoundException(ExternalServiceException):
    """Внешний сервис не нашёл запрошенный ресурс."""

    default_code = "NOT_FOUND"


class AuthenticationException(ExternalServiceException):
    """Внешний сервис отклонил учётные данные."""

    default_code = "AUTHENTICATION_ERROR"


class AuthorizationException(ExternalServiceException):
    """Учётные данные не дают доступ к операции внешнего сервиса."""

    default_code = "AUTHORIZATION_ERROR"
