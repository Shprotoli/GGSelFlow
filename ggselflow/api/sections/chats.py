"""Раздел ``bot.ggsel.chats``: чаты заказов и сообщения (V1)."""
from collections.abc import AsyncIterator

from ggselflow.api.pagination import next_by_total, paginate
from ggselflow.api.sections.base import ApiSection, field, parse_list
from ggselflow.enums import Operation
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.models.api.chat import ChatData
from ggselflow.models.api.message import MessageData
from ggselflow.models.api.page import Page


class Chats(ApiSection):
    async def send(self, invoice_id: int, text: str) -> None:
        """Отправляет текст в чат заказа (`create_message_without_file`); то же, что `result.answer`."""
        if not isinstance(text, str):
            raise ValidationException(
                "Текст сообщения должен быть строкой.",
                code=ErrorCode.INVALID_MESSAGE,
            )
        await self._call(
            Operation.CREATE_MESSAGE,
            self.v1.chats.create_message_without_file(invoice_id, text),
        )

    async def messages(
            self,
            invoice_id: int,
            *,
            id_from: int | str = "",
            id_to: int | str = "",
            newer: bool = False,
            count: int = 10,
    ) -> list[MessageData]:
        """Сообщения чата заказа (`list_messages`)."""
        response = await self._fetch(
            Operation.LIST_MESSAGES,
            self.v1.chats.list_messages(id_i=invoice_id, id_from=id_from, id_to=id_to, newer=newer, count=count),
        )
        return parse_list(Operation.LIST_MESSAGES, MessageData, field(response, "messages"))

    async def list(
            self,
            *,
            unread_only: bool = False,
            email: str = "",
            id_ds: str = "",
            page: int = 1,
            pagesize: int = 20,
    ) -> Page[ChatData]:
        """
        Страница чатов (`list_chats`).

        :param id_ds: Передаётся в API как есть; смысл параметра в документации GGSel не описан.
        """
        response = await self._fetch(
            Operation.LIST_CHATS,
            self.v1.chats.list_chats(filter_new=unread_only, email=email, id_ds=id_ds, pagesize=pagesize, page=page),
        )
        total_pages = field(response, "cnt_pages")
        return Page(
            # GGSel присылает чаты с `id_i`/`email`/`product` = null: они пропускаются, как при опросе
            items=parse_list(Operation.LIST_CHATS, ChatData, field(response, "items"), skip_invalid="id_i"),
            page=page,
            total_pages=total_pages,
            has_next=next_by_total(page, total_pages),
        )

    def iter_chats(self, *, max_pages: int | None = None, **filters) -> AsyncIterator[ChatData]:
        return paginate(lambda page: self.list(page=page, **filters), max_pages=max_pages)
