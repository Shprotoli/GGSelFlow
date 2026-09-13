from abc import ABC, abstractmethod

from ggsel_py.schemas.v1.info_order_object import InfoOrderObject
from ggsel_py.schemas.v1.unique_code_object import UniqueCodeObject
from ggsel_py.tools.handlers import ApiResult

from ggselflow.other.tool.project.validation import call_ggsel_api, require_api


class Context(ABC):
    CONTEXT_NAME: str

    @classmethod
    @abstractmethod
    async def fetch(cls, *args, **kwargs) -> ApiResult:
        raise NotImplementedError


class OrderContext(Context):
    CONTEXT_NAME = "_order_context"

    @classmethod
    async def fetch(cls, api_ctx, invoice_id: int | str) -> InfoOrderObject:
        api = require_api(api_ctx)
        return await call_ggsel_api(
            "order_info",
            api.api_v1.orders.order_info(invoice_id=invoice_id),
        )


class UniqueCodeContext(Context):
    CONTEXT_NAME = "_unique_code_context"

    @classmethod
    async def fetch(cls, api_ctx, unique_code: str) -> UniqueCodeObject:
        api = require_api(api_ctx)
        return await call_ggsel_api(
            "check_unique_code",
            api.api_v1.orders.check_unique_code(unique_code=unique_code),
        )
