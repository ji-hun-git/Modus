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
from typing import TYPE_CHECKING, Literal

from .lexicon import ALLOW, ALLOWED_DRINKS, EXCEPT_MARKERS, FAST, ONLY, PREP_FOODS, RESTRICT, SUGGEST, norm, tokens
from .model import Citation, DateMismatch, Source, Tree
from .proposals import printed_moments
from .sources._common import instruction_lines
from .tree import KST  # fixed UTC+09:00, the same offset as Asia/Seoul (no DST); the tz database is not installed here

if TYPE_CHECKING:
    from .prep import Appointment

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
# a sentence is negated only for a negated FAST or RESTRICT verb ("금식하지 마십시오", "피하지 않으셔도", "금지되지 않습니다"), for "no need"
# ("금식이 필요하지 않습니다", "피하실 필요는 없습니다") and for "not required" ("금식은 안 하셔도"); an eating verb with 지 마 / 지 않도록 /
# 면 안 되 ("섭취하지 마십시오", "드시면 안 됩니다") is a restriction, never a negation
_STEM = r"(?:금식|금지|금하|피하|제한|삼가)"
_NEGATED = re.compile(rf"{_STEM}\s*[을를은는이가]?\s*(?:하|되)?시?지[를는도만은]?\s*(?:마|않)"
                      rf"|{_STEM}[^.\n]{{0,8}}?(?:필요[가는도은]?\s*없|필요\s*하지\s*않|않아도|않으셔도|안\s*하셔도)")
# lexicon.RESTRICT with a particle allowed between 지 and 마/말 (드시지를 마십시오, 먹지는 마세요, 섭취하지도 마십시오) and spaces optional
_RESTRICT = re.compile("|".join(re.escape(w).replace(r"지\ ", r"지[를는도]?\s*").replace(r"\ ", r"\s*") for w in RESTRICT))
# "<foods> 외에는 …", "<foods>을 제외한 …": what stands before the marker is the only thing allowed
_EXCEPT = re.compile("|".join(re.escape(w).replace(r"\ ", r"\s*") for w in sorted(EXCEPT_MARKERS, key=len, reverse=True)))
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


# a label with one of these right before it on its line names another moment than the exam ("이전 검사 일시:", "재검사 예정일:", "접수 예약일시:")
_QUALIFIER = re.compile(r"(?:" + "|".join(w.replace(" ", r"\s*") for w in
                        ("이전", "지난", "직전", "재검사", "재", "다음", "추가", "접수", "수납", "상담", "결과", "외래", "진료", "변경 전", "원래"))
                        + r")[\s\[\]()·\-:/]*$")


def _year_rule(recorded: str):
    """The year a date printed without one takes: the sheet's recorded year, else the next, whichever puts it within
    [recorded day - 30 days, recorded day + 180 days]; 0 (unread) when neither does."""
    try:
        day = date.fromisoformat(recorded)
    except ValueError:
        return lambda month, dom: 0

    def year(month: int, dom: int) -> int:
        for y in (day.year, day.year + 1):
            try:
                found = date(y, month, dom)
            except ValueError:
                continue
            if day - timedelta(days=30) <= found <= day + timedelta(days=180):
                return y
        return 0
    return year


def printed_exam(source: Source) -> Printed | None:
    """The moment the sheet's first unqualified exam label (`검사|시술|예약 예정일|일시:`, spacing around the colon free) prints,
    read by proposals.printed_moments (a bare "H시" gives the day and no time). A label with a qualifier before it on its
    line ("이전", "재검사", "접수", ...) is skipped, a line that is instruction-like is data, and two unqualified labels that
    print different moments give nothing."""
    bad = [(s, e) for _, s, e in instruction_lines(source.text)]
    year = _year_rule(source.recorded_day)
    found: list[tuple[Printed | None, re.Match]] = []
    for m in _LABEL.finditer(source.text):
        line_start = source.text.rfind("\n", 0, m.start()) + 1
        if any(s < m.end() and m.start() < e for s, e in bad) or _QUALIFIER.search(source.text[line_start:m.start()]):
            continue
        moments = printed_moments(m.group(1), year, strict_hours=True)
        found.append((Printed(*moments[0], m.group(0).strip()) if moments else None, m))
    if not found or found[0][0] is None:
        return None
    first = found[0][0]
    if any(p is not None and (p.day, p.time) != (first.day, first.time) for p, _ in found[1:]):
        return None
    return first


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


_DIRECTION_END = re.compile(r"(?:" + "|".join(sorted((*(re.escape(w) for w in (*SUGGEST, *FAST, *ALLOW)), _RESTRICT.pattern), key=len, reverse=True))
                            + r")[^,，]{0,8}$")


# an eating verb that only links ("흰죽을 드시고", "김을 먹으며"): the piece has a verb, but none that gives a direction
_EATING_LINK = re.compile(r"(?:드시|먹|먹으|섭취하|복용하)(?:고|며)[\s,，]*$")


def _verbal(piece: str) -> bool:
    """Whether a piece holds a verb: one that gives a direction (restricting, suggesting, only, fast), allows, or an eating
    verb that links to the next piece. Such a piece stands on its own, so it never lends its foods to the next segment."""
    return _RESTRICT.search(piece) is not None or any(w in piece for w in (*SUGGEST, *ONLY, *FAST, *ALLOW)) \
        or _EATING_LINK.search(piece) is not None


def split_segments(part: str) -> list[str]:
    """The direction segments of one part: split after 고 (시고, 지 말고), 되 and 며 before a space, after a direction word
    followed by a comma ("금지, 권장,"), and at the edges of a parenthetical. A split stays only when the piece to its left
    holds a verb; a piece with none joins the next segment ("흑미 그리고 견과류는 피해 주십시오" is one segment)."""
    cuts = {m.end() for m in _SEGMENT.finditer(part)}
    cuts |= {m.end() for m in re.finditer(r"[,，]\s*", part) if _DIRECTION_END.search(part[:m.start()])}
    cuts |= {m.start() for m in re.finditer(r"\(", part)} | {m.end() for m in re.finditer(r"\)[\s,，]*", part)}
    out, begin = [], 0
    for cut in sorted(cuts):
        if cut > begin and _verbal(part[begin:cut]):
            out.append(part[begin:cut])
            begin = cut
    out.append(part[begin:])
    return [p for p in (x.strip(" ,，") for x in out) if p]


def _has_direction(segment: str) -> bool:
    """A word that restricts, suggests, allows only, or fasts (an allow word alone is not a direction)."""
    return _RESTRICT.search(segment) is not None or any(w in segment for w in (*SUGGEST, *ONLY, *FAST))


def _direction(segment: str) -> tuple[Literal["restrict", "suggest", "only"], tuple[str, ...]] | None:
    """The one direction a segment's own verb gives and the foods it names. A segment with no verb, or with verbs of both
    kinds (restricting and suggesting, or restricting and only/fast), gives nothing. "<foods> 외에는 드시지 마세요" allows
    only those foods."""
    restrict = _RESTRICT.search(segment)
    exception = _EXCEPT.search(segment)
    if exception and restrict and restrict.start() >= exception.start():
        if any(w in segment for w in (*SUGGEST, *ONLY, *FAST)):
            return None
        return "only", _foods(segment, PREP_FOODS, exception.start())
    only_i = _only_at(segment)
    fast = any(w in segment for w in FAST)
    if only_i >= 0 or fast:
        if restrict:
            return None
        return "only", () if fast else _foods(segment, ALLOWED_DRINKS, only_i)
    suggest = any(w in segment for w in SUGGEST)
    if (restrict is not None) == suggest:
        return None
    return ("restrict" if restrict else "suggest"), _foods(segment, PREP_FOODS)


def _part_reads(part: str, exam: datetime | None, inherited_day: str | None):
    """(segment, what its verb says, its window) per direction segment of the part. The window is read from the whole
    part and is None when it cannot be read, when there is no exam moment, or when the part is negated."""
    for segment in split_segments(part):
        read = _direction(segment)
        usable = read is not None and (bool(read[1]) or any(w in segment for w in FAST))
        yield segment, read, (_window(part, exam, inherited_day, read[0] == "suggest") if usable and exam is not None else None)


def _part_clauses(source_id: str, part: str, exam: datetime, inherited_day: str | None) -> list[Clause]:
    """One clause per direction segment of the part, each with its own foods and the window the whole part prints."""
    return [Clause(source_id, part, read[0], read[1], *window)
            for _, read, window in _part_reads(part, exam, inherited_day) if read is not None and window]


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

# words that name an exam; a sheet is linked to a booking on another day only through one they share
_EXAM_WORDS = ("대장내시경", "위내시경", "내시경", "장정결", "CT", "MRI", "초음파", "조영", "채혈", "혈액검사", "조직검사", "생검", "검진")


def _exam_words(text: str) -> set[str]:
    return {w for w in _EXAM_WORDS if re.search(rf"(?<![A-Za-z]){w}(?![A-Za-z])" if w.isascii() else w, text, re.I if w.isascii() else 0)}


@dataclass(frozen=True)
class Anchor:
    exam: datetime | None                 # None: no moment to read the windows against
    day: str = ""                         # the day the sheet prints ("" when none)
    mismatch: DateMismatch | None = None  # the sheet's printed day is not the booking's day: the sheet gives no clause
    booking: "Appointment | None" = None  # the person's booking the sheet is linked to


def _squash(text: str) -> str:
    return "".join(text.split())


def linked_booking(tree: Tree, source: Source, printed: Printed) -> "Appointment | None":
    """The person's own current booking (prep.current_bookings: not cancelled, on or after the sheet's recorded day) the sheet
    belongs to. Its issuer and the booking's organizer, location or summary must contain one another (spacing aside). On the
    printed day: the one at the printed time, or when no time is printed the only one whose summary shares an exam word
    with the sheet's title or label line. On another day (a moved exam): the only one whose summary shares an exam word.
    Otherwise none: the windows then hang on the printed moment."""
    from .prep import current_bookings
    issuer = _squash(source.issuer)
    mine = [a for a in current_bookings(tree, source.recorded_day)
            if issuer and any(p and (issuer in p or p in issuer) for p in a.parties)]
    words = _exam_words(f"{source.title} {printed.quote}")
    shares = [a for a in mine if words & _exam_words(a.summary)]
    same_day = [a for a in mine if a.day == printed.day]
    if printed.time:
        if hit := [a for a in same_day if a.time == printed.time]:
            return hit[0]
    elif len(day_hits := [a for a in shares if a.day == printed.day]) == 1:
        return day_hits[0]
    other = [a for a in shares if a.day != printed.day]
    return other[0] if len(other) == 1 else None


def anchor(tree: Tree, source: Source) -> Anchor:
    printed = printed_exam(source)
    if printed is None:
        return Anchor(None)
    booking = linked_booking(tree, source, printed)
    if booking is None:
        return Anchor(_at(printed.day, printed.time) if printed.time else None, printed.day)
    if booking.day != printed.day:
        return Anchor(None, printed.day, DateMismatch(printed.day, booking.day, Citation(source.source_id, printed.quote),
                                                      Citation(booking.source_id, booking.quote)), booking)
    time = booking.time or printed.time
    return Anchor(_at(booking.day, time) if time else None, printed.day, None, booking)


def _sheets(tree: Tree) -> list[Source]:
    return [s for s in tree.sources() if any(f.key == "doc.instruction" for f in s.facts)]


def active(tree: Tree, at: datetime) -> list[Clause]:
    """Clauses whose window holds `at` (start inclusive, end exclusive), over the latest version of every source with
    instruction facts and an exam moment (the person's booking when the sheet is linked to one). A sheet whose printed
    day is not its booking's day gives none."""
    out: list[Clause] = []
    for s in _sheets(tree):
        a = anchor(tree, s)
        if a.exam is not None and a.mismatch is None:
            out += [c for c in clauses(s, a.exam) if c.start <= at < c.end]
    return out


def date_mismatches(tree: Tree, at: datetime | None = None) -> list[DateMismatch]:
    """Sheets whose printed exam day is not the day of the booking they are linked to, with both lines. With `at`, only
    while that day (the sheet's or the booking's, whichever is later) has not passed."""
    out = [m for s in _sheets(tree) if (m := anchor(tree, s).mismatch) is not None]
    if at is not None:
        today = at.astimezone(KST).date().isoformat()
        out = [m for m in out if today <= max(m.sheet_day, m.booking_day)]
    return out


def _unread(source: Source, sentence: str, exam: datetime | None) -> bool:
    """Whether a sentence that bears on food or time has a direction segment that gives no clause. A negated part was read
    (it says nothing is needed), an allow-only segment has no direction, and a bare suggestion that names no food ("가볍게
    드십시오") has nothing to show."""
    if not (_foods(sentence, PREP_FOODS) or _TIME_WORD.search(sentence) or any(w in sentence for w in FAST)):
        return False
    days = set(_DAYWORD.findall(sentence))
    inherited = next(iter(days)) if len(days) == 1 else None
    for part in split_parts(sentence):
        if _NEGATED.search(part):
            continue
        for segment, read, window in _part_reads(part, exam, inherited):
            if _has_direction(segment) and window is None and not (read is not None and read[0] == "suggest" and not read[1]):
                return True
    return False


def unread_sentences(tree: Tree, at: datetime) -> int:
    """How many instruction sentences of a live prep sheet the grammar could not read: the sentence has a direction word
    and one of its direction segments yields no clause. Only sheets with a readable exam day (printed, or the day of the
    booking they are linked to) count, from the sheet's recorded day to the end of the exam day, and not a sheet already in
    a date mismatch. A document without an exam label is never counted."""
    today = at.astimezone(KST).date().isoformat()
    n = 0
    for s in _sheets(tree):
        a = anchor(tree, s)
        if a.mismatch is not None or not a.day or not (s.recorded_day <= today <= a.day):
            continue
        n += sum(1 for sentence in _sentences(s) if _unread(s, sentence, a.exam))
    return n
