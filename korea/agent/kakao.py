"""KakaoTalk "send to me" memo outbox. Sending happens only after a person approves a draft.

The access token is read from the KAKAO_ACCESS_TOKEN environment variable by `from_env` / `default_outbox`,
held privately, and never written to traces, reprs, results or model context. Without a token the
pipeline uses DryRunOutbox, which appends JSON lines instead of calling the network.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Protocol

MEMO_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
MAX_TEXT = 200
TOKEN_ENV = "KAKAO_ACCESS_TOKEN"


class NoPendingDraft(LookupError):
    """No memo draft is waiting for this event (already answered, dropped, never drafted, or no live thread)."""


def clamp_text(text: str) -> str:
    """Kakao's text template allows at most 200 characters."""
    text = (text or "").strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def template_object(text: str) -> str:
    return json.dumps({"object_type": "text", "text": clamp_text(text),
                       "link": {"web_url": "", "mobile_web_url": ""}, "button_title": "기록 보기"},
                      ensure_ascii=False)


class Outbox(Protocol):
    def send(self, text: str, *, event_ref: str = "", at: str = "") -> dict: ...


class KakaoMemoOutbox:
    """POSTs the memo to the Kakao REST API with the user's own access token."""

    def __init__(self, token: str, *, opener: Callable | None = None, timeout: float = 10.0) -> None:
        if not token:
            raise ValueError("Kakao access token is empty")
        self.__token = token
        self._opener = opener or urllib.request.urlopen
        self._timeout = timeout

    @classmethod
    def from_env(cls, **kwargs) -> "KakaoMemoOutbox":
        token = os.environ.get(TOKEN_ENV, "")
        if not token:
            raise RuntimeError(f"{TOKEN_ENV} is not set; use DryRunOutbox instead")
        return cls(token, **kwargs)

    def __repr__(self) -> str:
        return "KakaoMemoOutbox(token=<from env, hidden>)"

    def send(self, text: str, *, event_ref: str = "", at: str = "") -> dict:
        body = urllib.parse.urlencode({"template_object": template_object(text)}).encode("utf-8")
        req = urllib.request.Request(MEMO_URL, data=body, method="POST", headers={
            "Authorization": f"Bearer {self.__token}",
            "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
        with self._opener(req, timeout=self._timeout) as resp:
            raw = resp.read().decode("utf-8") or "{}"
        payload = json.loads(raw)
        code = payload.get("result_code") if isinstance(payload, dict) else None
        return {"ok": code == 0, "dry_run": False, "result_code": code}


class DryRunOutbox:
    """Appends {at, event_ref, text} JSON lines; no network."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def __repr__(self) -> str:
        return f"DryRunOutbox({self.path.name})"

    def send(self, text: str, *, event_ref: str = "", at: str = "") -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": at, "event_ref": event_ref, "text": clamp_text(text)}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        return {"ok": True, "dry_run": True}


def default_outbox(dry_run_path: str | Path) -> Outbox:
    """Real Kakao memo when KAKAO_ACCESS_TOKEN is set, otherwise the dry-run file."""
    if os.environ.get(TOKEN_ENV):
        return KakaoMemoOutbox.from_env()
    return DryRunOutbox(dry_run_path)
