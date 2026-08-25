from abc import abstractmethod, ABC

import ggselflow.globals as gg_globals
from ggsel_py.tools.handlers import ApiResult


class InteractionMessage(ABC):
    """
    Класс, содержащий методы и объекты, для контекста, предполагающий работу с сообщениями
    """

    async def answer(self, message: str) -> ApiResult:
        return await gg_globals.ggsel_api.api_v1.chats.create_message_without_file(
            self.chat_id,
            message,
        )

    @property
    @abstractmethod
    def chat_id(self) -> int: raise NotImplementedError
