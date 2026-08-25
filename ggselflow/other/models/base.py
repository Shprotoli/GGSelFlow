from typing import Any

from pydantic import BaseModel, ConfigDict
from ggsel_py import GgselApiMaster

import ggselflow.globals as gg_globals
from ggselflow.other.tool.models.compare.contains import contains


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

    @property
    def ctx_api(self) -> GgselApiMaster:
        """
        Возвращает экземпляр API GGSel.

        API берётся из глобального контекста приложения и доступно
        всем моделям, наследующимся от ``BaseSchema``.

        Returns:
            GgselApiMaster: Экземпляр API GGSel.
        """
        return gg_globals.ggsel_api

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
