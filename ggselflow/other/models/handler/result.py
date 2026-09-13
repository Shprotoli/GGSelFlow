from abc import abstractmethod
from typing import TypedDict

from ggselflow.other.context import Context, OrderContext, UniqueCodeContext
from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.api import OrderData, InvoiceData, MessageData, ChatData, UniqueCodeData
from ggselflow.other.models.handler.context_interaction import InteractionChat


class HandlerResult(BaseSchema):
    result_api: TypedDict

    _order_context: OrderData | None = None
    _unique_code_context: ChatData | None = None

    async def _get_ctx(
            self,
            context: type[Context],
            model: type[BaseSchema],
            **kwargs,
    ):
        title = context.CONTEXT_NAME
        ctx = getattr(self, title)

        if ctx is None:
            await self._load_ctx(context, model, **kwargs)
            ctx = getattr(self, title)

        return ctx

    async def _load_ctx(
            self,
            context: type[Context],
            model: type[BaseSchema],
            **kwargs,
    ):
        result_api = await context.fetch(**kwargs)

        if hasattr(result_api, "content"):
            data = result_api.content
        elif hasattr(result_api, "__dict__"):
            data = vars(result_api)
        else:
            data = result_api

        setattr(
            self,
            context.CONTEXT_NAME,
            model.model_validate(data),
        )

    @property
    async def order_ctx(self) -> OrderData:
        return await self._get_ctx(
            OrderContext,
            OrderData,
            api_ctx=self.api,
            invoice_id=self.chat_id,
        )

    @property
    async def unique_code_ctx(self) -> UniqueCodeData:
        # todo: Вернуть нормальную ошибку если ответ 404
        #  подробнее: Метод API V1 (https://seller.ggsel.com/docs/check-unique-code) возвращает информацию о заказе по его уникальному коду.
        #  Заказ доступен в этой ручке только в статусах «оплачен» и «завершён». Во всех остальных статусах заказа,
        #  а также при невалидном значении unique_code возвращается ошибка 404.
        #  unique_code — UUID в каноническом формате 8-4-4-4-12: только строчные символы 0-9a-f, дефисы обязательны.
        #  Пример валидного значения: 123e4567-e89b-12d3-a456-426614174000. Код в верхнем регистре, без дефисов,
        #  в фигурных скобках или других символах считается невалидным — вернётся 404.
        #  ggsel не автоматизирует выдачу товара по уникальным кодам, поэтому проверка на вашей стороне обязательна:
        #   1) Проверьте HTTP-статус ответа (200 / 404 / 401).
        #   2) Сверьте inv (уникальный номер заказа) и name_invoice (ваш unique_code из системы GGSel).
        #  Сохраняйте inv у себя: если по этому номеру заказа вы уже делали выдачу — не выдавайте товар повторно,
        #  сначала проверьте статус предыдущей выдачи.
        #   3) Проверьте состояние кода в объекте unique_code_state, поле state:
        #     1 — заказ оплачен;
        #     3 — заказ успешно выполнен.
        #  Повторный запрос с тем же unique_code вернёт актуальное состояние заказа: тело ответа то же, меняется только state.
        #  Если заказ выйдет из статусов «оплачен»/«завершён» (возврат, отмена и т.п.), метод начнёт возвращать 404.
        ctx = await self._get_ctx(
            UniqueCodeContext,
            UniqueCodeData,
            api_ctx=self.api,
            unique_code=(await self.order_ctx).name,
        )
        print(ctx)

        return ctx

    @property
    @abstractmethod
    def chat_id(self) -> int:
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
