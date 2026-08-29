from ggselflow.other.models.base import BaseSchema

class ChatData(BaseSchema):
    id_i: int
    email: str
    product: int
    last_message: str
    cnt_msg: int | None = None
    cnt_new: int | None = None
