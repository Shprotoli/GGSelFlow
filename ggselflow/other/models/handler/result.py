from typing import TypedDict

from ggselflow.other.context import Context, OrderContext
from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.handler.order import OrderData, InvoiceData
from ggselflow.other.models.handler.context_interaction import InteractionMessage


class HandlerResult(BaseSchema):
    result_api: TypedDict

    _order_context: OrderData | None = None

    async def _get_ctx(
            self,
            context: type[Context],
            **kwargs,
    ):
        title = context.CONTEXT_NAME
        ctx = getattr(self, title)

        if ctx is None:
            await self._load_ctx(context, **kwargs)
            ctx = getattr(self, title)

        return ctx

    async def _load_ctx(
            self,
            context: type[Context],
            **kwargs,
    ):
        result_api = await context.fetch(**kwargs)

        setattr(
            self,
            context.CONTEXT_NAME,
            OrderData.model_validate(result_api.content),
        )


class OrderHandlerResult(HandlerResult, InteractionMessage):
    result_api: InvoiceData

    @property
    async def order(self) -> OrderData:
        kwargs_ctx = {
            "ctx_api": self.ctx_api,
            "invoice_id": self.result_api.invoice_id
        }

        return await self._get_ctx(
            OrderContext,
            **kwargs_ctx,
        )

    @property
    def chat_id(self) -> int:
        return self.result_api.invoice_id