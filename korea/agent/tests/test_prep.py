"""Visit-prep note: found by code three days ahead, filled by code from the record, one per booking."""
from __future__ import annotations

import dataclasses

from korea.agent.cards import CardRenderer
from korea.agent.model import Citation, Event, Profile
from korea.agent.prep import (as_of, code_items, prep_fingerprint, related_sources, render_note, template_note,
                              upcoming_appointments)
from korea.agent.tests.helpers import (approval, clock, outbox_lines, persona_pipeline, run_deep, run_events, run_more,
                                       trace)

CAL = "file:calendar.ics#1"
SUBJECT = f"e15:prep:{CAL}"
UNTIL_E15 = ["e00", "e02", "e03", "e04", "e06", "e15"]


def notes(decisions):
    return [d for d in decisions if d.reason_code == "visit_prep"]


def write_calendar(pipe, swaps):
    path = pipe.persona_dir / "calendar.ics"
    text = path.read_text(encoding="utf-8")
    for old, new in swaps.items():
        assert old in text
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


def calendar_changed(eid, at):
    return Event(eid, at, "calendar_changed", {"path": "calendar.ics"})


def test_clock_three_days_before_opens_one_template_note(tmp_path):
    pipe = persona_pipeline(tmp_path)
    out = run_events(pipe, UNTIL_E15)
    (note,) = notes(out[SUBJECT])
    assert note.card.title == "진료 준비 노트: 대장내시경 예약 (11/20)"
    assert note.card.body.startswith("기록 기준: 가장 최근 자료의 기록일 ")
    assert [h in note.card.body for h in ("일정", "챙길 것", "의사에게 물을 것", "확인할 기록")] == [True] * 4
    checks = [i for i in note.note if i.section == "check"]
    assert any("아스피린" in c.quote for i in checks for c in i.citations)      # recorded prescription
    assert any("땅콩" in c.quote for i in checks for c in i.citations)          # allergy record
    assert all(i.origin == "code" for i in note.note)
    assert note.approval == "pending" and note.tier == "interrupt" and note.verified
    assert note.citations[0].source_id == CAL and note.citations[0].quote.startswith("일시: 2026-11-20 14:00")
    assert note.card.next_step == "진료 때 물을 질문 1개를 챙겨 가세요."
    assert notes(run_more(pipe, [clock("e15b", "2026-11-18T09:00:00+09:00")])) == []  # one note per appointment


def test_note_says_recorded_prescription_with_its_issue_day_and_never_current_medicine(tmp_path):
    out = run_events(persona_pipeline(tmp_path), UNTIL_E15)
    (note,) = notes(out[SUBJECT])
    texts = [i.text for i in note.note if i.section == "check"]
    assert "기록된 처방: 아스피린 (발행일 2026-09-01)" in texts and "알레르기 기록: 땅콩" in texts
    assert "복용 중" not in " ".join(texts) and "현재 복용" not in note.card.body


def test_template_note_asks_about_the_document_that_names_a_medicine_on_record(tmp_path):
    out = run_events(persona_pipeline(tmp_path), UNTIL_E15)
    (note,) = notes(out[SUBJECT])
    (ask,) = [i for i in note.note if i.section == "ask_doctor"]
    assert ask.text.endswith("?") and "의료진에게 물을 질문 초안" in ask.text
    assert {c.source_id for c in ask.citations} == {"fhir:DocumentReference/prep-1110", "fhir:MedicationRequest/rx-0901"}
    assert "근거: 합성달빛소화기내과의 대장내시경 장정결·시술 안내문 '4. 아스피린" in note.card.body


def test_cancelled_booking_gets_no_note(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e02", "e03", "e04", "e06"])
    write_calendar(pipe, {"STATUS:CONFIRMED": "STATUS:CANCELLED"})
    out = run_more(pipe, [calendar_changed("c1", "2026-11-16T12:00:00+09:00"), clock("e15", "2026-11-17T09:00:00+09:00")])
    assert pipe.tree.source(CAL).status == "cancelled"
    assert notes(out) == [] and upcoming_appointments(pipe.tree, "2026-11-17", 3) == []


def test_moved_booking_gets_a_new_note_and_only_one(tmp_path):
    pipe = persona_pipeline(tmp_path)
    first = notes(run_events(pipe, UNTIL_E15)[SUBJECT])
    assert len(first) == 1
    write_calendar(pipe, {"DTSTART;TZID=Asia/Seoul:20261120T140000": "DTSTART;TZID=Asia/Seoul:20261119T150000",
                            "DTEND;TZID=Asia/Seoul:20261120T150000": "DTEND;TZID=Asia/Seoul:20261119T160000"})
    out = run_more(pipe, [calendar_changed("c1", "2026-11-17T12:00:00+09:00"),
                          clock("c2", "2026-11-18T09:00:00+09:00"), clock("c3", "2026-11-18T10:00:00+09:00")])
    (second,) = notes(out)
    assert second.card.title == "진료 준비 노트: 대장내시경 예약 (11/19)"
    assert second.citations[0].quote.startswith("일시: 2026-11-19 15:00")
    assert second.event_id == f"c2:prep:{CAL}" and second.citations[0] != first[0].citations[0]


def test_past_and_far_bookings_get_no_note(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e02", "e03"])
    for today, expected in (("2026-11-16", []), ("2026-11-17", [CAL]), ("2026-11-20", [CAL]), ("2026-11-21", [])):
        assert [a.source_id for a in upcoming_appointments(pipe.tree, today, 3)] == expected, today
    assert [a.source_id for a in upcoming_appointments(pipe.tree, "2026-11-16", 4)] == [CAL]
    assert notes(run_more(pipe, [clock("c1", "2026-11-16T09:00:00+09:00")])) == []


def test_quiet_hours_hold_then_note_next_morning(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e02", "e03", "e04"])
    early = run_more(pipe, [clock("c1", "2026-11-17T06:30:00+09:00")])
    assert [(d.event_id, d.decision, d.reason_code, d.gate) for d in early if d.reason_code == "quiet_hours"] == [
        (f"c1:prep:{CAL}", "hold", "quiet_hours", "quiet_hours")]
    assert notes(early) == []
    late = run_more(pipe, [clock("c2", "2026-11-17T07:30:00+09:00")])
    (note,) = notes(late)
    assert (note.decision, note.event_id, note.verified) == ("act", f"c2:prep:{CAL}", True)


def test_note_approval_sends_the_code_memo(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, UNTIL_E15)
    assert outbox_lines(tmp_path) == []
    [done] = run_more(pipe, [approval("e16", SUBJECT, "approve", at="2026-11-17T09:05:00+09:00")])
    assert done.approval == "approved"
    [line] = outbox_lines(tmp_path)
    assert line["event_ref"] == SUBJECT
    assert line["text"] == "진료 준비 노트: 대장내시경 예약 11/20. 일정 1 · 챙길 것 0 · 질문 1 · 확인 4. 자세한 내용은 앱에서."


def test_an_approval_on_the_clock_id_never_answers_the_note(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, UNTIL_E15)
    assert run_more(pipe, [approval("a1", "e15", "approve")]) == []
    assert outbox_lines(tmp_path) == []
    assert trace(tmp_path, "a1")["note"] == "no_pending_draft"


def test_over_the_daily_cap_the_note_goes_to_the_digest_without_a_draft(tmp_path):
    out = run_events(persona_pipeline(tmp_path, max_interrupts_per_day=0), UNTIL_E15)
    (note,) = notes(out[SUBJECT])
    assert (note.tier, note.kakao_draft, note.approval, note.verified) == ("digest", "", "", True)
    assert notes(run_more(out.pipe, [clock("e15b", "2026-11-17T09:30:00+09:00")])) == []  # still one note


def test_an_app_channel_note_has_no_draft(tmp_path):
    out = run_events(persona_pipeline(tmp_path, channel="app"), UNTIL_E15)
    (note,) = notes(out[SUBJECT])
    assert (note.kakao_draft, note.approval, note.tier) == ("", "", "interrupt")


def test_trace_keeps_no_note_text(tmp_path):
    run_events(persona_pipeline(tmp_path), UNTIL_E15)
    line = trace(tmp_path, SUBJECT, "visit_prep")
    assert (line["gate"], line["tier"], line["runner"], line["verified"]) == ("agent", "interrupt", "template", True)
    assert line["verifier"] == [] and line["trigger"] == "e15"
    text = (tmp_path / "trace.jsonl").read_text(encoding="utf-8")
    assert "진료 준비 노트" not in text and "땅콩" not in text


def test_fingerprint_is_the_appointment_and_its_quote_only(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e02", "e03"])
    (a,) = upcoming_appointments(pipe.tree, "2026-11-17", 3)
    import hashlib
    assert prep_fingerprint(a) == hashlib.sha256(f"visit_prep|{CAL}|{a.quote}".encode()).hexdigest()
    assert (a.day, a.time, a.title, a.issuer) == ("2026-11-20", "14:00", "대장내시경 예약", "합성달빛소화기내과")
    assert not pipe.tree.was_notified(prep_fingerprint(a))


def test_code_items_and_related_sources_follow_the_record(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e02", "e03", "e04", "e06", "e17"])
    (a,) = upcoming_appointments(pipe.tree, "2026-11-18", 3)
    items = code_items(pipe.tree, a)
    assert [i.section for i in items] == ["schedule", "check", "check", "check", "check"]
    assert items[0].text == "대장내시경 예약, 2026-11-20 14:00"
    assert Citation(CAL, "일정: 대장내시경 예약 (합성달빛소화기내과)") in items[0].citations
    assert [i.text for i in items[1:]] == ["기록된 처방: 아스피린 (발행일 2026-09-01)",
                                           "기록된 처방: 아목시실린수화물 (발행일 2026-11-12)",
                                           "알레르기 기록: 페니실린계 항생제", "알레르기 기록: 땅콩"]
    related = {s.source_id for s in related_sources(pipe.tree, a, "2026-11-18")}
    # same issuer (the guide) or same screening case (the FIT result); the unsigned alimtalk and the rest are not
    assert related == {"fhir:DocumentReference/prep-1110", "fhir:Observation/fit-1006"}
    assert as_of(pipe.tree) == "2026-11-12"
    note = render_note(a, template_note(pipe.tree, a, {"related": [pipe.tree.source("fhir:DocumentReference/prep-1110")]}),
                       "2026-11-12", CardRenderer(pipe.tree))
    assert note.body.splitlines()[0] == "기록 기준: 가장 최근 자료의 기록일 2026-11-12"


def test_inactive_prescriptions_and_allergies_are_not_listed(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e03"])
    (a,) = upcoming_appointments(pipe.tree, "2026-11-17", 3)
    for src in pipe.tree.sources():
        if src.branch == "medication" or src.source_id.startswith("fhir:Allergy"):
            pipe.tree.upsert(dataclasses.replace(src, status="inactive" if src.branch == "allergy" else "completed",
                                                 text=src.text + "\n"), "2026-11-10T09:00:00+09:00")
    assert [i.section for i in code_items(pipe.tree, a)] == ["schedule", "check"]  # only the self-written peanut note


def test_card_without_questions_points_at_the_records(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e03"])
    (a,) = upcoming_appointments(pipe.tree, "2026-11-17", 3)
    card = render_note(a, code_items(pipe.tree, a), "2026-10-20", CardRenderer(pipe.tree))
    assert card.next_step == "노트의 기록을 진료 전에 확인해 보세요."


def test_deep_runner_builds_the_same_code_only_note_without_a_model_call(tmp_path):
    ids = ["e00", "e02", "e03", "e15"]  # no document reaches the model: the script is empty
    template = notes(run_events(persona_pipeline(tmp_path / "t"), ids)[SUBJECT])[0]
    deep = notes(run_deep(tmp_path / "d", ids, script=[])[SUBJECT])
    assert len(deep) == 1
    assert deep[0].card == template.card and deep[0].note == template.note
    assert trace(tmp_path / "d", SUBJECT, "visit_prep")["runner"].startswith("deep_agent:")


def test_prescription_items_name_the_medicine_and_omit_an_empty_issue_day(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00", "e03", "e06"])
    (a,) = upcoming_appointments(pipe.tree, "2026-11-17", 3)
    texts = [i.text for i in code_items(pipe.tree, a) if i.text.startswith("기록된 처방")]
    assert texts == ["기록된 처방: 아스피린 (발행일 2026-09-01)", "기록된 처방: 아목시실린수화물 (발행일 2026-11-12)"]
    src = pipe.tree.source("fhir:MedicationRequest/rx-0901")
    pipe.tree.upsert(dataclasses.replace(src, recorded_day="", text=src.text + "\n"), "2026-11-13T09:00:00+09:00")
    texts = [i.text for i in code_items(pipe.tree, a) if i.text.startswith("기록된 처방")]
    assert "기록된 처방: 아스피린" in texts and not any("()" in t or "발행일 )" in t for t in texts)


def test_a_due_screening_deadline_becomes_a_verified_schedule_item(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, ["e00"])  # a positive FIT, no colonoscopy booked: the deadline stays open
    text = (pipe.persona_dir / "calendar.ics").read_text(encoding="utf-8")
    for old, new in (("20261120T140000", "20270119T100000"), ("20261120T150000", "20270119T110000"),
                     ("대장내시경 예약", "내과 진료 예약"), ("scope-20261120-0208", "visit-20270119-0001")):
        assert old in text
        text = text.replace(old, new)
    (pipe.persona_dir / "visit.ics").write_text(text, encoding="utf-8")
    run_more(pipe, [Event("v1", "2027-01-10T09:00:00+09:00", "calendar_changed", {"path": "visit.ics"})])
    out = run_more(pipe, [clock("c1", "2027-01-17T09:00:00+09:00")])
    (note,) = notes(out)
    assert note.verified and note.card.title == "진료 준비 노트: 내과 진료 예약 (1/19)"
    (item,) = [i for i in note.note if i.text.startswith("대장검진 2단계 기한")]
    assert item.section == "schedule" and item.text == "대장검진 2단계 기한: 2027-01-31"
    assert note.citations[0].source_id == "file:visit.ics#1"  # the appointment is always the first citation
    assert "근거: " in note.card.body and "분변잠혈검사 결과: 양성" in note.card.body


class RaisingPrep:
    """A runner whose prep fails; everything else is the template's."""

    def __init__(self, tree, profile):
        from korea.agent.cards import TemplateRunner
        self.inner = TemplateRunner(tree, profile)
        self.label = "raising"

    def __call__(self, event, ctx):
        return self.inner(event, ctx)

    def prep(self, event, ctx):
        raise RuntimeError("scripted prep failure with 땅콩")


def test_a_failing_prep_holds_that_booking_and_the_clock_still_sends_its_digest(tmp_path):
    pipe = persona_pipeline(tmp_path, RaisingPrep, max_interrupts_per_day=0)  # the e04 act waits for the digest
    run_events(pipe, ["e00", "e02", "e03", "e04"])
    out = run_more(pipe, [clock("c1", "2026-11-17T20:30:00+09:00")])
    (hold,) = [d for d in out if d.event_id == f"c1:prep:{CAL}"]
    assert (hold.decision, hold.reason_code, hold.gate, hold.trace_id) == ("hold", "agent_error", "agent", hold.event_id)
    assert [d.event_id for d in out if d.reason_code == "digest"] == ["c1:digest"]
    line = trace(tmp_path, hold.event_id)
    assert line["agent_error"] == "RuntimeError" and "땅콩" not in (tmp_path / "trace.jsonl").read_text(encoding="utf-8")
    assert not pipe.tree.was_notified(prep_fingerprint(upcoming_appointments(pipe.tree, "2026-11-17", 3)[0]))
    from korea.agent.cards import TemplateRunner
    pipe.runner = TemplateRunner(pipe.tree, pipe.profile)
    (note,) = notes(run_more(pipe, [clock("c2", "2026-11-17T21:00:00+09:00")]))
    assert note.verified and note.event_id == f"c2:prep:{CAL}"
