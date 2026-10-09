# Аудит надёжности ggselflow

Аудит выполнен для всех исходных модулей `ggselflow`, точек входа, обработчиков, моделей, кэшей, цикла событий и интеграции `ggsel_py`. Проверены контракты Seller API V1: список чатов содержит `id_i`, `last_message` и nullable-счётчики; список продаж — `invoice_id` и дату; `order_info` и `check_unique_code` документируют ответ 404. См. [документацию GGSel](https://seller.ggsel.com/docs/seller-api-v-1), [чаты](https://seller.ggsel.com/docs/schemas/chats-object), [продажи](https://seller.ggsel.com/docs/schemas/last-sales-object), [заказ](https://seller.ggsel.com/docs/get-order-info) и [уникальный код](https://seller.ggsel.com/docs/check-unique-code).

Текущая версия аудита соответствует изменениям надёжности: единым исключениям проекта, защищённым API-вызовам, восстановлению polling-цикла и валидации ответов.

## Карта исправленных рисков

| Где | Сценарий и прежний сбой | Категория | Обработка |
| --- | --- | --- | --- |
| `event_loop.py`, `worker` | Сетевая ошибка update попадала в `task.result()`, завершала worker, а удалённый handler не возвращался в очередь. | Инфраструктура | `ExternalServiceException` логируется в worker; handler возвращается в реестр, цикл продолжается. |
| `event_loop.py`, фоновые задачи | Ошибка при передаче результата в ограниченную очередь оставалась необработанной. | Состояние очереди | Ошибка фоновой задачи извлекается и логируется; `listen` отменяет producer и worker при выходе. |
| `handler.py`, `chat_handler.py`, `order_handler.py` | `KeyError`, `AttributeError`, `IndexError`, `TypeError`, `ValueError` или `ValidationError` от несовместимого ответа могли завершить dispatch с частично обновлённым кэшем. | Контракт ответа | `ResponseValidationException`; на уровне handler выполняются логирование и `Cache.recover()`. Итерация не прогревает обработчик. |
| `chat_handler.py` | Каждый список сообщений сопоставлялся со всеми новыми чатами; два чата давали дубли и неверный `chat_id`. | Целостность данных | Каждый результат `list_messages` обрабатывается только вместе со своим `ChatData`. |
| `chat_handler.py`, `order_handler.py` | Повреждённый отдельный элемент игнорировался бы как успешный; следующая корректная выборка могла выдать историческое событие как новое. | Согласованность кэша | Вся итерация атомарно откатывается через `ResponseValidationException`. |
| `context.py`, `context_interaction.py` | `httpx`-ошибка, error-объект `ggsel_py`, 401/403/404 или ответ без ожидаемой структуры утекали вызывающему коду в разных формах. | Внешний сервис | `call_ggsel_api` преобразует ошибки в единый контракт. Контексты передают исключение вызывающему коду; polling-handler восстанавливается и продолжает работу. |
| `result.py` | Параллельные обращения к `order_ctx` или `unique_code_ctx` создавали несколько одинаковых запросов. Пустой `name` уходил в `check_unique_code`. | Race condition / invalid state | Lock на имя контекста и `InvalidStateException` с кодом `MISSING_UNIQUE_CODE`. |
| `base.py`, `event_dispatcher.py` | Глобальный API мог быть заменён вторым Bot: уже созданный результат первого бота отправлял запросы с чужими учётными данными. | Изоляция экземпляров | `bind_api()` рекурсивно закрепляет результат handler за API породившего Bot; глобальный API остался fallback для вручную созданной модели. |
| `globals.py`, `BaseSchema.api` | Аннотация без присваивания не создавала атрибут `ggsel_api`: непривязанная модель до создания Bot получала `AttributeError` до вызова `require_api()`. | Начальное состояние | `ggsel_api: GgselApiMaster \| None = None`; `require_api()` вызывает `InvalidStateException(code="API_NOT_CONFIGURED")`. Тест `tests/test_global_api.py` проверяет свежий процесс без fixture-инициализации, явную привязку и глобальный fallback. |
| `bot.py`, `event_dispatcher.py`, `event_loop.py` | Пустые credentials, нулевая/нечисловая задержка и невалидные лимиты давали поздние ошибки клиента или `sleep`. | Конфигурация | `ConfigurationException` до создания клиента и запуска цикла. |
| `handler.py` | Невалидный callback, ошибка фильтра или исключение callback оставляли необработанную задачу. | Контракт расширения | `ValidationException` при регистрации; callback и фильтр изолированы, их ошибка не прерывает доставку остальных событий. |
| Модели Pydantic и `Date` | Nullable-поля без default были обязательными; несопоставимые даты и неверные условия фильтра могли бросить низкоуровневую ошибку. | Десериализация / валидация | Nullable-поля имеют `= None`; `ValidationException` для неверного условия, повреждённая дата даёт `False`. |
| `contains.py` | Циклическая dict/list-структура приводила к бесконечной рекурсии. | Некорректные данные | Посещённые контейнеры отслеживаются по `id`. |

## Иерархия исключений

```mermaid
classDiagram
    Exception <|-- ProjectException
    ProjectException <|-- ConfigurationException
    ProjectException <|-- ValidationException
    ProjectException <|-- ResponseValidationException
    ProjectException <|-- InvalidStateException
    ProjectException <|-- ExternalServiceException
    ExternalServiceException <|-- NotFoundException
    ExternalServiceException <|-- AuthenticationException
    ExternalServiceException <|-- AuthorizationException
```

`ProjectException` содержит безопасные `code`, `cause` и `context`. В `context` передаётся только имя операции и доступный HTTP-статус: токены, email, текст API-ответа и прочие персональные данные не добавляются.

| Исключение | Когда возникает | Где обрабатывается |
| --- | --- | --- |
| `ConfigurationException` | Некорректные credentials, задержка или лимит. | Сразу у вызывающего `Bot`/`EventDispatcher`. |
| `ValidationException` | Некорректный параметр публичного API: callback, параметры callback, сообщение или условие даты. | У вызывающего кода; ошибка фильтра дополнительно изолирована в handler. |
| `ResponseValidationException` | GGSel вернул неполный, неверно типизированный либо несогласованный ответ. | Handler откатывает кэш; ленивый контекст передаёт ошибку вызывающему коду. |
| `InvalidStateException` | API не инициализирован или у заказа нет уникального кода. | У вызывающего кода. |
| `ExternalServiceException` | Сеть, timeout, error-объект GGSel или HTTP 5xx/неизвестная ошибка API. | Worker восстанавливает polling; контексты и `answer` передают ошибку вызывающему коду. |
| `NotFoundException`, `AuthenticationException`, `AuthorizationException` | Доступный статус 404, 401, 403. | У вызывающего кода контекста или `answer`. |

## Проверки

Запуск:

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q --cov=ggselflow --cov-report=term-missing
```

Проверка 2026-10-08 после задачи №13: 80 тестов (79 проходят, 1 `xfail(strict=True)`), 100% покрытия строк и ветвлений (`934` исполняемые строки, `158` ветвлений). Полный запуск завершился с кодом 1: при очистке брошенной корутины возник `PytestUnraisableExceptionWarning`, соответствующий известному дефекту ниже. Запуск с исключением `test_invalid_chat_does_not_leave_unawaited_message_requests` завершился с кодом 0: `79 passed, 1 deselected`. Использован параметр `-o cache_dir=.cache/pytest-global-api`, поскольку существующий каталог кэша недоступен для записи в sandbox; асинхронные тесты запущены вне sandbox после зависания внутри него.

Сквозные сценарии `tests/test_event_flow.py` проверяют однократную доставку через реальные `Bot`, `EventLoop` и handlers; тесты отката в `tests/handlers/` проверяют, что сбой в середине снимка не теряет событие. `tests/test_global_api.py::test_unbound_model_reports_unconfigured_api_in_fresh_process` проверяет начальное состояние API и приоритет привязки модели в отдельном процессе. Тесты работают только на mock API; fixture запрещает сетевые запросы.

## Оставшиеся эксплуатационные границы

- Состояние кэшей находится только в памяти. После перезапуска первый успешный снимок намеренно считается прогревом и не вызывает callback; это исключает повторную доставку исторических событий, но не хранит прогресс между процессами.
- `last_sales(top=25)` и `list_chats(filter_new=True)` сохранены как контракт библиотеки. API не предоставляет здесь подтверждения доставки, поэтому гарантируется at-most-once внутри живого процесса для неизменённого маркера, а не сквозная exactly-once доставка.
- Известный дефект: если в снимке `list_chats` повреждённый элемент идёт после нового корректного чата, `_prepare_new_chat_requests` уже создал корутину `list_messages` для этого чата и не закрывает её. Кэш откатывается корректно, запрос не отправляется, но при сборке мусора появляется `RuntimeWarning: coroutine ... was never awaited`. Зафиксирован тестом `test_invalid_chat_does_not_leave_unawaited_message_requests` с `xfail(strict=True)`.
- `ggsel_py` может превращать JSON-ошибку V1 в `ErrorResponseObject` без HTTP-статуса. Такой ответ корректно классифицируется как `ExternalServiceException`; различить 404 и ошибку авторизации без потерянного статуса невозможно.
