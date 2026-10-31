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
| `ggselflow/handlers/` | Обработчики событий (чаты, продажи) и кэш маркеров событий. |
| `ggselflow/api/` | Граница с ggsel_py: `calls.py` — вызов API и ошибки, `contexts.py` — ленивые контексты и `ContextCache`. |
| `ggselflow/models/` | Pydantic-модели данных API (`api/`) и результаты событий с контекстами (`handler/`). |
| `ggselflow/filters/` | Фильтры подписок: `F`, `Date`, прежний `contains`. |
| `ggselflow/enums.py`, `settings.py`, `exceptions.py` | `EventType`, `Operation`; значения по умолчанию и проверка конфигурации; `ErrorCode` и исключения. |
| `ggselflow/logger/`, `ggselflow/typing/` | Логирование и вспомогательные типы. |

## Фильтры подписок

Позиционные фильтры декоратора должны выполняться все. Фильтр строится от `F` по пути атрибутов результата; путь ищется в самом результате (`F.message`, `F.chat.product`, `F.chat_id`), затем в `result_api` (`F.product.id`, `F.date`, `F.date_written`).

- Сравнения: `==`, `!=`, `<`, `<=`, `>`, `>=`; методы `in_([...])`, `contains(part, ignore_case=False)`, `startswith(...)`, `regex(pattern)`, `is_missing()`.
- Комбинации: `&`, `|`, `~`; любая синхронная функция `result -> bool` тоже фильтр.
- Даты: `F.date == Date.ge("2026-10-01 00:00:00")`. Даты GGSel приходят в ISO 8601 с часовым поясом; условие без пояса сравнивается в локальном времени.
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

- Контекст загружается при первом обращении и хранится в результате; `result.invalidate("order")` (или без аргументов — все) сбрасывает его, следующее обращение выполнит новый запрос.
- `await result.prefetch("order", "product")` загружает несколько контекстов параллельно.
- Результаты одного Bot делят `ContextCache`: одновременные обращения к одному ключу выполняют один запрос, успешный ответ переиспользуется (заказ и уникальный код — 60 с, товар — 300 с, история чата — 5 с), ошибки не кэшируются, размер ограничен 1024 записями.
- Новый контекст объявляется одним объектом `Context` в `ggselflow/models/handler/contexts.py` и свойством результата.

## Текущее поведение

- Producer удаляет обработчик из реестра перед update; после dispatch обработчик возвращается в реестр. Пока итерация не завершена (`Handler.is_running`), повторная подписка не запускает второй параллельный опрос.
- Callback-функции запускаются отдельными задачами, ссылки на которые хранит обработчик до их завершения. Ошибка одного callback логируется и не останавливает другие события.
- Кэш чатов использует уникальный ID заказа (`id_i`) и `last_message`, кэш заказов — ID и дату продажи (не более 10 000 маркеров, вытесняются самые старые). Дополнительно `ChatHandler` помнит ID последнего доставленного сообщения каждого чата: `list_messages(newer=True)` возвращает все непрочитанные сообщения, и без этой отметки старые приходили бы повторно.
- Сообщения запрашиваются с id_i и newer=True; заказы — last_sales(top=25).
- Снимок чатов и продаж разбирается целиком до запросов и изменения кэша: повреждённый элемент откатывает итерацию и не оставляет брошенных корутин.
- Первая успешная итерация наполняет кэш без уведомлений. Для чатов доставляются только сообщения, пришедшие после запуска: непрочитанные сообщения чатов из первого снимка запоминаются и не доставляются; чат, появившийся позже, доставляется сразу. Сбой запроса сообщений одного чата не отменяет доставку остальных: повторно запрашивается только он.
- Режим отладки `Bot(..., receive_unread_on_start=True)` доставляет при запуске все уже непрочитанные сообщения (каждое один раз).
- Ответ 429 Too Many Requests не роняет запрос: ggsel_py повторяет его, пока он не пройдёт (с учётом `Retry-After`), приостанавливает на это время все запросы процесса и пишет предупреждение в лог `ggsel_py.api.client`. Для 503 доставка не гарантируется (3 попытки), остальные ошибки возвращаются сразу.
- Отмена незавершённого dispatch откатывает кэш к последней успешной итерации, затем отмена распространяется дальше.
- До создания Bot глобальный API равен `None`: обращение к `api` непривязанной модели вызывает `InvalidStateException(code="API_NOT_CONFIGURED")`. `bind_api()` / `bind(api, cache)` задают API модели явно.
- Ошибки сети, статусы API и повреждённые ответы преобразуются в исключения ggselflow с кодом `ErrorCode`; обработчик восстанавливает кэш и продолжает опрос.
- Логи ошибок содержат сообщение, код и тип исключения. Полная трассировка (`ggselflow.logger.config.FULL_EXCEPTION_LOG = True`) выключена по умолчанию; при включении значения `token=`, `sign=`, `Authorization` и т. п. заменяются на `***` (токен V1 передаётся в URL и попадал в текст ошибок httpx).
- Имена order_ctx, unique_code_ctx, message_ctx, invoice_ctx, api и message сохранены.

## Проверки

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q --cov=ggselflow --cov-report=term-missing
```

Тесты проверяют контракты на моках API, логирование, исключения, отказоустойчивость EventLoop, гонки контекстов, фильтры и импорт пакета; реальные запросы к GGSel в них не выполняются. Набор содержит 107 тестов и 6 живых, покрытие строк и ветвлений `ggselflow` — 100%, полный запуск завершается с кодом 0.

Живые тесты (`tests/live`, только запросы на чтение: list_chats, list_messages, last_sales, order_info, check_unique_code, product_info) запускаются отдельно, ключи берутся из `.env.test` (см. `.env.test.example`):

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q -m live tests/live
```
