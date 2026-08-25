from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.handler.message import MessageData, OrderData, ProductData, UniqueCodeData
from ggselflow.other.models.handler.context.context_interaction import InteractionMessage


class MessageContext(BaseSchema, InteractionMessage):
    message: MessageData
    order: OrderData
    product: ProductData
    unique_code: UniqueCodeData

    @property
    def chat_id(self) -> int: return self.unique_code.invoice_id

    @property
    def product_id(self) -> int: return self.unique_code.product_id

    @property
    def text(self) -> str: return self.message.text
