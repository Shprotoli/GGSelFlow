from abc import abstractmethod, ABC

from ggsel_py.tools.handlers import ApiResult

from ggselflow.enums import Operation
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.api.calls import call_ggsel_api


class InteractionChat(ABC):
    """
    Класс, содержащий методы и объекты, для контекста, предполагающий работу с сообщениями
    """

    async def answer(self, message: str) -> ApiResult:
        if not isinstance(message, str):
            raise ValidationException(
                "Текст сообщения должен быть строкой.",
                code=ErrorCode.INVALID_MESSAGE,
            )
        return await call_ggsel_api(
            Operation.CREATE_MESSAGE,
            self.api.api_v1.chats.create_message_without_file(
                self.chat_id,
                message,
            ),
            api=self.api,
        )

    @property
    @abstractmethod
    def chat_id(self) -> int: raise NotImplementedError
