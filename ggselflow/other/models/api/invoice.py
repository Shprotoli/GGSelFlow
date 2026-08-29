from ggselflow.other.models.base import BaseSchema
from ggselflow.other.models.api.order import ProductData


class InvoiceData(BaseSchema):
    invoice_id: int
    date: str
    product: ProductData
