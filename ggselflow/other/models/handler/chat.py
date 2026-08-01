from pydantic import BaseModel


class ChatItem(BaseModel):
    id_i: int
    email: str
    product: int
    last_message: str
    cnt_msg: None
    cnt_new: None
