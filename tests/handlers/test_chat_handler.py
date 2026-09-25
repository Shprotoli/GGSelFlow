import asyncio
import gc
import warnings
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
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


@async_test
async def test_message_request_failure_rolls_back_marker_and_delivers_on_next_poll(handler, api):
    """
    Что тестирует:
        Откат маркера чата при сетевой ошибке list_messages после прогрева.
    Порядок действий:
        Прогревает кэш, затем для изменившегося чата list_messages падает с ConnectError;
        после этого тот же снимок приходит ещё два раза с рабочим API.
    Ожидаемый результат:
        Во время сбоя callback не вызывается и кэш возвращается к прежнему last_message;
        на следующем опросе сообщение доставляется ровно один раз, на третьем — не повторяется.
    Что предотвращает:
        Вечную потерю сообщения покупателя: если маркер «new» остался бы в кэше после сбоя,
        следующий опрос посчитал бы чат уже обработанным.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    # Ровно три запроса: прогрев, сбой, повтор. Четвёртый опрос не должен запрашивать сообщения.
    api.api_v1.chats.list_messages.side_effect = [
        NS(messages=[message()]),
        httpx.ConnectError("offline"),
        NS(messages=[message(2, "after retry")]),
    ]

    await handler._dispatch(NS(items=[chat(last_message="old")]))
    await handler._dispatch(NS(items=[chat(last_message="new")]))
    await asyncio.sleep(0)
    callback.assert_not_awaited()
    assert handler._cache.get(1) == "old"

    await handler._dispatch(NS(items=[chat(last_message="new")]))
    await handler._dispatch(NS(items=[chat(last_message="new")]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].message == "after retry"
    assert api.api_v1.chats.list_messages.await_count == 3


def release_dropped_requests(logger: Mock) -> None:
    """
    Освобождает исключение с брошенными корутинами list_messages внутри теста.

    Traceback исключения хранится в аргументах logger.exception; без сброса корутины
    собираются сборщиком мусора в другом тесте и роняют его через filterwarnings=error.
    """
    logger.reset_mock()
    gc.collect()


# Сбой валидации второго чата оставляет неожидаемую корутину первого (см. xfail ниже).
@pytest.mark.filterwarnings("ignore:coroutine .* was never awaited:RuntimeWarning")
@async_test
async def test_invalid_chat_in_snapshot_rolls_back_new_markers_of_valid_chats(handler, api, monkeypatch):
    """
    Что тестирует:
        Целостный откат ChatCache, когда повреждён один из элементов снимка list_chats.
    Порядок действий:
        Прогревает кэш чатом 1, затем передаёт снимок с новым чатом 2 и повреждённым элементом,
        после чего — корректный снимок с чатами 1 и 2.
    Ожидаемый результат:
        Повреждённая итерация не уведомляет и не меняет кэш (чат 1 не удаляется через sync_state,
        маркер чата 2 не сохраняется); следующий корректный опрос доставляет только чат 2 и один раз.
    Что предотвращает:
        Потерю сообщения чата 2: его маркер записывается в кэш до обнаружения повреждённого
        элемента, и без полного recover сообщение больше никогда не было бы доставлено.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    await handler._dispatch(NS(items=[chat(1)]))
    logger = Mock()
    monkeypatch.setattr("ggselflow.handlers.chat_handler.logger", logger)

    await handler._dispatch(NS(items=[chat(2), {"id_i": "broken"}]))
    release_dropped_requests(logger)
    await asyncio.sleep(0)
    callback.assert_not_awaited()
    assert handler._cache._state == {1: "first"}

    await handler._dispatch(NS(items=[chat(1), chat(2)]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Известный дефект: _prepare_new_chat_requests создаёт корутины list_messages до проверки "
        "всех чатов и не закрывает их при ResponseValidationException."
    ),
)
@async_test
async def test_invalid_chat_does_not_leave_unawaited_message_requests(handler, api, monkeypatch):
    """
    Что тестирует:
        Отсутствие брошенных корутин запросов при повреждённом элементе снимка чатов.
    Порядок действий:
        Передаёт снимок из корректного чата и повреждённого элемента, собирает мусор
        и перехватывает RuntimeWarning.
    Ожидаемый результат:
        Предупреждений «coroutine ... was never awaited» нет. Сейчас тест помечен xfail(strict=True):
        после исправления дефекта он начнёт проходить и потребует снять отметку.
    Что предотвращает:
        Шум RuntimeWarning в логах продакшена и ложные падения тестов при filterwarnings=error.
        Реальный запрос не отправляется: корутина ggsel_py не запускается.
    """
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    logger = Mock()
    monkeypatch.setattr("ggselflow.handlers.chat_handler.logger", logger)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await handler._dispatch(NS(items=[chat(1), {"id_i": "broken"}]))
        release_dropped_requests(logger)

    assert not [warning for warning in caught if "never awaited" in str(warning.message)]
