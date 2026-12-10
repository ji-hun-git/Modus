"""Agent tests run offline: no tracing exporter, model key or KakaoTalk token survives into a test.

The variables are removed once when pytest loads this file (before any test module imports LangChain or
LangSmith) and again around every test, so a test that sets one cannot leak it into the next. LangSmith caches
environment lookups, so that cache is cleared too.
"""
from __future__ import annotations

import os

import pytest

OFFLINE_EXACT = frozenset({"LANGCHAIN_API_KEY", "LANGCHAIN_ENDPOINT", "LANGCHAIN_PROJECT", "OPENAI_API_KEY",
                           "KAKAO_ACCESS_TOKEN"})
OFFLINE_PREFIXES = ("LANGSMITH_", "LANGCHAIN_TRACING")


def is_online_setting(name: str) -> bool:
    upper = name.upper()
    return upper in OFFLINE_EXACT or upper.startswith(OFFLINE_PREFIXES)


def _clear_langsmith_cache() -> None:
    try:
        from langsmith import utils
    except ImportError:  # pragma: no cover - langsmith ships with langchain-core
        return
    for name in ("get_env_var", "get_tracer_project"):
        cache_clear = getattr(getattr(utils, name, None), "cache_clear", None)
        if callable(cache_clear):
            cache_clear()


for _name in [k for k in os.environ if is_online_setting(k)]:
    del os.environ[_name]


@pytest.fixture(autouse=True)
def offline_environment(monkeypatch):
    for name in [k for k in os.environ if is_online_setting(k)]:
        monkeypatch.delenv(name)
    _clear_langsmith_cache()
    yield
    for name in [k for k in os.environ if is_online_setting(k)]:  # set during the test (e.g. by replay)
        del os.environ[name]
    _clear_langsmith_cache()
