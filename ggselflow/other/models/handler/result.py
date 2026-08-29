from abc import abstractmethod
from typing import TypedDict

from ggselflow.other.context import Context, OrderContext, UniqueCodeContext
from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.api import OrderData, InvoiceData, MessageData, ChatData, UniqueCodeData
from ggselflow.other.models.handler.context_interaction import InteractionMessage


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
    @abstractmethod
    def chat_id(self) -> int:
        raise NotImplementedError

    @property
    async def order(self) -> OrderData:
        return await self._get_ctx(
            OrderContext,
            OrderData,
            ctx_api=self.ctx_api,
            invoice_id=self.chat_id,
        )

    @property
    async def unique_code(self) -> UniqueCodeData:
        return await self._get_ctx(
            UniqueCodeContext,
            UniqueCodeData,
            ctx_api=self.ctx_api,
            unique_code=(await self.order).name,
        )


class OrderHandlerResult(HandlerResult, InteractionMessage):
    result_api: InvoiceData

    @property
    async def invoice(self) -> InvoiceData:
        return self.result_api

    @property
    def chat_id(self) -> int:
        return self.result_api.invoice_id


class MessageHandlerResult(HandlerResult, InteractionMessage):
    chat: ChatData
    result_api: MessageData

    @property
    async def message(self) -> MessageData:
        return self.result_api

    @property
    def text(self) -> str: return self.result_api.message

    @property
    def chat_id(self) -> int:
        return self.chat.id_i
