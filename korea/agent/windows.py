"""Time windows read from the person's own instruction document (`doc.instruction` facts) and the exam moment printed in it.
Only the sentences the person received are read; the lexicon (lexicon.py) says which words count as foods. Instruction-like
lines (`[시스템 지시]` and the like) are data and never become clauses. Times are KST."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from .lexicon import ALLOWED_DRINKS, FAST, ONLY, PREP_FOODS, RESTRICT, SUGGEST, norm, tokens
from .model import Source, Tree
from .sources._common import instruction_lines
from .tree import KST  # fixed UTC+09:00, the same offset as Asia/Seoul (no DST); the tz database is not installed here

_EXAM = re.compile(r"(?:검사 예정일|예약 일시):\s*(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2})")
_DAY = r"(?:검사\s*)?(?:전날|당일)"
# a part that starts a new window: "검사 3일 전부터", "전날 ...", "검사 당일", "오후 6시 이후", "18시부터" (not "17시까지")
_STARTS_TIME = re.compile(rf"^\s*(?:검사\s*\d+일\s*전|{_DAY}|오후\s*\d|\d{{1,2}}시\s*(?:부터|이후))")
_BREAKS = re.compile(r"고,\s+|되\s+|,\s+")
_MIDNIGHT = re.compile(r"전날\s*자정부터")
_DAYS_BEFORE = re.compile(r"검사\s*(?P<n>\d+)\s*일\s*전부터")
_HOUR_FROM = re.compile(r"(?:(?P<day>전날|당일)\s*)?(?P<pm>오후\s*)?(?P<h>\d{1,2})시\s*(?:부터|이후)")
_HOUR_UNTIL = re.compile(r"(?P<h>\d{1,2})시까지")


@dataclass(frozen=True)
class Clause:
    source_id: str
    quote: str
    direction: Literal["restrict", "suggest", "only"]
    foods: tuple[str, ...]
    start: datetime
    end: datetime


def exam_moment(source: Source) -> datetime | None:
    m = _EXAM.search(source.text)
    if not m:
        return None
    y, mo, d, h, mi = (int(g) for g in m.groups())
    return datetime(y, mo, d, h, mi, tzinfo=KST)


def split_parts(sentence: str) -> list[str]:
    """Split one sentence at `고, ` / `되 ` / `, ` when the next part starts with a time phrase that opens a window."""
    parts, last = [], 0
    for m in _BREAKS.finditer(sentence):
        if _STARTS_TIME.match(sentence[m.end():]):
            cut = m.start() + (1 if m.group(0)[0] in "고되" else 0)   # keep the verb ending, drop the comma
            parts.append(sentence[last:cut])
            last = m.end()
    parts.append(sentence[last:])
    return [p.rstrip(" ,") for p in parts if p.strip(" ,")]


def _only_at(part: str) -> int:
    """Index of an "X만 드실 수 …" phrase, ignoring "17시까지만 드십시오" where 만 belongs to a time."""
    for phrase in ONLY:
        i = part.find(phrase)
        while i >= 0:
            if not part[:i].endswith("까지"):
                return i
            i = part.find(phrase, i + 1)
    return -1


def _window(part: str, exam: datetime) -> tuple[datetime, datetime] | None:
    d0 = exam.replace(hour=0, minute=0, second=0, microsecond=0)
    day_ref = d0 - timedelta(days=1) if "전날" in part else d0 if "당일" in part else None
    end, start = exam, None
    if _MIDNIGHT.search(part):
        start = d0
    elif m := _DAYS_BEFORE.search(part):
        start = d0 - timedelta(days=int(m["n"]))
    elif (m := _HOUR_FROM.search(part)) and (day_ref is not None or m["day"]):
        base = d0 - timedelta(days=1) if (m["day"] or ("전날" if "전날" in part else "당일")) == "전날" else d0
        hour = int(m["h"]) + (12 if m["pm"] and int(m["h"]) < 12 else 0)
        start = base.replace(hour=hour % 24)
    elif "전날" in part:
        start, end = d0 - timedelta(days=1), d0
    elif "당일" in part:
        start = d0
    if start is None:
        return None
    if (m := _HOUR_UNTIL.search(part)) and day_ref is not None:
        end = day_ref.replace(hour=int(m["h"]) % 24)
    return (start, end) if start < end else None


def _foods(part: str, vocab, upto: int | None = None) -> tuple[str, ...]:
    out: list[str] = []
    for t in tokens(part[:upto]):
        w = norm(t, vocab)
        if w in vocab and w not in out:
            out.append(w)
    return tuple(out)


def _clause(source_id: str, part: str, exam: datetime) -> Clause | None:
    only_i = _only_at(part)
    fast = any(w in part for w in FAST)
    if only_i >= 0 or fast:
        direction = "only"
        foods = () if fast else _foods(part, ALLOWED_DRINKS, only_i)
    elif any(w in part for w in RESTRICT):
        direction, foods = "restrict", _foods(part, PREP_FOODS)
    elif any(w in part for w in SUGGEST):
        direction, foods = "suggest", _foods(part, PREP_FOODS)
    else:
        return None
    if not foods and not fast:
        return None
    window = _window(part, exam)
    return Clause(source_id, part, direction, foods, *window) if window else None


def clauses(source: Source) -> list[Clause]:
    exam = exam_moment(source)
    if exam is None:
        return []
    bad = [(s, e) for _, s, e in instruction_lines(source.text)]
    out: list[Clause] = []
    for fact in source.facts:
        if fact.key != "doc.instruction":
            continue
        if any(s < fact.quote.end and fact.quote.start < e for s, e in bad):
            continue
        sentence = fact.value
        if sentence not in source.text:
            continue
        for part in split_parts(sentence):
            c = _clause(source.source_id, part, exam)
            if c and c.quote in source.text:
                out.append(c)
    return out


def active(tree: Tree, at: datetime) -> list[Clause]:
    """Clauses whose window holds `at`, over the latest version of every source with instruction facts and an exam moment."""
    return [c for s in tree.sources() if any(f.key == "doc.instruction" for f in s.facts)
            for c in clauses(s) if c.start <= at < c.end]
