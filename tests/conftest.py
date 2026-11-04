import httpx
import requests

import pytest

import ggselflow.globals as gg_globals
import ggselflow.logger.config as logger_config
from tests.helpers import api_mock


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(gg_globals, "ggsel_api", None, raising=False)
    monkeypatch.setattr(gg_globals, "ggsel", None, raising=False)
    monkeypatch.setattr(gg_globals, "events", None, raising=False)
    # Bot(debug=True) включает TimeLogger глобально; состояние не должно переходить в другие тесты.
    monkeypatch.setattr(logger_config, "ENABLE_TIME_LOGGER", False)

    def no_network(*args, **kwargs):
        raise AssertionError("Unit-тест не должен обращаться к сети")

    monkeypatch.setattr(httpx.AsyncClient, "request", no_network)
    monkeypatch.setattr(requests.sessions.Session, "request", no_network)


@pytest.fixture
def api():
    return api_mock()
