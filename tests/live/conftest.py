"""
Живые тесты: реальные запросы к GGSel API через ggsel_py.

Запускаются только с `-m live` и только когда ключи заданы в `.env.test` (см. `.env.test.example`)
или в окружении. Без ключей тесты пропускаются.
"""
import os
from hashlib import sha256
from pathlib import Path
from time import time

import pytest

from ggsel_py.api.ggsel_api import GgselApiV1
from ggsel_py.schemas.v1.token_object import TokenObject

import ggselflow.globals as gg_globals
import ggselflow.logger.config as logger_config

ENV_FILE = Path(__file__).resolve().parents[2] / ".env.test"


def load_env_file(path: Path) -> None:
    """Переносит строки `KEY=value` из `path` в `os.environ`; уже заданные переменные не меняются."""
    if not path.is_file():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_env_file(ENV_FILE)


class Secret(str):
    """Строка с ключом, которую pytest не выводит в traceback: repr скрывает значение."""

    def __repr__(self) -> str:
        return "'***'"


def env(name: str) -> str:
    return os.environ.get(name, "").strip()


async def last_sale(bot):
    """
    Последняя продажа аккаунта из `.env.test`: заказ и товар живых тестов берутся из неё,
    а не из ID конкретного продавца. Без продаж тест пропускается.
    """
    sales = await bot.ggsel.orders.last_sales(top=1)
    if not sales:
        pytest.skip("у продавца нет продаж: живому тесту нужен хотя бы один заказ")
    return sales[0]


def pytest_configure(config):
    config.addinivalue_line("markers", "live: реальные запросы к GGSel API (запуск: -m live)")
    # ggsel_py передаёт тело POST в httpx как `data=<str>`, httpx 0.28 предупреждает об этом
    # (DeprecationWarning), а `filterwarnings = error` превращает предупреждение в ошибку каждого
    # POST V1. Исправляется в ggsel_py (`content=`); здесь игнорируется только это предупреждение.
    config.addinivalue_line("filterwarnings", "ignore:Use 'content=:DeprecationWarning")


def pytest_collection_modifyitems(config, items):
    if "live" in (config.option.markexpr or ""):
        return

    skip = pytest.mark.skip(reason="живой тест: запуск с -m live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    """Заменяет `isolate` из tests/conftest.py: глобальное состояние сбрасывается, но сеть разрешена."""
    monkeypatch.setattr(gg_globals, "ggsel_api", None, raising=False)
    monkeypatch.setattr(gg_globals, "ggsel", None, raising=False)
    monkeypatch.setattr(gg_globals, "events", None, raising=False)
    monkeypatch.setattr(logger_config, "ENABLE_TIME_LOGGER", False)


@pytest.fixture(scope="session")
def api_key() -> str:
    if not env("GGSEL_API_KEY"):
        pytest.skip("не задан GGSEL_API_KEY (.env.test)")
    return Secret(env("GGSEL_API_KEY"))


@pytest.fixture(scope="session")
def token() -> str:
    """Токен V1: `GGSEL_TOKEN` или полученный через `api_login` по `GGSEL_SELLER_ID` + `GGSEL_API_SECRET`."""
    if env("GGSEL_TOKEN"):
        return Secret(env("GGSEL_TOKEN"))

    seller_id, secret = env("GGSEL_SELLER_ID"), env("GGSEL_API_SECRET")
    if not (seller_id and secret):
        pytest.skip("не заданы ни GGSEL_TOKEN, ни GGSEL_SELLER_ID + GGSEL_API_SECRET (.env.test)")

    timestamp = str(int(time() * 1000))
    sign = sha256((secret + timestamp).encode()).hexdigest()
    result = GgselApiV1().api_login.api_login(int(seller_id), timestamp, sign)

    assert isinstance(result, TokenObject), f"api_login вернул {type(result).__name__}"
    return Secret(result.token)


@pytest.fixture(scope="session")
def unique_code() -> str:
    if not env("GGSEL_LIVE_UNIQUE_CODE"):
        pytest.skip("не задан GGSEL_LIVE_UNIQUE_CODE (.env.test)")
    return env("GGSEL_LIVE_UNIQUE_CODE")
