from typing import Any

from ggselflow.bot import Bot
from ggselflow.api.contexts import ContextName
from ggselflow.enums import (
    DeliveryType,
    EventType,
    InvoiceState,
    OfferStatus,
    OptionType,
    ProductStatus,
    VariantStatus,
    VisibilityStatus,
)
from ggselflow.signals import SignalResult
from ggselflow.filters import Date, F, Filter


def __getattr__(name: str) -> Any:
    """
    Глобальный доступ к последнему созданному Bot без ссылки на него:
    ``from ggselflow import ggsel, events``.

    Значение берётся при обращении, поэтому импорт работает и до создания Bot;
    обращение до создания Bot — :py:class:`InvalidStateException` (`API_NOT_CONFIGURED`).
    """
    if name in ("ggsel", "events"):
        import ggselflow.globals as gg_globals
        from ggselflow.api.calls import require_api

        return require_api(getattr(gg_globals, name))
    raise AttributeError(f"module 'ggselflow' has no attribute {name!r}")
