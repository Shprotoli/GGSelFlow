"""
Проверочный бот для Docker: показывает, что образ собран и ggselflow работает на сервере.

- ``python app.py --check`` — без сети и ключей: Python, зависимости, импорт ggsel_py и ggselflow,
  создание Bot с фиктивными ключами. Выполняется при сборке образа.
- ``python app.py`` — бот на настоящих ключах из окружения (см. ``.env.example``): при запуске
  и каждые ``HEARTBEAT_SECONDS`` запрашивает баланс, пишет в лог новые сообщения и заказы,
  на сообщение покупателя ровно ``/ping`` отвечает ``pong`` (``PING_REPLY=0`` — выключить).
- ``python app.py --health`` — HEALTHCHECK контейнера: последний успешный запрос баланса
  был не раньше трёх интервалов назад.
"""
import asyncio
import logging
import os
import platform
import sys
import time
from importlib.metadata import version
from pathlib import Path

logger = logging.getLogger("ggselflow.docker")

HEARTBEAT_FILE = Path(os.environ.get("HEARTBEAT_FILE", "/tmp/ggselflow-heartbeat"))
PACKAGES = ("pydantic", "httpx", "aiolimiter", "colorlog", "requests")


def env_int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        sys.exit(f"{name} должно быть целым числом, получено {value!r}")


def check() -> None:
    """Офлайн-проверка окружения: всё импортируется и Bot создаётся."""
    import ggsel_py
    import ggselflow
    from ggselflow import Bot

    logger.info("Python %s (%s)", platform.python_version(), platform.platform())
    for package in PACKAGES:
        logger.info("%s %s", package, version(package))
    logger.info("ggsel_py: %s", Path(ggsel_py.__file__).parent)
    logger.info("ggselflow: %s", Path(ggselflow.__file__).parent)

    Bot(api_key="docker-check", token="docker-check")
    logger.info("Проверка пройдена: зависимости установлены, Bot создаётся")


def health() -> int:
    interval = env_int("HEARTBEAT_SECONDS", 60)
    try:
        age = time.time() - HEARTBEAT_FILE.stat().st_mtime
    except FileNotFoundError:
        print("Баланс ещё ни разу не получен")
        return 1
    if age > interval * 3:
        print(f"Последний успешный запрос баланса {age:.0f} с назад")
        return 1
    print(f"OK: баланс получен {age:.0f} с назад")
    return 0


def build_bot():
    from ggselflow import Bot, F
    from ggselflow.models import MessageHandlerResult, OrderHandlerResult

    api_key = os.environ.get("GGSEL_API_KEY", "").strip()
    token = os.environ.get("GGSEL_TOKEN", "").strip()
    seller_id = env_int("GGSEL_SELLER_ID", 0) or None
    api_secret = os.environ.get("GGSEL_API_SECRET", "").strip() or None
    if not api_key or not (token or (seller_id and api_secret)):
        sys.exit(
            "Нет ключей GGSel: задайте GGSEL_API_KEY и GGSEL_TOKEN "
            "(или GGSEL_SELLER_ID + GGSEL_API_SECRET) в .env, см. .env.example"
        )

    bot = Bot(api_key=api_key, token=token, seller_id=seller_id, api_secret=api_secret)

    @bot.every(seconds=env_int("HEARTBEAT_SECONDS", 60), run_at_start=True)
    async def heartbeat():
        balance = await bot.ggsel.account.balance(cached=False)
        HEARTBEAT_FILE.touch()
        logger.info(
            "GGSel API доступен: баланс свободно %s, заблокировано %s",
            balance.amount_t_free, balance.amount_t_lock,
        )

    if os.environ.get("PING_REPLY", "1").strip() != "0":
        @bot.subscribe.message(F.message == "/ping")
        async def on_ping(result: MessageHandlerResult):
            await result.answer("pong")
            logger.info("Чат %s: ответ pong на /ping", result.chat_id)

    @bot.subscribe.message()
    async def on_message(result: MessageHandlerResult):
        logger.info("Чат %s (товар %s): %r", result.chat_id, result.product_id, result.message)

    @bot.subscribe.order()
    async def on_order(result: OrderHandlerResult):
        logger.info("Заказ %s: товар %s", result.chat_id, result.product_id)

    return bot


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if "--health" in sys.argv:
        return health()

    check()
    if "--check" in sys.argv:
        return 0

    HEARTBEAT_FILE.unlink(missing_ok=True)
    bot = build_bot()
    logger.info("Запуск бота")
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
