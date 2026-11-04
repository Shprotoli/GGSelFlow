# ggselflow

Асинхронная библиотека ботов GGSel с подписками на сообщения и продажи, фильтрами и ленивыми контекстами.

## Запуск

Нужен Python 3.12+, зависимости из requirements.txt и отдельно подключённый ggsel_py. В рабочем окружении аудита он доступен из D:\ggsel_py.

```python
import asyncio
import os

from ggselflow import Bot, Date, F
from ggselflow.models import MessageHandlerResult, OrderHandlerResult

bot = Bot(api_key=os.environ["GGSEL_API_KEY"], token=os.environ["GGSEL_TOKEN"])


@bot.subscribe.message(F.message.contains("возврат", ignore_case=True), F.chat.product == 102238375)
async def on_refund(result: MessageHandlerResult):
    order = await result.order_ctx              # order_info: покупатель, сумма, отзыв
    history = await result.chat_history_ctx     # последние 100 сообщений чата
    await result.answer(f"Заказ {result.chat_id}: сообщений в чате {len(history.messages)}")


@bot.subscribe.order((F.product.price_rub >= 500) | F.product.name.contains("Steam"))
async def on_big_order(result: OrderHandlerResult):
    await result.prefetch("order", "product")   # два запроса параллельно
    product = await result.product_ctx          # product_info: цена, наличие, статистика
    print(product.num_in_stock, (await result.order_ctx).amount)


asyncio.run(bot.run())
```

## Docker

Образ на Python 3.12 ставит зависимости из `requirements.txt`, ggsel_py (по умолчанию с GitHub, `Shprotoli/py-GgselApi`, ветка `main`) и ggselflow, а при сборке выполняет офлайн-проверку `docker/app.py --check`. Запускается проверочный бот `docker/app.py`: при старте и каждые `HEARTBEAT_SECONDS` он запрашивает баланс, пишет в лог новые сообщения и заказы и отвечает `pong` на сообщение покупателя ровно `/ping`.

```bash
cp .env.example .env          # заполнить GGSEL_API_KEY и GGSEL_TOKEN (или GGSEL_SELLER_ID + GGSEL_API_SECRET)
docker compose up -d --build
docker compose logs -f        # «GGSel API доступен: баланс ...» — бот развернулся и видит API
docker compose ps             # healthy: баланс получен не раньше трёх интервалов назад
```

- Версия ggsel_py: `GGSEL_PY_REF=<ветка|тег|SHA> docker compose build` или `docker build --build-arg GGSEL_PY_REF=... .`.
- Локальная копия ggsel_py вместо GitHub (папка репозитория с `ggsel_py/` и `requirements.txt`): `docker build --build-context ggsel_py=D:/ggsel_py .` или `additional_contexts` в `docker-compose.yml`.
- Тесты внутри образа (без сети и ключей): `docker build --target test .`.
- Свой бот: замените `docker/app.py` (копируется в `/app/app.py`) или подключите файл и передайте команду: `docker compose run -v ./my_bot.py:/app/my_bot.py ggselflow python my_bot.py`; `ggselflow` и `ggsel_py` уже в `PYTHONPATH`.
- `.env` не попадает в образ (`.dockerignore`); контейнер работает от пользователя без прав root.

## Структура

| Путь | Назначение |
| --- | --- |
| `ggselflow/bot.py`, `event_dispatcher.py`, `event_loop.py` | Фасад, подписки, цикл опроса и очередь результатов. |
| `ggselflow/handlers/` | Обработчики событий (чаты, продажи) и отметки просмотренных событий (`seen_events.py`: `SeenChats`, `SeenSales`). |
| `ggselflow/api/` | Граница с ggsel_py: `calls.py` — вызов API и ошибки, `contexts.py` — ленивые контексты и `ContextCache`, `auth.py` — токен V1 по `seller_id` + `api_secret`, `pagination.py` — обход страниц. |
| `ggselflow/api/facade.py`, `api/sections/` | `bot.ggsel`: ручные запросы по разделам (account, categories, chats, orders, products, reviews, offers, stock, options, jobs). |
| `ggselflow/scheduler.py`, `ggselflow/signals.py` | `@bot.every` — периодические задачи; `bot.events` — пользовательские события (сигналы). |
| `ggselflow/models/` | Pydantic-модели данных API (`api/`) и результаты событий с контекстами (`handler/`). |
| `ggselflow/filters/` | Фильтры подписок: `F`, `Date`, прежний `contains`. |
| `ggselflow/enums.py`, `settings.py`, `exceptions.py` | `EventType`, `Operation`; значения по умолчанию и проверка конфигурации; `ErrorCode` и исключения. |
| `ggselflow/logger/`, `ggselflow/typing/` | Логирование и вспомогательные типы. |
| `Dockerfile`, `docker-compose.yml`, `docker/` | Образ, запуск и проверочный бот для сервера (см. «Docker»). |

## Фильтры подписок

Позиционные фильтры декоратора должны выполняться все. Фильтр строится от `F` по пути атрибутов результата; путь ищется в самом результате (`F.message`, `F.chat.product`, `F.chat_id`), затем в `result_api` (`F.product.id`, `F.date`, `F.date_written`).

- Сравнения: `==`, `!=`, `<`, `<=`, `>`, `>=`; методы `in_([...])`, `contains(part, ignore_case=False)`, `startswith(...)`, `regex(pattern)`, `is_missing()`.
- Комбинации: `&`, `|`, `~` со скобками, например `(F.product.price_rub > 500) & (F.product.price_rub < 1000)`; любая синхронная функция `result -> bool` тоже фильтр. `and`, `or`, `not` и цепочки сравнений (`500 < F.product.price_rub < 1000`) молча отбросили бы часть условия, поэтому вызывают `ValidationException(code="INVALID_FILTER")`.
- Даты: `F.date == Date.ge("2026-10-01 00:00:00")`. Даты GGSel приходят в ISO 8601 с часовым поясом; условие без пояса сравнивается в локальном времени. Строка условия, которая не разбирается ни по формату, ни как ISO 8601, — `ValidationException(code="INVALID_DATE_CONDITION")` при объявлении; неразбираемое значение поля просто не совпадает.
- Ленивые контексты (`F.order_ctx...` и любые `*_ctx`) асинхронны и в фильтрах недоступны: такой путь отклоняется при объявлении, данные контекста проверяйте внутри callback (`if (await result.order_ctx).amount > 0: ...`). Другое async-значение на пути фильтра (корутина закрывается) — ошибка фильтра `INVALID_FILTER` в логе, callback не вызывается.
- Отсутствующее поле и несравнимые типы не совпадают. Ошибка в фильтре (неверный regex, async-функция, пустой путь) — `ValidationException(code="INVALID_FILTER")` сразу при объявлении подписки.
- Прежний формат `@bot.subscribe.order(match_all=True, invoice_id=[1, 2])` (рекурсивный поиск поля по имени) сохранён и объединяется с позиционными фильтрами через И.

## Ленивые контексты

| Контекст | Запрос | Модель |
| --- | --- | --- |
| `order_ctx` | `order_info` | `OrderData` (`unique_code` = поле `name`, подтверждено на реальном API) |
| `unique_code_ctx` | `check_unique_code` по коду из `order_ctx` | `UniqueCodeData` |
| `product_ctx` | `product_info` | `ProductInfoData` |
| `chat_history_ctx` | `list_messages(count=100)` | `ChatHistoryData` (`buyer_messages`, `last_message`) |
| `offer_ctx` | `get_offer` (V2) по ID товара события | `OfferData` (статус, цена, остаток `in_stock`, настройки выдачи) |
| `options_ctx` | `order_ctx` + `list_active_offer_options` (V2) | `OfferOptionsData`: только опции и варианты, выбранные в заказе, выбор покупателя — в `OptionData.value`; `await result.options_ctx.all` — все опции товара |
| `review_ctx` | из `order_ctx` (без отдельного запроса) | `FeedbackData` — отзыв покупателя на этот заказ, `None` — отзыва нет или он удалён |
| `invoice_ctx` / `message_ctx` | без запроса | данные события |

- Контекст загружается при первом обращении и хранится в результате; `result.invalidate("order")` (или без аргументов — все) сбрасывает его, следующее обращение выполнит новый запрос. Сброс отвязывает и запрос, который ещё выполняется: его данные (до сброса) не попадут в кэш и не будут отданы следующему обращению.
- `await result.prefetch("order", "product")` загружает несколько контекстов параллельно. Неизвестное имя контекста в `invalidate`/`prefetch` — `ValidationException(code="VALIDATION_ERROR")`.
- Результаты одного Bot делят `ContextCache`: одновременные обращения к одному ключу выполняют один запрос, успешный ответ переиспользуется в пределах TTL (заказ — 120 с, товар — 300 с, уникальный код — без срока, `NEVER_EXPIRES`), ошибки не кэшируются. Товар общий для всех заказов и чатов с тем же ID товара. У каждого контекста свой лимит записей (`Context.max_entries`: 256, история чата — 16), поэтому поток заказов не вытесняет товары. Вытеснение двух видов и независимо: по сроку (при обращении к ключу и при каждой записи в контекст) и при переполнении — самая давно использованная запись (LRU).
- История чата (`fresh_per_event`) не старше события: событию отдаётся только история, загрузка которой началась после его обнаружения (начала итерации опроса). Поэтому история нового сообщения содержит это сообщение, а 5 сообщений одного чата за один опрос делят один `list_messages`. Срок для истории не нужен. Остальные контексты от момента события не зависят и живут по своему TTL. Для вручную созданных моделей без `ContextCache` поведение прежнее.
- Новый контекст объявляется одним объектом `Context` в `ggselflow/models/handler/contexts.py` и свойством результата.
- ID оффера V2 совпадает с ID товара V1, поэтому `offer_ctx` и `options_ctx` работают по `result.product_id`. TTL: оффер — 120 с, опции — 300 с. `review_ctx` живёт вместе с `order_ctx`; `result.invalidate("review")` сбрасывает и заказ. Все отзывы о товаре — `bot.ggsel.reviews`, не контекст.
- `await result.check_unique_code(code)` проверяет произвольный код (например, присланный в чат) через общий кэш и не подменяет `unique_code_ctx` заказа.
- `result.offer` — действия с оффером товара события: `await result.offer.pause()`, `activate()`, `set_price(199)`, `patch(OfferPatch(...))`, `result.offer.stock()`, `result.offer.options`. После изменения `offer_ctx`, `product_ctx` и `options_ctx` результата и записи общего кэша сбрасываются.

## Токен V1

`Bot(api_key=..., token=...)` работает как раньше. Вместо готового токена можно передать ID продавца и секретный ключ API:

```python
bot = Bot(api_key=os.environ["GGSEL_API_KEY"], seller_id=123456, api_secret=os.environ["GGSEL_API_SECRET"])
```

Тогда Bot сам получает токен через `apilogin` (подпись SHA256(секрет + timestamp)) при запуске и обновляет его за 5 минут до `valid_thru`, а также после ответа 401. Одновременные запросы ждут одно обновление. Неверный секрет обнаруживается в `bot.run()` до цикла событий (`AuthenticationException`). Если `valid_thru` не разбирается, токен считается действительным 30 минут. Неполная пара — `ConfigurationException(code="MISSING_SELLER_CREDENTIALS")`, ни токена, ни пары — `MISSING_TOKEN`.

## Ручные запросы `bot.ggsel`

`bot.ggsel` (и глобально `from ggselflow import ggsel`, значение последнего созданного Bot) — все методы ggsel_py с общим `ContextCache`, обновлением токена, ошибками ggselflow и моделями pydantic.

| Раздел | Методы |
| --- | --- |
| `account` | `balance(cached=True)`, `receipts(...)` → `Page`, `iter_receipts(max_pages=None, **filters)` |
| `categories` | `all_v1()` (GGSel отвечает около 20 с), `children(parent_id=None)` (без ID — корневые), `iter_children`, `search(q)` |
| `chats` | `send(invoice_id, text)`, `messages(invoice_id, ...)`, `list(unread_only=False, ...)`, `iter_chats` |
| `orders` | `last_sales(top=10)`, `info(invoice_id)`, `check_code(code)` |
| `products` | `info(product_id)`, `list_v1(ids)`, `seller_goods(seller_id=None, ...)`, `iter_seller_goods` |
| `reviews` | `summary(product_id)`, `list(product_id, type=ReviewType.ALL)`, `iter_reviews` |
| `offers` | `get(id)`, `list(status, delivery, search, ...)`, `iter_offers(deliveries=(AUTO, MANUAL))`, `create(OfferCreate)`, `patch(id, OfferPatch)`, `set_price(id, price)`, `activate(*ids)`, `pause(*ids)`, `delete(*ids)` |
| `stock(offer_id, variant_id=None)` | `list(status=IN_STOCK)`, `iter_items`, `count()`, `add(values)`, `archive(*ids)`, `archive_all()`; с `variant_id` — разделённые товары варианта |
| `options(offer_id)` | `list()`, `get(option_id)`, `create(*OptionCreate)`, `archive(*ids)`, `archive_all()`, `set_visibility({id: VisibilityStatus})`, `upsert_variants(option_id, *VariantUpsert)`, `archive_variants(option_id, *ids, wait=True)`, `archive_all_variants`, `set_variants_visibility` |
| `jobs` | `get(job_id)`, `wait(job_id, timeout=60)` (пауза растёт вдвое до 10 с) |

```python
offer = await bot.ggsel.offers.get(102238375)
if offer.in_stock < 5:
    await bot.ggsel.stock(offer.id).add(["KEY-1", "KEY-2"])
await bot.ggsel.offers.patch(offer.id, OfferPatch(price=499, is_autoselling=True))
async for offer in bot.ggsel.offers.iter_offers(status=OfferStatus.PAUSED):
    print(offer.id, offer.title_ru)
```

- Списки разбираются строго: повреждённый элемент — `ResponseValidationException(code="INVALID_LIST_ITEM")` с индексом, а не пропуск. Ошибка V1 (`retval` ≠ 0) и V2 (`errors[].code`, без текстов) — `ExternalServiceException(code="GGSEL_API_ERROR")`.
- Пустые входы (`pause()`, `stock.add([])`, `OfferPatch().payload()`) отклоняются до запроса (`INVALID_OFFER_IDS`, `INVALID_STOCK_ITEMS`, `INVALID_OFFER_PAYLOAD`, `INVALID_OPTION_PAYLOAD`). В `OfferPatch` отправляются только заданные поля.
- `iter_*` обходят страницы последовательно через общий лимит запросов ggsel_py; `max_pages` ограничивает обход.
- `get`/`info`/`list` опций и `balance` идут через тот же кэш, что и контексты событий; изменения сбрасывают оффер, опции и карточку товара.
- `archive_variants` удаляет варианты фоновой задачей GGSel: с `wait=True` метод ждёт её (`ASYNC_JOB_FAILED`, `ASYNC_JOB_TIMEOUT`), с `wait=False` возвращает `job_id`.
- Значения `id_ds`, `lock_state`, `unique_code_state.state` в документации GGSel не перечислены и остаются строками и числами.
- Ошибка V2 даёт `ExternalServiceException` с `context["error_codes"]` и `context["error_descriptions"]` (описания GGSel, например «Нельзя скрыть обязательную опцию»; в лог не пишутся).
- Особенности GGSel, найденные живыми тестами: корневые категории отдаются только без `parent_id` (`children()` без аргумента); `activate()` приостановленного оффера отправляет его на модерацию (`OfferStatus.ON_REVIEW`), и `pause()` из неё не действует; товары и опции удаляются фоном, поэтому `stock.archive*()` и `options.archive*()` по умолчанию ждут фактического удаления (`wait=True`); опцию с разделёнными товарами нельзя создать, пока у оффера есть коды; radio_button всегда обязательна, а обязательную опцию нельзя скрыть.
- Обходы ошибок ggsel_py (сам ggsel_py не меняется): корневые категории без `parent_id`, ключ `option_ids` вместо `options_ids` в `archive_options`, ответ `get_async_job_result` вида `{"data": {...}}` с `results` строкой JSON, методы без схемы ответа (`@endpoint(None)`).
- Секрет для `apilogin` (`api_secret`) — тот же API-ключ, что и для V2 (живой тест).

## Периодические задачи

```python
@bot.every(minutes=10, run_at_start=True)
async def refill():
    for offer in await bot.ggsel.offers.list():
        if offer.in_stock < 3:
            await stock_low.emit(product_id=offer.id, in_stock=offer.in_stock)
```

`seconds`, `minutes`, `hours` складываются; интервал отсчитывается от начала запуска. Следующий запуск не начнётся, пока не закончился предыдущий. Ошибка запуска логируется (`Operation.PERIODIC_TASK`) и не останавливает расписание. Задачи запускаются вместе с `bot.run()` и останавливаются вместе с ним. Неверный интервал — `ConfigurationException(code="INVALID_SCHEDULE")`, не async-функция — `CALLBACK_NOT_ASYNC`.

## Пользовательские события

`bot.events` (глобально — `from ggselflow import events`) — реестр сигналов: событие объявляется с моделью данных pydantic, на него подписываются декоратором с фильтрами `F`, испускают из любого места.

```python
from pydantic import BaseModel
from ggselflow import F, SignalResult


class StockLow(BaseModel):
    product_id: int
    in_stock: int


stock_low = bot.events.register("stock_low", StockLow)


@stock_low.connect(F.payload.in_stock == 0)
async def sold_out(result: SignalResult[StockLow]):
    await result.offer.pause()                  # product_id из payload: работают offer_ctx, result.offer


await stock_low.emit(product_id=102238375, in_stock=0)     # или events.emit("stock_low", ...)
result = await stock_low.wait_for(F.payload.in_stock == 0, timeout=60)
```

- `emit` возвращает число подписчиков, прошедших фильтры, и не ждёт их (`wait=True` — ждёт); ошибки подписчиков логируются (`Operation.SIGNAL`). `connect(once=True)` — одноразовая подписка, `disconnect(func)` — отписка.
- Если в данных есть `invoice_id` / `product_id`, у результата работают все контексты, `answer()` и `result.offer`; иначе — `InvalidStateException(code="SIGNAL_CONTEXT_UNAVAILABLE")`.
- Цепочка испусканий глубже 16 (событие испускает само себя) обрывается с `SIGNAL_RECURSION`. Неверные данные — `INVALID_SIGNAL_PAYLOAD`, повторное имя — `SIGNAL_ALREADY_REGISTERED`, неизвестное — `UNKNOWN_SIGNAL`.

## Текущее поведение

- Producer удаляет обработчик из реестра перед update; после dispatch обработчик возвращается в реестр. Пока итерация не завершена (`Handler.is_running`), повторная подписка не запускает второй параллельный опрос.
- Callback-функции запускаются отдельными задачами, ссылки на которые хранит обработчик до их завершения. Ошибка одного callback логируется и не останавливает другие события.
- Отметки чатов (`SeenChats`) используют уникальный ID заказа (`id_i`) и `last_message`, отметки продаж (`SeenSales`) — ID и дату продажи (не более 10 000 маркеров, вытесняются самые старые). Дополнительно `ChatHandler` помнит ID последнего доставленного сообщения каждого чата: `list_messages(newer=True)` возвращает все непрочитанные сообщения, и без этой отметки старые приходили бы повторно.
- Сообщения запрашиваются с id_i и newer=True; заказы — last_sales(top=25).
- Снимок чатов и продаж разбирается целиком до запросов и изменения отметок, поэтому не остаётся брошенных корутин. Список неверного типа откатывает итерацию. Отдельный повреждённый элемент (например, чат с `id_i: null`, который реально присылает API) пропускается с предупреждением `INVALID_CHAT_ITEM` / `INVALID_SALE_ITEM` (ID и имена неверных полей, без значений; одно предупреждение, пока элемент повреждён). Отметка для него не ставится: когда API пришлёт его корректным, событие будет доставлено, а остальные события снимка доставляются как обычно.
- Первая успешная итерация наполняет отметки без уведомлений. Для чатов доставляются только сообщения, пришедшие после запуска: непрочитанные сообщения чатов из первого снимка запоминаются и не доставляются; чат, появившийся позже, доставляется сразу. Сбой запроса сообщений одного чата не отменяет доставку остальных: повторно запрашивается только он.
- Режим отладки `Bot(..., receive_unread_on_start=True)` доставляет при запуске все уже непрочитанные сообщения (каждое один раз).
- Ответ 429 Too Many Requests не роняет запрос: ggsel_py повторяет его, пока он не пройдёт (с учётом `Retry-After`), приостанавливает на это время все запросы процесса и пишет предупреждение в лог `ggsel_py.api.client`. Для 503 доставка не гарантируется (3 попытки), остальные ошибки возвращаются сразу.
- Отмена незавершённого dispatch откатывает отметки к последней успешной итерации, затем отмена распространяется дальше.
- До создания Bot глобальный API равен `None`: обращение к `api` непривязанной модели вызывает `InvalidStateException(code="API_NOT_CONFIGURED")`. `bind_api()` / `bind(api, cache)` задают API модели явно.
- Ошибки сети, статусы API и повреждённые ответы преобразуются в исключения ggselflow с кодом `ErrorCode`; обработчик восстанавливает отметки и продолжает опрос.
- Логи ошибок содержат сообщение, код и тип исключения. Полная трассировка (`ggselflow.logger.config.FULL_EXCEPTION_LOG = True`) выключена по умолчанию; при включении значения `token=`, `sign=`, `Authorization` и т. п. заменяются на `***` (токен V1 передаётся в URL и попадал в текст ошибок httpx).
- httpx пишет на INFO строку `HTTP Request: GET ...?token=...` на каждый запрос. При импорте ggselflow на логгеры `httpx` и `httpcore` вешается фильтр, заменяющий секреты на `***` (в том числе при `logging.basicConfig(level=logging.INFO)` в вашем коде), а `Bot(debug=True)` поднимает их уровень до WARNING.
- Имена order_ctx, unique_code_ctx, message_ctx, invoice_ctx, api и message сохранены.

## Проверки

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q --cov=ggselflow --cov-report=term-missing
```

Тесты проверяют контракты на моках API, логирование, исключения, отказоустойчивость EventLoop, гонки контекстов, фильтры и импорт пакета; реальные запросы к GGSel в них не выполняются. Набор содержит 207 тестов и 28 живых (пропускаются без `-m live`); полный запуск завершается с кодом 0. Покрытие строк и ветвлений `ggselflow` — 100% с локальным `.coveragerc` (исключает `@abstractmethod`); без него — 99%: не покрыты только тела абстрактных методов.

Живые тесты (`tests/live`) запускаются отдельно. `test_live_flow.py`, `test_live_api_read.py` и `test_live_new_features.py` только читают данные (чаты, заказы, товары, офферы, опции, склад, баланс, выписку, категории, отзывы, контексты результата; обходы `iter_*`, `review_ctx`, `options_ctx` и `.all`, `check_unique_code`, `result.offer`, глобальные `ggsel`/`events`, пользовательские события и `@bot.every`). `test_live_api_write.py` меняет данные в кабинете и запускается только с `GGSEL_LIVE_WRITE=1`: пауза, запуск и цена +1 ₽ товара `GGSEL_LIVE_WRITE_OFFER_ID` (исходные значения восстанавливаются), создание тестового товара на паузе и склад, опции и варианты на нём, ключи берутся из `.env.test` (см. `.env.test.example`). ID заказов и товаров в тестах не зашиты: заказ и товар берутся из последней продажи аккаунта, контексты заказа — по `GGSEL_LIVE_UNIQUE_CODE`, а без `GGSEL_LIVE_WRITE_OFFER_ID` запись идёт на тестовый товар; без нужных данных тест пропускается. Среди них — сквозной прогон `bot.run()` на две итерации опроса (без отправки сообщений):

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q -m live tests/live
```
