import asyncio
import gc
import logging
import warnings
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from ggselflow.handlers.seen_events import SeenChats
from ggselflow.handlers.chat_handler import ChatHandler
from ggselflow.models.api import ChatData
from tests.helpers import async_test, chat, message


@pytest.fixture
def handler(api):
    return ChatHandler(AsyncMock(), {}, api, SeenChats())


@async_test
async def test_prepare_new_chat_requests_builds_requests_and_marks_seen_chats(handler, api):
    """
    Что тестирует:
        Поиск нового чата, создание запроса сообщений и запоминание его маркера по ID заказа.
    Порядок действий:
        Передаёт один новый чат, ожидает созданную корутину, затем повторяет тот же снимок.
    Ожидаемый результат:
        Первый вызов заполняет списки и отметки, второй не создаёт повторный запрос.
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
    assert handler._seen.get(1) == "first"

    await asyncio.gather(*requests)
    api.api_v1.chats.list_messages.assert_awaited_once_with(id_i=1, newer=True)

    assert handler._prepare_new_chat_requests(NS(items=[chat()]), set(), []) == ([], [])


@async_test
async def test_prepare_new_chat_requests_separates_orders_with_same_email(handler, api):
    """
    Что тестирует:
        Независимые отметки чатов двух заказов одного покупателя по ID заказа.
    Порядок действий:
        Последовательно передаёт два чата с одинаковой почтой, но разными id_i.
    Ожидаемый результат:
        Для каждого заказа создаётся собственный запрос и собственный ключ в отметках.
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
    assert handler._seen.get(1) == "first"
    assert handler._seen.get(2) == "first"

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
        Передаёт один чат и ответ с одним валидным сообщением.
    Ожидаемый результат:
        Возвращается один контекст (не None — повторная обработка не нужна).
    Что предотвращает:
        Потерю текста сообщения или неверную валидацию стандартного ответа API.
    """
    contexts = handler._build_message_contexts(
        ChatData.model_validate(chat()),
        NS(messages=[message()]),
    )

    assert len(contexts) == 1
    assert contexts[0].chat_id == 1
    assert contexts[0].message == "hello"


def test_build_message_contexts_marks_broken_response_for_retry(handler):
    """
    Что тестирует:
        Формирование retry_invoice_ids при ответе без поля messages.
    Порядок действий:
        Передаёт новый чат и объект ответа без ожидаемого атрибута.
    Ожидаемый результат:
        Контексты не создаются, возвращается None — чат нужно запросить повторно.
    Что предотвращает:
        Фиксацию в отметках чата, сообщения которого не удалось разобрать.
    """
    assert handler._build_message_contexts(ChatData.model_validate(chat()), NS()) is None
    assert handler._build_message_contexts(
        ChatData.model_validate(chat()),
        NS(messages=[message(), {"id": "broken"}]),
    ) is None


@async_test
async def test_dispatch_warms_up_notifies_changed_chat_and_syncs_seen_chats(handler, api):
    """
    Что тестирует:
        Полный lifecycle ChatHandler: прогрев, уведомление о новом маркере и очистку исчезнувшего чата.
    Порядок действий:
        Регистрирует callback, обрабатывает начальный снимок, изменённый last_message и пустой снимок.
    Ожидаемый результат:
        Начальный снимок не уведомляет, изменённый уведомляет, пустой удаляет ID заказа из отметок.
    Что предотвращает:
        Уведомления о старых событиях, потерю новых сообщений и накопление устаревших ключей.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    api.api_v1.chats.list_messages.return_value = NS(messages=[message(1, "old")])

    await handler._dispatch_safely(NS(items=[chat()]))
    await asyncio.sleep(0)
    callback.assert_not_awaited()
    assert handler.is_warmed_up

    api.api_v1.chats.list_messages.return_value = NS(messages=[message(2)])
    await handler._dispatch_safely(NS(items=[chat(last_message="next")]))
    await asyncio.sleep(0)
    callback.assert_awaited_once()
    assert callback.await_args.args[0].message == "hello"

    await handler._dispatch_safely(NS(items=[]))
    assert handler._seen.get(1) is None


@async_test
async def test_dispatch_removes_failed_chat_from_cache_for_retry(handler, api):
    """
    Что тестирует:
        Откат маркера конкретного чата при неразбираемом ответе list_messages.
    Порядок действий:
        Сначала возвращает ответ без messages, затем корректный ответ для того же чата.
    Ожидаемый результат:
        ID заказа удаляется из отметок после сбоя, прогрев не завершается и запрос повторяется.
    Что предотвращает:
        Вечную потерю сообщений после временно повреждённого ответа API.
    """
    api.api_v1.chats.list_messages.return_value = NS()
    await handler._dispatch_safely(NS(items=[chat()]))

    assert handler._seen.get(1) is None
    assert not handler.is_warmed_up

    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    await handler._dispatch_safely(NS(items=[chat()]))
    assert api.api_v1.chats.list_messages.await_count == 2


@async_test
async def test_dispatch_recovers_backup_on_invalid_chat_snapshot(handler):
    """
    Что тестирует:
        Восстановление SeenChats при AttributeError до обработки снимка.
    Порядок действий:
        Создаёт резервную копию отметок и передаёт объект без поля items.
    Ожидаемый результат:
        Состояние остаётся равным резервной копии.
    Что предотвращает:
        Потерю дедупликации чатов после неполного ответа list_chats.
    """
    handler._seen.add(1, "saved")
    handler._seen.backup_state()
    handler._seen.add(1, "changed")

    await handler._dispatch_safely(NS())

    assert handler._seen.get(1) == "saved"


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
        Прогревает отметки, затем для изменившегося чата list_messages падает с ConnectError;
        после этого тот же снимок приходит ещё два раза с рабочим API.
    Ожидаемый результат:
        Во время сбоя callback не вызывается и отметки возвращаются к прежнему last_message;
        на следующем опросе сообщение доставляется ровно один раз, на третьем — не повторяется.
    Что предотвращает:
        Вечную потерю сообщения покупателя: если маркер «new» остался бы в отметках после сбоя,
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

    await handler._dispatch_safely(NS(items=[chat(last_message="old")]))
    await handler._dispatch_safely(NS(items=[chat(last_message="new")]))
    await asyncio.sleep(0)
    callback.assert_not_awaited()
    assert handler._seen.get(1) == "old"

    await handler._dispatch_safely(NS(items=[chat(last_message="new")]))
    await handler._dispatch_safely(NS(items=[chat(last_message="new")]))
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


@async_test
async def test_invalid_chat_in_snapshot_is_skipped_and_valid_chats_delivered(handler, api, caplog):
    """
    Что тестирует:
        Пропуск повреждённого элемента снимка list_chats без блокировки остальных чатов.
    Порядок действий:
        Прогревает отметки чатом 1, затем дважды передаёт снимок с новым чатом 2 и чатом,
        у которого id_i, email и product равны null (так их прислал живой API), и наконец
        снимок без повреждённого чата и снова с ним.
    Ожидаемый результат:
        Чат 2 доставляется один раз, итерации успешны, отметка для повреждённого чата не ставится.
        Предупреждение с кодом INVALID_CHAT_ITEM и именами полей (без значений, без email) пишется
        один раз, пока чат повреждён, и снова, когда он повреждается повторно.
    Что предотвращает:
        Остановку доставки всех сообщений, пока в непрочитанных висит один чат с пустыми полями,
        и засорение лога одинаковым предупреждением на каждом опросе.
    """
    caplog.set_level(logging.DEBUG, logger="BaseLogger")
    callback = AsyncMock()
    handler.register(callback, {})
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    broken = {"id_i": None, "email": None, "product": None, "last_message": "secret@example.com"}
    await handler._dispatch_safely(NS(items=[chat(1)]))

    await handler._dispatch_safely(NS(items=[chat(1), chat(2), broken]))
    await handler._dispatch_safely(NS(items=[chat(1), chat(2), broken]))
    await asyncio.sleep(0)

    callback.assert_awaited_once()
    assert callback.await_args.args[0].chat_id == 2
    assert handler._success_iteration == 3
    assert handler._seen._state == {1: "first", 2: "first"}

    def warnings_():
        return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "INVALID_CHAT_ITEM" in r.getMessage()]

    assert len(warnings_()) == 1
    assert "id_i: None" in warnings_()[0] and "email, id_i, product" in warnings_()[0]
    assert "secret@example.com" not in caplog.text

    await handler._dispatch_safely(NS(items=[chat(1), chat(2)]))
    await handler._dispatch_safely(NS(items=[chat(1), chat(2), broken]))
    assert len(warnings_()) == 2


@async_test
async def test_invalid_chat_does_not_leave_unawaited_message_requests(handler, api, monkeypatch):
    """
    Что тестирует:
        Отсутствие брошенных корутин запросов при повреждённом элементе снимка чатов.
    Порядок действий:
        Передаёт снимок из корректного чата и повреждённого элемента, собирает мусор
        и перехватывает RuntimeWarning.
    Ожидаемый результат:
        Предупреждений «coroutine ... was never awaited» нет: снимок разбирается целиком
        (parse_items) до создания первой корутины list_messages.
    Что предотвращает:
        Шум RuntimeWarning в логах продакшена и ложные падения тестов при filterwarnings=error.
        Реальный запрос не отправляется: корутина ggsel_py не запускается.
    """
    api.api_v1.chats.list_messages.return_value = NS(messages=[message()])
    logger = Mock()
    monkeypatch.setattr("ggselflow.handlers.chat_handler.logger", logger)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await handler._dispatch_safely(NS(items=[chat(1), {"id_i": "broken"}]))
        release_dropped_requests(logger)

    assert not [warning for warning in caught if "never awaited" in str(warning.message)]


@async_test
async def test_unread_messages_from_before_start_are_not_delivered_again(handler, api):
    """
    Что тестирует:
        Отсутствие повторного уведомления: list_messages(newer=True) возвращает все непрочитанные
        сообщения чата, включая уже доставленные и полученные до запуска.
    Порядок действий:
        При старте в чате непрочитано сообщение 1; затем приходит 2 (ответ содержит 1 и 2),
        затем 3 (ответ содержит 1, 2 и 3).
    Ожидаемый результат:
        Сообщение 1 не доставляется, 2 и 3 доставляются по одному разу.
    Что предотвращает:
        Повторную доставку старых непрочитанных сообщений при каждом новом сообщении в чате.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    list_messages = api.api_v1.chats.list_messages

    list_messages.return_value = NS(messages=[message(1, "до запуска")])
    await handler._dispatch_safely(NS(items=[chat(last_message="a")]))
    list_messages.return_value = NS(messages=[message(1, "до запуска"), message(2, "второе")])
    await handler._dispatch_safely(NS(items=[chat(last_message="b")]))
    list_messages.return_value = NS(messages=[message(3, "третье"), message(2, "второе"), message(1, "до запуска")])
    await handler._dispatch_safely(NS(items=[chat(last_message="c")]))
    await asyncio.sleep(0)

    assert [call.args[0].message for call in callback.await_args_list] == ["второе", "третье"]


@async_test
async def test_chat_that_appears_after_start_is_delivered_without_warm_up(handler, api):
    """
    Что тестирует:
        Доставку сообщений чата, которого не было среди непрочитанных при запуске.
    Порядок действий:
        Первый снимок пуст, следующий содержит новый чат с сообщением.
    Ожидаемый результат:
        Сообщение доставляется сразу: оно пришло после запуска.
    Что предотвращает:
        Потерю сообщений, пришедших между первым и вторым опросом.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    api.api_v1.chats.list_messages.return_value = NS(messages=[message(7, "новое")])

    await handler._dispatch_safely(NS(items=[]))
    await handler._dispatch_safely(NS(items=[chat()]))
    await asyncio.sleep(0)

    callback.assert_awaited_once()
    assert callback.await_args.args[0].message == "новое"


@async_test
async def test_debug_mode_delivers_unread_messages_on_start_once(api):
    """
    Что тестирует:
        Режим отладки receive_unread_on_start=True.
    Порядок действий:
        При старте в чате два непрочитанных сообщения; затем снимок меняется, ответ API тот же.
    Ожидаемый результат:
        Оба сообщения доставляются на первой итерации и не повторяются на следующей.
    Что предотвращает:
        Невозможность проверить бизнес-логику на существующих непрочитанных сообщениях
        и повторную доставку в режиме отладки.
    """
    handler = ChatHandler(AsyncMock(), {}, api, SeenChats(), receive_unread_on_start=True)
    callback = AsyncMock()
    handler.register(callback, {})
    api.api_v1.chats.list_messages.return_value = NS(messages=[message(1, "a"), message(2, "b")])

    await handler._dispatch_safely(NS(items=[chat(last_message="x")]))
    await handler._dispatch_safely(NS(items=[chat(last_message="y")]))
    await asyncio.sleep(0)

    assert [call.args[0].message for call in callback.await_args_list] == ["a", "b"]


@async_test
async def test_failed_chat_does_not_discard_messages_of_other_chats(handler, api):
    """
    Что тестирует:
        Независимую обработку чатов одной итерации.
    Порядок действий:
        После пустого стартового снимка приходят два чата; запрос сообщений первого падает.
    Ожидаемый результат:
        Сообщение второго чата доставляется сразу, маркер первого откатывается,
        и на следующем опросе запрашивается только первый чат.
    Что предотвращает:
        Повторные запросы и задержку доставки всех чатов из-за сбоя одного из них.
    """
    callback = AsyncMock()
    handler.register(callback, {})
    list_messages = api.api_v1.chats.list_messages

    async def messages(id_i, newer):
        if id_i == 1 and list_messages.await_count == 1:
            raise httpx.ConnectError("offline")
        return NS(messages=[message(id_i * 10, f"chat {id_i}")])

    list_messages.side_effect = messages

    await handler._dispatch_safely(NS(items=[]))
    await handler._dispatch_safely(NS(items=[chat(1), chat(2)]))
    await asyncio.sleep(0)
    assert [call.args[0].message for call in callback.await_args_list] == ["chat 2"]
    assert handler._seen.get(1) is None and handler._seen.get(2) == "first"

    await handler._dispatch_safely(NS(items=[chat(1), chat(2)]))
    await asyncio.sleep(0)
    assert [call.args[0].message for call in callback.await_args_list] == ["chat 2", "chat 1"]
    assert list_messages.await_count == 3


@async_test
async def test_chat_read_by_seller_and_reopened_delivers_only_new_message(handler, api):
    """
    Что тестирует:
        Чат, бывший непрочитанным при запуске, прочитан продавцом и снова получил сообщение.
    Порядок действий:
        Стартовый снимок с чатом, затем пустой снимок, затем чат с новым сообщением.
    Ожидаемый результат:
        Новое сообщение доставляется один раз.
    Что предотвращает:
        Пропуск сообщения из-за того, что чат ошибочно остался «стартовым».
    """
    callback = AsyncMock()
    handler.register(callback, {})
    list_messages = api.api_v1.chats.list_messages

    list_messages.return_value = NS(messages=[message(1, "старое")])
    await handler._dispatch_safely(NS(items=[chat(last_message="a")]))
    await handler._dispatch_safely(NS(items=[]))
    list_messages.return_value = NS(messages=[message(2, "новое")])
    await handler._dispatch_safely(NS(items=[chat(last_message="b")]))
    await asyncio.sleep(0)

    callback.assert_awaited_once()
    assert callback.await_args.args[0].message == "новое"


@async_test
async def test_message_id_marks_are_bounded_and_startup_chat_without_messages_is_released(handler, api, monkeypatch):
    """
    Что тестирует:
        Ограничение памяти отметок ID сообщений и стартовый чат без непрочитанных сообщений в ответе.
    Порядок действий:
        Ограничивает число отметок одной записью; стартовый чат 1 отвечает пустым списком,
        затем приходят сообщения в чатах 2 и 1.
    Ожидаемый результат:
        Хранится только отметка последнего активного чата; сообщение чата 1 после запуска доставляется.
    Что предотвращает:
        Неограниченный рост памяти и вечное «стартовое» состояние чата с пустым ответом API.
    """
    monkeypatch.setattr("ggselflow.handlers.chat_handler.MAX_TRACKED_CHATS", 1)
    callback = AsyncMock()
    handler.register(callback, {})
    list_messages = api.api_v1.chats.list_messages

    list_messages.return_value = NS(messages=[])
    await handler._dispatch_safely(NS(items=[chat(1, last_message="a")]))
    list_messages.side_effect = lambda id_i, newer: NS(messages=[message(id_i * 10, f"chat {id_i}")])
    await handler._dispatch_safely(NS(items=[chat(1, last_message="b"), chat(2)]))
    await asyncio.sleep(0)

    assert sorted(call.args[0].message for call in callback.await_args_list) == ["chat 1", "chat 2"]
    assert len(handler._last_message_ids) == 1


@async_test
async def test_cancelled_message_request_cancels_dispatch(handler, api):
    """
    Что тестирует:
        Распространение отмены из запроса сообщений чата.
    Порядок действий:
        Запрос list_messages завершается CancelledError.
    Ожидаемый результат:
        _dispatch отменяется, а не считает чат обычным сбоем.
    Что предотвращает:
        Зависание остановки бота из-за проглоченной отмены.
    """
    api.api_v1.chats.list_messages.side_effect = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await handler._dispatch_safely(NS(items=[chat()]))
