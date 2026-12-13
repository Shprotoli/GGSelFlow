"""Исключения и безопасные границы взаимодействия с GGSel API."""
from enum import StrEnum
from typing import TypeVar

T = TypeVar("T")


class ErrorCode(StrEnum):
    """Машиночитаемые коды :py:attr:`ProjectException.code`; сравниваются и со строками."""
    PROJECT_ERROR = "PROJECT_ERROR"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    RESPONSE_VALIDATION_ERROR = "RESPONSE_VALIDATION_ERROR"
    INVALID_STATE = "INVALID_STATE"
    EXTERNAL_SERVICE_ERROR = "EXTERNAL_SERVICE_ERROR"
    NOT_FOUND = "NOT_FOUND"
    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR"
    AUTHORIZATION_ERROR = "AUTHORIZATION_ERROR"
    GGSEL_API_ERROR = "GGSEL_API_ERROR"
    MISSING_API_KEY = "MISSING_API_KEY"
    MISSING_TOKEN = "MISSING_TOKEN"
    INVALID_DELAY = "INVALID_DELAY"
    INVALID_REQUEST_LIMIT = "INVALID_REQUEST_LIMIT"
    API_NOT_CONFIGURED = "API_NOT_CONFIGURED"
    INVALID_CALLBACK = "INVALID_CALLBACK"
    INVALID_CALLBACK_PARAMETERS = "INVALID_CALLBACK_PARAMETERS"
    INVALID_FILTER = "INVALID_FILTER"
    CALLBACK_NOT_ASYNC = "CALLBACK_NOT_ASYNC"
    INVALID_CHATS_RESPONSE = "INVALID_CHATS_RESPONSE"
    INVALID_CHAT_ITEM = "INVALID_CHAT_ITEM"
    # Больше не выдаётся (ответы list_messages разбираются по одному чату); оставлен для совместимости
    CHAT_RESPONSE_COUNT_MISMATCH = "CHAT_RESPONSE_COUNT_MISMATCH"
    INVALID_MESSAGES_RESPONSE = "INVALID_MESSAGES_RESPONSE"
    INCOMPLETE_CHAT_WINDOW = "INCOMPLETE_CHAT_WINDOW"
    INCOMPLETE_MESSAGE_WINDOW = "INCOMPLETE_MESSAGE_WINDOW"
    INCOMPLETE_SALES_WINDOW = "INCOMPLETE_SALES_WINDOW"
    INVALID_SALES_RESPONSE = "INVALID_SALES_RESPONSE"
    INVALID_SALE_ITEM = "INVALID_SALE_ITEM"
    MISSING_UNIQUE_CODE = "MISSING_UNIQUE_CODE"
    INVALID_MESSAGE = "INVALID_MESSAGE"
    INVALID_DATE_CONDITION = "INVALID_DATE_CONDITION"
    MISSING_SELLER_CREDENTIALS = "MISSING_SELLER_CREDENTIALS"
    TOKEN_NOT_ISSUED = "TOKEN_NOT_ISSUED"
    INVALID_LIST_RESPONSE = "INVALID_LIST_RESPONSE"
    INVALID_LIST_ITEM = "INVALID_LIST_ITEM"
    INVALID_REQUEST_PARAMETER = "INVALID_REQUEST_PARAMETER"
    INVALID_OFFER_PAYLOAD = "INVALID_OFFER_PAYLOAD"
    INVALID_OFFER_IDS = "INVALID_OFFER_IDS"
    INVALID_STOCK_ITEMS = "INVALID_STOCK_ITEMS"
    INVALID_OPTION_PAYLOAD = "INVALID_OPTION_PAYLOAD"
    INVALID_UNIQUE_CODE = "INVALID_UNIQUE_CODE"
    ASYNC_JOB_FAILED = "ASYNC_JOB_FAILED"
    ASYNC_JOB_TIMEOUT = "ASYNC_JOB_TIMEOUT"
    INVALID_SCHEDULE = "INVALID_SCHEDULE"
    UNKNOWN_SIGNAL = "UNKNOWN_SIGNAL"
    SIGNAL_ALREADY_REGISTERED = "SIGNAL_ALREADY_REGISTERED"
    INVALID_SIGNAL_NAME = "INVALID_SIGNAL_NAME"
    INVALID_SIGNAL_PAYLOAD = "INVALID_SIGNAL_PAYLOAD"
    SIGNAL_RECURSION = "SIGNAL_RECURSION"
    SIGNAL_CONTEXT_UNAVAILABLE = "SIGNAL_CONTEXT_UNAVAILABLE"


class ProjectException(Exception):
    """Базовое исключение ggselflow с безопасным контекстом диагностики."""

    default_code = ErrorCode.PROJECT_ERROR

    def __init__(
            self,
            message: str,
            *,
            code: ErrorCode | str | None = None,
            cause: Exception | None = None,
            context: dict[str, str | int | float | bool | None] | None = None,
    ):
        self.code = code or self.default_code
        self.cause = cause
        self.context = context or {}
        super().__init__(message)


class ConfigurationException(ProjectException):
    """Некорректная конфигурация бота или лимитов запросов."""

    default_code = ErrorCode.CONFIGURATION_ERROR


class ValidationException(ProjectException):
    """Некорректный входной параметр публичного API библиотеки."""

    default_code = ErrorCode.VALIDATION_ERROR


class ResponseValidationException(ProjectException):
    """Ответ GGSel не соответствует ожидаемому контракту."""

    default_code = ErrorCode.RESPONSE_VALIDATION_ERROR


class InvalidStateException(ProjectException):
    """Операция вызвана в состоянии, в котором она невозможна."""

    default_code = ErrorCode.INVALID_STATE


class ExternalServiceException(ProjectException):
    """Сетевая ошибка либо ошибка ответа внешнего сервиса."""

    default_code = ErrorCode.EXTERNAL_SERVICE_ERROR


class NotFoundException(ExternalServiceException):
    """Внешний сервис не нашёл запрошенный ресурс."""

    default_code = ErrorCode.NOT_FOUND


class AuthenticationException(ExternalServiceException):
    """Внешний сервис отклонил учётные данные."""

    default_code = ErrorCode.AUTHENTICATION_ERROR


class AuthorizationException(ExternalServiceException):
    """Учётные данные не дают доступ к операции внешнего сервиса."""

    default_code = ErrorCode.AUTHORIZATION_ERROR
