from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.handler.order import OrderData, ProductData
from ggselflow.other.models.handler.context.context_interaction import InteractionMessage


class OrderContext(BaseSchema, InteractionMessage):
    order: OrderData
    product: ProductData

    @property
    def chat_id(self) -> int: return self.order.content_id
