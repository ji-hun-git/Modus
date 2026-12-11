"""Appointment proposals: what a quoted line prints, whether a proposal matches it, and the source an approval writes.

The model may propose a follow-up appointment from one verbatim line of a document it was given. Code reads the moments
that line prints (`printed_moments`) and accepts the proposal only when its day and time are among them
(`check_proposal`). A proposal waits for a person; only an approval event turns it into a calendar source
(`proposal_source`), stamped available at the approval's own time by the pipeline.
"""
from __future__ import annotations

import re
from datetime import datetime

from .model import Decision, Fact, Proposal, Quote, Source
from .sources._common import printed_day

_FULL_DATE = re.compile(r"(?<!\d)(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})(?!\d)")
_SLASH_DATE = re.compile(r"(?<![\d/.])(\d{1,2})/(\d{1,2})(?![\d/])")
_KOREAN_DATE = re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_COLON_TIME = re.compile(r"(오전|오후)?\s*(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
# "N시" is a clock time only when it is not "N시간" (a duration) or "N시 간…" (the hour is a word's start)
_KOREAN_TIME = re.compile(r"(오전|오후)?\s*(?<!\d)(\d{1,2})\s*시(?!\s*간)(?:\s*(\d{1,2})\s*분)?")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME = re.compile(r"\d{2}:\d{2}")
_VISIT_DAY = re.compile(r"(?m)^\s*(?:진료일|작성일)\s*[:：]?\s*(.*)$")


def _iso(year: int, month: int, day: int) -> str:
    try:
        return datetime(year, month, day).date().isoformat()
    except ValueError:
        return ""


def _clock(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}" if 0 <= hour < 24 and 0 <= minute < 60 else ""


def printed_moments(quote: str, default_year: int) -> list[tuple[str, str]]:
    """(YYYY-MM-DD, HH:MM) pairs a quote prints, in order. A date with no printed time pairs with "" (a time without
    a date, or an impossible date or time, is dropped). A date without a year takes `default_year`."""
    return [(day, at) for day, at, _ in moment_spans(quote, default_year)]


def moment_spans(quote: str, default_year: int) -> list[tuple[str, str, list[tuple[int, int]]]]:
    """printed_moments, each with the spans of the quote it was read from: its date's and, when paired, its time's."""
    dates: list[tuple[int, int, str]] = []  # start, end, iso day
    for m in _FULL_DATE.finditer(quote):
        if day := _iso(*(int(g) for g in m.groups())):
            dates.append((m.start(), m.end(), day))
    taken = [(m.start(), m.end()) for m in _FULL_DATE.finditer(quote)]
    for rx in (_SLASH_DATE, _KOREAN_DATE):
        for m in rx.finditer(quote):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            if default_year > 0 and (day := _iso(default_year, int(m.group(1)), int(m.group(2)))):
                dates.append((m.start(), m.end(), day))
    dates.sort()
    times: list[tuple[int, int, str]] = []  # start, end, HH:MM
    for rx in (_COLON_TIME, _KOREAN_TIME):
        for m in rx.finditer(quote):
            hour = int(m.group(2))
            if m.group(1) == "오후" and hour < 12:
                hour += 12
            elif m.group(1) == "오전" and hour == 12:
                hour = 0
            if at := _clock(hour, int(m.group(3) or 0)):
                times.append((m.start(), m.end(), at))
    times.sort()
    out = []
    for i, (start, end, day) in enumerate(dates):
        limit = dates[i + 1][0] if i + 1 < len(dates) else len(quote) + 1
        t = next(((a, b, at) for a, b, at in times if end <= a < limit), None)
        out.append((day, t[2] if t else "", [(start, end)] + ([(t[0], t[1])] if t else [])))
    return out


def _default_year(source: Source, event_day: str) -> int:
    for m in _VISIT_DAY.finditer(source.text):
        if day := printed_day(m.group(1)):
            return int(day[:4])
    return int(event_day[:4]) if event_day[:4].isdigit() else 0


def check_proposal(p: Proposal, source: Source, event_day: str) -> list[str]:
    """Problems with a proposal against the source it must come from; an empty list means it matches its quote."""
    out = []
    day_ok = bool(_DAY.fullmatch(p.day)) and bool(_iso(int(p.day[:4]), int(p.day[5:7]), int(p.day[8:])))
    time_ok = p.time == "" or (bool(_TIME.fullmatch(p.time)) and bool(_clock(int(p.time[:2]), int(p.time[3:]))))
    if not day_ok:
        out.append("bad_day")
    if not time_ok:
        out.append("bad_time")
    quote = p.citation.quote
    if p.citation.source_id != source.source_id:
        out.append("citation_not_in_source")
    elif not quote or quote not in source.text:
        out.append("citation_not_verbatim")
    elif day_ok and time_ok and (p.day, p.time) not in printed_moments(quote, _default_year(source, event_day)):
        out.append("moment_mismatch")
    return out


def proposal_source(d: Decision, origin: Source, available_day: str) -> Source:
    """The calendar source an approved proposal becomes. It states only what the quoted line says, and names the
    person's confirmation as its issuer. `available_day` is the day the approval makes it available; the tree stamps
    availability itself from the approval event's time, so nothing here carries it."""
    p = d.proposal
    if p is None:
        raise ValueError("decision carries no proposal")
    text = p.citation.quote
    fact = Fact("calendar.appointment", "appointment", p.title, Quote(0, len(text), text), day=p.day)
    return Source(source_id=f"agent-proposal:{d.event_id}", branch="calendar", title=p.title, issuer="본인 확인",
                  text=text, recorded_day=p.day, identity=("agent-proposal", origin.source_id, p.day, p.time),
                  facts=(fact,), raw_format="agent-proposal", synthetic=origin.synthetic)
