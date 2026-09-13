# Task: Commit reliability improvements

## Metadata

* **Date:** 2026-09-13
* **Time:** 14:30:29
* **Task file:** TASK_2026-09-13_14-30-29_commit-reliability-improvements.md
* **Status:** completed

## Original Prompt

проанализируй вновь внесенные изменения в проект, проанализируй на какие комиты можно поделить и предложи оформления комитов. Все коммиты сейчас должны быть с {AI}

делай

---

## Task Summary

Изменения надёжности разделены на атомарные коммиты по ответственности: ошибки API, модели и контексты, обработчики, runtime-цикл, тесты и документация. Перед подготовкой коммитов точечно нормализованы переводы строк в затронутых файлах, чтобы `git diff --check` не считал CRLF пробельной ошибкой. Аудит надёжности и README приведены в соответствие с реализованным контрактом.

---

## Changed Files

* `ggselflow/exceptions.py` — created — единая иерархия исключений проекта.
* `ggselflow/other/tool/project/validation.py` — created — безопасные адаптеры API и преобразование ошибок.
* `ggselflow/other/context.py` — modified — защищённая загрузка ленивых контекстов.
* `ggselflow/other/models/base.py` — modified — привязка результатов к API конкретного Bot.
* `ggselflow/other/models/api/order.py` — modified — nullable-поля Pydantic.
* `ggselflow/other/models/api/other.py` — modified — nullable-поля Pydantic.
* `ggselflow/other/models/handler/context_interaction.py` — modified — безопасная отправка сообщения в чат.
* `ggselflow/other/models/handler/result.py` — modified — Lock для ленивых контекстов и проверка unique code.
* `ggselflow/other/tool/models/compare/contains.py` — modified — защита от циклических данных.
* `ggselflow/other/tool/models/compare/date.py` — modified — безопасные сравнения и ошибки условий даты.
* `ggselflow/handlers/cache.py` — modified — проверка существования маркера.
* `ggselflow/handlers/handler.py` — modified — изоляция ошибок dispatch, фильтров и callback.
* `ggselflow/handlers/chat_handler.py` — modified — валидация и точное сопоставление чатов с сообщениями.
* `ggselflow/handlers/order_handler.py` — modified — валидация продаж и восстановление кэша.
* `ggselflow/bot.py` — modified — проверка конфигурации и лимитов.
* `ggselflow/event_dispatcher.py` — modified — проверка credentials и API экземпляра.
* `ggselflow/event_loop.py` — modified — восстановление handler и очистка фоновых задач.
* `tests/test_reliability.py` — created — регрессионные проверки надёжности.
* `tests/handlers/test_chat_handler.py` — modified — ожидание типизированного ChatData.
* `README.md` — modified — документирование гарантий надёжности и покрытия.
* `RELIABILITY_AUDIT.md` — modified — фиксация актуального покрытия рисков.

---

## Changes

### Change 1: Reliability boundaries

#### What was changed

Добавлены `ProjectException` и специализированные исключения, а API-вызовы проходят через `call_ggsel_api()`.

#### Why

Технические ошибки сети, HTTP и повреждённых ответов должны иметь единый безопасный контракт.

#### Previous behavior

Исключения API и низкоуровневые ошибки передавались в разных формах и могли остановить polling.

#### New behavior

Ошибки классифицируются по `code`; handler и EventLoop логируют их без тела ответа и продолжают обработку.

#### Implementation details

`ggselflow/exceptions.py` определяет иерархию ошибок. `ggselflow/other/tool/project/validation.py` реализует `call_ggsel_api()`, `to_project_exception()` и `require_api()`.

#### Related files

* `ggselflow/exceptions.py`
* `ggselflow/other/tool/project/validation.py`

#### Side effects

Публичные ошибочные сценарии теперь возвращают исключения ggselflow вместо технических исключений библиотек.

### Change 2: Safe event processing

#### What was changed

Усилены обработчики, EventLoop и привязка моделей к API экземпляра Bot.

#### Why

Нужно исключить остановку цикла, потерю handler, повторные запросы контекста и смешивание API двух ботов.

#### Previous behavior

Ошибка update/dispatch могла завершить worker, а параллельные запросы контекста дублировали вызовы API.

#### New behavior

Handler возвращается в реестр после сбоя, контексты загружаются один раз, а ответ с чатами не смешивается между заказами.

#### Implementation details

`EventLoop.worker()` восстанавливает связанный `Handler`; `Handler._dispatch_safely()` и `_run_callback()` изолируют ошибки; `BaseSchema.bind_api()` рекурсивно назначает `_api_ctx`; `HandlerResult._get_ctx()` использует `Lock`.

#### Related files

* `ggselflow/event_loop.py`
* `ggselflow/handlers/handler.py`
* `ggselflow/handlers/chat_handler.py`
* `ggselflow/other/models/base.py`
* `ggselflow/other/models/handler/result.py`

#### Side effects

Повреждённая итерация откатывает кэш и не считается прогревом.

---

## Architecture / Design Decisions

### Decision: Centralize external-error adaptation

**Problem**

Разные слои по-разному обрабатывали ошибки GGSel и транспорта.

**Decision**

Использовать `call_ggsel_api()` и `ProjectException` на границах внешнего API.

**Reason**

Это даёт единые коды ошибок и исключает утечку чувствительного тела ответа в логи.

**Alternatives considered**

No significant alternatives were considered.

**Trade-offs**

Новые точки API обязаны использовать адаптер, иначе единообразие ошибок нарушится.

---

## Behavior Comparison

### Before

Сбой API, callback или повреждённый ответ мог остановить обработку события либо оставить кэш в частично изменённом состоянии.

### After

Сбой классифицируется, логируется безопасно, кэш восстанавливается, а polling продолжает работать.

---

## Testing / Verification

Выполнена команда `\.venv-audit\Scripts\python.exe -m pytest -q --cov=ggselflow --cov-branch --cov-report=term-missing -o cache_dir=C:\Users\shprot\.codex\visualizations\2026\09\13\01a09843-1ea0-7c80-a895-04116f4f7fbd\pytest-cache`. Результат: `67 passed`, 100% покрытия строк и ветвлений (`934` строк, `158` ветвлений).

---

## Risks / Known Issues

Состояние кэшей остаётся in-memory; межпроцессная exactly-once доставка не гарантируется.

---

## Review Notes

Проверить `ggselflow/handlers/handler.py` (`_dispatch_safely`, `_run_callback`), `ggselflow/event_loop.py` (`worker`) и `ggselflow/other/tool/project/validation.py` (`to_project_exception`).

---

## Search Keywords

reliability, ProjectException, call_ggsel_api, EventLoop.worker, Handler._dispatch_safely, BaseSchema.bind_api, HandlerResult._get_ctx, ChatHandler, ResponseValidationException
