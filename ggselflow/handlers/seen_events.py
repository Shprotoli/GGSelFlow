"""
Отметки уже обработанных событий: какие чаты и продажи бот видел на прошлых итерациях опроса.

Это не кэш данных: отметки нельзя сбросить без последствий, иначе бот заново доставит старые
сообщения и продажи. Ответы API для ленивых контекстов хранит :py:class:`ggselflow.api.contexts.ContextCache`.
"""
from typing import Any, Hashable, Collection

from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)

# Сколько маркеров продаж хранит SeenSales; окно last_sales намного меньше
MAX_TRACKED_SALES = 10_000


class SeenEvents:
    """Маркеры просмотренных событий с резервной копией последней успешной итерации."""

    def __init__(self):
        self._state = {}
        self._state_backup = {}
        self._dirty = False

    def get(self, key: Hashable, default: Any = None) -> Any:
        return self._state.get(key, default)

    def has_key(self, key: Hashable) -> bool:
        """Проверяет наличие маркера, не смешивая пустое значение с отсутствием."""
        return key in self._state

    def is_changed(self, key: Hashable, value: Any) -> bool:
        """Возвращает ``True``, если маркера нет или он отличается от `value`: событие новое."""
        return not self.has_key(key) or not self.value_equals(key, value)

    def value_equals(self, key: Hashable, value: Any) -> bool:
        """
        Данный метод сравнивает переданное значение и значение, которое находится в :py:attr:`SeenEvents._state`

        :param key: Ключ для получения текущего значения в `state`
        :param value: Значение, с которым хотим сравнить
        """
        return self.get(key) == value

    def state_and_backup_equals(self) -> bool:
        """
        Сравнивает текущее состояние с резервной копией :py:attr:`_state_backup`.
        """
        return not self._dirty or self._state == self._state_backup

    def delete(self, key: Hashable):
        self._dirty = True
        self._state.pop(key, None)

    def delete_keys(self, keys: Collection[Hashable]):
        for key in keys:
            self.delete(key)

    def snapshot(self) -> dict:
        """Возвращает копию текущего состояния для точечного отката через :py:meth:`rollback_key`."""
        return self._state.copy()

    def rollback_key(self, key: Hashable, snapshot: dict):
        """Возвращает значение ключа из `snapshot`; если ключа там не было, удаляет его."""
        if key in snapshot:
            self._add(key, snapshot[key])
        else:
            self.delete(key)

    def recover(self):
        """
        Восстанавливает состояние атрибута :py:attr:`SeenEvents._state`, существовавшее
        до последнего вызова :py:meth:`Handler._dispatch`.


        Например, если до вызова :py:meth:`Handler._dispatch` состояние экземпляра
        класса :py:class:`Handler` (или его подкласса) было::

            {"key_1": obj, "key_2": obj}

        а после вызова метода стало::

            {"key_2": new_obj, "key_3": obj}

        то после вызова :py:meth:`recover` состояние снова будет равно::

            {"key_1": obj, "key_2": obj}


        Для каждого измененного ключа восстанавливается его предыдущее значение.
        Если ключ отсутствовал до вызова :py:meth:`Handler._dispatch`, он удаляется
        из :py:attr:`SeenEvents._state`.
        """
        self._state = self._state_backup.copy()
        self._dirty = False
        logger.debug(f"Отметки восстановлены из резервной копии [ключей: {len(self._state)}]")

    def backup_state(self):
        """
        Сохраняет текущее состояние как точку восстановления для :py:meth:`recover`.
        """
        self._state_backup = self._state.copy()
        self._dirty = False
        logger.debug(f"Резервная копия отметок обновлена [ключей: {len(self._state_backup)}]")

    def _add(self, key: Hashable, value: Any):
        self._dirty = True
        self._state[key] = value


class SeenChats(SeenEvents):
    """Отметки чатов: уникальный ID заказа -> `last_message` из снимка `list_chats`."""

    def add(self, invoice_id: int, last_active: str):
        """Сохраняет маркер чата по уникальному ID заказа."""
        self._add(invoice_id, last_active)

    def sync_state(self, last_events_keys: set[int]):
        """
        Удаляет из :py:attr:`SeenEvents._state` ключи, которые больше не являются
        актуальными и не должны храниться в отметках.

        :param last_events_keys: Последние актуальные ключи событий.


        Например, если :py:attr:`SeenEvents._state` содержит::

            {
                101: obj,
                102: obj,
                103: obj,
                104: obj,
            }

        и в аргумент `last_events_keys` передано::

            {
                101,
                103,
            }

        то после выполнения метода :py:attr:`SeenEvents._state` будет содержать::

            {
                101: obj,
                103: obj,
            }


        Аргумент `last_events_keys` представляет последнее актуальное состояние,
        а :py:attr:`SeenEvents._state` содержит состояние отметок.
        Поэтому ключи, отсутствующие в `last_events_keys`, считаются устаревшими и удаляются.
        """
        legacy_state_keys = set(self._state.keys()) - last_events_keys
        if legacy_state_keys:
            self.delete_keys(legacy_state_keys)


class SeenSales(SeenEvents):
    """Отметки продаж: ID заказа -> дата продажи из `last_sales`."""

    def __init__(self, max_size: int = MAX_TRACKED_SALES):
        super().__init__()
        self._max_size = max_size

    def add(self, id_i: int, date_sale: str):
        """
        Сохраняет маркер продажи. Ключи по окну `last_sales` не удаляются, поэтому размер ограничен:
        вытесняются самые давно добавленные продажи, давно покинувшие окно ответа.
        """
        # Переставляем ключ в конец словаря, чтобы вытеснялись самые старые продажи
        self._state.pop(id_i, None)
        self._add(id_i, date_sale)
        while len(self._state) > self._max_size:
            self._state.pop(next(iter(self._state)))
