from asyncio import CancelledError
from collections.abc import Awaitable

import httpx
from pydantic import ValidationError
from ggsel_py.schemas.v1.error_response_object import ErrorResponseObject

from ggselflow.exceptions import (
    T,
    ExternalServiceException,
    AuthenticationException,
    AuthorizationException,
    NotFoundException,
    ProjectException,
    ResponseValidationException,
    InvalidStateException,
)


def api_error_from_status(
        status_code: int,
        *,
        operation: str,
        cause: Exception | None = None,
) -> ExternalServiceException:
    """Преобразует HTTP-статус GGSel в исключение предметного уровня."""
    context = {"operation": operation, "status_code": status_code}
    if status_code == 401:
        return AuthenticationException(
            "GGSel API отклонил учётные данные.",
            cause=cause,
            context=context,
        )
    if status_code == 403:
        return AuthorizationException(
            "Недостаточно прав для операции в GGSel API.",
            cause=cause,
            context=context,
        )
    if status_code == 404:
        return NotFoundException(
            "Запрошенный ресурс не найден в GGSel API.",
            cause=cause,
            context=context,
        )
    return ExternalServiceException(
        "GGSel API вернул ошибочный ответ.",
        code="GGSEL_API_ERROR",
        cause=cause,
        context=context,
    )


def ensure_successful_api_response(response: T, *, operation: str) -> T:
    """Не даёт error-объектам ggsel_py попасть в обработчики как данные."""
    if isinstance(response, ErrorResponseObject):
        raise ExternalServiceException(
            "GGSel API вернул ошибку при выполнении операции.",
            code="GGSEL_API_ERROR",
            context={"operation": operation},
        )

    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and status_code >= 400:
        raise api_error_from_status(status_code, operation=operation)

    return response


def to_project_exception(error: Exception, *, operation: str) -> ProjectException:
    """Приводит ожидаемые низкоуровневые ошибки к единому контракту."""
    if isinstance(error, ProjectException):
        return error

    if isinstance(error, httpx.HTTPStatusError):
        return api_error_from_status(
            error.response.status_code,
            operation=operation,
            cause=error,
        )

    if isinstance(error, (httpx.HTTPError, OSError, TimeoutError)):
        return ExternalServiceException(
            "Не удалось выполнить запрос к GGSel API.",
            cause=error,
            context={"operation": operation},
        )

    if isinstance(error, (AttributeError, IndexError, KeyError, TypeError, ValueError, ValidationError)):
        return ResponseValidationException(
            "GGSel API вернул данные в неожиданном формате.",
            cause=error,
            context={"operation": operation},
        )

    return ProjectException(
        "Не удалось обработать операцию ggselflow.",
        cause=error,
        context={"operation": operation},
    )


async def call_ggsel_api(operation: str, request: Awaitable[T]) -> T:
    """Выполняет запрос и заменяет техническую ошибку исключением проекта."""
    try:
        response = await request
    except CancelledError:
        raise
    except Exception as error:
        raise to_project_exception(error, operation=operation) from error

    return ensure_successful_api_response(response, operation=operation)


def require_api(api: T | None) -> T:
    """Возвращает настроенный API либо сообщает об ошибке состояния."""
    if api is None:
        raise InvalidStateException(
            "GGSel API не инициализирован.",
            code="API_NOT_CONFIGURED",
        )
    return api
