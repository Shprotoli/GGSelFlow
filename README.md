# ggselflow

Асинхронная библиотека ботов GGSel с подписками на сообщения и продажи, фильтрами и ленивыми контекстами.

По запросу пользователя восстановлена логика обработки событий и API, существовавшая до архитектурной очистки.

## Запуск

Нужен Python 3.12+, зависимости из requirements.txt и отдельно подключённый ggsel_py. В рабочем окружении аудита он доступен из D:\ggsel_py.

```python
import asyncio
import os

from ggselflow import Bot
from ggselflow.other.models import MessageHandlerResult

bot = Bot(api_key=os.environ["GGSEL_API_KEY"], token=os.environ["GGSEL_TOKEN"])


@bot.subscribe.message()
async def on_message(result: MessageHandlerResult):
    print(result.message)
    order = await result.order_ctx


asyncio.run(bot.run())
```

## Текущее поведение

- Producer удаляет обработчик из очереди перед update; после dispatch обработчик возвращается в очередь.
- Callback-функции запускаются отдельными задачами, без добавленного последовательного ожидания и таймаутов.
- Кэш чатов использует уникальный ID заказа (`id_i`) и `last_message`, кэш заказов — ID и дату продажи.
- Сообщения запрашиваются с id_i и newer=True; заказы — last_sales(top=25). Добавленная при очистке пагинация отменена.
- Первая успешная итерация наполняет кэш без уведомлений, включая сохранённую пользовательскую правку для заказов.
- Контексты и answer используют глобальный API. Добавленные блокировки, привязка API к моделям и проверки ответа уникального кода отменены.
- Имена order_ctx, unique_code_ctx, message_ctx, invoice_ctx, api и message сохранены.

## Проверки

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q
```

Тесты проверяют восстановленные контракты на моках API, логирование и импорт пакета. Реальные запросы к GGSel не выполняются.

Тесты отменённой очистки архивированы в .cache/cleanup-before-rollback/tests. Прежние показатели 153 теста и 100% покрытия относятся к той версии; текущий код по ним не оценивался.

Подробности текущего устройства — в [AGENTS.md](AGENTS.md). [ARCHITECTURE_AUDIT.md](ARCHITECTURE_AUDIT.md) оставлен как исторический отчёт и помечен соответствующим образом.
