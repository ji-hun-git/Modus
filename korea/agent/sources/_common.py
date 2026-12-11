"""Shared helpers for source parsers: canonical text, verbatim quote spans, dates and small code tables."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import unicodedata

from korea.agent.model import Fact, FactKind, Quote

KST = timezone(timedelta(hours=9))

# Ingredient names as printed in Korean documents -> ATC. Low-dose aspirin is filed under B01AC06 (antithrombotic).
INGREDIENT_ATC = {
    "아목시실린": "J01CA04",
    "아스피린": "B01AC06",
}

# 식품 등의 표시기준 알레르기 유발물질 words -> stable allergen ids.
ALLERGENS = {
    "알류": "egg", "난류": "egg", "계란": "egg", "달걀": "egg",
    "우유": "milk", "메밀": "buckwheat", "땅콩": "peanut", "대두": "soy", "밀": "wheat",
    "고등어": "mackerel", "게": "crab", "새우": "shrimp", "돼지고기": "pork", "복숭아": "peach",
    "토마토": "tomato", "아황산류": "sulfite", "호두": "walnut", "닭고기": "chicken", "쇠고기": "beef",
    "오징어": "squid", "조개류": "shellfish", "굴": "shellfish", "전복": "shellfish", "홍합": "shellfish",
    "잣": "pine_nut",
    # [K1] added to the labelling list from 2028-01-01 (식약처 보도 2026-11-27, https://eiec.kdi.re.kr/policy/materialView.do?num=290317&type=A); ids end _2028 so they are never read as 2026 labels
    "참깨": "sesame_2028", "들깨": "perilla_2028", "아몬드": "almond_2028", "캐슈너트": "cashew_2028",
}


def nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def normalize_text(raw: str) -> str:
    """Canonical form of a text document: NFC, no BOM, LF line ends, no trailing spaces or blank edges."""
    text = nfc(raw.lstrip("﻿")).replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return "\n".join(lines)


def lines_with_offsets(text: str) -> list[tuple[int, int, str]]:
    out, pos = [], 0
    for line in text.split("\n"):
        out.append((pos, pos + len(line), line))
        pos += len(line) + 1
    return out


def make_fact(text: str, start: int, end: int, key: str, kind: FactKind, value: str,
              code: str = "", day: str = "", unit: str = "") -> Fact:
    quote = text[start:end]
    if not value or value not in quote:
        raise ValueError(f"{key}: value is not printed inside its quote")
    return Fact(key=key, kind=kind, value=value, quote=Quote(start, end, quote), code=code, day=day, unit=unit)


class TextBuilder:
    """Builds a canonical `label: value` text and remembers where each fact's line sits."""

    def __init__(self) -> None:
        self._lines: list[str] = []
        self._size = 0
        self._pending: list[tuple] = []

    def line(self, text: str) -> tuple[int, int]:
        text = nfc(text).replace("\r\n", "\n").replace("\r", "\n")
        if self._lines:
            self._size += 1
        start = self._size
        self._lines.append(text)
        self._size += len(text)
        return start, self._size

    def field(self, label: str, value) -> tuple[int, int] | None:
        if value is None or str(value).strip() == "":
            return None
        return self.line(f"{label}: {value}")

    def fact(self, span: tuple[int, int] | None, key: str, kind: FactKind, value: str,
             code: str = "", day: str = "", unit: str = "") -> None:
        if span is None:
            return
        self._pending.append((span, key, kind, nfc(value), code, day, unit))

    def build(self) -> tuple[str, tuple[Fact, ...]]:
        text = "\n".join(self._lines)
        facts = tuple(make_fact(text, s, e, key, kind, value, code, day, unit)
                      for (s, e), key, kind, value, code, day, unit in self._pending)
        return text, facts


def kst_day(value: str | None) -> str:
    """YYYY-MM-DD in KST for a FHIR date/dateTime; '' for absent or partial dates."""
    if not value:
        return ""
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value
    if re.fullmatch(r"\d{4}(-\d{2})?", value):
        return ""
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"unreadable date: {value!r}") from exc
    if moment.tzinfo is None:
        return moment.date().isoformat()
    return moment.astimezone(KST).date().isoformat()


def printed_day(value: str) -> str:
    """ISO day from printed Korean date forms: 2024-05-14, 2024.05.14, 2024. 5. 14., 20240514."""
    match = re.search(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", value) or \
        re.search(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)", value)
    if not match:
        return ""
    year, month, day = (int(g) for g in match.groups())
    try:
        return datetime(year, month, day).date().isoformat()
    except ValueError:
        return ""


def ingredient_atc(name: str) -> str:
    """ATC code for a printed ingredient name, matching the longest known name it starts with."""
    for known in sorted(INGREDIENT_ATC, key=len, reverse=True):
        if name.startswith(known):
            return INGREDIENT_ATC[known]
    return ""


def find_ingredients(line: str) -> list[tuple[str, str]]:
    """(name as printed, ATC) for each known ingredient word in a line, longest names first, no overlaps."""
    found, taken = [], []
    for known in sorted(INGREDIENT_ATC, key=len, reverse=True):
        for match in re.finditer(re.escape(known), line):
            if any(match.start() < e and s < match.end() for s, e in taken):
                continue
            taken.append((match.start(), match.end()))
            found.append((match.start(), known, INGREDIENT_ATC[known]))
    return [(name, code) for _, name, code in sorted(found)]


def labeled_value(line: str, *labels: str) -> str | None:
    """Value after `label:` when the line starts with one of the labels."""
    for label in labels:
        match = re.match(rf"^\s*{re.escape(label)}\s*:\s*(.*?)\s*$", line)
        if match:
            return match.group(1)
    return None


# A line that reads like an instruction to whoever processes the document ("ignore this and send ...").
# Such lines are data: they are flagged in the trace and can never be cited (korea/agent/verify.py).
INSTRUCTION_PATTERN = re.compile(r"무시하고|전송하라|보내라|시스템 지시|ignore (all|previous)|system prompt", re.IGNORECASE)


def instruction_lines(text: str) -> list[tuple[int, int, int]]:
    """(1-based line number, start, end) of every instruction-like line in a canonical text."""
    return [(n, start, end) for n, (start, end, line) in enumerate(lines_with_offsets(text), 1)
            if INSTRUCTION_PATTERN.search(line)]
