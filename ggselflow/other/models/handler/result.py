from abc import abstractmethod
from typing import TypedDict

from asyncio import Lock
from pydantic import PrivateAttr

from ggselflow.other.context import Context, OrderContext, UniqueCodeContext
from ggselflow.exceptions import InvalidStateException
from ggselflow.other.tool.project.validation import to_project_exception
from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.api import OrderData, InvoiceData, MessageData, ChatData, UniqueCodeData
from ggselflow.other.models.handler.context_interaction import InteractionChat


class HandlerResult(BaseSchema):
    result_api: TypedDict

    _order_context: OrderData | None = None
    _unique_code_context: UniqueCodeData | None = None
    _context_locks: dict[str, Lock] = PrivateAttr(default_factory=dict)

    async def _get_ctx(
            self,
            context: type[Context],
            model: type[BaseSchema],
            **kwargs,
    ):
        title = context.CONTEXT_NAME
        ctx = getattr(self, title)

        if ctx is not None:
            return ctx

        lock = self._context_locks.setdefault(title, Lock())
        async with lock:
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

        try:
            result = model.model_validate(data)
        except Exception as error:
            raise to_project_exception(
                error,
                operation=context.__name__,
            ) from error

        result.bind_api(self.api)
        setattr(self, context.CONTEXT_NAME, result)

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
        unique_code = (await self.order_ctx).name
        if not isinstance(unique_code, str) or not unique_code.strip():
            raise InvalidStateException(
                "У заказа отсутствует уникальный код.",
                code="MISSING_UNIQUE_CODE",
            )

        ctx = await self._get_ctx(
            UniqueCodeContext,
            UniqueCodeData,
            api_ctx=self.api,
            unique_code=unique_code,
        )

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
