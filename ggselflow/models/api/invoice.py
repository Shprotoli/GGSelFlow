from ggselflow.models.base import BaseSchema
from ggselflow.models.api.order import ProductData


class InvoiceData(BaseSchema):
    invoice_id: int
    date: str
    product: ProductData
