from abc import abstractmethod, ABC

from ggsel_py.tools.handlers import ApiResult

from ggselflow.exceptions import ValidationException
from ggselflow.other.tool.project.validation import call_ggsel_api


class InteractionChat(ABC):
    """
    Класс, содержащий методы и объекты, для контекста, предполагающий работу с сообщениями
    """

    async def answer(self, message: str) -> ApiResult:
        if not isinstance(message, str):
            raise ValidationException(
                "Текст сообщения должен быть строкой.",
                code="INVALID_MESSAGE",
            )
        return await call_ggsel_api(
            "create_message_without_file",
            self.api.api_v1.chats.create_message_without_file(
                self.chat_id,
                message,
            ),
        )

    @property
    @abstractmethod
    def chat_id(self) -> int: raise NotImplementedError
