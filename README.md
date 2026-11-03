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

## Структура

| Путь | Назначение |
| --- | --- |
| `ggselflow/bot.py`, `event_dispatcher.py`, `event_loop.py` | Фасад, подписки, цикл опроса и очередь результатов. |
| `ggselflow/handlers/` | Обработчики событий (чаты, продажи) и отметки просмотренных событий (`seen_events.py`: `SeenChats`, `SeenSales`). |
| `ggselflow/api/` | Граница с ggsel_py: `calls.py` — вызов API и ошибки, `contexts.py` — ленивые контексты и `ContextCache`. |
| `ggselflow/models/` | Pydantic-модели данных API (`api/`) и результаты событий с контекстами (`handler/`). |
| `ggselflow/filters/` | Фильтры подписок: `F`, `Date`, прежний `contains`. |
| `ggselflow/enums.py`, `settings.py`, `exceptions.py` | `EventType`, `Operation`; значения по умолчанию и проверка конфигурации; `ErrorCode` и исключения. |
| `ggselflow/logger/`, `ggselflow/typing/` | Логирование и вспомогательные типы. |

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
| `invoice_ctx` / `message_ctx` | без запроса | данные события |

- Контекст загружается при первом обращении и хранится в результате; `result.invalidate("order")` (или без аргументов — все) сбрасывает его, следующее обращение выполнит новый запрос. Сброс отвязывает и запрос, который ещё выполняется: его данные (до сброса) не попадут в кэш и не будут отданы следующему обращению.
- `await result.prefetch("order", "product")` загружает несколько контекстов параллельно. Неизвестное имя контекста в `invalidate`/`prefetch` — `ValidationException(code="VALIDATION_ERROR")`.
- Результаты одного Bot делят `ContextCache`: одновременные обращения к одному ключу выполняют один запрос, успешный ответ переиспользуется в пределах TTL (заказ — 120 с, товар — 300 с, уникальный код — без срока, `NEVER_EXPIRES`), ошибки не кэшируются. Товар общий для всех заказов и чатов с тем же ID товара. У каждого контекста свой лимит записей (`Context.max_entries`: 1024, история чата — 64), поэтому поток заказов не вытесняет товары. Вытеснение двух видов и независимо: по сроку (при обращении к ключу и при каждой записи в контекст) и при переполнении — самая давно использованная запись (LRU).
- История чата (`fresh_per_event`) не старше события: событию отдаётся только история, загрузка которой началась после его обнаружения (начала итерации опроса). Поэтому история нового сообщения содержит это сообщение, а 5 сообщений одного чата за один опрос делят один `list_messages`. Срок для истории не нужен. Остальные контексты от момента события не зависят и живут по своему TTL. Для вручную созданных моделей без `ContextCache` поведение прежнее.
- Новый контекст объявляется одним объектом `Context` в `ggselflow/models/handler/contexts.py` и свойством результата.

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

Тесты проверяют контракты на моках API, логирование, исключения, отказоустойчивость EventLoop, гонки контекстов, фильтры и импорт пакета; реальные запросы к GGSel в них не выполняются. Набор содержит 136 тестов и 7 живых (пропускаются без `-m live`); полный запуск завершается с кодом 0. Покрытие строк и ветвлений `ggselflow` — 100% с локальным `.coveragerc` (исключает `@abstractmethod`); без него — 99%: не покрыты только тела абстрактных методов.

Живые тесты (`tests/live`, только запросы на чтение: list_chats, list_messages, last_sales, order_info, check_unique_code, product_info) запускаются отдельно, ключи берутся из `.env.test` (см. `.env.test.example`). Среди них — сквозной прогон `bot.run()` на две итерации опроса (без отправки сообщений):

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q -m live tests/live
```
