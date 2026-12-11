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

# Code dictionary, not an official list: a printed word -> one or more ids of ALLERGENS. Each row names its source; a word
# that is not here and not in ALLERGENS is never read as an allergen. It only adds codes: the person's text stays as written.
# (The 표준국어대사전 glosses below are short paraphrases of the 뜻풀이, not copies of the entries.)
ALLERGEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    # [K1] 식품 등의 표시기준, 알레르기 유발물질 표시 대상: the standard spelling beside 쇠고기
    "소고기": ("beef",),
    # [K1] 식품 등의 표시기준: 조개류 is a group (굴, 전복, 홍합 and the other shellfish are its members)
    "조개": ("shellfish",),
    # [K2] 원산지 표시 대상 item names (농수산물의 원산지 표시 등에 관한 법률 시행규칙)
    "꽃게": ("crab",),
    "가리비": ("shellfish",),
    # [표준국어대사전] 제육: 식용으로 하는 돼지고기
    "제육": ("pork",),
    # [표준국어대사전] 돼지: 돼지고기의 돼지 (read only at a token's start: 돼지국밥, 돼지갈비)
    "돼지": ("pork",),
    # [표준국어대사전] 닭: 닭고기의 닭 (read only at a token's start: 닭갈비, 닭발)
    "닭": ("chicken",),
    # [표준국어대사전] 대게, 홍게, 털게: 게의 한 종류
    "대게": ("crab",), "홍게": ("crab",), "털게": ("crab",),
    # [표준국어대사전] 바지락, 꼬막, 재첩, 키조개, 모시조개: 조개의 한 종류 (K1 group 조개류)
    "바지락": ("shellfish",), "꼬막": ("shellfish",), "재첩": ("shellfish",), "키조개": ("shellfish",), "모시조개": ("shellfish",),
    # [표준국어대사전] 메추리알: 메추리의 알 (K1 알류)
    "메추리알": ("egg",),
    # [표준국어대사전] 대하: 큰 새우 (K1 새우)
    "대하": ("shrimp",),
    # [표준국어대사전] 콩: 대두를 포함한 콩과 식물의 씨 (K1 대두; read only at a token's start: 콩국수, 콩나물)
    "콩": ("soy",),
    # [표준국어대사전] 갑각류: 게, 새우, 가재 따위 (K1 게, 새우)
    "갑각류": ("crab", "shrimp"),
    # [표준국어대사전] 견과류: 단단한 껍데기에 싸인 열매 (K1 호두, 잣; the _2028 tree-nut ids are 아몬드 and 캐슈너트)
    "견과류": ("walnut", "pine_nut", "almond_2028", "cashew_2028"),
    # 외래어 표기, 코드 사전: loanwords as printed on menus and labels
    "에그": ("egg",), "치킨": ("chicken",), "밀크": ("milk",), "비프": ("beef",), "쉬림프": ("shrimp",), "크랩": ("crab",),
    "피넛": ("peanut",),
}
# Words read only at the start of a token (돼지 is not read inside 멧돼지류 words); every word of one syllable is read
# only there too. A token that starts with one of these never matches a one-syllable allergen word (굴비 is not 굴).
START_ONLY = frozenset({"돼지", "닭"})
ONE_SYLLABLE_EXCEPTIONS = ("굴비", "굴림", "게임", "밀키트")
ALLERGEN_TABLE: dict[str, tuple[str, ...]] = {**{w: (i,) for w, i in ALLERGENS.items()}, **ALLERGEN_SYNONYMS}
_WORDS_LONGEST_FIRST = sorted(ALLERGEN_TABLE, key=len, reverse=True)
_SPLIT = re.compile(r"[\s,，、·/():—]+")


def token_allergens(token: str) -> list[tuple[str, tuple[str, ...]]]:
    """(table word, ids) for the allergen words a printed token holds. The longest word at the token's start wins, so
    밀크티 holds 밀크 (milk), not 밀 (wheat). Words of 2+ syllables are also read inside the token (땅콩버터빵, 킹크랩),
    after that start word. A one-syllable start word is skipped on the exception tokens (굴비, 굴림, 게임, 밀키트)."""
    found: list[tuple[str, tuple[str, ...]]] = []
    first = next((w for w in _WORDS_LONGEST_FIRST if token.startswith(w)), "")
    if first and len(first) == 1 and token.startswith(ONE_SYLLABLE_EXCEPTIONS):
        first = ""
    if first:
        found.append((first, ALLERGEN_TABLE[first]))
    for word in _WORDS_LONGEST_FIRST:
        if len(word) >= 2 and word not in START_ONLY and token.find(word, max(len(first), 1)) >= 0:
            found.append((word, ALLERGEN_TABLE[word]))
    return found


def allergen_ids(text: str) -> tuple[str, ...]:
    """The allergen ids named by the tokens of a printed text, in reading order and without repeats."""
    ids: list[str] = []
    for token in (t for t in _SPLIT.split(text) if t):
        for _, hit in token_allergens(token):
            ids += [i for i in hit if i not in ids]
    return tuple(ids)


def allergen_code(text: str) -> str:
    """`ALLERGEN:<id>[,<id>...]` for a printed allergy word or text, or "" when no table word is in it."""
    ids = allergen_ids(text)
    return f"ALLERGEN:{','.join(ids)}" if ids else ""


def code_allergen_ids(code: str) -> tuple[str, ...]:
    """The ids of an `ALLERGEN:` fact code ("ALLERGEN:crab,shrimp"); () for any other code."""
    return tuple(i for i in code[9:].split(",") if i) if code.startswith("ALLERGEN:") else ()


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
