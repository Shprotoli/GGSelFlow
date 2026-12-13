from typing import Any

from pydantic import BaseModel, ConfigDict, PrivateAttr
from ggsel_py import GgselApiMaster

import ggselflow.globals as gg_globals
from ggselflow.api.calls import require_api
from ggselflow.filters.contains import contains


class BaseSchema(BaseModel):
    """
    Базовая модель проекта.

    Все модели проекта должны наследоваться от этого класса.
    Предоставляет общую конфигурацию Pydantic и вспомогательные
    методы для работы с моделями.
    """
    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
    )

    _api_ctx: GgselApiMaster | None = PrivateAttr(default=None)

    @property
    def api(self) -> GgselApiMaster:
        """
        Возвращает экземпляр API GGSel.

        Для результатов обработчиков используется API породившего их бота.
        Для вручную созданных моделей сохраняется совместимый fallback на
        глобальный контекст приложения.

        Returns:
            GgselApiMaster: Экземпляр API GGSel.
        """
        return require_api(self._api_ctx or gg_globals.ggsel_api)

    def bind_api(self, api: GgselApiMaster) -> None:
        """Привязывает результат к API обработавшего его бота."""
        self._bind_api(require_api(api), set())

    def _bind_api(self, api: GgselApiMaster, visited: set[int]) -> None:
        pending: list[Any] = [self]
        while pending:
            value = pending.pop()
            if not isinstance(value, (BaseModel, dict, list, tuple)) or id(value) in visited:
                continue
            visited.add(id(value))
            if isinstance(value, BaseSchema):
                value._api_ctx = api
            if isinstance(value, BaseModel):
                pending.extend(getattr(value, name) for name in type(value).model_fields)
            elif isinstance(value, dict):
                pending.extend(value.values())
            else:
                pending.extend(value)

    def contains(
            self,
            *,
            match_all: bool = False,
            **conditions: Any,
    ) -> bool:
        """
        Проверяет соответствие модели переданным условиям.

        Позволяет проверить значения одного или нескольких полей модели.
        По умолчанию достаточно совпадения хотя бы одного условия.

        Args:
            match_all:
                Если ``True``, все переданные условия должны выполняться.
                Если ``False``, достаточно выполнения хотя бы одного условия.

            **conditions:
                Условия для проверки в формате ``имя_поля=значение``.

        Returns:
            bool: `True`, если модель соответствует условиям, иначе `False`

        Examples:
            Проверка одного поля:

            >> product.contains(name="Product")
            True

            Проверка нескольких полей:

            >> product.contains(name="Product", price=100)
            True

            Проверка всех условий:

            >> product.contains(match_all=True, name="Product", price=100)
            True
        """
        return contains(self, match_all=match_all, **conditions)
