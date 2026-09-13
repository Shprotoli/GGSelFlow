from ggsel_py.schemas.v1.info_order_object import InfoOrderObject
from ggsel_py.schemas.v1.unique_code_object import UniqueCodeObject
from ggsel_py.tools.handlers import ApiResult


class Context:
    CONTEXT_NAME: str

    @classmethod
    async def fetch(cls, *args, **kwargs) -> ApiResult:
        pass


class OrderContext(Context):
    CONTEXT_NAME = "_order_context"

    @classmethod
    async def fetch(cls, api_ctx, invoice_id: int | str) -> InfoOrderObject:
        return await api_ctx.api_v1.orders.order_info(invoice_id=invoice_id)


class UniqueCodeContext(Context):
    CONTEXT_NAME = "_unique_code_context"

    @classmethod
    async def fetch(cls, api_ctx, unique_code: str) -> UniqueCodeObject:
        return await api_ctx.api_v1.orders.check_unique_code(unique_code=unique_code)
