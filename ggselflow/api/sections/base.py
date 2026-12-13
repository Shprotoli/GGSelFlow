"""
Общая основа разделов ``bot.ggsel``: вызов метода ggsel_py, проверка ответа и разбор в модели.

Списки проверяются строго. Для чатов и последних продаж skip_invalid разрешает пропуск
повреждённых элементов с предупреждением.
"""
from collections.abc import Awaitable, Hashable
from math import isfinite
from typing import Any, TypeVar

from ggsel_py.schemas.general_objects import UndetectedObject
from ggsel_py.schemas.ggsel_object import GgselObject
from pydantic import ValidationError

from ggselflow.api.calls import call_ggsel_api, require_api, to_project_exception
from ggselflow.api.contexts import Context, ContextCache, ContextName, response_data
from ggselflow.api.pagination import next_by_total
from ggselflow.enums import Operation
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ResponseValidationException, ValidationException
from ggselflow.logger.loggers import GLogger
from ggselflow.models.api.page import Page

logger = GLogger(__name__)

M = TypeVar("M")


def field(value: Any, name: str, default: Any = None) -> Any:
    """Поле ответа ggsel_py: атрибут dataclass или ключ словаря (вложенные объекты остаются dict)."""
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def parse_model(operation: Operation, model: type[M], data: Any) -> M:
    """Разбирает данные ответа в модель; ошибка формата — :py:class:`ResponseValidationException`."""
    try:
        return model.model_validate(data)
    except Exception as error:
        raise to_project_exception(error, operation=operation) from error


def parse_list(operation: Operation, model: type[M], items: Any, *, skip_invalid: str | None = None) -> list[M]:
    """
    Разбирает список ответа целиком; неверный тип списка или элемента — ResponseValidationException.

    :param skip_invalid: Поле ID элемента. Если задано, повреждённый элемент пропускается
        с предупреждением (ID и имена неверных полей, без значений). Нужно для списков, где GGSel
        реально присылает неполные элементы (чат с ``id_i: null``), как при опросе событий.
    """
    if not isinstance(items, list):
        raise ResponseValidationException(
            "GGSel API вернул список в неверном формате.",
            code=ErrorCode.INVALID_LIST_RESPONSE,
            context={"operation": operation},
        )
    parsed = []
    for index, item in enumerate(items):
        try:
            parsed.append(model.model_validate(response_data(item)))
        except ValidationError as error:
            if skip_invalid is not None:
                item_id = field(item, skip_invalid)
                item_id = item_id if isinstance(item_id, int) else None
                fields = sorted({".".join(map(str, issue["loc"])) for issue in error.errors()})
                logger.warning(
                    f"[{ErrorCode.INVALID_LIST_ITEM}] {operation}: элемент списка пропущен "
                    f"[{skip_invalid}: {item_id} | неверные поля: {', '.join(fields)}]"
                )
                continue
            raise ResponseValidationException(
                "GGSel API вернул элемент списка в неверном формате.",
                code=ErrorCode.INVALID_LIST_ITEM,
                cause=error,
                context={"operation": operation, "index": index},
            ) from error
    return parsed


def checked_payload(operation: Operation, response: Any) -> Any:
    """
    Проверяет ответ типизированного метода ggsel_py.

    - `UndetectedObject` — ответ не совпал со схемой ggsel_py (ошибка API без известной схемы
      или изменённый формат): :py:class:`ResponseValidationException`.
    - Объект V1 с `retval` не 0 — ошибка GGSel: :py:class:`ExternalServiceException`.
    """
    if isinstance(response, UndetectedObject):
        raise ResponseValidationException(
            "GGSel API вернул ответ в неожиданном формате.",
            context={"operation": operation},
        )
    if isinstance(response, GgselObject) and response.retval not in (0, None):
        raise ExternalServiceException(
            "GGSel API вернул ошибку при выполнении операции.",
            code=ErrorCode.GGSEL_API_ERROR,
            context={"operation": operation, "retval": response.retval},
        )
    return response


def ensure_success(operation: Operation, response: Any) -> Any:
    """`success_object`: явный ``success: false`` — ошибка GGSel, хотя HTTP-статус успешный."""
    if field(response, "success") is False:
        raise ExternalServiceException(
            "GGSel API не выполнил операцию.",
            code=ErrorCode.GGSEL_API_ERROR,
            context={"operation": operation},
        )
    return response


def validate_archive_timeout(timeout: float) -> None:
    """Проверяет срок ожидания до отправки команды архивации."""
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not isfinite(timeout) or timeout <= 0:
        raise ValidationException("Неверный срок ожидания архивации.", code=ErrorCode.INVALID_REQUEST_PARAMETER)


def require_ids(ids: tuple[int, ...], code: ErrorCode, subject: str) -> list[int]:
    """Проверяет непустой список целых ID до запроса."""
    if not ids or any(isinstance(item, bool) or not isinstance(item, int) for item in ids):
        raise ValidationException(
            f"Нужен хотя бы один целый ID ({subject}).",
            code=code,
        )
    return list(ids)


def v2_page(operation: Operation, model: type[M], response: Any) -> Page[M]:
    """Страница V2: `data` + `pagination` (`pagination_object`)."""
    response = checked_payload(operation, response)
    items = parse_list(operation, model, field(response, "data"))
    pagination = field(response, "pagination") or {}
    page = field(pagination, "page", 1) or 1
    total_pages = field(pagination, "total_pages")
    return Page(
        items=items,
        page=page,
        total_pages=total_pages,
        total_count=field(pagination, "total_count"),
        has_next=next_by_total(page, total_pages),
    )


class ApiSection:
    """Раздел ``bot.ggsel``: API и общий ContextCache того Bot, которому он принадлежит."""

    def __init__(self, api: Any, cache: ContextCache | None = None):
        self._api = api
        self._cache = cache

    @property
    def api(self) -> Any:
        return require_api(self._api)

    @property
    def v1(self) -> Any:
        return self.api.api_v1

    @property
    def v2(self) -> Any:
        return self.api.api_v2

    async def _call(self, operation: Operation, request: Awaitable[Any]) -> Any:
        return await call_ggsel_api(operation, request, api=self._api)

    async def _fetch(self, operation: Operation, request: Awaitable[Any]) -> Any:
        """Вызов типизированного метода с проверкой `checked_payload`."""
        return checked_payload(operation, await self._call(operation, request))

    async def _parse(
            self,
            operation: Operation,
            request: Awaitable[Any],
            model: type[M],
            attribute: str | None = None,
    ) -> M:
        response = await self._fetch(operation, request)
        return parse_model(operation, model, response_data(response, attribute))

    async def _context(self, context: Context[M], key: Hashable) -> M:
        """Загружает контекст через общий кэш Bot (TTL, один запрос на ключ) либо напрямую."""
        if self._cache is not None:
            value = await self._cache.get(context, self._api, key)
        else:
            value = await context.fetch(self._api, key)
        value.bind_api(self.api)
        return value

    def _invalidate(self, name: ContextName, *keys: Hashable) -> None:
        if self._cache is not None:
            for key in keys:
                self._cache.invalidate(name, key)
