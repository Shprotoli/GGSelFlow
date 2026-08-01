from typing import Any, Hashable, Collection

from ggselflow.other.models.handler.chat import ChatItem


class Cache:
    _state: dict

    def __init__(self):
        self._new_event = []
        self._old_state_values = []

    def get(self, key: Hashable, default: Any = None) -> Any:
        return self._state.get(key, default)

    def value_equals(self, key: Hashable, value: Any) -> bool:
        """
        Данный метод сравнивает переданное значение и значение, которое находится в :py:attr:`Handler.state`

        :param key: Ключ для получения текущего значения в `state`
        :param value: Значение, с которым хотим сравнить
        """
        return self.get(key) == value

    def clear_new_event(self):
        self._new_event.clear()

    def delete(self, key: Hashable):
        self._state.pop(key, None)

    def delete_keys(self, keys: Collection[Hashable]):
        for key in keys:
            self.delete(key)

    def recover(self):
        """
        Восстанавливает состояние атрибута :py:attr:`Handler.state`, существовавшее
        до последнего вызова :py:meth:`Handler._dispatch`.


        Например, если до вызова :py:meth:`Handler._dispatch` состояние экземпляра
        класса :py:class:`Handler` (или его подкласса) было::

            {"email_1": obj, "email_2": obj}

        а после вызова метода стало::

            {"email_2": new_obj, "email_3": obj}

        то после вызова :py:meth:`recover` состояние снова будет равно::

            {"email_1": obj, "email_2": obj}


        Для каждого измененного ключа восстанавливается его предыдущее значение.
        Если ключ отсутствовал до вызова :py:meth:`Handler._dispatch`, он удаляется
        из :py:attr:`Handler.state`.
        """
        for key, old_values in self._old_state_values:
            if old_values:
                self._add(key, old_values)
            else:
                self.delete(key)

    def _add(self, key: Hashable, value: Any):
        self._state[key] = value

    def _backup_value(self, key: Hashable):
        """
        Метод, который сохраняет старое значение (если есть, если нет, то None)
        события в Бэкап список (т.е. `_old_state_values`)

        :param key: Ключ который нужно сохранить
        """
        old_value: Any | None = self.get(key)
        self._old_state_values.append((key, old_value))


class ChatCache(Cache):
    _state = {}

    def sync_state(self, last_events_keys: set):
        """
        Удаляет из :py:attr:`Handler.state` ключи, которые больше не являются
        актуальными и не должны храниться в кеше.

        :param last_events_keys: Последние актуальные ключи событий.


        Например, если :py:attr:`Handler.state` содержит::

            {
                "email_1": obj,
                "email_2": obj,
                "email_3": obj,
                "email_4": obj,
            }

        и в аргумент `last_events_keys` передано::

            {
                "email_1",
                "email_3",
            }

        то после выполнения метода :py:attr:`Handler.state` будет содержать::

            {
                "email_1": obj,
                "email_3": obj,
            }


        Аргумент `last_events_keys` представляет последнее актуальное состояние,
        а :py:attr:`Handler.state` содержит состояние кеша.
        Поэтому ключи, отсутствующие в `last_events_keys`, считаются устаревшими и удаляются.
        """
        legacy_state_keys = set(self._state.keys()) - last_events_keys
        if legacy_state_keys:
            self.delete_keys(legacy_state_keys)

    def add(self, chat: ChatItem, email: str, last_active: str):
        self._backup_value(email)

        self._add(email, last_active)
        self._new_event.append(chat)
