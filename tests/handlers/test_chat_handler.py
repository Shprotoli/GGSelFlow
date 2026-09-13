import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from ggselflow.handlers.cache import ChatCache
from ggselflow.handlers.chat_handler import ChatHandler
from ggselflow.other.models.api import ChatData
from tests.helpers import async_test, chat, message


@pytest.fixture
def handler(api):
    return ChatHandler(AsyncMock(), {}, api, ChatCache())


@async_test
async def test_prepare_new_chat_requests_builds_requests_and_invoice_id_cache(handler, api):
    """
    Что тестирует:
        Поиск нового чата, создание запроса сообщений и кэширование его маркера по ID заказа.
    Порядок действий:
        Передаёт один новый чат, ожидает созданную корутину, затем повторяет тот же снимок.
    Ожидаемый результат:
        Первый вызов заполняет списки и кэш, второй не создаёт повторный запрос.
    Что предотвращает:
        Повторную доставку неизменённого чата и неверные параметры list_messages.
    """
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    active_invoice_ids, new_invoice_ids = set(), []

    chats, requests = handler._prepare_new_chat_requests(
        NS(items=[chat()]),
        active_invoice_ids,
        new_invoice_ids,
    )

    assert chats == [ChatData.model_validate(chat())]
    assert active_invoice_ids == {1}
    assert new_invoice_ids == [1]
    assert handler._cache.get(1) == "first"

    await asyncio.gather(*requests)
    api.api_v1.chats.list_messages.assert_awaited_once_with(id_i=1, newer=True)

    assert handler._prepare_new_chat_requests(NS(items=[chat()]), set(), []) == ([], [])


@async_test
async def test_prepare_new_chat_requests_separates_orders_with_same_email(handler, api):
    """
    Что тестирует:
        Независимое кэширование чатов двух заказов одного покупателя по ID заказа.
    Порядок действий:
        Последовательно передаёт два чата с одинаковой почтой, но разными id_i.
    Ожидаемый результат:
        Для каждого заказа создаётся собственный запрос и собственный ключ в кэше.
    Что предотвращает:
        Пропуск сообщений второго заказа из-за совпадающего email покупателя.
    """
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    first_chats, first_requests = handler._prepare_new_chat_requests(
        NS(items=[chat(id_i=1)]),
        set(),
        [],
    )
    second_chats, second_requests = handler._prepare_new_chat_requests(
        NS(items=[chat(id_i=2)]),
        set(),
        [],
    )

    assert first_chats == [ChatData.model_validate(chat(id_i=1))]
    assert second_chats == [ChatData.model_validate(chat(id_i=2))]
    assert handler._cache.get(1) == "first"
    assert handler._cache.get(2) == "first"

    await asyncio.gather(*first_requests, *second_requests)
    assert api.api_v1.chats.list_messages.await_args_list[0].kwargs == {
        "id_i": 1,
        "newer": True,
    }
    assert api.api_v1.chats.list_messages.await_args_list[1].kwargs == {
        "id_i": 2,
        "newer": True,
    }


def test_build_message_contexts_creates_context_for_one_chat(handler):
    """
    Что тестирует:
        Преобразование ответа list_messages в MessageHandlerResult.
    Порядок действий:
        Передаёт один ID заказа, один чат и ответ с одним валидным сообщением.
    Ожидаемый результат:
        Возвращается один контекст без ID заказа для повторной обработки.
    Что предотвращает:
        Потерю текста сообщения или неверную валидацию стандартного ответа API.
    """
    contexts, retry_invoice_ids = handler._build_message_contexts(
        [1],
        [ChatData.model_validate(chat())],
        [NS(messages=[message()])],
    )

    assert len(contexts) == 1
    assert contexts[0].chat_id == 1
    assert contexts[0].message == "hello"
    assert retry_invoice_ids == set()


def test_build_message_contexts_marks_broken_response_for_retry(handler):
    """
    Что тестирует:
        Формирование retry_invoice_ids при ответе без поля messages.
    Порядок действий:
        Передаёт новый чат и объект ответа без ожидаемого атрибута.
    Ожидаемый результат:
        Контексты не создаются, ID заказа добавляется в retry_invoice_ids.
    Что предотвращает:
        Фиксацию в кэше чата, сообщения которого не удалось разобрать.
    """
    contexts, retry_invoice_ids = handler._build_message_contexts(
        [1],
        [ChatData.model_validate(chat())],
        [NS()],
    )

    assert contexts == []
    assert retry_invoice_ids == {1}


@async_test
async def test_dispatch_warms_up_notifies_changed_chat_and_syncs_cache(handler, api):
    """
    Что тестирует:
        Полный lifecycle ChatHandler: прогрев, уведомление о новом маркере и очистку исчезнувшего чата.
    Порядок действий:
        Регистрирует callback, обрабатывает начальный снимок, изменённый last_message и пустой снимок.
    Ожидаемый результат:
        Начальный снимок не уведомляет, изменённый уведомляет, пустой удаляет ID заказа из кэша.
    Что предотвращает:
        Уведомления о старых событиях, потерю новых сообщений и накопление устаревших ключей.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])

    await handler._dispatch(NS(items=[chat()]))
    await asyncio.sleep(0)
    callback.assert_not_awaited()
    assert handler.is_warmed_up

    await handler._dispatch(NS(items=[chat(last_message="next")]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].message == "hello"

    await handler._dispatch(NS(items=[]))
    assert handler._cache.get(1) is None


@async_test
async def test_dispatch_removes_failed_chat_from_cache_for_retry(handler, api):
    """
    Что тестирует:
        Откат маркера конкретного чата при неразбираемом ответе list_messages.
    Порядок действий:
        Сначала возвращает ответ без messages, затем корректный ответ для того же чата.
    Ожидаемый результат:
        ID заказа удаляется из кэша после сбоя, прогрев не завершается и запрос повторяется.
    Что предотвращает:
        Вечную потерю сообщений после временно повреждённого ответа API.
    """
    api.api_v1.chats.list_messages.return_value = NS()
    await handler._dispatch(NS(items=[chat()]))

    assert handler._cache.get(1) is None
    assert not handler.is_warmed_up

    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    await handler._dispatch(NS(items=[chat()]))
    assert api.api_v1.chats.list_messages.await_count == 2


@async_test
async def test_dispatch_recovers_backup_on_invalid_chat_snapshot(handler):
    """
    Что тестирует:
        Восстановление ChatCache при AttributeError до обработки снимка.
    Порядок действий:
        Создаёт резервную копию кэша и передаёт объект без поля items.
    Ожидаемый результат:
        Состояние остаётся равным резервной копии.
    Что предотвращает:
        Потерю дедупликации чатов после неполного ответа list_chats.
    """
    handler._cache.add(1, "saved")
    handler._cache.backup_state()
    handler._cache.add(1, "changed")

    await handler._dispatch(NS())

    assert handler._cache.get(1) == "saved"


@async_test
async def test_update_delegates_to_original_api_function_once(handler):
    """
    Что тестирует:
        Базовый _update ChatHandler без дополнительной пагинации или преобразования ответа.
    Порядок действий:
        Настраивает mock API на возврат снимка и вызывает _update.
    Ожидаемый результат:
        Возвращается тот же объект, API вызывается один раз с исходными аргументами.
    Что предотвращает:
        Незаметное изменение частоты вызовов list_chats и формы передаваемого ответа.
    """
    snapshot = NS(cnt_pages=3, items=[])
    handler._func_api.return_value = snapshot

    assert await handler._update() is snapshot
    handler._func_api.assert_awaited_once_with()
