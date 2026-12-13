"""
Перечисления ggselflow: типы событий, имена операций для диагностики и значения GGSel API.

Доменные перечисления содержат только значения, перечисленные в документации GGSel
(https://seller.ggsel.com/docs) или уже объявленные в ggsel_py. Перечисления ggsel_py
переэкспортируются под понятными именами, чтобы не было двух несовместимых `StrEnum`
с одинаковыми значениями.
"""
from enum import IntEnum, StrEnum

from ggsel_py.parameters.account import CodeFilter, Type as ReceiptType
from ggsel_py.parameters.api import AsyncJobStatus
from ggsel_py.parameters.globals import Currency, Lang, Locale
from ggsel_py.parameters.offers import DeliveryStatus as DeliveryType, SortOffer
from ggsel_py.parameters.options import (
    DiscountType,
    ImpactType,
    StatusVariantType as VariantStatus,
    VisibilityStatus,
)
from ggsel_py.parameters.products import OrderDir, StatusProduct as ProductStatus
from ggsel_py.parameters.reviews import TypeReview as ReviewType


class EventType(StrEnum):
    """
    Тип события и ключ обработчика в реестре подписок :py:class:`EventLoop`.

    Значения совпадают с прежними строковыми ``HANDLER_TITLE``, поэтому реестр
    по-прежнему можно читать строковыми ключами ``"chats"`` и ``"order"``.
    """
    MESSAGE = "chats"
    ORDER = "order"


class Operation(StrEnum):
    """Имя операции в контексте :py:class:`ProjectException` и в логах."""
    # Запросы к GGSel API
    LIST_CHATS = "list_chats"
    LIST_MESSAGES = "list_messages"
    LAST_SALES = "last_sales"
    ORDER_INFO = "order_info"
    CHECK_UNIQUE_CODE = "check_unique_code"
    PRODUCT_INFO = "product_info"
    CREATE_MESSAGE = "create_message_without_file"
    API_LOGIN = "api_login"
    SELLER_BALANCE = "seller_balance_info"
    SELLER_RECEIPTS = "seller_receipts"
    ALL_CATEGORIES = "all_categories"
    ALL_PRODUCTS = "all_products"
    SELLER_GOODS = "all_products_for_seller"
    USER_REVIEWS = "user_reviews"
    # Запросы Seller API V2
    CALCULATE_BID_COSTS = "calculate_bid_costs"
    LIST_BIDS = "list_bids"
    CREATE_BIDS = "create_bids"
    LIST_TEMPLATES = "list_templates"
    CREATE_TEMPLATE = "create_template"
    DELETE_TEMPLATES = "delete_templates"
    GET_TEMPLATE = "get_template"
    RENAME_TEMPLATE = "rename_template"
    LIST_TEMPLATE_ITEMS = "list_template_items"
    ADD_TEMPLATE_OFFERS = "add_template_offers"
    UPDATE_TEMPLATE_BIDS = "update_template_bids"
    REMOVE_TEMPLATE_OFFERS = "remove_template_offers"
    LIST_CATEGORIES = "list_of_categories"
    SEARCH_CATEGORIES = "search_categories"
    LIST_OFFERS = "list_offers"
    GET_OFFER = "get_offer"
    CREATE_OFFER = "create_offer"
    PATCH_OFFER = "patch_offer"
    ACTIVATE_OFFERS = "batch_activate_offers"
    PAUSE_OFFERS = "batch_pause_offers"
    DELETE_OFFERS = "batch_delete_offers"
    LIST_PRODUCTS = "list_products"
    CREATE_PRODUCTS = "create_products"
    ARCHIVE_PRODUCTS = "archive_products"
    VIEW_OPTION = "view_option"
    LIST_OPTIONS = "list_active_offer_options"
    CREATE_OPTIONS = "create_many"
    ARCHIVE_OPTIONS = "archive_options"
    OPTIONS_VISIBILITY = "batch_update_options_visibility"
    UPSERT_VARIANTS = "create_or_update_variants"
    ARCHIVE_VARIANTS = "archive_option_variants_asynchronously"
    VARIANTS_VISIBILITY = "batch_update_variants_visibility"
    ASYNC_JOB_RESULT = "get_async_job_result"

    # Внутренние этапы обработки событий
    HTTP_REQUEST = "http_request"
    EVENT_UPDATE = "event_update"
    EVENT_DISPATCH = "event_dispatch"
    RESULT_QUEUE = "result_queue"
    CALLBACK = "callback"
    CALLBACK_FILTER = "callback_filter"
    PERIODIC_TASK = "periodic_task"
    SIGNAL = "signal"


class InvoiceState(IntEnum):
    """Состояние заказа `order_info.invoice_state`: «1-создан, 2-отменен, 3-оплачен, 4-выполнен, 5-возвращен»."""
    CREATED = 1
    CANCELED = 2
    PAID = 3
    COMPLETED = 4
    REFUNDED = 5


class FeedbackType(StrEnum):
    """Тип отзыва покупателя `order_info.feedback.feedback_type`."""
    POSITIVE = "positive"
    NEGATIVE = "negative"


class OfferStatus(StrEnum):
    """Состояние оффера V2 (`offer_object.status`); в ggsel_py `StatusOffer` нет `archived`."""
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"
    # На модерации: в документации нет, приходит после activate() приостановленного товара (живой тест)
    ON_REVIEW = "on_review"


class NotificationType(StrEnum):
    """Канал уведомления о новом заказе (`notification_settings.type`)."""
    EMAIL = "email"
    URL = "url"


class NotificationMethod(StrEnum):
    """HTTP-метод уведомления о новом заказе (`notification_settings.http_method`)."""
    GET = "GET"
    POST = "POST"


class OptionType(StrEnum):
    """Тип опции оффера V2: значения `OptionVariant` из ggsel_py."""
    CHECKBOX = "check_box"
    RADIO = "radio_button"
    TEXT = "text"
    MULTILINE_TEXT = "multiline_text"
