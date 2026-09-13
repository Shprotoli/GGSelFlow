import httpx
import requests

import pytest

import ggselflow.globals as gg_globals
from tests.helpers import api_mock


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(gg_globals, "ggsel_api", None, raising=False)

    def no_network(*args, **kwargs):
        raise AssertionError("Unit-тест не должен обращаться к сети")

    monkeypatch.setattr(httpx.AsyncClient, "request", no_network)
    monkeypatch.setattr(requests.sessions.Session, "request", no_network)


@pytest.fixture
def api():
    return api_mock()
