from abc import abstractmethod, ABC

import ggselflow.globals as gg_globals
from ggsel_py.tools.handlers import ApiResult


class InteractionMessage(ABC):
    async def answer(self, message: str) -> ApiResult:
        return await gg_globals.ggsel_api.api_v1.chats.create_message_without_file(
            self.invoice_id,
            message,
        )

    @property
    @abstractmethod
    def invoice_id(self) -> int:
        raise NotImplementedError
