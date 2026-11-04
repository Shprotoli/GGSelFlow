"""Страница списка GGSel API с признаком следующей страницы для :py:func:`ggselflow.api.pagination.paginate`."""
from dataclasses import dataclass, field
from typing import Generic, TypeVar

M = TypeVar("M")


@dataclass(frozen=True)
class Page(Generic[M]):
    """
    Элементы одной страницы и сведения о пагинации.

    :ivar has_next: Есть ли следующая страница; считается по полям конкретного ответа
        (`pagination` V2, `has_next_page`, `cnt_pages`, `totalPages`).
    """
    items: list[M] = field(default_factory=list)
    page: int = 1
    total_pages: int | None = None
    total_count: int | None = None
    has_next: bool = False

    def __iter__(self):
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)
