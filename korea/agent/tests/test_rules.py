"""Rules tests run on the real persona fixtures loaded into an in-memory tree."""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from korea.agent.model import Episode, Fact, Quote, Source
from korea.agent.rules import (allergy_matches, deadline_due, document_medication_mentions, genetic_diff,
                               record_links, screening_episodes)
from korea.agent.sources import load_any
from korea.agent.tree import open_tree

PERSONA = Path(__file__).resolve().parents[2] / "fixtures" / "persona"
HISTORY = ["fhir/history_bundle.json", "nhis_checkup_2024.csv", "dtc_dna_2022.txt", "self_allergy_note.txt",
           "rules/cancer_screening_criteria.txt"]
FIT_ID = "fhir:Observation/fit-1006"
RX_AMOX = "fhir:MedicationRequest/rx-1112"
RX_ASA = "fhir:MedicationRequest/rx-0901"
ALLERGY_PCN = "fhir:AllergyIntolerance/allergy-0012"
ALLERGY_SELF = "file:self_allergy_note.txt#1"
FOOD = "file:food_label_snack.txt#1"
PREP = "fhir:DocumentReference/prep-1110"
CAL = "file:calendar.ics#1"
SCOPE = "fhir:Procedure/scope-1120"
PATH = "fhir:DiagnosticReport/path-1127"
RULE = "file:cancer_screening_criteria.txt#1"


def load(tree, rels):
    for rel in rels:
        for s in load_any(PERSONA / rel):
            tree.upsert(s, "2026-11-01T09:00:00+09:00")


@pytest.fixture
def tree():
    t = open_tree(":memory:")
    yield t
    t.close()


@pytest.fixture
def full(tree):
    load(tree, HISTORY + ["fhir/fit_repeat.json", "calendar.ics", "fhir/prep_instructions.json",
                          "fhir/amoxicillin_request.json", "food_label_snack.txt",
                          "fhir/colonoscopy_procedure.json", "fhir/pathology_report.json"])
    return tree


def only(episodes):
    assert len(episodes) == 1
    return episodes[0]


def test_positive_fit_2026_deadline_2027_01_31(tree):
    load(tree, HISTORY)
    ep = only(screening_episodes(tree, "2026-12-10"))
    assert ep.episode_id == f"colorectal:{FIT_ID}"
    assert ep.kind == "colorectal_screening"
    assert ep.stage == "fit_positive"
    assert ep.deadline == "2027-01-31"
    assert ep.rule_citation.source_id == RULE
    assert ep.rule_citation.quote in tree.source(RULE).text
    assert "다음 연도 1월말까지" in ep.rule_citation.quote


def test_episode_stages_progress_through_persona_timeline(tree):
    load(tree, HISTORY)
    assert only(screening_episodes(tree, "2026-11-01")).stage == "fit_positive"
    load(tree, ["calendar.ics"])
    ep = only(screening_episodes(tree, "2026-11-05"))
    assert ep.stage == "scope_scheduled" and ep.source_ids == (FIT_ID, CAL)
    load(tree, ["fhir/colonoscopy_procedure.json"])
    ep = only(screening_episodes(tree, "2026-11-20"))
    assert ep.stage == "scope_done" and ep.source_ids == (FIT_ID, CAL, SCOPE)
    load(tree, ["fhir/pathology_report.json"])
    ep = only(screening_episodes(tree, "2026-11-27"))
    assert ep.stage == "closed" and ep.source_ids == (FIT_ID, CAL, SCOPE, PATH)


def test_episode_closed_after_pathology(full):
    assert only(screening_episodes(full, "2026-12-10")).stage == "closed"


def test_amended_pathology_keeps_episode_closed(full):
    load(full, ["fhir/pathology_amended.json", "fhir/pathology_amended_repeat.json"])
    ep = only(screening_episodes(full, "2026-12-10"))
    assert ep.stage == "closed"
    assert ep.source_ids.count(PATH) == 1


def test_negative_fit_makes_no_episode(tree):
    s = load_any(PERSONA / "fhir/history_bundle.json")[0]
    text = s.text.replace("양성", "음성")
    q = s.facts[0].quote
    start = text.index("음성")
    fact = dataclasses.replace(s.facts[0], value="음성", quote=Quote(start, start + 2, "음성"))
    tree.upsert(dataclasses.replace(s, text=text, facts=(fact,)), "2026-11-01T09:00:00+09:00")
    assert screening_episodes(tree, "2026-12-10") == []


def test_no_deadline_when_rule_missing(tree):
    load(tree, ["fhir/history_bundle.json"])
    ep = only(screening_episodes(tree, "2026-12-10"))
    assert ep.deadline == "" and ep.rule_citation is None


def test_no_deadline_when_rule_text_unverified(tree):
    load(tree, ["fhir/history_bundle.json"])
    text = "확인 필요: 암검진 실시기준 원문을 아직 확인하지 못함"
    fact = Fact(key="rule.colorectal_second_stage", kind="deadline", value=text, quote=Quote(0, len(text), text))
    tree.upsert(Source(source_id="file:rule_unverified#1", branch="note", title="합성 규정 메모", issuer="합성",
                       text=text, recorded_day="2026-01-01", identity=("rule-unverified",), facts=(fact,)),
                "2026-11-01T09:00:00+09:00")
    ep = only(screening_episodes(tree, "2026-12-10"))
    assert ep.deadline == "" and ep.rule_citation is None


def test_amoxicillin_matches_penicillin_allergy_with_both_citations(full):
    ms = allergy_matches(full, RX_AMOX)
    assert len(ms) == 1
    m = ms[0]
    assert m.kind == "medication_allergy"
    assert m.left.source_id == RX_AMOX and m.right.source_id == ALLERGY_PCN
    assert m.left.quote in full.source(RX_AMOX).text and m.right.quote in full.source(ALLERGY_PCN).text
    assert "아목시실린" in m.left.quote and "페니실린" in m.right.quote
    assert m.basis == "ATC J01CA04 ⊂ J01C"


def test_food_label_peanut_matches_self_allergy(full):
    ms = allergy_matches(full, FOOD)
    assert len(ms) == 1
    m = ms[0]
    assert m.kind == "food_allergy" and m.basis == "ALLERGEN peanut"
    assert m.left.source_id == FOOD and m.right.source_id == ALLERGY_SELF
    assert "땅콩" in m.left.quote and "땅콩" in m.right.quote
    assert m.left.quote in full.source(FOOD).text and m.right.quote in full.source(ALLERGY_SELF).text


def test_no_match_for_unrelated_drug(full):
    assert allergy_matches(full, RX_ASA) == []
    assert allergy_matches(full, PREP) == []
    assert allergy_matches(full, "missing") == []


def test_prep_doc_mentions_current_aspirin(full):
    ms = document_medication_mentions(full, PREP)
    assert len(ms) == 1
    m = ms[0]
    assert m.kind == "document_mentions_medication"
    assert m.left.source_id == PREP and m.right.source_id == RX_ASA
    assert m.left.quote in full.source(PREP).text and m.right.quote in full.source(RX_ASA).text
    assert "아스피린" in m.left.quote and "아스피린" in m.right.quote
    assert document_medication_mentions(full, RX_AMOX) == []


def test_deadline_due_respects_lead_days():
    ep = Episode("e", "colorectal_screening", "fit_positive", ("a",), deadline="2027-01-31")
    assert deadline_due(ep, "2027-01-17", 14) is True      # exactly 14 days before
    assert deadline_due(ep, "2027-01-16", 14) is False     # 15 days before
    assert deadline_due(ep, "2027-01-31", 14) is True      # due day
    assert deadline_due(ep, "2027-02-01", 14) is False     # past
    assert deadline_due(dataclasses.replace(ep, stage="scope_scheduled"), "2027-01-20", 14) is False
    assert deadline_due(dataclasses.replace(ep, stage="closed"), "2027-01-20", 14) is False
    assert deadline_due(dataclasses.replace(ep, deadline=""), "2027-01-20", 14) is False


def test_record_links_is_idempotent(full):
    eps = screening_episodes(full, "2026-12-10")
    ms = allergy_matches(full, RX_AMOX) + allergy_matches(full, FOOD) + document_medication_mentions(full, PREP)
    record_links(full, eps, ms)
    n = len(full.graph()["edges"])
    record_links(full, eps, ms)
    assert len(full.graph()["edges"]) == n
    rels = {(e["src"], e["rel"], e["dst"]) for e in full.graph()["edges"]}
    assert (f"source:{FIT_ID}", "PRECEDES", f"source:{CAL}") in rels
    assert (f"source:{SCOPE}", "PRECEDES", f"source:{PATH}") in rels
    assert (f"source:{PATH}", "PART_OF", f"episode:colorectal:{FIT_ID}") in rels
    assert (f"source:{RX_AMOX}", "MATCHES_ALLERGY", f"source:{ALLERGY_PCN}") in rels
    assert (f"source:{FOOD}", "MATCHES_ALLERGY", f"source:{ALLERGY_SELF}") in rels
    assert (f"source:{PREP}", "MENTIONS_MEDICATION", f"source:{RX_ASA}") in rels
    ev = [x for x in full.neighbors(f"source:{RX_AMOX}") if x["rel"] == "MATCHES_ALLERGY"][0]["evidence"]
    assert ev["basis"] == "ATC J01CA04 ⊂ J01C" and ev["left"]["source_id"] == RX_AMOX


def _with_day(source, key, day):
    facts = tuple(dataclasses.replace(f, day=day) if f.key == key else f for f in source.facts)
    return dataclasses.replace(source, facts=facts, recorded_day=day if day != "" else source.recorded_day)


@pytest.mark.parametrize("bad", ["미상", "unknown", "2026-9-5", "2026.11.05"])
def test_malformed_fit_day_gives_episode_without_deadline(tree, bad):
    load(tree, HISTORY[1:])
    fit = load_any(PERSONA / "fhir/history_bundle.json")[0]
    tree.upsert(_with_day(fit, "fit.result", bad), "2026-11-01T09:00:00+09:00")
    ep = only(screening_episodes(tree, "2026-12-10"))
    assert ep.stage == "fit_positive" and ep.deadline == "" and ep.rule_citation is None


@pytest.mark.parametrize("bad", ["미정", "2026.11.20", "2026-11-5"])
def test_malformed_appointment_day_does_not_advance_stage(tree, bad):
    load(tree, HISTORY)
    cal = load_any(PERSONA / "calendar.ics")[0]
    tree.upsert(_with_day(cal, "calendar.appointment", bad), "2026-11-05T12:00:00+09:00")
    ep = only(screening_episodes(tree, "2026-12-10"))
    assert ep.stage == "fit_positive" and ep.source_ids == (FIT_ID,)


def test_deadline_due_false_for_unparseable_input():
    ep = Episode("e", "colorectal_screening", "fit_positive", ("a",), deadline="2027-01-31")
    assert deadline_due(ep, "미정", 14) is False
    assert deadline_due(dataclasses.replace(ep, deadline="2027.01.31"), "2027-01-20", 14) is False
    assert deadline_due(dataclasses.replace(ep, deadline="2027-01-31"), "2027-01-20T09:00:00+09:00", 14) is True


# ---- record status, booking and rule-sentence seams ----------------------------------------------
import json  # noqa: E402

CALENDAR_ICS = (PERSONA / "calendar.ics").read_text(encoding="utf-8")


def bundle_with(tmp_path, resource_id: str, change) -> Path:
    data = json.loads((PERSONA / "fhir/history_bundle.json").read_text(encoding="utf-8"))
    for entry in data["entry"]:
        if entry["resource"].get("id") == resource_id:
            change(entry["resource"])
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def load_bundle(tree, path):
    for s in load_any(path):
        tree.upsert(s, "2026-11-01T09:00:00+09:00")
    load(tree, HISTORY[1:] + ["fhir/amoxicillin_request.json", "fhir/prep_instructions.json"])


@pytest.mark.parametrize("field, code", [("verificationStatus", "refuted"), ("verificationStatus", "entered-in-error"),
                                         ("clinicalStatus", "inactive"), ("clinicalStatus", "resolved")])
def test_refuted_or_inactive_allergy_is_not_matched(tree, tmp_path, field, code):
    def change(r):
        r[field] = {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/allergyintolerance-"
                                          + ("verification" if field == "verificationStatus" else "clinical"),
                                "code": code}]}
    load_bundle(tree, bundle_with(tmp_path, "allergy-0012", change))
    assert tree.source(ALLERGY_PCN).status == code
    assert allergy_matches(tree, RX_AMOX) == []


def test_active_confirmed_allergy_still_matches(tree, tmp_path):
    load_bundle(tree, bundle_with(tmp_path, "allergy-0012", lambda r: None))
    assert tree.source(ALLERGY_PCN).status == "active"
    assert [m.right.source_id for m in allergy_matches(tree, RX_AMOX)] == [ALLERGY_PCN]


@pytest.mark.parametrize("status, matched", [("active", True), ("on-hold", True), ("completed", False),
                                             ("stopped", False), ("cancelled", False), ("entered-in-error", False)])
def test_medication_mentions_only_current_prescriptions(tree, tmp_path, status, matched):
    load_bundle(tree, bundle_with(tmp_path, "rx-0901", lambda r: r.update(status=status)))
    assert bool(document_medication_mentions(tree, PREP)) is matched


def calendar(tmp_path, *, status="CONFIRMED", start="20261120T140000", folder="first") -> Path:
    text = CALENDAR_ICS.replace("STATUS:CONFIRMED", f"STATUS:{status}").replace("20261120T140000", start)
    (tmp_path / folder).mkdir(exist_ok=True)
    path = tmp_path / folder / "calendar.ics"  # a re-export of the same calendar file
    path.write_text(text, encoding="utf-8")
    return path


def test_cancelled_booking_does_not_count_as_scheduled(tree, tmp_path):
    load(tree, HISTORY)
    for s in load_any(calendar(tmp_path)):
        tree.upsert(s, "2026-11-05T12:00:00+09:00")
    assert only(screening_episodes(tree, "2026-11-06")).stage == "scope_scheduled"
    for s in load_any(calendar(tmp_path, status="CANCELLED", folder="later")):
        tree.upsert(s, "2026-11-07T12:00:00+09:00")
    ep = only(screening_episodes(tree, "2027-01-17"))
    assert (ep.stage, ep.source_ids) == ("fit_positive", (FIT_ID,))
    assert deadline_due(ep, "2027-01-17", 14) is True


@pytest.mark.parametrize("start, stage", [("20270310T140000", "fit_positive"), ("20270131T090000", "scope_scheduled")])
def test_booking_counts_only_on_or_before_the_deadline(tree, tmp_path, start, stage):
    load(tree, HISTORY)
    for s in load_any(calendar(tmp_path, start=start)):
        tree.upsert(s, "2026-11-05T12:00:00+09:00")
    ep = only(screening_episodes(tree, "2027-01-17"))
    assert ep.stage == stage and deadline_due(ep, "2027-01-17", 14) is (stage == "fit_positive")


def rule_source(sentence: str) -> Source:
    text = f"합성 규정 발췌 (합성 데이터)\n{sentence}"
    start = text.index(sentence)
    fact = Fact(key="rule.colorectal_second_stage", kind="deadline", value=sentence,
                quote=Quote(start, start + len(sentence), sentence))
    return Source(source_id="file:rule_variant#1", branch="note", title="합성 규정", issuer="합성", text=text,
                  recorded_day="2026-01-01", identity=("rule-variant",), facts=(fact,))


@pytest.mark.parametrize("sentence, deadline", [
    ("2단계 이상 검진은 다음 연도 1월말까지 실시할 수 있다.", "2027-01-31"),
    ("2단계 이상 검진은 다음 연도 2월말까지 실시할 수 있다.", "2027-02-28"),
    ("2단계 이상 검진은 다음 해 3월 15일까지 실시할 수 있다.", "2027-03-15"),
    ("2단계 이상 검진은 해당 연도 12월 31일까지 실시할 수 있다.", "2026-12-31"),
    ("2단계 이상 검진은 별도로 정하는 날까지 실시할 수 있다.", ""),
])
def test_deadline_is_parsed_from_the_cited_rule_sentence(tree, sentence, deadline):
    load(tree, ["fhir/history_bundle.json"])
    tree.upsert(rule_source(sentence), "2026-11-01T09:00:00+09:00")
    ep = only(screening_episodes(tree, "2026-12-10"))
    assert ep.deadline == deadline
    assert (ep.rule_citation.quote if ep.rule_citation else "") == (sentence if deadline else "")


# ---- genetic reports: compared item by item, never interpreted -------------------------------------
DNA_2022 = "file:dtc_dna_2022.txt#1"
DNA_2026 = "file:dtc_dna_2026.txt#1"


def test_genetic_diff_names_the_items_no_earlier_report_has(tree):
    load(tree, ["dtc_dna_2022.txt", "dtc_dna_2026.txt"])
    diff = genetic_diff(tree, DNA_2026)
    assert [s.source_id for s in diff.earlier] == [DNA_2022]
    assert [f.code for f in diff.new_items] == ["rs671", "rs1815739"]
    assert diff.changed == ()


def test_genetic_diff_keeps_a_genotype_recorded_differently_with_both_lines(tree, tmp_path):
    load(tree, ["dtc_dna_2022.txt"])
    text = (PERSONA / "dtc_dna_2026.txt").read_text(encoding="utf-8").replace("CYP1A2 rs762551 AA", "CYP1A2 rs762551 AC")
    (tmp_path / "dtc_dna_2026.txt").write_text(text, encoding="utf-8")
    for s in load_any(tmp_path / "dtc_dna_2026.txt"):
        tree.upsert(s, "2026-11-14T10:00:00+09:00")
    [(now, before)] = genetic_diff(tree, DNA_2026).changed
    assert now.quote.text == "CYP1A2 rs762551 AC 빠른 편"
    assert (before.source_id, before.quote) == (DNA_2022, "CYP1A2 rs762551 AA 빠른 편")


def test_genetic_diff_of_the_only_report_has_no_earlier_and_no_new_items(tree):
    load(tree, ["dtc_dna_2026.txt"])
    diff = genetic_diff(tree, DNA_2026)
    assert diff.earlier == () and diff.new_items == () and diff.changed == ()


# ---- R54, R55: medication allergies by substance name, cross-contact lines on the notification path ----------------
MIXED = "알레르기 유발물질: 우유, 대두, 밀 함유, 땅콩 혼입 가능"


def aspirin_rx(tmp_path, atc="N02BA01"):
    data = json.loads((PERSONA / "fhir/amoxicillin_request.json").read_text(encoding="utf-8"))
    concept = data["entry"][0]["resource"]["medicationCodeableConcept"]
    display = "합성아스피린정500밀리그램(아스피린)_(0.5g/1정)"
    concept["text"] = display
    for coding in concept["coding"]:
        if coding["system"].endswith("atc"):
            coding.update(code=atc, display="acetylsalicylic acid")
        else:
            coding["display"] = display
    path = tmp_path / "aspirin_rx.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return load_any(path)[0]


def note_file(tmp_path, allergies, name="note.txt"):
    path = tmp_path / name
    path.write_text(f"[합성] 본인 메모\n작성일: 2026-10-20\n알레르기: {allergies}\n", encoding="utf-8")
    return load_any(path)[0]


def test_aspirin_allergy_matches_aspirin_under_another_atc(tree, tmp_path):
    note = note_file(tmp_path, "아스피린")
    rx = aspirin_rx(tmp_path, "N02BA01")
    tree.upsert(note, "2026-11-01T09:00:00+09:00")
    tree.upsert(rx, "2026-11-12T23:10:00+09:00")
    assert [f.code for f in note.facts] == ["ATC:B01AC06"]
    assert [f.code for f in rx.facts if f.key == "med.ingredient"] == ["ATC:N02BA01"]
    [m] = allergy_matches(tree, rx.source_id)
    assert m.kind == "medication_allergy" and (m.left.source_id, m.right.source_id) == (rx.source_id, note.source_id)
    assert "아스피린" in m.left.quote and m.right.quote == "알레르기: 아스피린"
    assert m.basis == "성분명 일치: 아스피린"


def test_a_substance_match_and_an_atc_match_are_one_match(tree, tmp_path):
    tree.upsert(note_file(tmp_path, "아스피린"), "2026-11-01T09:00:00+09:00")
    rx = aspirin_rx(tmp_path, "B01AC06")
    tree.upsert(rx, "2026-11-12T23:10:00+09:00")
    assert [m.basis for m in allergy_matches(tree, rx.source_id)] == ["ATC B01AC06 ⊂ B01AC06"]


def test_substance_names_compare_after_spacing_and_particles(tree, tmp_path):
    from korea.agent.rules import same_substance
    assert same_substance("아스피린", "아스피린을") and same_substance("아스피린 ", " 아 스피린") and same_substance("ＡＳＰ", "ASP")
    assert not same_substance("아스피린", "아세트아미노펜") and not same_substance("", "")
    tree.upsert(note_file(tmp_path, "이부프로펜"), "2026-11-01T09:00:00+09:00")
    rx = aspirin_rx(tmp_path, "N02BA01")
    tree.upsert(rx, "2026-11-12T23:10:00+09:00")
    assert allergy_matches(tree, rx.source_id) == []


def test_an_allergy_sentence_is_not_a_substance_name(tree, tmp_path):
    tree.upsert(note_file(tmp_path, "아스피린 알레르기"), "2026-11-01T09:00:00+09:00")
    rx = aspirin_rx(tmp_path, "N02BA01")
    tree.upsert(rx, "2026-11-12T23:10:00+09:00")
    assert allergy_matches(tree, rx.source_id) == []     # only equal names match; no free-text reading


def spaced_label(tmp_path):
    """The persona label as it is: it prints 제조시설 without a space."""
    return load_any(PERSONA / "food_label_snack.txt")[0]


def test_cross_contact_line_matches_on_the_notification_path(tree, tmp_path):
    label = spaced_label(tmp_path)
    tree.upsert(note_file(tmp_path, "호두"), "2026-11-01T09:00:00+09:00")
    tree.upsert(label, "2026-11-16T13:00:00+09:00")
    [m] = allergy_matches(tree, label.source_id)
    assert m.kind == "food_may_contain" and m.basis == "ALLERGEN walnut (혼입 표시)"
    assert m.left.quote == "이 제품은 우유, 메밀, 호두를 사용한 제품과 같은 제조시설에서 제조하고 있습니다."
    assert m.right.quote == "알레르기: 호두"
    assert [(f.value, f.code) for f in label.facts if f.key == "food.may_contain"] == \
        [("우유", "ALLERGEN:milk"), ("메밀", "ALLERGEN:buckwheat"), ("호두", "ALLERGEN:walnut")]


def test_contained_and_may_contain_matches_are_never_merged(tree, tmp_path):
    label = spaced_label(tmp_path)
    tree.upsert(note_file(tmp_path, "호두, 대두"), "2026-11-01T09:00:00+09:00")
    tree.upsert(label, "2026-11-16T13:00:00+09:00")
    got = sorted((m.kind, m.left.quote) for m in allergy_matches(tree, label.source_id))
    assert [k for k, _ in got] == ["food_allergy", "food_may_contain"]
    assert got[0][1] == "알레르기 유발물질: 밀, 땅콩, 대두 함유" and got[1][1].startswith("이 제품은 우유")


def test_mixed_line_makes_declared_and_may_contain_facts_apart(tmp_path):
    path = tmp_path / "mixed.txt"
    path.write_text(f"[합성 식품 표시 예시]\n제품명: 합성 과자\n원재료명: 밀가루, 설탕\n{MIXED}\n", encoding="utf-8")
    [label] = load_any(path)
    # R109: the 원재료명 line is read too (밀가루), after the declaration line's facts; this checks the declaration line's own
    assert [f.value for f in label.facts if f.key == "food.allergen" and f.quote.text.startswith("알레르기")] == ["우유", "대두", "밀"]
    assert [f.value for f in label.facts if f.key == "food.may_contain"] == ["땅콩"]


# ---- fix round 1: R96 (one reading of a label on both paths), R98 (salts, ATC fallback) ----------------------------
FRAME = ["제품명: 합성 시험 과자", "원재료명: 설탕, 정제소금", "알레르기 유발물질: 밀 함유"]
ID_WORD = {"milk": "우유", "peanut": "땅콩", "soy": "대두", "wheat": "밀", "egg": "계란", "crab": "게", "buckwheat": "메밀",
           "walnut": "호두", "shrimp": "새우"}


def framed(row):
    """The test frame of R96: a declaration line replaces the third line, a 원재료명 line the second, else a fourth line."""
    lines = list(FRAME)
    if row.startswith("알레르기 유발물질:"):
        lines[2] = row
    elif row.startswith("원재료명:"):
        lines[1] = row
    else:
        lines.append(row)
    return lines


def both_paths(tmp_path, lines, recorded):
    """({recorded word: strongest kind} on the notification path, the same on the photo path, the photo item's state)."""
    from datetime import datetime
    from korea.agent.glasses import Frame, code_states, frame_source, label_kinds, photo_kind
    path = tmp_path / f"label{abs(hash(tuple(lines)))}.txt"
    path.write_text("[합성 식품 표시 예시]\n" + "\n".join(lines) + "\n", encoding="utf-8")
    [label] = load_any(path)
    t = open_tree(":memory:")
    t.upsert(note_file(tmp_path, ", ".join(recorded), name=f"n{abs(hash(tuple(recorded)))}.txt"), "2026-11-01T09:00:00+09:00")
    t.upsert(label, "2026-11-16T13:00:00+09:00")
    notified: dict[str, str] = {}
    for m in allergy_matches(t, label.source_id):
        for allergen_id in m.basis.removeprefix("ALLERGEN ").split(" ")[0].split(","):
            word, kind = ID_WORD[allergen_id], "may" if m.kind == "food_may_contain" else "contains"
            notified[word] = "contains" if "contains" in (kind, notified.get(word)) else "may"
    photo = {ID_WORD[i]: k for i, k in label_kinds(lines, t).items()}
    state = ""
    frame = Frame("p1", "합성", {}, tuple((l, 0.95) for l in lines))
    src = frame_source(frame, photo_kind(frame))
    t.upsert(src, "2026-11-25T12:30:00+09:00")
    items = code_states(frame, photo_kind(frame), src, t, datetime.fromisoformat("2026-11-25T12:30:00+09:00"))[0]
    return notified, photo, items[0].state


PERSONA_LINES = [l for l in (PERSONA / "food_label_snack.txt").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
K = "contains"
M = "may"


@pytest.mark.parametrize("lines, recorded, expected", [
    (PERSONA_LINES, ["우유"], {"우유": M}),
    (PERSONA_LINES, ["땅콩", "대두"], {"땅콩": K, "대두": K}),
    (PERSONA_LINES, ["우유", "호두"], {"우유": M, "호두": M}),
    (framed("본 제품은 땅콩, 대두를 사용한 제품과 같은 제조시설에서 제조하고 있습니다."), ["땅콩", "대두"], {"땅콩": M, "대두": M}),
    (framed("원재료명: 밀가루(밀: 미국산), 설탕, 본 제품은 우유를 사용한 제품과 같은 제조시설에서 제조"), ["밀", "우유"], {"밀": K, "우유": M}),
    (framed("이 제품은 우유, 게(꽃게: 국산)를 사용한 제품과 같은 제조시설에서 제조하고 있습니다."), ["우유", "게"], {"우유": M, "게": M}),
    (framed("※ 이 제품은 우유, 메밀, 조개류(굴, 전복, 홍합 포함)를 사용한 제품과 같은 제조 시설에서 제조하고 있습니다."), ["우유"], {"우유": M}),
    (framed("알레르기 유발물질: 우유 함유, 알류(계란), 땅콩 혼입 가능"), ["계란"], {"계란": M}),
    (framed("알레르기 유발물질: 밀, 대두 함유. 이 제품은 알류(가금류), 땅콩, 조개류(굴)를 사용한 제품과 같은 제조 시설에서 제조"),
     ["밀", "계란"], {"밀": K, "계란": M}),
    (framed("알레르기 유발물질: 땅콩 혼입 가능, 우유 함유"), ["우유"], {"우유": K}),
    (framed("알레르기 유발물질: 우유, 대두. 땅콩 혼입 가능"), ["우유", "땅콩"], {"우유": K, "땅콩": M}),
    ([*FRAME[:2], "알레르기 유발물질: 밀, 땅콩 함유", "이 제품은 땅콩, 호두를 사용한 제품과 같은 제조 시설에서 제조하고 있습니다."],
     ["밀", "땅콩"], {"밀": K, "땅콩": K}),
    (framed("알레르기 유발물질: 우유, 대두 / 땅콩 혼입 가능"), ["우유", "대두", "땅콩"], {"우유": M, "대두": M, "땅콩": M}),   # accepted residual
    # R109: every printed line is read on the notification path too
    (["제품명: 우유맛 쿠키", *FRAME[1:]], ["우유"], {"우유": K}),
    ([FRAME[0], "원재료명: 설탕, 우유분말", FRAME[2]], ["우유"], {"우유": K}),
    (PERSONA_LINES, ["대두"], {"대두": K}),
    # R115: a negated cross-contact phrase names nothing
    (framed("알레르기 유발물질: 밀 함유, 땅콩 혼입 가능성 없음"), ["땅콩"], {}),
    (framed("알레르기 유발물질: 밀 함유, 땅콩 혼입 가능성이 없습니다"), ["땅콩", "밀"], {"밀": K}),
    # R120: non-ingredient fields are not read, and an allergen word with an absence word is neither declared nor may-contain
    (framed("제조원: 게이트푸드"), ["게"], {}),
    (framed("보관방법: 우유 코너 냉장 보관"), ["우유"], {}),
    (framed("판매원: 게이트푸드"), ["게"], {}),
    (framed("우유 무첨가"), ["우유"], {}),
    (framed("원재료명: 설탕, 정제소금, 우유 무첨가"), ["우유"], {}),
    (framed("땅콩 없음"), ["땅콩"], {}),
    (framed("계란 不使用"), ["계란"], {}),
    (framed("우유불포함"), ["우유"], {}),
    (framed("메인: 새우튀김"), ["새우"], {"새우": K}),
    (framed("알레르기 유발물질: 우유, 대두 함유, 땅콩 없음"), ["우유", "땅콩"], {"우유": K}),
])
def test_one_label_gives_one_result_on_both_paths(tmp_path, lines, recorded, expected):
    notified, photo, state = both_paths(tmp_path, lines, recorded)
    assert notified == photo == expected
    assert state == ("record_match" if K in expected.values() else "may_contain" if expected else "no_overlap_printed")


def test_the_persona_label_reads_as_it_is_on_the_notification_path(tree, tmp_path):
    label = load_any(PERSONA / "food_label_snack.txt")[0]
    assert "제조시설" in label.text
    tree.upsert(note_file(tmp_path, "우유"), "2026-11-01T09:00:00+09:00")
    tree.upsert(label, "2026-11-16T13:00:00+09:00")
    [m] = allergy_matches(tree, label.source_id)
    assert (m.kind, m.basis) == ("food_may_contain", "ALLERGEN milk (혼입 표시)")


def test_cross_contact_words_split_outside_parentheses_only():
    from korea.agent.lexicon import split_cross_contact, split_list
    line = "이 제품은 우유, 조개류(굴, 전복, 홍합 포함), 게(꽃게: 국산)를 사용한 제품과 같은 제조시설에서 제조하고 있습니다."
    decl, cross = split_cross_contact(line)
    assert [line[a:b] for a, b, _ in cross] == ["우유, 조개류(굴, 전복, 홍합 포함), 게(꽃게: 국산)"]
    assert all("우유" not in line[a:b] for a, b in decl)
    assert split_list(line[cross[0][0]:cross[0][1]]) == ["우유", "조개류(굴, 전복, 홍합 포함)", "게(꽃게: 국산)"]
    assert split_cross_contact("알레르기 유발물질: 밀 함유")[1] == []


def test_an_uncoded_fhir_allergy_to_amoxicillin_matches_the_persona_prescription(tree, tmp_path):
    def change(r):
        r["code"] = {"text": "아목시실린"}
        r["category"] = ["medication"]
    load_bundle(tree, bundle_with(tmp_path, "allergy-0012", change))
    assert [f.code for f in tree.source(ALLERGY_PCN).facts] == ["ATC:J01CA04"]       # the ingredient_atc fallback, as in a note
    [m] = allergy_matches(tree, RX_AMOX)
    assert m.kind == "medication_allergy" and m.right.source_id == ALLERGY_PCN


@pytest.mark.parametrize("allergy, ingredient, same", [
    ("아목시실린", "아목시실린수화물", True), ("아목시실린", "아목시실린나트륨", True), ("암로디핀", "암로디핀베실산염", True),
    ("아목시실린수화물", "아목시실린", True), ("메트포르민", "메트포르민염산염", True), ("아목시실린", "아목시실린삼수화물을", True),
    ("칼슘", "탄산칼슘", False), ("나트륨", "염화나트륨", False), ("칼슘", "칼슘", True), ("암로디핀", "암로디핀과", True),
    ("염화나트륨", "염화칼륨", False), ("염화칼륨", "염화칼슘", False), ("구연산나트륨", "구연산칼륨", False),
    ("탄산수소나트륨", "탄산수소칼륨", False), ("인산칼슘", "인산나트륨", False), ("탄산칼슘", "탄산", False),
    ("아목시실린수화물", "아목시실린나트륨", True), ("클라불란산", "클라불란산칼륨", True),
    ("아스피린", "아세트아미노펜", False)])
def test_salt_and_hydrate_suffixes_do_not_make_another_substance(allergy, ingredient, same):
    from korea.agent.rules import same_substance
    assert same_substance(allergy, ingredient) is same


def test_a_bare_salt_word_never_matches_everything():
    from korea.agent.rules import same_substance
    assert not same_substance("칼슘", "염화칼슘") and not same_substance("수화물", "아목시실린수화물")


# ---- fix round 2: R109 (every line), R115, minors ---------------------------------------------------------------------
def test_one_match_per_allergen_cites_every_line_it_appears_on(tree, tmp_path):
    label = load_any(PERSONA / "food_label_snack.txt")[0]
    tree.upsert(note_file(tmp_path, "대두"), "2026-11-01T09:00:00+09:00")
    tree.upsert(label, "2026-11-16T13:00:00+09:00")
    [m] = allergy_matches(tree, label.source_id)
    assert (m.kind, m.basis) == ("food_allergy", "ALLERGEN soy")
    assert m.left.quote == "알레르기 유발물질: 밀, 땅콩, 대두 함유"      # the declaration line leads
    assert [c.quote for c in m.more] == [next(l for l in label.text.splitlines() if l.startswith("원재료명"))]


def test_a_declared_allergen_is_not_also_a_may_contain_match(tree, tmp_path):
    path = tmp_path / "both.txt"
    path.write_text("[합성 식품 표시 예시]\n제품명: 합성 과자\n원재료명: 설탕\n알레르기 유발물질: 땅콩 함유\n"
                    "이 제품은 땅콩, 호두를 사용한 제품과 같은 제조 시설에서 제조\n", encoding="utf-8")
    [label] = load_any(path)
    tree.upsert(note_file(tmp_path, "땅콩"), "2026-11-01T09:00:00+09:00")
    tree.upsert(label, "2026-11-16T13:00:00+09:00")
    assert [m.kind for m in allergy_matches(tree, label.source_id)] == ["food_allergy"]


def test_a_label_without_the_allergy_line_is_still_refused(tmp_path):
    path = tmp_path / "plain.txt"
    path.write_text("[합성 식품 표시 예시]\n제품명: 우유맛 쿠키\n원재료명: 설탕, 우유분말\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_any(path)


def test_declared_lists_hold_no_punctuation_only_items_and_may_values_no_leading_symbols(tmp_path):
    def read(*lines):
        path = tmp_path / f"r{abs(hash(lines))}.txt"
        path.write_text("[합성 식품 표시 예시]\n제품명: 합성 과자\n원재료명: 설탕\n" + "\n".join(lines) + "\n", encoding="utf-8")
        return load_any(path)[0]
    label = read("알레르기 유발물질: 우유, 대두 함유 (땅콩 혼입가능)")
    assert [f.value for f in label.facts if f.key == "food.allergen" and f.quote.text.startswith("알레르기")] == ["우유", "대두"]
    assert [f.value for f in label.facts if f.key == "food.may_contain"] == ["땅콩"]
    label = read("알레르기 유발물질: 밀 함유; 땅콩 혼입 가능")
    assert [f.value for f in label.facts if f.key == "food.may_contain"] == ["땅콩"]
    label = read("알레르기 유발물질: 밀 함유", "※ 땅콩을 사용한 제품과 같은 제조시설에서 제조")
    assert [f.value for f in label.facts if f.key == "food.may_contain"] == ["땅콩"]


def test_a_non_ingredient_field_is_not_read_for_allergen_words(tmp_path):
    lines = ["제품명: 합성 시험 과자", "원재료명: 설탕, 정제소금", "알레르기 유발물질: 대두 함유", "제조원: 밀양식품(주) 밀양공장"]
    assert both_paths(tmp_path, lines, ["밀"])[:2] == ({}, {})
    assert both_paths(tmp_path, lines, ["밀"])[2] == "no_overlap_printed"
    lines = ["제품명: 합성 시험 과자", "원재료명: 설탕, 정제소금", "알레르기 유발물질: 대두 함유", "밀 프리"]
    assert both_paths(tmp_path, lines, ["밀"])[:2] == ({}, {})


# ---- fix round 4: R122 (an absence word cancels only the allergen word it directly follows) ---------------------------
FRAME_NO_WHEAT = [*FRAME[:2], "알레르기 유발물질: 대두 함유"]     # round 3's frame, for rows with 밀 recorded


@pytest.mark.parametrize("placement", ["원재료명 item", "line 4"])
@pytest.mark.parametrize("item, recorded, expected", [
    # no match: the allergen word, optional spaces, an absence word, then a boundary
    ("우유 무첨가", "우유", {}), ("우유불포함", "우유", {}), ("밀 프리", "밀", {}), ("땅콩 없음", "땅콩", {}),
    ("계란 不使用", "계란", {}), ("땅콩버터(우유 무첨가)", "우유", {}),
    # declared: an absence word before the allergen word, or inside a longer word, cancels nothing
    ("프리미엄 우유", "우유", {"우유": K}), ("우유프리미엄푸딩", "우유", {"우유": K}), ("무첨가 우유", "우유", {"우유": K}),
    ("밀가루프리믹스", "밀", {"밀": K}), ("땅콩프리터", "땅콩", {"땅콩": K}), ("땅콩버터(우유 무첨가)", "땅콩", {"땅콩": K}),
    ("우유 무첨가 땅콩버터", "땅콩", {"땅콩": K}), ("땅콩크림(우유불포함)", "땅콩", {"땅콩": K}),
    ("프리지아 새우", "새우", {"새우": K})])
def test_an_absence_word_cancels_only_the_allergen_word_it_directly_follows(tmp_path, item, recorded, expected, placement):
    frame = FRAME_NO_WHEAT if recorded == "밀" else FRAME
    lines = [frame[0], f"원재료명: 설탕, 정제소금, {item}", frame[2]] if placement == "원재료명 item" else [*frame, item]
    notified, photo, state = both_paths(tmp_path, lines, [recorded])
    assert notified == photo == expected
    assert state == ("record_match" if expected else "no_overlap_printed")


def test_the_one_reading_helper_blanks_the_cancelled_word_with_its_absence_word_only():
    from korea.agent.lexicon import read_text_of
    line = "원재료명: 땅콩버터(우유 무첨가), 무첨가 우유, 우유프리미엄, 밀가루프리믹스, 우유불포함"
    assert read_text_of(line) == "원재료명: 땅콩버터(      ), 무첨가 우유, 우유프리미엄, 밀가루프리믹스,      "
    assert read_text_of("우유 무첨가빵, 땅콩 없음표시") == "우유 무첨가빵, 땅콩 없음표시"     # no boundary after the absence word
    # the boundaries of the ruling, the item separators ，、 and the full-width ） and ： the code reads as ) and : elsewhere
    assert [read_text_of(f"땅콩 프리{b}x") for b in ",.)]}/·;: ，、）："] == [f"     {b}x" for b in ",.)]}/·;: ，、）："]


def test_a_partly_cancelled_item_keeps_its_printed_text_and_is_coded_by_what_stays(tmp_path):
    path = tmp_path / "partly.txt"
    path.write_text("[합성 식품 표시 예시]\n제품명: 합성 과자\n원재료명: 설탕, 땅콩버터(우유 무첨가), 우유 무첨가 땅콩크림, 우유 무첨가\n"
                    "알레르기 유발물질: 대두, 땅콩크림(우유불포함) 함유\n", encoding="utf-8")
    [label] = load_any(path)
    facts = [(f.value, f.code) for f in label.facts if f.key == "food.allergen"]
    assert facts == [("대두", "ALLERGEN:soy"), ("땅콩크림(우유불포함)", "ALLERGEN:peanut"),
                     ("땅콩버터(우유 무첨가)", "ALLERGEN:peanut"), ("땅콩크림", "ALLERGEN:peanut")]
