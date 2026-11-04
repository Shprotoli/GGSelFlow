# Задача: полное покрытие GGSel API, @bot.every и пользовательские события

## Метаданные

* **Дата:** 2026-11-04
* **Время:** 01:11:02
* **Файл задачи:** TASK_2026-11-04_01-11-02_full-api-coverage.md
* **Статус:** выполнено

## Исходный запрос

Приступай к выполнению кода, после написания кода покрой все тестами + добавь живые тесты на get запросы (глобальные и получение контекста) / запросы которые что-то меняют (удаляют, редактируют и т.п.) выкидывай хуки на них с данными которые тебе нужно дать, и после того как я дам тебе нужные данные пиши тесты под это / Live Тесты которые можешь написать на взаимодействие с товаром (это пауза, запуск, редактирование) сделай с товаром с id - 102416491 / Также можешь сделать Live тест по созданию товара, используй тестовые заголовки и описания, категорию любую, после создания такого товара сразу поставь его на паузу / Для всех реализаций которые "требуют внимания" выбрасывай мне хуки, с информацией что именно требует внимания и что требуется от меня (какие-то данные или информация) также добавляй варианты ответа если можешь (рекомендованные и т.п.) / Комментируй в git каждое серьезное изменение

---

## Краткое описание задачи

Реализован план `IMPLEMENTATION_PLAN_FULL_API_2026-11-04.md`: все методы ggsel_py доступны через `bot.ggsel` (V1 и V2, включая запись офферов, склада, опций и вариантов), токен V1 получается и обновляется по `seller_id` + `api_secret`, добавлены `@bot.every` и пользовательские события `bot.events`, новые контексты результата и `result.offer`. Юнит-тесты покрывают весь код (100% строк и ветвлений), добавлены живые тесты на чтение и запись. Живые тесты прогнаны на ПК владельца через Remote Control; найденные ими ошибки исправлены (изменение 6).

---

## Изменённые файлы

* `ggselflow/enums.py` — изменён — доменные перечисления, реэкспорт перечислений ggsel_py, новые `Operation`
* `ggselflow/exceptions.py` — изменён — новые `ErrorCode`
* `ggselflow/models/api/order.py` — изменён — `InvoiceState`, `FeedbackType`, `is_paid`/`is_canceled`/`is_refunded`
* `ggselflow/api/calls.py` — изменён — `ErrorWithEntityObject`, параметр `api=` и связь с `TokenManager`
* `ggselflow/api/auth.py` — создан — `TokenManager`, `sign_request`, `parse_valid_thru`
* `ggselflow/api/pagination.py` — создан — `paginate`, `next_by_total`
* `ggselflow/api/contexts.py` — изменён — `ContextName.OFFER/OPTIONS/REVIEWS/BALANCE`, `api=` в `Context.fetch`
* `ggselflow/api/facade.py` — создан — `GGSel`
* `ggselflow/api/sections/*.py` — созданы — разделы `base`, `account`, `categories`, `chats`, `orders`, `products`, `reviews`, `offers`, `stock`, `options`, `jobs`
* `ggselflow/models/api/{page,account,category,review,seller_goods,offer,stock,option,job}.py` — созданы — модели ответов и тел запросов
* `ggselflow/models/api/__init__.py`, `ggselflow/models/__init__.py` — изменены — экспорт моделей
* `ggselflow/models/handler/contexts.py` — изменён — `OFFER_CONTEXT`, `OPTIONS_CONTEXT`, `REVIEWS_CONTEXT`, `BALANCE_CONTEXT`
* `ggselflow/models/handler/result.py` — изменён — `offer_ctx`, `options_ctx`, `reviews_ctx`, `check_unique_code`, `offer`, `context_cache`, проверка `prefetch`
* `ggselflow/models/handler/offer_interaction.py` — создан — `OfferHandle`
* `ggselflow/handlers/handler.py`, `ggselflow/handlers/chat_handler.py`, `ggselflow/models/handler/context_interaction.py` — изменены — передача `api=` в `call_ggsel_api`
* `ggselflow/scheduler.py` — создан — `Scheduler`, `PeriodicTask`
* `ggselflow/signals.py` — создан — `EventRegistry`, `Signal`, `SignalResult`
* `ggselflow/settings.py` — изменён — `validate_credentials` с `seller_id`/`api_secret`
* `ggselflow/event_dispatcher.py` — изменён — `TokenManager`, `GGSel`, `EventRegistry`
* `ggselflow/bot.py` — изменён — `seller_id`, `api_secret`, `ggsel`, `events`, `every`, запуск планировщика
* `ggselflow/globals.py`, `ggselflow/__init__.py` — изменены — глобальные `ggsel`, `events`, экспорт
* `tests/test_api_sections.py`, `tests/test_api_auth.py`, `tests/test_result_offer.py`, `tests/test_scheduler.py`, `tests/test_signals.py`, `tests/test_bot_features.py` — созданы — юнит-тесты
* `tests/conftest.py`, `tests/live/conftest.py` — изменены — сброс новых глобальных объектов
* `tests/live/test_live_api_read.py`, `tests/live/test_live_api_write.py` — созданы — живые тесты
* `.env.test.example` — изменён — переменные живых тестов записи
* `README.md` — изменён — документация новых возможностей

---

## Изменения

### Изменение 1: перечисления, операции и коды ошибок

#### Что изменено

В `ggselflow/enums.py` реэкспортированы перечисления ggsel_py (`DeliveryType`, `ProductStatus`, `VariantStatus`, `VisibilityStatus`, `ReviewType`, `SortOffer`, `AsyncJobStatus` и др.) и добавлены `InvoiceState`, `FeedbackType`, `OfferStatus`, `NotificationType`, `NotificationMethod`, `OptionType`. `Operation` и `ErrorCode` дополнены значениями новых методов.

#### Зачем

Чтобы код пользователя и модели не сравнивали «магические» строки и числа и не было двух несовместимых `StrEnum`.

#### Поведение до

`OrderData.invoice_state` — `int`, `feedback_type` — `str`.

#### Поведение после

`OrderData.invoice_state: InvoiceState | int`, свойства `is_paid`, `is_canceled`, `is_refunded`; неизвестные значения GGSel по-прежнему принимаются.

#### Детали реализации

Перечисления с недокументированными значениями (`unique_code_state.state`, `lock_state`, `payment_method`, `id_ds`) оставлены `int`/`str` по решению пользователя.

#### Связанные файлы

* `ggselflow/enums.py`
* `ggselflow/exceptions.py`
* `ggselflow/models/api/order.py`

#### Побочные эффекты

Известных побочных эффектов нет.

### Изменение 2: токен V1 по seller_id + api_secret

#### Что изменено

`TokenManager` в `ggselflow/api/auth.py` получает токен через `api_login.api_login(seller_id, timestamp, sha256(secret + timestamp))`, хранит `valid_thru` и обновляет токен за `REFRESH_BEFORE` (300 с) до срока. `call_ggsel_api(..., api=)` вызывает `ensure()` перед запросом и `expire()` после `AuthenticationException`.

#### Зачем

Токен V1 живёт ограниченное время; без обновления долго работающий Bot переставал получать события.

#### Поведение до

Bot принимал только готовый `token`.

#### Поведение после

`Bot(api_key, seller_id=..., api_secret=...)` получает токен в `bot.run()` и обновляет его сам; `Bot(api_key, token)` работает как раньше.

#### Детали реализации

Одновременные `ensure()` ждут один `apilogin` (`asyncio.Lock` с повторной проверкой). Наивный `valid_thru` считается московским временем; неразбираемый — `FALLBACK_TOKEN_TTL` (1800 с). При ошибке `ensure()` незапущенная корутина запроса закрывается.

#### Связанные файлы

* `ggselflow/api/auth.py`
* `ggselflow/api/calls.py`
* `ggselflow/settings.py`
* `ggselflow/event_dispatcher.py`
* `ggselflow/bot.py`

#### Побочные эффекты

Все вызовы `call_ggsel_api` внутри библиотеки передают `api=`; для Bot с токеном поведение не меняется.

### Изменение 3: разделы bot.ggsel

#### Что изменено

`GGSel` (`ggselflow/api/facade.py`) объединяет разделы `account`, `categories`, `chats`, `orders`, `products`, `reviews`, `offers`, `jobs` и фабрики `stock(offer_id, variant_id)`, `options(offer_id)`. Общая основа — `ApiSection` и помощники `parse_list`, `checked_payload`, `ensure_success`, `require_ids`, `v2_page` в `ggselflow/api/sections/base.py`.

#### Зачем

Покрыть весь функционал ggsel_py с ошибками, моделями и кэшем ggselflow.

#### Поведение до

Ручные запросы делались через сырой `GgselApiMaster` без моделей и обработки ошибок.

#### Поведение после

Все методы возвращают модели pydantic или `Page`; ошибки V1 (`retval`) и V2 (`errors[].code`) — исключения ggselflow; изменения сбрасывают кэш оффера, опций и карточки товара.

#### Детали реализации

`Offers.iter_offers` обходит автовыдачу и ручную выдачу отдельными запросами (решение пользователя). `Options.archive_variants(wait=True)` ждёт фоновую задачу через `Jobs.wait` с удвоением паузы. `edit/prices`, `shop_search` и статус async job V1 не реализованы (решение пользователя).

#### Связанные файлы

* `ggselflow/api/facade.py`
* `ggselflow/api/sections/*.py`
* `ggselflow/api/pagination.py`
* `ggselflow/models/api/*.py`

#### Побочные эффекты

Известных побочных эффектов нет.

### Изменение 4: контексты результата и result.offer

#### Что изменено

`HandlerResult` получил `offer_ctx`, `options_ctx`, `reviews_ctx`, `check_unique_code(code)` и `offer` (`OfferHandle`). `prefetch` отклоняет имена контекстов, которых нет у результата.

#### Зачем

Работа с оффером товара события без ручных ID и без устаревшего кэша.

#### Поведение до

Были только `order_ctx`, `unique_code_ctx`, `product_ctx`, `chat_history_ctx`.

#### Поведение после

`await result.offer.pause()` и т. п. сбрасывают `offer_ctx`, `product_ctx`, `options_ctx` результата и общий кэш.

#### Детали реализации

Импорт `OfferHandle` и `normalize_unique_code` внутри методов разрывает циклический импорт `models` ↔ `api.sections`.

#### Связанные файлы

* `ggselflow/models/handler/result.py`
* `ggselflow/models/handler/offer_interaction.py`
* `ggselflow/models/handler/contexts.py`

#### Побочные эффекты

`prefetch("balance")` теперь `ValidationException` (раньше был бы `AttributeError`).

### Изменение 5: @bot.every и пользовательские события

#### Что изменено

`Scheduler` (`ggselflow/scheduler.py`) и `EventRegistry`/`Signal`/`SignalResult` (`ggselflow/signals.py`), свойства `Bot.every`, `Bot.events`, глобальные `ggselflow.ggsel` и `ggselflow.events`.

#### Зачем

Периодические задачи и сигналы в стиле Godot по концепту `CUSTOM_EVENTS_CONCEPT_2026-11-04.md`.

#### Поведение до

Возможностей не было.

#### Поведение после

`bot.run()` запускает цикл событий и планировщик параллельно; отмена останавливает обоих. Сигналы фильтруются `F`, поддерживают `once`, `wait_for`, `wait=True`, защиту от рекурсии (16).

#### Детали реализации

Модуль назван `signals.py`, а не `events.py`: иначе подмодуль `ggselflow.events` перекрыл бы глобальный реестр `from ggselflow import events`.

#### Связанные файлы

* `ggselflow/scheduler.py`
* `ggselflow/signals.py`
* `ggselflow/bot.py`
* `ggselflow/__init__.py`
* `ggselflow/globals.py`

#### Побочные эффекты

Известных побочных эффектов нет.

### Изменение 6: исправления по живым тестам

#### Что изменено

* `ggselflow/api/auth.py`: `GGSEL_TIMEZONE` — фиксированное UTC+3 вместо `ZoneInfo("Europe/Moscow")`.
* `ggselflow/api/sections/base.py`: `parse_list(..., skip_invalid=...)`; `chats.list` и `orders.last_sales` пропускают элементы с null-полями с предупреждением.
* `ggselflow/models/api/account.py`: `ReceiptData.response: int | str | None`.
* `ggselflow/api/sections/categories.py`: `root_categories_request` — корни без `parent_id`.
* `ggselflow/api/calls.py`: `_v2_errors`, `_v2_error_descriptions` — ошибки V2 из `UndetectedObject(data={"errors": ...})`, описания в `context["error_descriptions"]`.
* `ggselflow/api/sections/stock.py`: `count()` по длине списка; `archive()`/`archive_all()` с `wait=True` ждут удаления.
* `ggselflow/enums.py`: `OfferStatus.ON_REVIEW`.
* `ggselflow/api/sections/options.py`: `set_visibility`/`set_variants_visibility` через `_call`; `archive_options_request` с ключом `option_ids`; `archive()`/`archive_all()` ждут удаления.
* `ggselflow/api/sections/jobs.py`, `ggselflow/models/api/job.py`: разбор `{"data": {...}}` и `results` строкой JSON.
* `ggselflow/models/api/option.py`: `OptionCreate` запрещает необязательную radio_button.
* `tests/live/*`: тест 102416491 не запускает приостановленный товар; уборка в `finally`; проверка скрытия на check_box.

#### Зачем

Живые прогоны показали расхождения реального API с документацией и ggsel_py.

#### Поведение до

Импорт падал на Windows без `tzdata`; `chats.list` падал на чате с `id_i: null`; `children(0)` возвращал пустой список; `stock.count()` возвращал 999 при 3 кодах; удаление опций давало `INVALID_OPERATION`; ожидание фоновой задачи падало с «неожиданным форматом»; успешные ответы методов без схемы считались ошибкой; `activate()` приостановленного товара 102416491 отправил его на модерацию.

#### Поведение после

Все 20 живых тестов проходят (чтение 16/16, запись 4/4 дважды подряд); товары возвращаются в исходное состояние.

#### Детали реализации

Обходы ошибок ggsel_py собирают запрос описанием метода ggsel_py (`Endpoint.build`) и вызывают `ggsel_py.tools.handlers.async_request_and_parse`, поэтому лимиты и повторы ggsel_py сохраняются; сам ggsel_py не менялся.

#### Связанные файлы

* `ggselflow/api/sections/options.py`
* `ggselflow/api/sections/stock.py`
* `ggselflow/api/sections/categories.py`
* `ggselflow/api/calls.py`

#### Побочные эффекты

`stock.archive*()` и `options.archive*()` по умолчанию ждут удаления (до 30 и 60 с); `wait=False` возвращает прежнее поведение.

---

## Архитектурные решения

### Решение: TokenManager как атрибут GgselApiMaster

**Проблема**

Обновлять токен нужно во всех вызовах: обработчики, контексты, `answer()`, `bot.ggsel`.

**Решение**

Менеджер привязывается к `GgselApiMaster` (`TokenManager.attach`), а `call_ggsel_api` находит его через `token_manager_of(api)`.

**Обоснование**

Одна точка вызова API уже существовала; ggsel_py менять не нужно.

**Рассмотренные альтернативы**

Обёртка над клиентом ggsel_py (требует изменения ggsel_py); проверка токена в каждом разделе (легко пропустить).

**Компромиссы**

Вызовы `call_ggsel_api` без `api=` не обновляют токен; внутри библиотеки `api=` передаётся везде.

---

## Сравнение поведения

### До

Bot опрашивал чаты и продажи; ручная работа с товарами, складом, опциями и балансом шла через сырой ggsel_py; токен V1 задавался вручную.

### После

Весь функционал ggsel_py доступен через `bot.ggsel` с моделями и ошибками ggselflow; токен V1 обновляется сам; есть `@bot.every`, `bot.events`, `offer_ctx`, `options_ctx`, `reviews_ctx`, `result.offer`.

---

## Тестирование и проверка

* `/home/user/venv/bin/python -m pytest -q --cov=ggselflow --cov-branch --cov-report=term-missing` — 196 passed, 20 skipped; покрытие строк и ветвлений 100% (с локальным `.coveragerc`). Запуск повторён трижды без нестабильных результатов.
* `pytest -q -m live tests/live` в контейнере разработки — 20 skipped (нет доступа к GGSel API).
* На ПК владельца (`D:\ggsel_flow`, Remote Control): юнит-тесты 200 passed, 100%; живое чтение `tests/live/test_live_flow.py` + `tests/live/test_live_api_read.py` — 16 passed; живая запись `GGSEL_LIVE_WRITE=1 tests/live/test_live_api_write.py` — 4 passed в двух прогонах подряд. Тестовый товар — 104028025 (на паузе, без кодов и опций).

---

## Риски и известные проблемы

* В `.env.test` владельца `GGSEL_API_SECRET` содержит JWT; `apilogin` принимает API-ключ V2. До исправления файла живые прогоны подставляли значение только в процессе.
* Обходы ошибок ggsel_py (`root_categories_request`, `archive_options_request`, разбор `Jobs.get`) зависят от внутреннего устройства ggsel_py (`Endpoint.build`); после исправления ggsel_py их можно убрать.
* Первый прогон теста записи запустил приостановленный товар 102416491, и GGSel отправил его на модерацию; после модерации он вернулся в `paused`, цена восстановлена. Тест исправлен.
* В ggsel_py `AsyncGClient.request` передаёт тело как `data=<str>`, httpx выдаёт DeprecationWarning; в живых тестах это предупреждение игнорируется.
* Локальные `AGENTS.md` и `RELIABILITY_AUDIT.md` исключены из Git и в этой ветке не обновлялись.

---

## Заметки для ревью

* `call_ggsel_api` в `ggselflow/api/calls.py`: закрытие корутины при ошибке `ensure()` и `expire()` после 401.
* `Options._archive_variants` в `ggselflow/api/sections/options.py`: сброс кэша до и после ожидания задачи.
* `Bot.run` в `ggselflow/bot.py`: `gather` цикла событий и планировщика с отменой в `finally`.
* `Signal.emit` и `Signal._run` в `ggselflow/signals.py`: глубина цепочки через `ContextVar`.

---

## Ключевые слова для поиска

bot.ggsel, GGSel, ApiSection, Offers, Stock, Options, Jobs, TokenManager, apilogin, valid_thru, paginate, Page, OfferPatch, OfferCreate, OptionCreate, VariantUpsert, offer_ctx, options_ctx, reviews_ctx, check_unique_code, OfferHandle, result.offer, Scheduler, bot.every, EventRegistry, Signal, SignalResult, bot.events, ggselflow/api/sections, ggselflow/signals.py, ggselflow/scheduler.py

## Дополнение: живые тесты без данных конкретного продавца

Запрос: живые тесты не должны включать ID или другую информацию, которая у разных пользователей разная.

* Убраны `ORDER_ID = 33455315`, `PRODUCT_ID = 102238375` и ID 102416491 по умолчанию.
* Заказ и товар берутся из последней продажи аккаунта (`tests/live/conftest.py: last_sale`); без продаж тест пропускается.
* Контексты заказа проверяются по заказу и товару из `GGSEL_LIVE_UNIQUE_CODE`.
* Пауза, запуск и цена — товар `GGSEL_LIVE_WRITE_OFFER_ID`, без него тестовый товар (`GGSEL_LIVE_TEST_OFFER_ID` или созданный тестом).
* `.env.test.example` и README обновлены.

## Дополнение: reviews_ctx заменён на review_ctx

Запрос: контекст должен относиться только к результату события; `reviews_ctx` отдавал все отзывы товара.

* `reviews_ctx` удалён, добавлен `review_ctx`: отзыв покупателя на заказ события из `order_ctx` (`OrderData.review` → `FeedbackData` или `None`, если отзыва нет, он пустой или удалён). Отдельного запроса нет.
* `result.invalidate("review")` сбрасывает и заказ. Имя кэша `bot.ggsel.reviews.summary()` — `reviews_summary`, контекстом результата оно не является.
* Тесты: 205 passed, покрытие 100%. README и NEW_FEATURES.md обновлены.

## Дополнение: options_ctx — выбор покупателя

Запрос: `options_ctx` должен возвращать то, что выбрал покупатель, а полный список опций товара — через отдельный атрибут.

* `await result.options_ctx` — только опции и варианты из `order_ctx.options` (`id` опции, `user_data_id` варианта), сопоставленные с опциями товара; выбор покупателя — в новом поле `OptionData.value` (несколько значений одной опции — через запятую). Удалённые или скрытые опции и варианты строятся из данных заказа.
* `await result.options_ctx.all` — прежнее поведение: все активные опции товара (`list_active_offer_options`).
* Отдельного запроса нет: используются `order_ctx` и опции товара из общего кэша. Соответствие ID опций V1-заказа и V2-опций на живом заказе с опциями не проверено.
* Тесты: 207 passed, покрытие 100%. README, NEW_FEATURES.md, живой тест обновлены.

## Дополнение: живые тесты чтения для новых возможностей

* `tests/live/test_live_new_features.py`, 8 тестов, только чтение: обходы `iter_*` всех разделов; `review_ctx` и `is_paid`/`is_canceled`/`is_refunded`; `options_ctx` и `.all` на заказе с опциями (совпадение ID опций и вариантов заказа V1 с V2); `result.check_unique_code`; чтение через `result.offer`; глобальные `ggsel` и `events`; пользовательское событие с контекстами и `wait_for`; `@bot.every` с запросом баланса.
* Данные берутся из продаж аккаунта; без заказа с опциями или без `GGSEL_LIVE_UNIQUE_CODE` тест пропускается.
