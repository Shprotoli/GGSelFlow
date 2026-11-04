# Новые возможности ggselflow: полное покрытие GGSel API

Здесь собраны возможности, добавленные в ветке `claude/full-api-coverage`, с примерами. Тесты сюда не входят.

Во всех примерах `bot` — созданный `Bot`, а код внутри `async def` выполняется в обработчике события, периодической задаче или другой корутине. ID в примерах — заглушки (`OFFER_ID`, `INVOICE_ID`), подставьте свои.

```python
import os

from ggselflow import Bot, F

bot = Bot(api_key=os.environ["GGSEL_API_KEY"], seller_id=int(os.environ["GGSEL_SELLER_ID"]),
          api_secret=os.environ["GGSEL_API_SECRET"])
OFFER_ID = 123456789      # ID вашего товара (оффер V2 и товар V1 — один ID)
INVOICE_ID = 987654321    # ID вашего заказа
```

## Содержание

1. [Подключение: токен V1 по ID продавца и секрету](#1-подключение-токен-v1-по-id-продавца-и-секрету)
2. [Новые контексты результата события](#2-новые-контексты-результата-события)
3. [Действия с оффером из события: `result.offer`](#3-действия-с-оффером-из-события-resultoffer)
4. [Ручные запросы `bot.ggsel` (глобальные запросы)](#4-ручные-запросы-botggsel-глобальные-запросы)
5. [Декоратор `@bot.every`: периодические задачи](#5-декоратор-botevery-периодические-задачи)
6. [Пользовательские события `bot.events`](#6-пользовательские-события-botevents)
7. [Глобальный доступ: `from ggselflow import ggsel, events`](#7-глобальный-доступ-from-ggselflow-import-ggsel-events)
8. [Новые модели и перечисления](#8-новые-модели-и-перечисления)
9. [Ошибки и коды](#9-ошибки-и-коды)

---

## 1. Подключение: токен V1 по ID продавца и секрету

Раньше нужен был готовый токен V1 (`token=...`). Теперь можно передать `seller_id` и `api_secret`: Bot сам получит токен через `apilogin`, обновит его за 5 минут до истечения и после ответа 401. Секрет для `apilogin` — тот же API-ключ, что и для V2.

```python
# Как раньше: готовый токен
bot = Bot(api_key=os.environ["GGSEL_API_KEY"], token=os.environ["GGSEL_TOKEN"])

# Новое: токен получается и обновляется сам
bot = Bot(
    api_key=os.environ["GGSEL_API_KEY"],
    seller_id=int(os.environ["GGSEL_SELLER_ID"]),
    api_secret=os.environ["GGSEL_API_KEY"],
)
```

- Неверный секрет обнаруживается в `bot.run()` до цикла событий: `AuthenticationException`.
- Неполная пара (`api_secret` без `seller_id`) — `ConfigurationException(code="MISSING_SELLER_CREDENTIALS")`; ни токена, ни пары — `MISSING_TOKEN`.
- `seller_id` также используется по умолчанию в `bot.ggsel.products.seller_goods()`.

## 2. Новые контексты результата события

К прежним (`order_ctx`, `unique_code_ctx`, `product_ctx`, `chat_history_ctx`) добавлены три контекста. Они загружаются лениво при первом обращении и идут через общий кэш Bot. Каждый контекст относится только к самому событию: к его заказу и его товару. Списки «всего» (все отзывы товара, все заказы, все чаты) получаются через `bot.ggsel`, а не через контексты.

| Контекст | Запрос | Модель | TTL |
| --- | --- | --- | --- |
| `offer_ctx` | `get_offer` (V2) | `OfferData`: статус, цена, остаток `in_stock`, настройки выдачи | 120 с |
| `options_ctx` | `order_ctx` + `list_active_offer_options` (V2) | `OfferOptionsData`: только опции и варианты, выбранные покупателем в этом заказе; выбор — в `OptionData.value`. `await result.options_ctx.all` — все опции товара | как у заказа и опций (120 и 300 с) |
| `review_ctx` | из `order_ctx`, без отдельного запроса | `FeedbackData`: отзыв покупателя на этот заказ (`feedback`, `feedback_type`, `positive`, `comment`); `None` — отзыва нет | как у заказа, 120 с |

```python
from ggselflow.enums import OfferStatus


@bot.subscribe.order()
async def on_order(result):
    offer = await result.offer_ctx
    if offer.status == OfferStatus.ACTIVE and offer.in_stock < 3:
        await result.answer("Спасибо за покупку! Товар скоро закончится.")

    chosen = await result.options_ctx           # что выбрал покупатель в этом заказе
    for option in chosen.options:
        print(option.title_ru, "→", option.value)   # «Срок → 3 месяца», «Ник → Player123»
        for variant in option.variants:         # только выбранные варианты
            print("  вариант", variant.id, variant.price)

    full = await result.options_ctx.all         # все опции и варианты товара, как в кабинете
    print(len(full.options), "опций у товара")

    review = await result.review_ctx            # отзыв именно на этот заказ
    if review is not None and not review.positive:
        await result.answer("Жаль, что вам не понравилось. Напишите, что пошло не так, и мы поможем.")

    # Несколько контекстов параллельно
    await result.prefetch("offer", "options", "review")
```

Проверка произвольного уникального кода, например присланного покупателем в чат. Она не подменяет `unique_code_ctx` заказа:

```python
@bot.subscribe.message(F.message.contains("код"))
async def on_code(result):
    code = await result.check_unique_code(result.message.split()[-1])
    if code.inv:
        await result.answer(f"Код подтверждён, заказ {code.inv}.")
```

Новые свойства заказа (`order_ctx`, модель `OrderData`): `invoice_state` теперь `InvoiceState`, добавлены `is_paid`, `is_canceled`, `is_refunded`; `feedback_type` — `FeedbackType`.

```python
@bot.subscribe.order()
async def on_paid(result):
    order = await result.order_ctx
    if order.is_paid:
        await result.answer("Оплата получена.")
```

## 3. Действия с оффером из события: `result.offer`

`result.offer` — оффер товара события. После изменения сбрасываются `offer_ctx`, `product_ctx` и `options_ctx` результата и записи общего кэша, поэтому следующее обращение вернёт новые данные.

```python
from ggselflow.models import OfferPatch


@bot.subscribe.order()
async def keep_stock(result):
    offer = await result.offer_ctx
    if offer.in_stock == 0:
        await result.offer.pause()
    else:
        await result.offer.set_price(offer.price + 10)

    await result.offer.patch(OfferPatch(title_en="New title", is_autoselling=True))
    await result.offer.activate()

    # Склад и опции этого же оффера
    print(await result.offer.stock().count())
    print(await result.offer.options.list())
```

## 4. Ручные запросы `bot.ggsel` (глобальные запросы)

`bot.ggsel` — все методы ggsel_py по разделам, с общим кэшем контекстов, обновлением токена, ошибками ggselflow и моделями pydantic. Работает вне событий: в периодических задачах, скриптах, обработчиках пользовательских событий.

| Раздел | Методы |
| --- | --- |
| `account` | `balance(cached=True)`, `receipts(...)`, `iter_receipts(max_pages=None, **filters)` |
| `categories` | `children(parent_id=None)`, `iter_children(...)`, `search(q)`, `all_v1()` |
| `chats` | `send(invoice_id, text)`, `messages(invoice_id, ...)`, `list(unread_only=False, ...)`, `iter_chats(...)` |
| `orders` | `last_sales(top=10)`, `info(invoice_id)`, `check_code(code)` |
| `products` | `info(product_id)`, `list_v1(ids)`, `seller_goods(seller_id=None, ...)`, `iter_seller_goods(...)` |
| `reviews` | `summary(product_id)`, `list(product_id, type=ReviewType.ALL)`, `iter_reviews(...)` |
| `offers` | `get(id)`, `list(...)`, `iter_offers(...)`, `create(OfferCreate)`, `patch(id, OfferPatch)`, `set_price(id, price)`, `activate(*ids)`, `pause(*ids)`, `delete(*ids)` |
| `stock(offer_id, variant_id=None)` | `list()`, `iter_items()`, `count()`, `add(values)`, `archive(*ids)`, `archive_all()` |
| `options(offer_id)` | `list()`, `get(id)`, `create(*OptionCreate)`, `archive(*ids)`, `archive_all()`, `set_visibility(...)`, `upsert_variants(...)`, `archive_variants(...)`, `archive_all_variants(...)`, `set_variants_visibility(...)` |
| `jobs` | `get(job_id)`, `wait(job_id, timeout=60)` |

Все `iter_*` обходят страницы последовательно с общим лимитом запросов; `max_pages` ограничивает обход. Методы со страницами возвращают `Page` (`items`, `has_next`, итерация и `len()`).

### 4.1. Аккаунт

```python
async def account_report():
    balance = await bot.ggsel.account.balance()             # из кэша; cached=False — новый запрос
    print(balance.amount_t_free, balance.amount_t_lock)

    page = await bot.ggsel.account.receipts(count=20)
    for receipt in page:
        print(receipt.account_operation_id, receipt.operation.price if receipt.operation else None)

    async for receipt in bot.ggsel.account.iter_receipts(max_pages=3):
        print(receipt.date_free)
```

### 4.2. Категории

```python
async def find_category():
    roots = await bot.ggsel.categories.children()           # без ID — корневые категории
    games = await bot.ggsel.categories.children(roots.items[0].id, limit=20)
    found = await bot.ggsel.categories.search("Steam", limit=5)
    leaf = next(category for category in found if category.has_children is False)
    return leaf.id
```

### 4.3. Чаты

```python
async def chats_demo():
    await bot.ggsel.chats.send(INVOICE_ID, "Здравствуйте! Ваш заказ готов.")
    messages = await bot.ggsel.chats.messages(INVOICE_ID, count=20)
    unread = await bot.ggsel.chats.list(unread_only=True)
    async for chat in bot.ggsel.chats.iter_chats(max_pages=2):
        print(chat.id_i, chat.email)
```

### 4.4. Заказы

```python
async def orders_demo():
    for sale in await bot.ggsel.orders.last_sales(top=5):
        order = await bot.ggsel.orders.info(sale.invoice_id)
        print(sale.invoice_id, sale.product.id, order.is_paid)

    code = await bot.ggsel.orders.check_code("ABCDEF1234567890")
    print(code.inv, code.id_goods)
```

### 4.5. Товары V1 и отзывы

```python
from ggselflow.enums import ReviewType


async def products_demo():
    info = await bot.ggsel.products.info(OFFER_ID)
    rows = await bot.ggsel.products.list_v1([OFFER_ID])
    async for goods in bot.ggsel.products.iter_seller_goods(max_pages=1):  # seller_id из Bot
        print(goods.id_goods)

    summary = await bot.ggsel.reviews.summary(OFFER_ID)
    bad = await bot.ggsel.reviews.list(OFFER_ID, type=ReviewType.BAD)
    async for review in bot.ggsel.reviews.iter_reviews(OFFER_ID, max_pages=2):
        print(review.is_positive, review.info)
```

### 4.6. Офферы V2

```python
from ggselflow.enums import DeliveryType, OfferStatus
from ggselflow.models import OfferCreate, OfferPatch


async def offers_demo(category_id: int):
    offer = await bot.ggsel.offers.get(OFFER_ID)
    print(offer.status, offer.price, offer.in_stock)

    paused = await bot.ggsel.offers.list(status=OfferStatus.PAUSED, delivery=DeliveryType.MANUAL, limit=20)
    # Оба типа выдачи (auto и manual) за один обход
    async for item in bot.ggsel.offers.iter_offers(status=OfferStatus.ACTIVE):
        print(item.id, item.title_ru)

    created = await bot.ggsel.offers.create(OfferCreate(
        title_ru="Ключ игры", title_en="Game key",
        description_ru="Описание", description_en="Description",
        price=499, currency="RUB", is_autoselling=True, category_id=category_id,
    ))
    await bot.ggsel.offers.pause(created.id)

    # В patch отправляются только заданные поля
    await bot.ggsel.offers.patch(OFFER_ID, OfferPatch(price=599, title_en="Game key (global)"))
    await bot.ggsel.offers.set_price(OFFER_ID, 549)
    await bot.ggsel.offers.activate(OFFER_ID)       # приостановленный оффер GGSel может отправить на модерацию
    await bot.ggsel.offers.delete(created.id)
```

### 4.7. Склад (коды)

```python
from ggselflow.enums import ProductStatus


async def stock_demo():
    stock = bot.ggsel.stock(OFFER_ID)
    await stock.add(["KEY-AAAA-1111", "KEY-BBBB-2222"])
    print(await stock.count())                                  # в наличии
    sold = await stock.list(status=ProductStatus.SOLD)

    items = await stock.list()
    await stock.archive(items[0].id)            # ждёт, пока GGSel фактически уберёт код (wait=True)
    await stock.archive_all(timeout=60)

    # Коды конкретного варианта опции с разделёнными товарами
    variant_stock = bot.ggsel.stock(OFFER_ID, variant_id=111)
    await variant_stock.add(["VARIANT-KEY-1"])
```

### 4.8. Опции и варианты

```python
from ggselflow.enums import OptionType, VisibilityStatus
from ggselflow.models import OptionCreate, VariantUpsert


async def options_demo():
    options = bot.ggsel.options(OFFER_ID)

    region = (await options.create(OptionCreate(
        type=OptionType.RADIO, title_ru="Регион", title_en="Region", has_splitted_products=True,
    )))[0]
    variants = await options.upsert_variants(
        region.id,
        VariantUpsert(title_ru="Россия", title_en="Russia", price=0, is_default=True),
        VariantUpsert(title_ru="Весь мир", title_en="Global", price=100, position=1),
    )

    listed = await options.list()
    print(listed.find_variant(variants[1].id))

    await options.set_variants_visibility(region.id, {variants[1].id: VisibilityStatus.HIDDEN})

    # Необязательную опцию можно скрыть; radio_button всегда обязательна
    gift = (await options.create(OptionCreate(
        type=OptionType.CHECKBOX, title_ru="Подарок", title_en="Gift", is_required=False,
    )))[0]
    await options.set_visibility({gift.id: VisibilityStatus.HIDDEN})

    job = await options.archive_variants(region.id, variants[1].id)     # фоновая задача GGSel, ждёт её
    print(job.status, job.results)
    job_id = await options.archive_all_variants(region.id, wait=False)  # только ID задачи
    await options.archive(gift.id)
    await options.archive_all()
```

### 4.9. Фоновые задачи

```python
async def jobs_demo(job_id: str):
    job = await bot.ggsel.jobs.get(job_id)
    finished = await bot.ggsel.jobs.wait(job_id, timeout=120)    # пауза растёт вдвое до 10 с
    print(finished.status, finished.results)
```

## 5. Декоратор `@bot.every`: периодические задачи

Async-функция без аргументов выполняется каждые `seconds + minutes + hours`. Задачи запускаются вместе с `bot.run()` и останавливаются вместе с ним.

```python
from ggselflow.enums import OfferStatus


@bot.every(minutes=10, run_at_start=True)
async def pause_sold_out():
    async for offer in bot.ggsel.offers.iter_offers(status=OfferStatus.ACTIVE):
        if offer.in_stock == 0:
            await bot.ggsel.offers.pause(offer.id)


@bot.every(hours=1, minutes=30)
async def balance_log():
    balance = await bot.ggsel.account.balance(cached=False)
    print("Свободно:", balance.amount_t_free)
```

- Интервал отсчитывается от начала запуска; следующий запуск не начнётся, пока не закончился предыдущий.
- Ошибка внутри задачи логируется (`Operation.PERIODIC_TASK`) и не останавливает расписание.
- Неверный интервал — `ConfigurationException(code="INVALID_SCHEDULE")`, не async-функция — `CALLBACK_NOT_ASYNC`.

## 6. Пользовательские события `bot.events`

Событие объявляется с моделью данных pydantic, на него подписываются декоратором с фильтрами `F`, а испускают из любого места. Если в данных есть `invoice_id` и/или `product_id`, у результата работают все контексты, `answer()` и `result.offer`.

```python
from pydantic import BaseModel

from ggselflow import F, SignalResult


class StockLow(BaseModel):
    product_id: int
    in_stock: int


stock_low = bot.events.register("stock_low", StockLow)


@stock_low.connect(F.payload.in_stock == 0)
async def sold_out(result: SignalResult[StockLow]):
    await result.offer.pause()                      # product_id из данных события


@stock_low.connect(F.payload.in_stock < 5, once=True)   # одноразовая подписка
async def warn_once(result: SignalResult[StockLow]):
    print("Мало товара:", result.payload.product_id)


@bot.events.on("stock_low")                         # подписка по имени
async def log_all(result: SignalResult[StockLow]):
    print(result.signal, result.payload)


@bot.every(minutes=5)
async def check_stock():
    async for offer in bot.ggsel.offers.iter_offers():
        if offer.in_stock < 5:
            await stock_low.emit(product_id=offer.id, in_stock=offer.in_stock)
```

Испускание и ожидание:

```python
async def signals_demo():
    delivered = await stock_low.emit(product_id=OFFER_ID, in_stock=0)   # число подписчиков, прошедших фильтры
    await stock_low.emit(StockLow(product_id=OFFER_ID, in_stock=2), wait=True)  # дождаться подписчиков
    await bot.events.emit("stock_low", {"product_id": OFFER_ID, "in_stock": 1})

    result = await stock_low.wait_for(F.payload.product_id == OFFER_ID, timeout=60)
    stock_low.disconnect(sold_out)
```

Событие с заказом: работают `answer()` и контексты заказа.

```python
class Refund(BaseModel):
    invoice_id: int
    product_id: int
    reason: str


refund = bot.events.register("refund", Refund)


@refund.connect()
async def on_refund(result: SignalResult[Refund]):
    order = await result.order_ctx
    await result.answer(f"Возврат на {order.amount} {order.currency_type} оформлен: {result.payload.reason}")
```

- `emit` не ждёт подписчиков (с `wait=True` — ждёт); ошибки подписчиков логируются (`Operation.SIGNAL`).
- Цепочка испусканий глубже 16 обрывается с `SIGNAL_RECURSION`. Неверные данные — `INVALID_SIGNAL_PAYLOAD`, повторное имя — `SIGNAL_ALREADY_REGISTERED`, неизвестное — `UNKNOWN_SIGNAL`, контекст без `invoice_id`/`product_id` — `SIGNAL_CONTEXT_UNAVAILABLE`.
- Модель данных по умолчанию принимает любые поля: `bot.events.register("ping")`.

## 7. Глобальный доступ: `from ggselflow import ggsel, events`

`ggsel` и `events` — разделы последнего созданного Bot. Удобно в модулях, которые не получают `bot`.

```python
# handlers/stock.py
from ggselflow import events, ggsel


async def refill(offer_id: int, keys: list[str]):
    await ggsel.stock(offer_id).add(keys)
    await events.emit("stock_low", product_id=offer_id, in_stock=len(keys))
```

Обращение до создания Bot — `InvalidStateException(code="API_NOT_CONFIGURED")`.

## 8. Новые модели и перечисления

Модели (`from ggselflow.models import ...`): `OfferData`, `OfferCreate`, `OfferPatch`, `OfferOptionsData`, `OptionData`, `OptionVariantData`, `OptionCreate`, `VariantUpsert`, `StockItemData`, `AsyncJobData`, `BalanceData`, `ReceiptData`, `CategoryData`, `CategoryV1Data`, `GoodsRowData`, `ReviewData`, `ReviewsSummaryData`, `Page`.

Перечисления (`from ggselflow.enums import ...`; `OfferStatus`, `DeliveryType`, `OptionType`, `ProductStatus`, `VariantStatus`, `VisibilityStatus`, `InvoiceState` есть и в `from ggselflow import ...`):

| Перечисление | Значения |
| --- | --- |
| `OfferStatus` | `DRAFT`, `ACTIVE`, `PAUSED`, `ARCHIVED`, `ON_REVIEW` |
| `DeliveryType` | `AUTO`, `MANUAL` |
| `OptionType` | `CHECKBOX`, `RADIO`, `TEXT`, `MULTILINE_TEXT` |
| `VisibilityStatus`, `VariantStatus` | видимость опций и вариантов |
| `ProductStatus` | статус кода на складе (`IN_STOCK`, `SOLD`, ...) |
| `InvoiceState` | `CREATED`, `CANCELED`, `PAID`, `COMPLETED`, `REFUNDED` |
| `FeedbackType`, `ReviewType` | тип отзыва |
| `Locale`, `Lang`, `Currency`, `SortOffer`, `OrderDir` | параметры запросов |

```python
from ggselflow.models import OfferPatch

OfferPatch(price=199).payload()          # {"price": 199.0}: только заданные поля
OfferPatch().payload()                   # ValidationException(code="INVALID_OFFER_PAYLOAD") до запроса
```

## 9. Ошибки и коды

| Ситуация | Исключение и код |
| --- | --- |
| Ошибка V1 (`retval` ≠ 0) или V2 (`errors[]`) | `ExternalServiceException("GGSEL_API_ERROR")`, в `context["error_codes"]` и `context["error_descriptions"]` |
| Повреждённый элемент списка | `ResponseValidationException("INVALID_LIST_ITEM")` с индексом |
| Пустые входы (`pause()`, `stock.add([])`, пустой `OfferPatch`) | `INVALID_OFFER_IDS`, `INVALID_STOCK_ITEMS`, `INVALID_OFFER_PAYLOAD`, `INVALID_OPTION_PAYLOAD` |
| Фоновая задача GGSel не удалась или не успела | `ASYNC_JOB_FAILED`, `ASYNC_JOB_TIMEOUT` |
| Токен V1 не выдан | `AuthenticationException("TOKEN_NOT_ISSUED")` |
| Неверное расписание, ошибки событий | `INVALID_SCHEDULE`, `UNKNOWN_SIGNAL`, `SIGNAL_ALREADY_REGISTERED`, `INVALID_SIGNAL_NAME`, `INVALID_SIGNAL_PAYLOAD`, `SIGNAL_RECURSION`, `SIGNAL_CONTEXT_UNAVAILABLE` |

```python
from ggselflow.exceptions import ErrorCode, ExternalServiceException


async def safe_pause():
    try:
        await bot.ggsel.offers.pause(OFFER_ID)
    except ExternalServiceException as error:
        if error.code == ErrorCode.GGSEL_API_ERROR:
            print("GGSel отказал:", error.context.get("error_codes"), error.context.get("error_descriptions"))
```
