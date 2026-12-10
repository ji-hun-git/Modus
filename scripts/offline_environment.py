"""Credential-free child environments for installs, tests and offline checks.

Live evaluation runners intentionally do not use this helper. No values are
logged, and the caller's environment is left unchanged. Tracing exporters
(LangSmith, legacy LangChain tracing) and the KakaoTalk token are removed too,
so an offline child can neither upload traces nor send a message.
"""
import os
import socket


def local_connection(connection, address):
    """Loopback HTTP and local OS IPC only; Linux Secret Service uses D-Bus."""
    if isinstance(address, tuple):
        return address[0] in ('127.0.0.1', '::1', 'localhost')
    return (getattr(connection, 'family', None) == getattr(socket, 'AF_UNIX', object())
            and isinstance(address, (str, bytes)))


MODEL_CREDENTIALS = frozenset({'MODEL_API_KEY', 'MODUS_META_KEY', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY'})
ONLINE_SETTINGS = frozenset({'LANGCHAIN_API_KEY', 'LANGCHAIN_ENDPOINT', 'LANGCHAIN_PROJECT', 'KAKAO_ACCESS_TOKEN'})
ONLINE_PREFIXES = ('LANGSMITH_', 'LANGCHAIN_TRACING')


def _offline_name(key):
    upper = key.upper()
    return upper in MODEL_CREDENTIALS or upper in ONLINE_SETTINGS or upper.startswith(ONLINE_PREFIXES)


def offline_environment(base=None):
    source = os.environ if base is None else base
    result = {key: value for key, value in source.items() if not _offline_name(key)}
    result.update(MODUS_PROVIDER='offline', PYTHON_DOTENV_DISABLED='1')
    return result
