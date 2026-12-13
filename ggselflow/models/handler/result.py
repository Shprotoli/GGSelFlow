from abc import abstractmethod
from asyncio import Lock, gather
from collections.abc import Generator, Hashable
from typing import TYPE_CHECKING, Any

from ggsel_py import GgselApiMaster
from pydantic import PrivateAttr

from ggselflow.api.contexts import Context, ContextCache, ContextName
from ggselflow.exceptions import ErrorCode, InvalidStateException, ResponseValidationException, ValidationException
from ggselflow.models.base import BaseSchema
from ggselflow.models.api import (
    ChatData,
    ChatHistoryData,
    InvoiceData,
    MessageData,
    OfferData,
    OfferOptionsData,
    OptionData,
    OptionVariantData,
    OrderData,
    ProductInfoData,
    UniqueCodeData,
)
from ggselflow.models.api.order import FeedbackData
from ggselflow.models.handler.context_interaction import InteractionChat
from ggselflow.models.handler.contexts import (
    CHAT_HISTORY_CONTEXT,
    OFFER_CONTEXT,
    OPTIONS_CONTEXT,
    ORDER_CONTEXT,
    PRODUCT_CONTEXT,
    UNIQUE_CODE_CONTEXT,
)

if TYPE_CHECKING:  # pragma: no cover
    from ggselflow.models.handler.offer_interaction import OfferHandle


def _context_names(names: tuple[ContextName | str, ...]) -> list[ContextName]:
    """Приводит имена контекстов к :py:class:`ContextName`; неизвестное имя — :py:class:`ValidationException`."""
    try:
        return [ContextName(name) for name in names]
    except ValueError as error:
        raise ValidationException(
            f"Неизвестный контекст. Допустимые имена: {', '.join(ContextName)}.",
            cause=error,
        ) from error


def _order_option_id(value: Any) -> int | None:
    """ID из ответа `order_info`: целое число или строка с цифрами; иначе None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value)
    return None


def selected_options(order: OrderData, offer_options: OfferOptionsData) -> OfferOptionsData:
    """
    Опции, выбранные в заказе: `order.options` (`id` опции, `user_data_id` варианта, `user_data`)
    сопоставляются с опциями товара. Остаются только выбранные варианты; выбор покупателя — в `value`.

    Опция или вариант, которых уже нет среди активных у товара (удалены или скрыты),
    не теряются: они строятся из данных заказа (название и выбранное значение).
    """
    by_id = {option.id: option for option in offer_options.options}
    selected: dict[int, OptionData] = {}
    values: dict[int, dict[str, None]] = {}
    variants: dict[int, dict[int, OptionVariantData]] = {}
    chosen_variants: set[tuple[int, int]] = set()
    for entry in order.options:
        option_id = _order_option_id(entry.get("id"))
        if option_id is None:
            continue
        variant_id = _order_option_id(entry.get("user_data_id"))
        user_data = entry.get("user_data")
        value = None if user_data is None else str(user_data)

        option = selected.get(option_id)
        if option is None:
            source = by_id.get(option_id)
            if source is None:
                name = entry.get("name")
                option = OptionData(id=option_id, title_ru=None if name is None else str(name))
            else:
                option = source.model_copy(update={"variants": []})
            selected[option_id] = option
            variants[option_id] = {item.id: item for item in source.variants} if source else {}
            values[option_id] = {}

        if value is not None:
            values[option_id][value] = None
        if variant_id and (option_id, variant_id) not in chosen_variants:
            chosen_variants.add((option_id, variant_id))
            variant = variants[option_id].get(variant_id)
            option.variants.append(variant or OptionVariantData(id=variant_id, title_ru=value))

    for option_id, option in selected.items():
        option.value = ", ".join(values[option_id]) or None
    return OfferOptionsData(options=list(selected.values()))


class OptionsContext:
    """
    ``result.options_ctx``: ``await`` — опции, выбранные в заказе события;
    ``await result.options_ctx.all`` — все опции товара события.
    """

    def __init__(self, result: "HandlerResult"):
        self._result = result

    def __await__(self) -> Generator[Any, None, OfferOptionsData]:
        return self._result._selected_options().__await__()

    @property
    def all(self):
        """Все активные опции и варианты товара события (`list_active_offer_options`)."""
        return self._result._all_options()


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
    result_api: Any

    _contexts: dict[ContextName, Any] = PrivateAttr(default_factory=dict)
    _context_keys: dict[ContextName, Hashable] = PrivateAttr(default_factory=dict)
    _context_locks: dict[ContextName, Lock] = PrivateAttr(default_factory=dict)
    _context_cache: ContextCache | None = PrivateAttr(default=None)
    # Момент обнаружения события по часам общего кэша; `None` — без требования к возрасту данных
    _detected_at: float | None = PrivateAttr(default=None)

    def bind_context_cache(self, cache: ContextCache | None) -> None:
        """Подключает общий кэш контекстов Bot; без него контексты кэшируются только в этом результате."""
        self._context_cache = cache

    @property
    def context_cache(self) -> ContextCache | None:
        """Общий кэш контекстов Bot, к которому привязан результат."""
        return self._context_cache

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
            if context.name in self._contexts:
                return self._contexts[context.name]
            if self._context_locks.get(context.name) is not lock:
                return await self._get_ctx(context, key)
            self._context_keys[context.name] = key
            if self._context_cache is not None:
                value = await self._context_cache.get(context, self.api, key, not_before=self._detected_at)
            else:
                value = await context.fetch(self.api, key)
            if context.name == ContextName.UNIQUE_CODE and value.inv != self.chat_id:
                if self._context_locks.get(context.name) is lock:
                    self.invalidate(ContextName.UNIQUE_CODE)
                raise ResponseValidationException(
                    "Код относится к другому заказу.",
                    code=ErrorCode.INVALID_UNIQUE_CODE,
                )
            value.bind_api(self.api)
            # invalidate мог отвязать запрос во время ожидания. Его результат нужен только старым читателям.
            if self._context_locks.get(context.name) is lock:
                self._contexts[context.name] = value
            return value

    def invalidate(self, *names: ContextName | str) -> None:
        """
        Сбрасывает загруженные контексты (все — без аргументов): следующее обращение
        выполнит новый запрос. Запись общего кэша Bot по тому же ключу тоже удаляется.
        """
        names = _context_names(names) if names else list(ContextName)
        if ContextName.REVIEW in names:
            # Отзыв берётся из заказа: свежий отзыв требует нового `order_info`
            names.append(ContextName.ORDER)
        if ContextName.ORDER in names and ContextName.UNIQUE_CODE not in names:
            names.append(ContextName.UNIQUE_CODE)
        for name in names:
            self._contexts.pop(name, None)
            self._context_locks.pop(name, None)
            key = self._context_keys.pop(name, None)
            if self._context_cache is not None and key is not None:
                self._context_cache.invalidate(name, key)

    async def prefetch(self, *names: ContextName | str) -> None:
        """Загружает несколько контекстов параллельно, например ``await result.prefetch("order", "product")``."""
        names = _context_names(names)
        missing = [name for name in names if not hasattr(type(self), f"{name}_ctx")]
        if missing:
            raise ValidationException(
                f"У результата события нет контекста: {', '.join(missing)}.",
                context={"contexts": [str(name) for name in missing]},
            )
        await gather(*(getattr(self, f"{name}_ctx") for name in names))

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

        from ggselflow.api.sections.orders import normalize_unique_code

        return await self._get_ctx(UNIQUE_CODE_CONTEXT, normalize_unique_code(unique_code))

    @property
    async def product_ctx(self) -> ProductInfoData:
        """Подробные данные товара (`product_info`): цена, наличие, описание, статистика продаж."""
        return await self._get_ctx(PRODUCT_CONTEXT, self.product_id)

    @property
    async def chat_history_ctx(self) -> ChatHistoryData:
        """Последние сообщения чата заказа (до 100): `list_messages` без флага `newer`."""
        return await self._get_ctx(CHAT_HISTORY_CONTEXT, self.chat_id)

    @property
    async def offer_ctx(self) -> OfferData:
        """Оффер V2 товара события (`get_offer`): статус, цена, остаток, настройки выдачи."""
        return await self._get_ctx(OFFER_CONTEXT, self.product_id)

    @property
    def options_ctx(self) -> "OptionsContext":
        """
        Опции заказа события: ``await result.options_ctx`` — только то, что выбрал покупатель
        (выбранные варианты и введённые значения в `OptionData.value`).

        ``await result.options_ctx.all`` — все активные опции и варианты товара события
        (`list_active_offer_options`), как они настроены в кабинете.
        """
        return OptionsContext(self)

    async def _all_options(self) -> OfferOptionsData:
        return await self._get_ctx(OPTIONS_CONTEXT, self.product_id)

    async def _selected_options(self) -> OfferOptionsData:
        order, offer_options = await gather(self.order_ctx, self._all_options())
        return selected_options(order, offer_options)

    @property
    async def review_ctx(self) -> FeedbackData | None:
        """
        Отзыв покупателя на заказ этого события; ``None`` — отзыва нет (или он удалён).

        Берётся из `order_ctx` (`order_info` заказа), поэтому отдельного запроса не делает.
        Все отзывы о товаре — ``bot.ggsel.reviews``.
        """
        return (await self.order_ctx).review

    async def check_unique_code(self, code: str) -> UniqueCodeData:
        """
        Проверяет произвольный уникальный код, например присланный покупателем в чате.

        В отличие от `unique_code_ctx` результат не запоминается в этом событии:
        каждый код — свой ключ общего кэша Bot.
        """
        # Импорт внутри метода: разделы API импортируют модели, а модели — этот модуль
        from ggselflow.api.sections.orders import normalize_unique_code

        code = normalize_unique_code(code)
        if self._context_cache is not None:
            value = await self._context_cache.get(UNIQUE_CODE_CONTEXT, self.api, code)
        else:
            value = await UNIQUE_CODE_CONTEXT.fetch(self.api, code)
        value.bind_api(self.api)
        return value

    @property
    def offer(self) -> "OfferHandle":
        """Действия с оффером товара события: ``await result.offer.pause()``, ``result.offer.stock()``."""
        from ggselflow.models.handler.offer_interaction import OfferHandle

        return OfferHandle(self)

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
