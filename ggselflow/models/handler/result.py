from abc import abstractmethod
from asyncio import Lock, gather
from collections.abc import Hashable
from typing import Any, TypedDict

from ggsel_py import GgselApiMaster
from pydantic import PrivateAttr

from ggselflow.api.contexts import Context, ContextCache, ContextName
from ggselflow.exceptions import ErrorCode, InvalidStateException, ValidationException
from ggselflow.models.base import BaseSchema
from ggselflow.models.api import (
    ChatData,
    ChatHistoryData,
    InvoiceData,
    MessageData,
    OrderData,
    ProductInfoData,
    UniqueCodeData,
)
from ggselflow.models.handler.context_interaction import InteractionChat
from ggselflow.models.handler.contexts import (
    CHAT_HISTORY_CONTEXT,
    ORDER_CONTEXT,
    PRODUCT_CONTEXT,
    UNIQUE_CODE_CONTEXT,
)


def _context_names(names: tuple[ContextName | str, ...]) -> list[ContextName]:
    """Приводит имена контекстов к :py:class:`ContextName`; неизвестное имя — :py:class:`ValidationException`."""
    try:
        return [ContextName(name) for name in names]
    except ValueError as error:
        raise ValidationException(
            f"Неизвестный контекст. Допустимые имена: {', '.join(ContextName)}.",
            cause=error,
        ) from error


class HandlerResult(BaseSchema):
    """
    Результат события с ленивыми контекстами (``await result.order_ctx`` и т. д.).

    Контекст загружается при первом обращении и дальше берётся из памяти результата.
    Результаты одного Bot делят общий :py:class:`ContextCache`: два сообщения одного заказа
    выполнят один запрос `order_info`, а одновременные обращения ждут один и тот же запрос.
    Товар общий для всех заказов и чатов с тем же ID товара. Историю чата (`fresh_per_event`)
    событие получает только загруженную после своего обнаружения: история более позднего
    сообщения содержит это сообщение.
    """
    result_api: TypedDict

    _contexts: dict[ContextName, Any] = PrivateAttr(default_factory=dict)
    _context_keys: dict[ContextName, Hashable] = PrivateAttr(default_factory=dict)
    _context_locks: dict[ContextName, Lock] = PrivateAttr(default_factory=dict)
    _context_cache: ContextCache | None = PrivateAttr(default=None)
    # Момент обнаружения события по часам общего кэша; `None` — без требования к возрасту данных
    _detected_at: float | None = PrivateAttr(default=None)

    def bind_context_cache(self, cache: ContextCache | None) -> None:
        """Подключает общий кэш контекстов Bot; без него контексты кэшируются только в этом результате."""
        self._context_cache = cache

    def bind(
            self,
            api: GgselApiMaster,
            cache: ContextCache | None = None,
            detected_at: float | None = None,
    ) -> None:
        """
        Привязывает результат к API и кэшу контекстов обработавшего его Bot.

        :param detected_at: Момент обнаружения события по часам `cache` (:py:meth:`ContextCache.now`);
            по умолчанию — момент привязки.
        """
        self.bind_api(api)
        self.bind_context_cache(cache)
        if cache is not None:
            self._detected_at = cache.now() if detected_at is None else detected_at

    async def _get_ctx(self, context: Context, key: Hashable) -> Any:
        if context.name in self._contexts:
            return self._contexts[context.name]

        lock = self._context_locks.setdefault(context.name, Lock())
        async with lock:
            if context.name not in self._contexts:
                if self._context_cache is not None:
                    value = await self._context_cache.get(context, self.api, key, not_before=self._detected_at)
                else:
                    value = await context.fetch(self.api, key)
                value.bind_api(self.api)
                self._contexts[context.name] = value
                self._context_keys[context.name] = key

        return self._contexts[context.name]

    def invalidate(self, *names: ContextName | str) -> None:
        """
        Сбрасывает загруженные контексты (все — без аргументов): следующее обращение
        выполнит новый запрос. Запись общего кэша Bot по тому же ключу тоже удаляется.
        """
        for name in _context_names(names) if names else ContextName:
            self._contexts.pop(name, None)
            key = self._context_keys.pop(name, None)
            if self._context_cache is not None and key is not None:
                self._context_cache.invalidate(name, key)

    async def prefetch(self, *names: ContextName | str) -> None:
        """Загружает несколько контекстов параллельно, например ``await result.prefetch("order", "product")``."""
        await gather(*(getattr(self, f"{name}_ctx") for name in _context_names(names)))

    @property
    async def order_ctx(self) -> OrderData:
        """Полные данные заказа (`order_info`): покупатель, сумма, опции, отзыв, состояние кода."""
        return await self._get_ctx(ORDER_CONTEXT, self.chat_id)

    @property
    async def unique_code_ctx(self) -> UniqueCodeData:
        """Проверка уникального кода заказа (`check_unique_code`); код берётся из `order_ctx`."""
        unique_code = (await self.order_ctx).unique_code
        if not isinstance(unique_code, str) or not unique_code.strip():
            raise InvalidStateException(
                "У заказа отсутствует уникальный код.",
                code=ErrorCode.MISSING_UNIQUE_CODE,
            )

        return await self._get_ctx(UNIQUE_CODE_CONTEXT, unique_code)

    @property
    async def product_ctx(self) -> ProductInfoData:
        """Подробные данные товара (`product_info`): цена, наличие, описание, статистика продаж."""
        return await self._get_ctx(PRODUCT_CONTEXT, self.product_id)

    @property
    async def chat_history_ctx(self) -> ChatHistoryData:
        """Последние сообщения чата заказа (до 100): `list_messages` без флага `newer`."""
        return await self._get_ctx(CHAT_HISTORY_CONTEXT, self.chat_id)

    @property
    @abstractmethod
    def chat_id(self) -> int:
        raise NotImplementedError

    @property
    @abstractmethod
    def product_id(self) -> int:
        raise NotImplementedError


class OrderHandlerResult(HandlerResult, InteractionChat):
    result_api: InvoiceData

    @property
    async def invoice_ctx(self) -> InvoiceData:
        """Метод, возвращающий краткую информацию о заказе"""
        return self.result_api

    @property
    def chat_id(self) -> int:
        return self.result_api.invoice_id

    @property
    def product_id(self) -> int:
        return self.result_api.product.id


class MessageHandlerResult(HandlerResult, InteractionChat):
    chat: ChatData
    result_api: MessageData

    @property
    async def message_ctx(self) -> MessageData:
        return self.result_api

    @property
    def message(self) -> str:
        """Метод для получения текста сообщения"""
        return self.result_api.message

    @property
    def chat_id(self) -> int:
        return self.chat.id_i

    @property
    def product_id(self) -> int:
        return self.chat.product
