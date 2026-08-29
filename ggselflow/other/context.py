from ggsel_py.schemas.v1.info_order_object import InfoOrderObject
from ggsel_py.tools.handlers import ApiResult


class Context:
    CONTEXT_NAME: str

    @classmethod
    async def fetch(cls, *args, **kwargs) -> ApiResult:
        pass


class OrderContext(Context):
    CONTEXT_NAME = "_order_context"

    @classmethod
    async def fetch(cls, ctx_api, invoice_id) -> InfoOrderObject:
        return await ctx_api.api_v1.orders.order_info(invoice_id=invoice_id)
