"""Раздел ``bot.ggsel.options(offer_id)``: опции и варианты оффера Seller API V2."""
from __future__ import annotations

from asyncio import sleep, timeout as time_limit
from collections.abc import Mapping
from json import dumps, loads
from typing import Any

from ggsel_py.tools import handlers as ggsel_handlers

from ggselflow.api.contexts import ContextName, response_data
from ggselflow.api.sections.base import ApiSection, ensure_success, parse_list, require_ids, validate_archive_timeout
from ggselflow.api.sections.jobs import Jobs
from ggselflow.enums import Locale, Operation, VisibilityStatus
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ResponseValidationException, ValidationException
from ggselflow.models.api.job import AsyncJobData
from ggselflow.models.api.option import (
    OfferOptionsData,
    OptionCreate,
    OptionData,
    OptionVariantData,
    VariantUpsert,
    option_payload,
)
from ggselflow.models.handler.contexts import OPTIONS_CONTEXT


def visibility_items(statuses: Mapping[int, VisibilityStatus | str]) -> list[dict[str, Any]]:
    """`{id: статус}` → тело `batch_visibility`; пустой словарь или неизвестный статус — ошибка до запроса."""
    if not statuses:
        raise ValidationException(
            "Не переданы опции или варианты.",
            code=ErrorCode.INVALID_OPTION_PAYLOAD,
        )
    items = []
    for item_id, status in statuses.items():
        require_ids((item_id,), ErrorCode.INVALID_OPTION_PAYLOAD, "опции или варианты")
        try:
            items.append({"id": item_id, "status": str(VisibilityStatus(status))})
        except ValueError as error:
            raise ValidationException(
                "Неизвестный статус видимости.",
                code=ErrorCode.INVALID_OPTION_PAYLOAD,
                cause=error,
                context={"id": item_id},
            ) from error
    return items


def as_list(value: Any) -> list[Any]:
    """`data` ответа создания: один объект или список."""
    return value if isinstance(value, list) else [value]


def archive_options_request(options: Any, offer_id: int, ids: list[int] | None, *, delete_all: bool, locale):
    """
    Запрос `archive_options` с ключом `option_ids`.

    ggsel_py отправляет ID в ключе `options_ids`, и GGSel отвечает `INVALID_OPERATION`; с `option_ids`
    опции удаляются (проверено на живом API). Запрос собирается описанием метода ggsel_py, в теле
    меняется только имя ключа, ответ разбирается схемой метода через общий клиент ggsel_py.
    Для `delete_all` ID не передаются, и тело остаётся как в ggsel_py (так оно работает).
    """
    endpoint = type(options).archive_options
    spec = endpoint.build(options, offer_id, options_ids=ids, locale=locale, delete_all=delete_all)
    if ids is not None:
        payload = loads(spec["data"])
        payload["option_ids"] = payload.pop("options_ids")
        spec["data"] = dumps(payload)
    return ggsel_handlers.async_request_and_parse(options.client, lambda: spec, endpoint.schema)


class Options(ApiSection):
    def __init__(self, api: Any, cache=None, *, offer_id: int, jobs: Jobs | None = None):
        super().__init__(api, cache)
        self.offer_id = offer_id
        self._jobs = jobs if jobs is not None else Jobs(api, cache)

    async def list(self) -> OfferOptionsData:
        """Активные опции оффера (`list_active_offer_options`) через общий кэш Bot — то же, что `options_ctx.all`."""
        return await self._context(OPTIONS_CONTEXT, self.offer_id)

    async def get(self, option_id: int, *, locale: Locale | str = Locale.RU) -> OptionData:
        """Опция по ID, включая скрытые варианты (`view_option`)."""
        return await self._parse(
            Operation.VIEW_OPTION,
            self.v2.options.view_option(offer_id=self.offer_id, id=option_id, locale=locale),
            OptionData,
            "data",
        )

    async def create(self, *options: OptionCreate, locale: Locale | str = Locale.RU) -> list[OptionData]:
        """Создаёт опции оффера (`create_many`)."""
        response = await self._fetch(
            Operation.CREATE_OPTIONS,
            self.v2.options.create_many(
                offer_id=self.offer_id,
                body=option_payload(options, "options"),
                locale=locale,
            ),
        )
        self._forget()
        return parse_list(Operation.CREATE_OPTIONS, OptionData, as_list(response_data(response, "data")))

    async def archive(
            self,
            *option_ids: int,
            wait: bool = True,
            timeout: float = 60,
            locale: Locale | str = Locale.RU,
    ) -> None:
        """
        Убирает опции по ID (`archive_options`).

        GGSel удаляет опции фоновой задачей: с `wait=True` метод ждёт, пока опций не станет
        в списке активных (не дольше `timeout` секунд).
        """
        ids = require_ids(option_ids, ErrorCode.INVALID_OPTION_PAYLOAD, "опции")
        if wait:
            validate_archive_timeout(timeout)
        await self._archive_options(ids, delete_all=False, locale=locale)
        if wait:
            await self._wait_options_gone(set(ids), timeout)

    async def archive_all(self, *, wait: bool = True, timeout: float = 60, locale: Locale | str = Locale.RU) -> None:
        """Убирает все опции оффера; с `wait=True` ждёт, пока список активных опций не опустеет."""
        if wait:
            validate_archive_timeout(timeout)
        await self._archive_options(None, delete_all=True, locale=locale)
        if wait:
            await self._wait_options_gone(None, timeout)

    async def _wait_options_gone(self, ids: set[int] | None, timeout: float) -> None:
        """Ждёт, пока опций `ids` (``None`` — всех) не будет среди активных; пауза растёт вдвое до 2 с."""
        delay = 0.25
        left = None
        try:
            async with time_limit(timeout):
                while True:
                    self._forget()
                    options = (await self.list()).options
                    left = len(options) if ids is None else sum(option.id in ids for option in options)
                    if not left:
                        return
                    await sleep(delay)
                    delay = min(delay * 2, 2.0)
        except TimeoutError as error:
            self._forget()
            raise ExternalServiceException(
                "GGSel не убрал опции за отведённое время.",
                code=ErrorCode.ASYNC_JOB_TIMEOUT,
                context={"operation": Operation.ARCHIVE_OPTIONS, "left": left, "timeout": timeout},
            ) from error

    async def set_visibility(
            self,
            statuses: Mapping[int, VisibilityStatus | str],
            *,
            locale: Locale | str = Locale.RU,
    ) -> None:
        """
        Показывает или скрывает опции: `{option_id: VisibilityStatus}` (`batch_update_options_visibility`).

        Обязательную опцию (в том числе любую radio_button) GGSel скрыть не даёт: `INVALID_OPERATION`.
        """
        # Метод ggsel_py без схемы ответа (`@endpoint(None)`): успех приходит как UndetectedObject
        # или CompletedResponseObject, ошибки GGSel распознаёт call_ggsel_api
        await self._call(
            Operation.OPTIONS_VISIBILITY,
            self.v2.options.batch_update_options_visibility(
                offer_id=self.offer_id,
                options=visibility_items(statuses),
                locale=locale,
            ),
        )
        self._forget()

    async def upsert_variants(
            self,
            option_id: int,
            *variants: VariantUpsert,
            locale: Locale | str = Locale.RU,
    ) -> list[OptionVariantData]:
        """Создаёт варианты без `id` и изменяет варианты с `id` (`create_or_update_variants`)."""
        response = await self._fetch(
            Operation.UPSERT_VARIANTS,
            self.v2.options.create_or_update_variants(
                offer_id=self.offer_id,
                option_id=option_id,
                body=option_payload(variants, "variants"),
                locale=locale,
            ),
        )
        self._forget()
        return parse_list(Operation.UPSERT_VARIANTS, OptionVariantData, as_list(response_data(response, "data")))

    async def archive_variants(
            self,
            option_id: int,
            *variant_ids: int,
            wait: bool = True,
            timeout: float = 60,
            locale: Locale | str = Locale.RU,
    ) -> AsyncJobData | str:
        """
        Убирает варианты опции (`archive_option_variants_asynchronously`).

        GGSel выполняет удаление фоновой задачей. С `wait=True` метод дожидается её завершения
        и возвращает результат задачи, с `wait=False` — сразу возвращает `job_id`.
        """
        ids = require_ids(variant_ids, ErrorCode.INVALID_OPTION_PAYLOAD, "варианты")
        return await self._archive_variants(option_id, ids, delete_all=False, wait=wait, timeout=timeout, locale=locale)

    async def archive_all_variants(
            self,
            option_id: int,
            *,
            wait: bool = True,
            timeout: float = 60,
            locale: Locale | str = Locale.RU,
    ) -> AsyncJobData | str:
        """Убирает все варианты опции; ожидание — как у :py:meth:`archive_variants`."""
        return await self._archive_variants(option_id, None, delete_all=True, wait=wait, timeout=timeout, locale=locale)

    async def set_variants_visibility(
            self,
            option_id: int,
            statuses: Mapping[int, VisibilityStatus | str],
            *,
            locale: Locale | str = Locale.RU,
    ) -> None:
        """Показывает или скрывает варианты опции: `{variant_id: VisibilityStatus}`."""
        # Метод ggsel_py без схемы ответа (`@endpoint(None)`): успех приходит как UndetectedObject
        # или CompletedResponseObject, ошибки GGSel распознаёт call_ggsel_api
        await self._call(
            Operation.VARIANTS_VISIBILITY,
            self.v2.options.batch_update_variants_visibility(
                offer_id=self.offer_id,
                option_id=option_id,
                variants=visibility_items(statuses),
                locale=locale,
            ),
        )
        self._forget()

    async def _archive_options(self, ids: list[int] | None, *, delete_all: bool, locale) -> None:
        response = await self._fetch(
            Operation.ARCHIVE_OPTIONS,
            archive_options_request(self.v2.options, self.offer_id, ids, delete_all=delete_all, locale=locale),
        )
        ensure_success(Operation.ARCHIVE_OPTIONS, response)
        self._forget()

    async def _archive_variants(
            self,
            option_id: int,
            ids: list[int] | None,
            *,
            delete_all: bool,
            wait: bool,
            timeout: float,
            locale,
    ) -> AsyncJobData | str:
        if wait:
            validate_archive_timeout(timeout)
        response = await self._fetch(
            Operation.ARCHIVE_VARIANTS,
            self.v2.options.archive_option_variants_asynchronously(
                offer_id=self.offer_id,
                option_id=option_id,
                option_variant_ids=ids,
                locale=locale,
                delete_all=delete_all,
            ),
        )
        ensure_success(Operation.ARCHIVE_VARIANTS, response)
        self._forget()
        job_id = getattr(response, "job_id", None)
        if not isinstance(job_id, str) or not job_id:
            raise ResponseValidationException(
                "GGSel API не вернул ID фоновой задачи.",
                context={"operation": Operation.ARCHIVE_VARIANTS},
            )
        if not wait:
            return job_id
        try:
            return await self._jobs.wait(job_id, timeout=timeout)
        finally:
            # Варианты могли уже исчезнуть, даже если ожидание прервалось
            self._forget()

    def _forget(self) -> None:
        self._invalidate(ContextName.OPTIONS, self.offer_id)
        self._invalidate(ContextName.OFFER, self.offer_id)
