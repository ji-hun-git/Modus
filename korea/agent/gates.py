"""Deterministic gates: decide in code, with no model call, when the agent stays silent or holds.

pre_gate runs before the agent and returns a Decision, or None to pass the event on.
post_gate runs after verification and silences a repeat of something already notified.
Quiet hours are read on the profile's timezone (Asia/Seoul by default) whatever offset an event carries. A clock
with nothing due is silent at any hour; a clock that would act during quiet hours is held and re-evaluated later.
"""
from __future__ import annotations

import dataclasses
import json
import re
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path

from .model import Decision, Episode, Event, Profile, Source, Tree, UpsertResult
from .rules import allergy_matches, deadline_due, screening_episodes
from .verify import fingerprint


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


# Fixed offsets first: no tz database is needed for these, and neither observes daylight saving time.
FIXED_ZONES: dict[str, tzinfo] = {"Asia/Seoul": timezone(timedelta(hours=9)), "UTC": timezone.utc}


def zone(name: str) -> tzinfo:
    """The profile's timezone; an unknown name is refused rather than guessed."""
    if name in FIXED_ZONES:
        return FIXED_ZONES[name]
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception as exc:  # noqa: BLE001 - ZoneInfoNotFoundError, ValueError, missing tz database
        raise ValueError(f"unknown timezone {name!r}") from exc


def in_quiet_hours(at: str, quiet: tuple[str, str], tz: str = "Asia/Seoul") -> bool:
    """True when the moment, on the profile timezone's wall clock, falls in [start, end); start > end spans midnight.

    A timestamp without an offset is read as that timezone's local time.
    """
    where = zone(tz)
    t = datetime.fromisoformat(at)
    t = t.replace(tzinfo=where) if t.tzinfo is None else t.astimezone(where)
    now = t.hour * 60 + t.minute
    start, end = _minutes(quiet[0]), _minutes(quiet[1])
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


def load_profile(path: Path) -> Profile:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return Profile(
        name=raw["name"],
        goals=tuple(raw.get("goals", ())),
        channel=raw.get("channel", "app"),
        quiet_hours=tuple(raw.get("quiet_hours", ("22:00", "07:00"))),  # type: ignore[arg-type]
        lead_days=int(raw.get("lead_days", 14)),
        notify_genetics=bool(raw.get("notify_genetics", False)),
        watch_goals=tuple(raw.get("watch_goals", ())),
        timezone=_checked_zone(str(raw.get("timezone", "Asia/Seoul"))),
        prep_days=_checked_count("prep_days", raw.get("prep_days", 3)),
        digest_time=_checked_time(str(raw.get("digest_time", "20:00"))),
        max_interrupts_per_day=_checked_count("max_interrupts_per_day", raw.get("max_interrupts_per_day", 3)),
    )


def _checked_count(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a whole number >= 0")
    return value


def _checked_time(hhmm: str) -> str:
    if not re.fullmatch(r"\d\d:\d\d", hhmm):  # two-digit HH:MM, so string comparisons with "20:00" are safe
        raise ValueError(f"digest_time {hhmm!r} is not HH:MM")
    if not (0 <= _minutes(hhmm) < 24 * 60 and int(hhmm[3:]) < 60):
        raise ValueError(f"digest_time {hhmm!r} is not a clock time")
    return hhmm


def _checked_zone(name: str) -> str:
    zone(name)  # refuse an unknown timezone when the profile is loaded, not at the first quiet-hours check
    return name


def _d(event: Event, decision: str, reason: str, gate: str) -> Decision:
    return Decision(event.event_id, decision, reason, gate=gate)  # type: ignore[arg-type]


def _episode_gate(event: Event, source: Source, tree: Tree, today: str) -> Decision | None:
    keys = {f.key for f in source.facts}
    scheduled = "calendar.appointment" in keys
    scope = "scope.finding" in keys
    if not (scheduled or scope):
        return None  # pathology reports and amended sources are never silenced here
    for ep in screening_episodes(tree, today):
        if source.source_id not in ep.source_ids:
            continue
        if ep.stage == "closed":
            return _d(event, "silent", "resolved", "episode")
        if scope:
            return _d(event, "silent", "on_track", "episode")  # procedure arrived, pathology pending
        if _appointment_in_time(source, ep):
            return _d(event, "silent", "on_track", "episode")
    return None


def _appointment_in_time(source: Source, ep: Episode) -> bool:
    if not ep.deadline:
        return True
    for f in source.facts:
        if f.key == "calendar.appointment":
            day = f.day or source.recorded_day
            if day and day <= ep.deadline:
                return True
    return False


def pre_gate(event: Event, upsert: UpsertResult | None, source: Source | None, profile: Profile,
             tree: Tree, today: str, *, at: str | None = None, chat: bool = False) -> Decision | None:
    """`chat`: the person asked just now, so quiet hours do not hold the reply; every other gate applies."""
    when = at or event.at
    if event.type == "import_history":
        return _d(event, "silent", "first_import", "import")
    if upsert is not None and upsert.state == "duplicate":
        return _d(event, "silent", "duplicate", "dedupe")
    if source is not None:
        if source.branch == "device" and not ({f.key for f in source.facts} & set(profile.watch_goals)):
            return _d(event, "silent", "irrelevant_branch", "branch")
        if source.branch == "genetics" and not profile.notify_genetics:
            return _d(event, "silent", "preference_off", "preference")
        if allergy_matches(tree, source.source_id):
            return None  # allergy overlaps always reach the agent, even in quiet hours
        held = _episode_gate(event, source, tree, today)
        if held is not None:
            return held
    if event.type == "clock" and not any(ep.stage != "closed" and deadline_due(ep, today, profile.lead_days)
                                         for ep in screening_episodes(tree, today)):
        return _d(event, "silent", "on_track", "clock")  # nothing due: silent at any hour, never a self-hold
    if not chat and in_quiet_hours(when, profile.quiet_hours, profile.timezone):
        return _d(event, "hold", "quiet_hours", "quiet_hours")
    return None


def post_gate(decision: Decision, tree: Tree) -> Decision:
    if decision.verified and decision.decision in ("act", "ask") and tree.was_notified(fingerprint(decision)):
        return dataclasses.replace(decision, decision="silent", reason_code="already_notified",
                                   gate="notified", kakao_draft="", approval="", verified=False, proposal=None)
    return decision
