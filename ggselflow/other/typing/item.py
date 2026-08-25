"""
Типы элементов списков, возвращаемых GGSel API

Например, :class:`ChatItem` представляет отдельный тип элемента списка,
возвращаемого методом :meth:`self._api_v1.chats.list_chats`.
"""
from typing import TypedDict

from ggselflow.other.models.handler.order import ProductData


class ChatItem(TypedDict):
    id_i: int
    email: str
    product: int
    last_message: str
    cnt_msg: None
    cnt_new: None


class ProductItem(TypedDict):
    id: int
    name: str
    price_rub: float
    price_usd: float
    price_eur: float
    price_uah: float | None


class InvoiceItem(TypedDict):
    invoice_id: int
    date: str
    product: ProductItem | ProductData
