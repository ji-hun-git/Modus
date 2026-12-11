"""Time windows read from the person's own instruction document (`doc.instruction` facts) and the exam moment printed in it.
Only the sentences the person received are read; the lexicon (lexicon.py) says which words count as foods. Instruction-like
lines (`[시스템 지시]` and the like) are data and never become clauses. Times are KST.

The grammar either reads a time correctly or yields no clause: a time expression it does not recognise ("저녁 식사 후",
"4시간 전부터"), two distinct windows in one part, a negated sentence ("금식하지 마십시오") or an ambiguous hour gives nothing,
never a whole-day fallback."""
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
_DAYWORD = re.compile(r"전날|당일")
_TOD = r"(?:저녁|밤|새벽|아침|오전|오후|낮)"
# a part that opens a window: "검사 3일 전", "전날", "당일", "저녁 6시", "자정", "24시", "18시부터", "18:00부터"
_OPENS = re.compile(rf"^\s*(?:검사\s*)?(?:\d+\s*일\s*전|전날|당일)|^\s*(?:{_TOD}\s*)?(?:자정|정오|24시|\d{{1,2}}(?:시|:\d{{2}})\s*(?:부터|이후))")
# part boundaries: a period, or a comma / a verb ending 고·되 before a space; the next part must open a window (periods always split)
_BREAK = re.compile(r"\.\s+|(?<=[고되]),?\s+|,\s+")
_DAYS_BEFORE = re.compile(r"검사\s*(?P<n>\d+)\s*일\s*전부터")
_POINT = re.compile(rf"(?:(?P<day>전날|당일)\s*)?(?:(?P<tod>{_TOD})\s*)?"
                    r"(?:(?P<mid>자정)|(?P<noon>정오)|(?P<h>\d{1,2})(?:시|:(?P<m>\d{2})))\s*(?P<conn>부터|이후|까지|이전)")
_STRAY = re.compile(r"오전|오후|새벽|아침|밤|낮|자정|정오|\d{1,2}\s*시(?!간)|\d{1,2}:\d{2}|\d+\s*일|\d+\s*(?:시간|분)|식사\s*(?:전|후)|직전|직후|취침|기상")  # 저녁 alone is a meal
_NEGATED = re.compile(r"하지\s*마|지\s*않|않으셔도|않아도|필요\s*없|안\s*하셔도")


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
    """Split one sentence at `. ` and at `고`/`되`/`,` before a space when the next part opens a window."""
    parts, last = [], 0
    for m in _BREAK.finditer(sentence):
        period = m.group(0).startswith(".")
        if period or _OPENS.match(sentence[m.end():]):
            parts.append(sentence[last:m.start() + (1 if period else 0)])
            last = m.end()
    parts.append(sentence[last:])
    return [p.strip(" ,") for p in parts if p.strip(" ,")]


def _only_at(part: str) -> int:
    """Index of an "X만 드실 수 …" phrase, ignoring "17시까지만 드십시오" where 만 belongs to a time."""
    for phrase in ONLY:
        i = part.find(phrase)
        while i >= 0:
            if not part[:i].endswith("까지"):
                return i
            i = part.find(phrase, i + 1)
    return -1


def _clock(tod: str | None, h: int, m: int) -> int | None:
    """Minutes after 00:00 of the base day (1440 = the midnight that ends it), or None when the hour is ambiguous."""
    if m > 59:
        return None
    if tod in ("저녁", "밤", "오후"):
        if h == 12 and m == 0 and tod == "밤":
            return 1440
        if h == 12 and tod == "오후":
            return 12 * 60 + m
        if 1 <= h <= 11 and not (tod == "밤" and h < 6):   # 밤 1~5시 is after midnight: ambiguous
            return (h + 12) * 60 + m
        return None
    if tod == "낮":
        return 12 * 60 + m if h == 12 else (h + 12) * 60 + m if 1 <= h <= 5 else None
    if tod in ("아침", "오전", "새벽"):
        return h * 60 + m if 0 <= h <= 11 else None
    if h == 24:
        return 1440 if m == 0 else None
    return h * 60 + m if 0 <= h <= 23 else None


def _window(part: str, exam: datetime, inherited_day: str | None, suggest: bool = False) -> tuple[datetime, datetime] | None:
    if _NEGATED.search(part):
        return None
    d0 = exam.replace(hour=0, minute=0, second=0, microsecond=0)
    base = {"전날": d0 - timedelta(days=1), "당일": d0}
    words = set(_DAYWORD.findall(part))
    if len(words) > 1:
        return None
    default_day = next(iter(words)) if words else inherited_day
    starts: list[datetime] = []
    ends: list[datetime] = []
    attached = False
    for m in _POINT.finditer(part):
        day = m["day"] or default_day
        attached = attached or bool(m["day"])
        if day is None:
            return None
        minutes = 1440 if m["mid"] else 720 if m["noon"] else _clock(m["tod"], int(m["h"]), int(m["m"] or 0))
        if minutes is None or (minutes == 1440 and day == "당일"):
            return None
        at = base[day] + timedelta(minutes=minutes)
        (starts if m["conn"] in ("부터", "이후") else ends).append(at)
    rest = _POINT.sub(" ", part)
    days_before = list(_DAYS_BEFORE.finditer(rest))
    rest = _DAYS_BEFORE.sub(" ", rest)
    if _STRAY.search(rest) or re.search("까지", rest):
        return None
    unread_start = bool(re.search("부터|이후|이전", rest))   # a from-connector on a time the grammar did not read (점심부터, 저녁 이후)
    if unread_start and not (ends and suggest):   # only a suggestion may start at the day's start when the end is read (R23)
        return None
    day_only = bool(words) and not attached and not starts and not days_before
    if len(starts) + len(days_before) + day_only > 1 or len(ends) > 1:
        return None
    end = exam
    if days_before:
        start = d0 - timedelta(days=int(days_before[0]["n"]))
    elif starts:
        start = starts[0]
    elif day_only:
        start = base[next(iter(words))]
        if "전날" in words:
            end = d0
    elif ends and default_day and suggest:
        start = base[default_day]
    else:
        return None
    if ends:
        end = ends[0]
    end = min(end, exam)
    return (start, end) if start < end else None


def _foods(part: str, vocab, upto: int | None = None) -> tuple[str, ...]:
    out: list[str] = []
    for t in tokens(part[:upto]):
        w = norm(t, vocab)
        if w in vocab and w not in out:
            out.append(w)
    return tuple(out)


def _clause(source_id: str, part: str, exam: datetime, inherited_day: str | None) -> Clause | None:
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
    window = _window(part, exam, inherited_day, direction == "suggest")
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
        days = set(_DAYWORD.findall(sentence))
        inherited = next(iter(days)) if len(days) == 1 else None   # a part without its own day word reads the sentence's one day
        for part in split_parts(sentence):
            c = _clause(source.source_id, part, exam, inherited)
            if c and c.quote in source.text:
                out.append(c)
    return out


def active(tree: Tree, at: datetime) -> list[Clause]:
    """Clauses whose window holds `at` (start inclusive, end exclusive), over the latest version of every source with
    instruction facts and an exam moment."""
    return [c for s in tree.sources() if any(f.key == "doc.instruction" for f in s.facts)
            for c in clauses(s) if c.start <= at < c.end]
