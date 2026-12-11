"""Time windows read from the person's own instruction document (`doc.instruction` facts) and the exam moment printed in it.
Only the sentences the person received are read; the lexicon (lexicon.py) says which words count as foods. Instruction-like
lines (`[시스템 지시]` and the like) are data and never become clauses. Times are KST.

The grammar either reads a time correctly or yields no clause: a time expression it does not recognise ("저녁 식사 후",
"4시간 전부터"), two distinct windows in one part, a negated sentence ("금식하지 마십시오") or an ambiguous hour ("6시" with no
day part: morning or evening) gives nothing, never a whole-day fallback. A part is read segment by segment (each verb its own
foods and direction) against the one window the whole part prints. The windows hang on the person's own booking when the
sheet's issuer has one: a sheet whose printed exam day differs from that booking yields no clause and is reported instead
(`date_mismatches`), never read against a day the person no longer has."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from .lexicon import ALLOWED_DRINKS, FAST, ONLY, PREP_FOODS, RESTRICT, SUGGEST, norm, tokens
from .model import Citation, DateMismatch, Source, Tree
from .proposals import printed_moments
from .sources._common import instruction_lines
from .tree import KST  # fixed UTC+09:00, the same offset as Asia/Seoul (no DST); the tz database is not installed here

# the labelled line that prints the exam moment ("검사 예정일 : 2026.11.20(금) 14:00", "예약 일시: 11/20 14:00"); proposals.printed_moments reads it
_LABEL = re.compile(r"(?:검사|시술|예약)\s*(?:예정일|일시)\s*[:：]([^\n]*)")
_DAYWORD = re.compile(r"전날|당일")
_TOD = r"(?:저녁|밤|새벽|아침|오전|오후|낮)"
_PROC = r"(?:검사|시술|내시경)"
_CLOCK = r"\d{1,2}(?:시(?:\s*(?:\d{1,2}\s*분|반))?|:\d{2})"        # 18시, 18시 30분, 6시 반, 18:30
# a part that opens a window: "검사 3일 전", "사흘 전", "검사 전 3일간", "전날", "당일", "저녁 6시", "자정", "24시", "18시 30분부터", "18:00부터"
_OPENS = re.compile(rf"^\s*(?:{_PROC}\s*)?(?:\d+\s*일\s*전|(?:이틀|사흘|나흘)\s*전|전날|당일)|^\s*{_PROC}\s*전\s*\d+\s*일간"
                    rf"|^\s*(?:{_TOD}\s*)?(?:자정|정오|24시|{_CLOCK}\s*(?:부터|이후))")
# part boundaries: a period, or a comma / a verb ending 고·되 before a space; the next part must open a window (periods always split)
_BREAK = re.compile(r"\.\s+|(?<=[고되]),?\s+|,\s+")
# direction segments inside one part: after 고 (시고, 지 말고), 되 and 며 before a space, whether or not a window opens there
_SEGMENT = re.compile(r"(?<=[고되며]),?\s+")
_NDAYS = {"이틀": 2, "사흘": 3, "나흘": 4}
# "검사 3일 전부터", "시술 3일 전", "3일 전부터", "검사 3일전부터", "사흘 전부터", "검사 전 3일간"
_DAYS_BEFORE = re.compile(rf"(?:{_PROC}\s*)?(?:(?P<n>\d+)\s*일\s*전|(?P<w>이틀|사흘|나흘)\s*전)(?:\s*부터)?|{_PROC}\s*전\s*(?P<k>\d+)\s*일간")
_POINT = re.compile(rf"(?:(?P<day>전날|당일)\s*)?(?:(?P<tod>{_TOD})\s*)?"
                    r"(?:(?P<mid>자정)|(?P<noon>정오)|(?P<h>\d{1,2})(?:시(?:\s*(?:(?P<min>\d{1,2})\s*분|(?P<half>반)))?|:(?P<m>\d{2})))\s*(?P<conn>부터|이후|까지|이전)")
_STRAY = re.compile(r"오전|오후|새벽|아침|밤|낮|자정|정오|\d{1,2}\s*시(?!간)|\d{1,2}:\d{2}|\d+\s*일|\d+\s*(?:시간|분)|식사\s*(?:전|후)|직전|직후|취침|기상")  # 저녁 alone is a meal
# only a negated fast or restrict verb negates a sentence ("금식하지 마십시오", "피하지 않으셔도"), a particle may stand after 지 (금식하지는 마십시오);
# "섭취하지 마십시오" is a restriction, not a negation
_NEGATED = re.compile(r"금식\s*[을은는이]?\s*하지[를는도]?\s*(?:마|않)|(?:피하|제한하|삼가)지[를는도]?\s*(?:마|않)|않으셔도|않아도|필요\s*없|안\s*하셔도")
# lexicon.RESTRICT with a particle allowed between 지 and 마/말 (드시지를 마십시오, 먹지는 마세요, 섭취하지도 마십시오) and spaces optional
_RESTRICT = re.compile("|".join(re.escape(w).replace(r"지\ ", r"지[를는도]?\s*").replace(r"\ ", r"\s*") for w in RESTRICT))
# a sentence that names a time (read or not), for counting the sentences the grammar left unread
_TIME_WORD = re.compile(r"\d+\s*(?:시|일|분)|\d{1,2}:\d{2}|전날|당일|오전|오후|새벽|자정|정오|이틀|사흘|나흘")


@dataclass(frozen=True)
class Clause:
    source_id: str
    quote: str
    direction: Literal["restrict", "suggest", "only"]
    foods: tuple[str, ...]
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Printed:
    """The exam moment a sheet prints: its day, its time ("" when none is printed) and the verbatim labelled line."""
    day: str
    time: str
    quote: str


def _at(day: str, time: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), datetime.strptime(time, "%H:%M").time(), KST)


def printed_exam(source: Source) -> Printed | None:
    """The first moment a labelled line (`검사|시술|예약 예정일|일시:`, spacing around the colon free) prints, read by
    proposals.printed_moments. A line that is instruction-like is data and never counts."""
    bad = [(s, e) for _, s, e in instruction_lines(source.text)]
    year = int(source.recorded_day[:4]) if source.recorded_day[:4].isdigit() else 0
    for m in _LABEL.finditer(source.text):
        if any(s < m.end() and m.start() < e for s, e in bad):
            continue
        for day, time in printed_moments(m.group(1), year):
            return Printed(day, time, m.group(0).strip())
    return None


def exam_moment(source: Source) -> datetime | None:
    printed = printed_exam(source)
    return _at(printed.day, printed.time) if printed is not None and printed.time else None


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


def _clock(tod: str | None, h: int, m: int, colon: bool = False) -> int | None:
    """Minutes after 00:00 of the base day (1440 = the midnight that ends it), or None when the hour is ambiguous. A bare
    "6시" (1 to 11, no day part, not H:MM) is morning or evening: nothing."""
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
    if 1 <= h <= 11 and not colon:
        return None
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
        minute = int(m["m"] or m["min"] or (30 if m["half"] else 0)) if not (m["mid"] or m["noon"]) else 0
        minutes = 1440 if m["mid"] else 720 if m["noon"] else _clock(m["tod"], int(m["h"]), minute, m["m"] is not None)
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
        g = days_before[0]
        start = d0 - timedelta(days=int(g["n"] or g["k"]) if (g["n"] or g["k"]) else _NDAYS[g["w"]])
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


def split_segments(part: str) -> list[str]:
    """The direction segments of one part: split after 고 (시고, 지 말고), 되 and 며 before a space."""
    return [p for p in (x.strip(" ,") for x in _SEGMENT.split(part)) if p]


def _direction(segment: str) -> tuple[Literal["restrict", "suggest", "only"], tuple[str, ...]] | None:
    """The one direction a segment's own verb gives and the foods it names. A segment with no verb, or with verbs of both
    kinds (restricting and suggesting, or restricting and only/fast), gives nothing."""
    only_i = _only_at(segment)
    fast = any(w in segment for w in FAST)
    restrict = _RESTRICT.search(segment) is not None
    if only_i >= 0 or fast:
        if restrict:
            return None
        return "only", () if fast else _foods(segment, ALLOWED_DRINKS, only_i)
    suggest = any(w in segment for w in SUGGEST)
    if restrict == suggest:
        return None
    return ("restrict" if restrict else "suggest"), _foods(segment, PREP_FOODS)


def _part_clauses(source_id: str, part: str, exam: datetime, inherited_day: str | None) -> list[Clause]:
    """One clause per direction segment of the part, each with its own foods and the window the whole part prints."""
    out: list[Clause] = []
    for segment in split_segments(part):
        read = _direction(segment)
        if read is None or (not read[1] and not any(w in segment for w in FAST)):
            continue
        window = _window(part, exam, inherited_day, read[0] == "suggest")
        if window:
            out.append(Clause(source_id, part, read[0], read[1], *window))
    return out


def _sentences(source: Source):
    """The `doc.instruction` sentences that sit verbatim in the document and not on an instruction-like line."""
    bad = [(s, e) for _, s, e in instruction_lines(source.text)]
    for fact in source.facts:
        if fact.key == "doc.instruction" and fact.value in source.text \
                and not any(s < fact.quote.end and fact.quote.start < e for s, e in bad):
            yield fact.value


def _sentence_clauses(source: Source, sentence: str, exam: datetime) -> list[Clause]:
    days = set(_DAYWORD.findall(sentence))
    inherited = next(iter(days)) if len(days) == 1 else None   # a part without its own day word reads the sentence's one day
    return [c for part in split_parts(sentence) for c in _part_clauses(source.source_id, part, exam, inherited)
            if c.quote in source.text]


def clauses(source: Source, exam: datetime | None = None) -> list[Clause]:
    """The clauses of a sheet against `exam` (the person's booking), or against the moment the sheet itself prints."""
    exam = exam or exam_moment(source)
    if exam is None:
        return []
    return [c for sentence in _sentences(source) for c in _sentence_clauses(source, sentence, exam)]


# ---- the exam moment the windows hang on: the sheet's own printed moment, or the person's booking -------------------

@dataclass(frozen=True)
class Anchor:
    exam: datetime | None                 # None: no moment to read the windows against
    day: str = ""                         # the day the sheet prints ("" when none)
    mismatch: DateMismatch | None = None  # the sheet's printed day is not the booking's day: the sheet gives no clause


def linked_booking(tree: Tree, source: Source, day: str):
    """The person's own current booking (a calendar source that is not cancelled, latest version) from the sheet's issuer,
    spacing aside as in prep.related_sources: the one on the printed day, else the one nearest to it. None when there is none."""
    from .prep import _appointment    # prep imports this module for its note; imported here to keep the two apart at load time
    issuer = "".join(source.issuer.split())
    found = []
    for s in tree.sources("calendar") if issuer else ():
        if s.status == "cancelled":
            continue
        for f in s.facts:
            if f.key == "calendar.appointment" and (a := _appointment(s, f, tree)) is not None:
                if a.where == issuer:
                    found.append(a)
                break
    return min(found, key=lambda a: (a.day != day, abs((date.fromisoformat(a.day) - date.fromisoformat(day)).days), a.day, a.time),
               default=None)


def anchor(tree: Tree, source: Source) -> Anchor:
    printed = printed_exam(source)
    if printed is None:
        return Anchor(None)
    booking = linked_booking(tree, source, printed.day)
    if booking is None:
        return Anchor(_at(printed.day, printed.time) if printed.time else None, printed.day)
    if booking.day != printed.day:
        return Anchor(None, printed.day, DateMismatch(printed.day, booking.day, Citation(source.source_id, printed.quote),
                                                      Citation(booking.source_id, booking.quote)))
    time = booking.time or printed.time
    return Anchor(_at(booking.day, time) if time else None, printed.day)


def _sheets(tree: Tree) -> list[Source]:
    return [s for s in tree.sources() if any(f.key == "doc.instruction" for f in s.facts)]


def active(tree: Tree, at: datetime) -> list[Clause]:
    """Clauses whose window holds `at` (start inclusive, end exclusive), over the latest version of every source with
    instruction facts and an exam moment (the person's booking when the sheet's issuer has one). A sheet whose printed
    day is not its booking's day gives none."""
    out: list[Clause] = []
    for s in _sheets(tree):
        a = anchor(tree, s)
        if a.exam is not None and a.mismatch is None:
            out += [c for c in clauses(s, a.exam) if c.start <= at < c.end]
    return out


def date_mismatches(tree: Tree, at: datetime | None = None) -> list[DateMismatch]:
    """Sheets whose printed exam day is not the day of the person's own booking from the same issuer, with both lines. With
    `at`, only while that day (the sheet's or the booking's, whichever is later) has not passed."""
    out = [m for s in _sheets(tree) if (m := anchor(tree, s).mismatch) is not None]
    if at is not None:
        today = at.astimezone(KST).date().isoformat()
        out = [m for m in out if today <= max(m.sheet_day, m.booking_day)]
    return out


def unread_sentences(tree: Tree, at: datetime) -> int:
    """How many instruction sentences name a prep food or a time and still yield no clause: the grammar did not read them.
    A sheet in a date mismatch (already reported) and a sheet whose printed exam day has passed are not counted."""
    today = at.astimezone(KST).date().isoformat()
    n = 0
    for s in _sheets(tree):
        a = anchor(tree, s)
        if a.mismatch is not None or (a.day and a.day < today):
            continue
        for sentence in _sentences(s):
            if (_foods(sentence, PREP_FOODS) or _TIME_WORD.search(sentence)) \
                    and not (a.exam is not None and _sentence_clauses(s, sentence, a.exam)):
                n += 1
    return n
