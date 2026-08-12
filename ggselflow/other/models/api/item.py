"""
Модели элементов списков, возвращаемых GGSel API

Например, :class:`ChatItem` представляет отдельный элемент списка,
возвращаемого методом :meth:`self._api_v1.chats.list_chats`.
"""
from datetime import datetime

from pydantic import BaseModel


class ChatItem(BaseModel):
    id_i: int
    email: str
    product: int
    last_message: str
    cnt_msg: None
    cnt_new: None


class ProductItem(BaseModel):
    id: int
    name: str
    price_rub: float
    price_usd: float
    price_eur: float
    price_uah: float | None = None


class InvoiceItem(BaseModel):
    invoice_id: int
    date: datetime
    product: ProductItem
