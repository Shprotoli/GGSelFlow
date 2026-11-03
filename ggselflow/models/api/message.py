from ggselflow.models.base import BaseSchema


class MessageData(BaseSchema):
    id: int
    message: str
    buyer: int
    seller: int
    date_written: str
    is_img: int | None = None
    deleted: int | None = None
    date_seen: str | None = None
    is_file: int | None = None
    filename: str | None = None
    url: str | None = None
    preview: str | None = None

    @property
    def from_buyer(self) -> bool:
        """``True`` для сообщения покупателя, ``False`` — для сообщения продавца."""
        return bool(self.buyer)


class ChatHistoryData(BaseSchema):
    """Последние сообщения чата заказа (`list_messages` без флага `newer`, до 100 сообщений)."""
    messages: list[MessageData]

    @property
    def buyer_messages(self) -> list[MessageData]:
        return [message for message in self.messages if message.from_buyer]

    @property
    def last_message(self) -> MessageData | None:
        return max(self.messages, key=lambda message: message.id, default=None)
