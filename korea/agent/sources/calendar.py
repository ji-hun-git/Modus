"""iCalendar (RFC 5545) -> one calendar Source per VEVENT. Lines are unfolded; text values unescaped."""
from __future__ import annotations

from datetime import datetime, timezone
import re

from korea.agent.model import Source

from ._common import KST, TextBuilder, nfc

STATUS = {"CANCELLED": "cancelled", "TENTATIVE": "preliminary"}


def _unescape(value: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value)


def _content_lines(raw: str) -> list[tuple[str, dict, str]]:
    text = nfc(raw.lstrip("﻿")).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n[ \t]", "", text)  # RFC 5545 3.1 unfolding
    out = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        match = re.match(r"^(?P<name>[A-Za-z0-9-]+)(?P<params>(?:;[^:]*)?):(?P<value>.*)$", line)
        if not match:
            raise ValueError("unreadable iCalendar content line")
        params = {}
        for part in filter(None, match.group("params").split(";")):
            key, _, val = part.partition("=")
            params[key.upper()] = val.strip('"')
        out.append((match.group("name").upper(), params, match.group("value")))
    return out


def _moment(value: str, params: dict) -> tuple[str, str]:
    """(YYYY-MM-DD, HH:MM or '') in KST for a DTSTART/DTEND value."""
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date().isoformat(), ""
    utc = value.endswith("Z")
    moment = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    if utc:
        moment = moment.replace(tzinfo=timezone.utc).astimezone(KST)
    elif params.get("TZID") not in (None, "Asia/Seoul"):
        try:
            from zoneinfo import ZoneInfo
            moment = moment.replace(tzinfo=ZoneInfo(params["TZID"])).astimezone(KST)
        except Exception as exc:  # unknown zone: refuse rather than guess the day
            raise ValueError(f"unknown TZID {params['TZID']!r}") from exc
    return moment.date().isoformat(), moment.strftime("%H:%M")


def parse(raw: str, filename: str) -> list[Source]:
    lines = _content_lines(raw)
    if not lines or lines[0][0] != "BEGIN" or lines[0][2].upper() != "VCALENDAR":
        raise ValueError("not an iCalendar file")
    events, current, depth = [], None, []
    for name, params, value in lines:
        if name == "BEGIN":
            depth.append(value.upper())
            if value.upper() == "VEVENT":
                current = {}
        elif name == "END":
            if not depth or depth.pop() != value.upper():
                raise ValueError("unbalanced iCalendar components")
            if value.upper() == "VEVENT":
                events.append(current)
                current = None
        elif current is not None and depth and depth[-1] == "VEVENT":
            current.setdefault(name, (params, value))
    if not events:
        raise ValueError("iCalendar file without VEVENT")
    sources = []
    for number, event in enumerate(events, 1):
        summary = _unescape(event.get("SUMMARY", ({}, ""))[1])
        if "DTSTART" not in event or not summary:
            raise ValueError("VEVENT without DTSTART or SUMMARY")
        day, start = _moment(event["DTSTART"][1], event["DTSTART"][0])
        end = _moment(event["DTEND"][1], event["DTEND"][0])[1] if "DTEND" in event else ""
        organizer = event.get("ORGANIZER", ({}, ""))[0].get("CN", "")
        location = _unescape(event.get("LOCATION", ({}, ""))[1])
        status = event.get("STATUS", ({}, ""))[1].upper()
        issuer = organizer or location
        doc = TextBuilder()
        doc.line("일정 (iCalendar)")
        span = doc.field("일정", summary)
        when = day if not start else f"{day} {start}–{end} (KST)" if end else f"{day} {start} (KST)"
        doc.field("일시", when)
        doc.field("장소", location)
        doc.field("주최", organizer)
        doc.field("상태", status)
        doc.field("메모", _unescape(event.get("DESCRIPTION", ({}, ""))[1]))
        doc.fact(span, "calendar.appointment", "appointment", summary, day=day)
        text, facts = doc.build()
        uid = event.get("UID", ({}, ""))[1]
        sources.append(Source(source_id=f"file:{filename}#{number}", branch="calendar", title=summary, issuer=issuer,
                              text=text, recorded_day=day, identity=("file", "calendar", issuer, uid or filename),
                              status=STATUS.get(status, "final"), facts=facts, raw_format="ics", synthetic=True))
    return sources
