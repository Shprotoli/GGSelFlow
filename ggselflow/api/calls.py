from asyncio import CancelledError, timeout
from collections.abc import Awaitable, Callable
from inspect import iscoroutine
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from ggsel_py.api.v2.advertising import AdvertisingParameterError
from ggsel_py.schemas.v1.error_response_object import ErrorResponseObject
from ggsel_py.schemas.general_objects import UndetectedObject
from ggsel_py.schemas.v2.error_with_entity_object import ErrorWithEntityObject

from ggselflow.enums import Operation
from ggselflow.exceptions import (
    T,
    ErrorCode,
    ExternalServiceException,
    AuthenticationException,
    AuthorizationException,
    NotFoundException,
    ProjectException,
    ResponseValidationException,
    InvalidStateException,
    ValidationException,
)

M = TypeVar("M", bound=BaseModel)

# Включает ожидание слота и повторы ggsel_py. Обновление токена имеет собственный бюджет.
API_REQUEST_TIMEOUT = 120.0
V2_OPERATIONS = frozenset({
    Operation.CALCULATE_BID_COSTS, Operation.LIST_BIDS, Operation.CREATE_BIDS,
    Operation.LIST_TEMPLATES, Operation.CREATE_TEMPLATE, Operation.DELETE_TEMPLATES,
    Operation.GET_TEMPLATE, Operation.RENAME_TEMPLATE, Operation.LIST_TEMPLATE_ITEMS,
    Operation.ADD_TEMPLATE_OFFERS, Operation.UPDATE_TEMPLATE_BIDS, Operation.REMOVE_TEMPLATE_OFFERS,
    Operation.LIST_CATEGORIES, Operation.SEARCH_CATEGORIES, Operation.LIST_OFFERS, Operation.GET_OFFER,
    Operation.CREATE_OFFER, Operation.PATCH_OFFER, Operation.ACTIVATE_OFFERS, Operation.PAUSE_OFFERS,
    Operation.DELETE_OFFERS, Operation.LIST_PRODUCTS, Operation.CREATE_PRODUCTS, Operation.ARCHIVE_PRODUCTS,
    Operation.VIEW_OPTION, Operation.LIST_OPTIONS, Operation.CREATE_OPTIONS, Operation.ARCHIVE_OPTIONS,
    Operation.OPTIONS_VISIBILITY, Operation.UPSERT_VARIANTS, Operation.ARCHIVE_VARIANTS,
    Operation.VARIANTS_VISIBILITY, Operation.ASYNC_JOB_RESULT,
})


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
        code=ErrorCode.GGSEL_API_ERROR,
        cause=cause,
        context=context,
    )


def _v2_error_codes(errors: Any) -> str:
    """Коды ошибок V2 (`errors[].code`) без текстов: в описаниях могут быть данные товара."""
    codes = []
    for error in errors or []:
        code = error.get("code") if isinstance(error, dict) else getattr(error, "code", None)
        if code is not None:
            codes.append(str(code))
    return ",".join(codes)


def _v2_error_descriptions(errors: Any) -> list[str]:
    """
    Описания ошибок V2 (`errors[].entity.description`), например «Нельзя скрыть обязательную опцию».
    Попадают только в контекст исключения: в лог пишутся сообщение и код, без контекста.
    """
    descriptions = []
    for error in errors or []:
        entity = error.get("entity") if isinstance(error, dict) else getattr(error, "entity", None)
        description = entity.get("description") if isinstance(entity, dict) else getattr(entity, "description", None)
        if description:
            descriptions.append(str(description))
    return descriptions


def _v2_errors(response: Any) -> list | None:
    """
    Список `errors` ответа V2 с ошибкой. ggsel_py возвращает его как `ErrorWithEntityObject`
    либо, когда у ошибки нет полей схемы (`entity.id: null`), как `UndetectedObject(data={"errors": [...]})`
    (живой тест: `FAILED_TO_SAVE` при создании опции).
    """
    if isinstance(response, ErrorWithEntityObject):
        return response.errors or []
    if isinstance(response, UndetectedObject) and isinstance(response.data, dict):
        errors = response.data.get("errors")
        if isinstance(errors, list) and errors:
            return errors
    return None


def ensure_successful_api_response(response: T, *, operation: str) -> T:
    """Не даёт error-объектам ggsel_py попасть в обработчики как данные."""
    if isinstance(response, ErrorResponseObject) and operation == Operation.API_LOGIN:
        raise AuthenticationException("GGSel отклонил вход V1.", context={"operation": operation})

    if isinstance(response, ErrorResponseObject):
        raise ExternalServiceException(
            "GGSel API вернул ошибку при выполнении операции.",
            code=ErrorCode.GGSEL_API_ERROR,
            context={"operation": operation},
        )
    errors = _v2_errors(response)
    if errors is not None:
        raise ExternalServiceException(
            "GGSel API вернул ошибку при выполнении операции.",
            code=ErrorCode.GGSEL_API_ERROR,
            # В лог попадают только сообщение и код исключения; коды ошибок GGSel — в контексте
            context={
                "operation": operation,
                "error_codes": _v2_error_codes(errors),
                "error_descriptions": _v2_error_descriptions(errors),
            },
        )

    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and not 200 <= status_code < 300:
        raise api_error_from_status(status_code, operation=operation)

    payload = response.data if isinstance(response, UndetectedObject) else response
    retval = payload.get("retval") if isinstance(payload, dict) else getattr(payload, "retval", None)
    success = payload.get("success") if isinstance(payload, dict) else getattr(payload, "success", None)
    if success is False or (isinstance(retval, (int, str)) and retval not in (0, "0")):
        raise ExternalServiceException(
            "GGSel API не выполнил операцию.",
            code=ErrorCode.GGSEL_API_ERROR,
            context={"operation": operation},
        )
    if response is None or (operation == Operation.CREATE_MESSAGE and status_code != 200):
        raise ResponseValidationException(
            "GGSel API не подтвердил выполнение операции.",
            context={"operation": operation},
        )
    return response


def to_project_exception(error: Exception, *, operation: str) -> ProjectException:
    """Приводит ожидаемые низкоуровневые ошибки к единому контракту."""
    if isinstance(error, ProjectException):
        return error

    if isinstance(error, AdvertisingParameterError):
        return ValidationException(
            str(error), code=ErrorCode.INVALID_REQUEST_PARAMETER, context={"operation": operation},
        )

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


def log_project_error(log: Any, message: str, error: Exception, *, operation: str) -> ProjectException:
    """
    Приводит ошибку к :py:class:`ProjectException` и пишет её в лог как ``<message> [<code>].``

    В лог попадают только безопасное сообщение, код и тип исключения (см. :py:meth:`GLogger.exception`).

    :param log: :py:class:`ggselflow.logger.loggers.GLogger`, от имени которого пишется сообщение.
    """
    project_error = to_project_exception(error, operation=operation)
    log.exception(f"{message} [{project_error.code}].", project_error)
    return project_error


async def call_ggsel_api(operation: str, request: Awaitable[T], *, api: Any = None) -> T:
    """
    Выполняет запрос и заменяет техническую ошибку исключением проекта.

    :param api: `GgselApiMaster`, от имени которого выполняется запрос. Если у него есть
        :py:class:`ggselflow.api.auth.TokenManager` (Bot создан с `seller_id` + `api_secret`),
        токен V1 обновляется до запроса, а отказ в авторизации помечает токен устаревшим:
        следующий запрос получит новый.
    """
    # Импорт внутри функции: auth.py сам вызывает call_ggsel_api
    from ggselflow.api.auth import token_manager_of

    manager = None if operation in V2_OPERATIONS else token_manager_of(api)
    if manager is not None:
        try:
            await manager.ensure()
        except BaseException:
            # Запрос так и не выполнится: закрываем корутину, иначе asyncio предупредит о «never awaited»
            if iscoroutine(request):
                request.close()
            raise

    try:
        async with timeout(API_REQUEST_TIMEOUT):
            response = await request
    except CancelledError:
        raise
    except Exception as error:
        project_error = to_project_exception(error, operation=operation)
        if manager is not None and isinstance(project_error, AuthenticationException):
            manager.expire()
        if project_error.context.get("operation") == Operation.HTTP_REQUEST:
            project_error.context["operation"] = operation
            if operation == Operation.API_LOGIN and project_error.context.get("status_code") == 400:
                raise AuthenticationException(
                    "GGSel отклонил вход V1.", context={"operation": operation, "status_code": 400},
                ) from error
        if project_error is error:
            raise
        raise project_error from error

    try:
        return ensure_successful_api_response(response, operation=operation)
    except AuthenticationException:
        if manager is not None:
            manager.expire()
        raise


def require_api(api: T | None) -> T:
    """Возвращает настроенный API либо сообщает об ошибке состояния."""
    if api is None:
        raise InvalidStateException(
            "GGSel API не инициализирован.",
            code=ErrorCode.API_NOT_CONFIGURED,
        )
    return api


def parse_items(
        items: Any,
        model: type[M],
        *,
        list_code: ErrorCode,
        item_code: ErrorCode,
        subject: str,
        on_invalid: Callable[[Any, ValidationError], None] | None = None,
) -> list[M]:
    """
    Проверяет список из ответа GGSel целиком и разбирает каждый элемент в `model`.

    Ответ разбирается до каких-либо побочных эффектов (отметки событий, запросы), поэтому
    повреждённый элемент не оставляет частично обработанную итерацию.

    :param subject: Что содержится в списке, для сообщения об ошибке («чатов», «продаж»).
    :param on_invalid: Что делать с элементом, который не прошёл валидацию. ``None`` —
        :py:class:`ResponseValidationException` с кодом `item_code`; иначе функция получает элемент
        и ошибку, а элемент пропускается и остальные разбираются как обычно.
    """
    if not isinstance(items, list):
        raise ResponseValidationException(
            f"GGSel API вернул список {subject} в неверном формате.",
            code=list_code,
        )

    parsed: list[M] = []
    for item in items:
        try:
            parsed.append(model.model_validate(item))
        except ValidationError as error:
            if on_invalid is not None:
                on_invalid(item, error)
                continue
            raise ResponseValidationException(
                f"GGSel API вернул элемент списка {subject} в неверном формате.",
                code=item_code,
                cause=error,
            ) from error
    return parsed
