from typing import TYPE_CHECKING

from ggsel_py import GgselApiMaster

if TYPE_CHECKING:  # pragma: no cover
    from ggselflow.api.facade import GGSel
    from ggselflow.signals import EventRegistry

ggsel_api: GgselApiMaster | None = None
# Разделы GGSel API и реестр пользовательских событий последнего созданного Bot
ggsel: "GGSel | None" = None
events: "EventRegistry | None" = None
