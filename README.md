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
- Callback-функции запускаются отдельными задачами. Ошибка одного callback логируется и не останавливает другие события.
- Кэш чатов использует уникальный ID заказа (`id_i`) и `last_message`, кэш заказов — ID и дату продажи.
- Сообщения запрашиваются с id_i и newer=True; заказы — last_sales(top=25). Добавленная при очистке пагинация отменена.
- Первая успешная итерация наполняет кэш без уведомлений, включая сохранённую пользовательскую правку для заказов.
- Контексты загружаются один раз при параллельных обращениях и привязаны к API породившего их Bot. Ручные модели сохраняют fallback на глобальный API.
- До создания Bot глобальный API равен `None`: обращение к `api` непривязанной модели вызывает `InvalidStateException(code="API_NOT_CONFIGURED")`. `bind_api()` позволяет явно задать API модели; эта привязка имеет приоритет над глобальным fallback, который заменяется при создании следующего Bot.
- Ошибки сети, статусы API и повреждённые ответы преобразуются в исключения ggselflow; обработчик восстанавливает кэш и продолжает опрос.
- Имена order_ctx, unique_code_ctx, message_ctx, invoice_ctx, api и message сохранены.

## Проверки

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q
```

Тесты проверяют контракты на моках API, логирование, исключения, отказоустойчивость EventLoop, гонки контекстов и импорт пакета. Реальные запросы к GGSel не выполняются.

```powershell
.\.venv-audit\Scripts\python.exe -m pytest -q --cov=ggselflow --cov-report=term-missing
```

Актуальный набор содержит 80 тестов (79 проходят, один — `xfail(strict=True)` для известного дефекта, см. RELIABILITY_AUDIT.md) и обеспечивает 100% покрытия строк и ветвлений для `ggselflow`. Полный запуск может завершаться с кодом 1 из-за `PytestUnraisableExceptionWarning` при очистке брошенных корутин из известного дефекта `ChatHandler`.
