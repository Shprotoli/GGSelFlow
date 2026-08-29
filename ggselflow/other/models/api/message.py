from ggselflow.other.models.base import BaseSchema


class MessageData(BaseSchema):
    id: int
    message: str
    buyer: int
    seller: int
    date_written: str
    is_img: int
    deleted: int | None = None
    date_seen: str | None = None
    is_file: int | None = None
    filename: str | None = None
    url: str | None = None
    preview: str | None = None
