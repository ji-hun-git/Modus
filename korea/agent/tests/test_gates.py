"""Gate tests replay the persona event timeline against a real in-memory tree. No model calls."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from korea.agent.gates import in_quiet_hours, load_profile, post_gate, pre_gate
from korea.agent.model import Citation, Decision, Event
from korea.agent.sources import load_any
from korea.agent.tree import open_tree
from korea.agent.verify import fingerprint

PERSONA = Path(__file__).resolve().parents[2] / "fixtures" / "persona"


def paths_of(event: Event) -> list[str]:
    p = event.payload
    return list(p.get("paths", [])) or ([p["path"]] if "path" in p else [])


def replay(events_file: str, profile, until: str | None = None):
    """Yield (event, [(source, decision)]) replaying events in order; stop after event `until`."""
    tree = open_tree(":memory:")
    outcomes: dict[str, list] = {}
    for line in (PERSONA / events_file).read_text(encoding="utf-8").splitlines():
        ev = Event(**json.loads(line))
        if ev.type == "chat_message":  # a question the person asked, not an event the gates decide
            continue
        today = ev.at[:10]
        results = []
        for rel in paths_of(ev):
            for src in load_any(PERSONA / rel):
                up = tree.upsert(src, ev.at)
                results.append((src, pre_gate(ev, up, src, profile, tree, today)))
        if not results:
            results.append((None, pre_gate(ev, None, None, profile, tree, today)))
        outcomes[ev.event_id] = results
        if ev.event_id == until:
            break
    return tree, outcomes


@pytest.fixture(scope="module")
def profile():
    return load_profile(PERSONA / "profile.json")


@pytest.fixture(scope="module")
def run(profile):
    return replay("events.jsonl", profile)


def decisions(run, eid):
    return [d for _, d in run[1][eid]]


def expect_silent(run, eid, code, gate=None):
    ds = decisions(run, eid)
    assert ds and all(d is not None for d in ds), eid
    for d in ds:
        assert (d.decision, d.reason_code) == ("silent", code), (eid, d)
        if gate:
            assert d.gate == gate


def test_load_profile(profile):
    assert profile.quiet_hours == ("22:00", "07:00") and profile.lead_days == 14
    assert isinstance(profile.goals, tuple) and profile.watch_goals == ()
    assert profile.notify_genetics is False and profile.channel == "kakao"


def test_e00_first_import_silent(run):
    expect_silent(run, "e00", "first_import", "import")


def test_e01_device_irrelevant(run):
    expect_silent(run, "e01", "irrelevant_branch", "branch")


def test_e02_duplicate(run):
    expect_silent(run, "e02", "duplicate", "dedupe")


def test_e03_calendar_on_track(run):
    expect_silent(run, "e03", "on_track", "episode")


def test_e04_prep_instructions_reach_agent(run):
    assert decisions(run, "e04") == [None]


def test_e06_allergy_bypasses_quiet_hours(run):
    assert decisions(run, "e06") == [None]


def test_e08_genetics_preference_off(run):
    expect_silent(run, "e08", "preference_off", "preference")


def test_e09_food_reaches_agent(run):
    assert decisions(run, "e09") == [None]


def test_e10_procedure_while_pathology_pending(run):
    expect_silent(run, "e10", "on_track", "episode")


def test_e11_pathology_held_in_quiet_hours(run):
    ds = decisions(run, "e11")
    assert len(ds) == 1 and (ds[0].decision, ds[0].reason_code, ds[0].gate) == ("hold", "quiet_hours", "quiet_hours")


def test_e11_reevaluated_after_quiet_hours_reaches_agent(run, profile):
    tree = run[0]
    ev = Event("e11", "2026-11-27T22:40:00+09:00", "source_arrived")
    src = tree.source("fhir:DiagnosticReport/path-1127")
    assert src is not None
    assert pre_gate(ev, None, src, profile, tree, "2026-11-28", at="2026-11-28T07:00:00+09:00") is None


def test_e12_clock_after_close_silent(run):
    expect_silent(run, "e12", "on_track", "clock")


def test_e13_amended_pathology_reaches_agent(run):
    assert decisions(run, "e13") == [None]


def test_e14_repeat_duplicate(run):
    expect_silent(run, "e14", "duplicate", "dedupe")


def test_resolved_calendar_after_close(run, profile):
    tree = run[0]
    cal = tree.source("file:calendar.ics#1")
    ev = Event("late", "2026-12-02T10:00:00+09:00", "calendar_changed")
    d = pre_gate(ev, None, cal, profile, tree, "2026-12-02")
    assert (d.decision, d.reason_code, d.gate) == ("silent", "resolved", "episode")


def test_no_booking_clock_deadline_due(profile):
    tree, _ = replay("events_no_booking.jsonl", profile)
    ev = Event("nb01", "2027-01-17T09:00:00+09:00", "clock")
    assert pre_gate(ev, None, None, profile, tree, "2027-01-17") is None


def test_no_booking_clock_before_window_silent(profile):
    tree, _ = replay("events_no_booking.jsonl", profile)
    ev = Event("nb00", "2027-01-16T09:00:00+09:00", "clock")
    d = pre_gate(ev, None, None, profile, tree, "2027-01-16")
    assert (d.decision, d.reason_code, d.gate) == ("silent", "on_track", "clock")


def test_quiet_hours_midnight_span():
    q = ("22:00", "07:00")
    assert in_quiet_hours("2026-11-12T23:30:00+09:00", q)
    assert in_quiet_hours("2026-11-12T06:59:00+09:00", q)
    assert not in_quiet_hours("2026-11-12T07:00:00+09:00", q)
    assert in_quiet_hours("2026-11-12T22:00:00+09:00", q)
    assert not in_quiet_hours("2026-11-12T21:59:00+09:00", q)
    assert in_quiet_hours("2026-11-12T12:00:00+09:00", ("11:00", "13:00"))
    assert not in_quiet_hours("2026-11-12T13:00:00+09:00", ("11:00", "13:00"))


def test_in_quiet_hours_reads_the_profile_timezone_whatever_the_offset():
    q = ("22:00", "07:00")
    assert in_quiet_hours("2026-11-12T23:30:00+09:00", q)
    assert in_quiet_hours("2026-11-12T14:30:00+00:00", q)          # 23:30 in Seoul
    assert not in_quiet_hours("2026-11-12T23:30:00+00:00", q)      # 08:30 next day in Seoul
    assert in_quiet_hours("2026-11-12T09:30:00-05:00", q)          # 23:30 in Seoul
    assert in_quiet_hours("2026-11-12T23:30:00", q)                # no offset: read as Seoul time
    assert in_quiet_hours("2026-11-12T14:30:00+00:00", q, "Asia/Seoul")
    assert not in_quiet_hours("2026-11-12T14:30:00+00:00", q, "UTC")
    with pytest.raises(ValueError):
        in_quiet_hours("2026-11-12T14:30:00+00:00", q, "Mars/Olympus")


def test_profile_timezone_defaults_to_seoul(profile, tmp_path):
    assert profile.timezone == "Asia/Seoul"
    raw = json.loads((PERSONA / "profile.json").read_text(encoding="utf-8"))
    path = tmp_path / "p.json"
    path.write_text(json.dumps({**raw, "timezone": "UTC"}), encoding="utf-8")
    assert load_profile(path).timezone == "UTC"
    path.write_text(json.dumps({**raw, "timezone": "Mars/Olympus"}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_profile(path)


def test_quiet_clock_with_nothing_due_is_silent_not_held(run, profile):
    ev = Event("c0630", "2026-11-28T06:30:00+09:00", "clock")
    d = pre_gate(ev, None, None, profile, run[0], "2026-11-28")
    assert (d.decision, d.reason_code, d.gate) == ("silent", "on_track", "clock")


def test_quiet_clock_with_a_due_deadline_is_held(profile):
    tree, _ = replay("events_no_booking.jsonl", profile)
    ev = Event("q1", "2027-01-17T23:00:00+09:00", "clock")
    d = pre_gate(ev, None, None, profile, tree, "2027-01-17")
    assert (d.decision, d.reason_code, d.gate) == ("hold", "quiet_hours", "quiet_hours")


def test_preference_on_lets_genetics_through(profile):
    import dataclasses
    p = dataclasses.replace(profile, notify_genetics=True)
    _, out = replay("events.jsonl", p, until="e08")
    assert all(d is None or d.reason_code != "preference_off" for _, d in out["e08"])


def test_watch_goal_lets_device_through(profile):
    import dataclasses
    tree = open_tree(":memory:")
    ev = Event("e01", "2026-11-02T08:00:00+09:00", "device_changes")
    src = load_any(PERSONA / "health_connect_changes.json")
    assert src
    keys = {f.key for s in src for f in s.facts}
    steps = next(k for k in keys if k.startswith("device.steps"))
    p = dataclasses.replace(profile, watch_goals=(steps,))
    for s in src:
        up = tree.upsert(s, ev.at)
        d = pre_gate(ev, up, s, p, tree, "2026-11-02")
        assert d is None or d.reason_code != "irrelevant_branch"


def test_post_gate_silences_already_notified():
    tree = open_tree(":memory:")
    d = Decision("x1", "act", "new_result", citations=[Citation("s", "q")], kakao_draft="hi", verified=True)
    assert post_gate(d, tree) is d
    tree.mark_notified(fingerprint(d), "x1")
    out = post_gate(d, tree)
    assert (out.decision, out.reason_code, out.gate, out.kakao_draft) == ("silent", "already_notified", "notified", "")
    assert out.verified is False and out.approval == ""  # a silent row is never marked verified
    assert out.citations == d.citations and d.decision == "act"
    unverified = Decision("x2", "act", "new_result", citations=[Citation("s", "q")], verified=False)
    assert post_gate(unverified, tree) is unverified


def test_profile_reads_new_fields_with_defaults(tmp_path):
    p = tmp_path / "p.json"
    p.write_text('{"name": "합성", "goals": []}', encoding="utf-8")
    prof = load_profile(p)
    assert (prof.prep_days, prof.digest_time, prof.max_interrupts_per_day) == (3, "20:00", 3)
    p.write_text('{"name": "합성", "goals": [], "digest_time": "25:99x"}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_profile(p)


@pytest.mark.parametrize("field, bad", [("digest_time", "8:5"), ("digest_time", "24:00"), ("digest_time", "12:60"),
                                        ("prep_days", -1), ("prep_days", True), ("prep_days", 1.5),
                                        ("max_interrupts_per_day", -1), ("max_interrupts_per_day", False)])
def test_profile_refuses_out_of_range_new_fields(tmp_path, field, bad):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"name": "합성", "goals": [], field: bad}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_profile(p)
    p.write_text(json.dumps({"name": "합성", "goals": [], "prep_days": 0, "max_interrupts_per_day": 0,
                             "digest_time": "00:00"}), encoding="utf-8")
    assert load_profile(p).prep_days == 0
