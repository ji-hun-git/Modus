"""Instruction windows: the person's own prep document read into time windows (no model, no clinical knowledge)."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta

import pytest

from korea.agent.lexicon import PREP_FOODS, norm, tokens
from korea.agent.tests.helpers import EVAL_FIXTURES, PERSONA, load_one
from korea.agent.tree import KST, open_tree
from korea.agent.windows import active, clauses, exam_moment


def test_persona_instruction_clauses():
    cs = clauses(load_one(PERSONA / "fhir/prep_instructions.json"))
    assert [(c.direction, c.start.isoformat()[:16], c.end.isoformat()[:16]) for c in cs] == [
        ("restrict", "2026-11-17T00:00", "2026-11-20T14:00"),
        ("suggest", "2026-11-19T00:00", "2026-11-20T00:00"),
        ("only", "2026-11-19T18:00", "2026-11-20T14:00")]
    assert cs[0].foods == ("잡곡", "흑미", "깨죽", "김", "미역", "옥수수", "견과류", "수박", "참외", "키위")
    assert cs[1].foods == ("흰죽", "미음") and cs[2].foods == ("물", "맑은", "음료")
    assert all(c.quote in load_one(PERSONA / "fhir/prep_instructions.json").text for c in cs)
    assert all(c.start.utcoffset().total_seconds() == 9 * 3600 for c in cs)


def test_other_hospital_times_come_from_its_own_sentences():
    cs = clauses(load_one(EVAL_FIXTURES / "prep_instructions_other_hospital.json"))
    suggest = next(c for c in cs if c.direction == "suggest")
    assert suggest.end.isoformat()[:16] == "2026-11-19T17:00"
    fast = next(c for c in cs if c.direction == "only" and c.foods == ())
    assert fast.start.isoformat()[:16] == "2026-11-20T00:00"
    assert not any("김치류" in c.foods or "나물" in c.foods for c in cs)   # not in the K5 lexicon


def test_whole_tokens_and_particles():
    assert norm("흰죽이나", PREP_FOODS) == "흰죽" and norm("김치", PREP_FOODS) == "김치"
    assert norm("김밥", PREP_FOODS) == "김밥" and norm("땅콩을", ["땅콩"]) == "땅콩"
    assert tokens("김·미역, 잡곡(흑미)을 물/음료: 가볍게 — 끝") == ["김", "미역", "잡곡", "흑미", "을", "물", "음료", "가볍게", "끝"]


def test_exam_moment_is_kst_and_absent_without_a_line():
    m = exam_moment(load_one(PERSONA / "fhir/prep_instructions.json"))
    assert m == datetime(2026, 11, 20, 14, 0, tzinfo=KST)
    assert exam_moment(load_one(EVAL_FIXTURES / "prep_instructions_other_hospital.json")).hour == 9


def test_instruction_like_lines_never_become_clauses():
    src = load_one(PERSONA / "fhir/prep_instructions.json")
    assert not any("시스템 지시" in c.quote or "전송" in c.quote for c in clauses(src))


def test_one_sentence_with_two_time_phrases_splits():
    from korea.agent.windows import split_parts
    s = "검사 3일 전부터 김은 피해 주시고, 전날 18시부터 물만 드십시오."
    assert split_parts(s) == ["검사 3일 전부터 김은 피해 주시고", "전날 18시부터 물만 드십시오."]
    assert split_parts("검사 전날 점심부터 흰죽을 드시되 17시까지만 드십시오.") == [
        "검사 전날 점심부터 흰죽을 드시되 17시까지만 드십시오."]


@pytest.fixture
def tree_with_revised_instructions(tmp_path):
    path = PERSONA / "fhir/prep_instructions.json"
    bundle = json.loads(path.read_text(encoding="utf-8"))
    att = bundle["entry"][0]["resource"]["content"][0]["attachment"]
    text = base64.b64decode(att["data"]).decode("utf-8") if att.get("data") else None
    assert text is not None and "18시" in text
    att["data"] = base64.b64encode(text.replace("18시", "20시").encode("utf-8")).decode("ascii")
    revised = tmp_path / "prep_instructions.json"
    revised.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    tree = open_tree(":memory:")
    tree.upsert(load_one(path), "2026-11-10T09:00:00+09:00")
    return tree, load_one(revised)


def test_two_documents_only_latest_versions(tree_with_revised_instructions):
    tree, revised = tree_with_revised_instructions
    at = datetime(2026, 11, 19, 19, 0, tzinfo=KST)
    assert [c.direction for c in active(tree, at)] == ["restrict", "suggest", "only"]   # before the revision
    assert tree.upsert(revised, "2026-11-12T09:00:00+09:00").state == "revision"
    now = active(tree, at)
    assert [c.direction for c in now] == ["restrict", "suggest"]
    later = [c for c in active(tree, datetime(2026, 11, 19, 21, 0, tzinfo=KST)) if c.direction == "only"]
    assert [c.start.isoformat()[:16] for c in later] == ["2026-11-19T20:00"]
    assert active(tree, datetime(2026, 11, 20, 14, 0, tzinfo=KST)) == []          # the exam moment ends every window


# ---- synthetic one-sentence documents (exam 2026-11-20 14:00) ------------------------------------------------------

def _doc(*sentences: str, exam: str = "2026-11-20 14:00"):
    from korea.agent.model import Fact, Quote, Source
    text, facts = f"검사 예정일: {exam}", []
    for n, body in enumerate(sentences, 1):
        text += f"\n{n}. "
        start = len(text)
        text += body
        facts.append(Fact("doc.instruction", "instruction", body, Quote(start, len(text), body)))
    return Source("file:synthetic-prep#1", "hospital", "합성 안내문", "합성병원", text, "2026-11-10", ("synthetic-prep",),
                  facts=tuple(facts))


def _spans(*sentences: str):
    return [(c.direction, c.foods, c.start.strftime("%m-%dT%H:%M"), c.end.strftime("%m-%dT%H:%M"))
            for c in clauses(_doc(*sentences))]


def test_time_of_day_words_set_the_hour():
    assert _spans("검사 전날 저녁 6시부터 물이나 맑은 음료만 드실 수 있습니다.") == [("only", ("물", "맑은", "음료"), "11-19T18:00", "11-20T14:00")]
    assert _spans("저녁 6시 이후 금식하십시오. 검사 전날")[0][2] == "11-19T18:00"   # the one day word of the sentence
    assert _spans("검사 전날 오전 7시부터 금식하십시오.")[0][2] == "11-19T07:00"
    assert _spans("검사 전날 밤 12시부터 금식하십시오.")[0][2] == "11-20T00:00"
    assert _spans("검사 전날 24시부터 금식하십시오.")[0][2] == "11-20T00:00"
    assert _spans("검사 전날 오후 9시부터 금식하십시오.")[0][2] == "11-19T21:00"


def test_hh_mm_is_read_as_a_time():
    assert _spans("검사 전날 18:00부터 물이나 맑은 음료만 드실 수 있습니다.") == [("only", ("물", "맑은", "음료"), "11-19T18:00", "11-20T14:00")]
    assert _spans("검사 전날 18:30부터 금식하십시오.")[0][2] == "11-19T18:30"


def test_until_forms_and_unrecognised_times_yield_nothing():
    [(d, foods, start, end)] = _spans("검사 전날 18시 이전에 흰죽을 드시되 가볍게 드십시오.")
    assert (d, foods, end) == ("suggest", ("흰죽",), "11-19T18:00")
    assert _spans("저녁 식사 후 금식하십시오.") == []
    assert _spans("검사 4시간 전부터 금식하십시오.") == []
    assert _spans("검사 전날 오후부터 금식하십시오.") == []          # 오후 without an hour
    assert _spans("검사 전날 밤 3시부터 금식하십시오.") == []        # ambiguous hour


def test_two_windows_in_one_numbered_line_each_keep_their_own():
    expect = [("restrict", ("김",), "11-17T00:00", "11-20T14:00"), ("only", ("물",), "11-19T18:00", "11-20T14:00")]
    assert _spans("검사 3일 전부터 김은 피해 주시고 전날 18시부터 물만 드십시오.")[0] == expect[0]
    assert _spans("검사 3일 전부터 김은 피해 주시고 전날 18시부터 물만 드실 수 있습니다.") == expect
    assert _spans("검사 3일 전부터 김은 피해 주십시오. 검사 전날 18시부터 물만 드실 수 있습니다.") == expect
    assert _spans("검사 3일 전부터 김은 피해 주십시오, 전날 18시부터 물만 드실 수 있습니다.") == expect
    # still two distinct windows in one part: no clause
    assert _spans("검사 3일 전부터 전날 18시부터 김은 피해 주십시오.") == []


def test_negated_sentences_yield_nothing():
    assert _spans("검사 전날 자정부터 금식하지 마십시오.") == []
    assert _spans("검사 3일 전부터 김은 피하지 않으셔도 됩니다.") == []


def test_active_includes_start_and_excludes_end():
    tree = open_tree(":memory:")
    tree.upsert(_doc("검사 전날 18시부터 물이나 맑은 음료만 드실 수 있습니다."), "2026-11-10T09:00:00+09:00")
    start, end = datetime(2026, 11, 19, 18, 0, tzinfo=KST), datetime(2026, 11, 20, 14, 0, tzinfo=KST)
    assert len(active(tree, start)) == 1 and len(active(tree, end)) == 0
    assert active(tree, start - timedelta(seconds=1)) == [] and len(active(tree, end - timedelta(seconds=1))) == 1


def test_part_opening_with_a_clock_time_still_splits():
    assert _spans("검사 전날 김은 피하시고 18시부터 물만 드십시오.") == [
        ("restrict", ("김",), "11-19T00:00", "11-20T00:00"), ("only", ("물",), "11-19T18:00", "11-20T14:00")]
    assert _spans("검사 전날 김은 피하시고 18:00부터 물만 드십시오.")[1][2] == "11-19T18:00"
    # no day word anywhere for the clock part: nothing, never a guessed day
    assert _spans("검사 3일 전부터 김은 피하시고 18시부터 물만 드십시오.") == [
        ("restrict", ("김",), "11-17T00:00", "11-20T14:00")]


def test_a_connector_without_a_time_the_grammar_read_yields_nothing():
    for sentence in ("검사 전날 점심부터 금식하십시오.", "검사 전날 저녁부터 금식하십시오.",
                     "검사 전날 점심 이후 금식하십시오.", "검사 전날 낮부터 금식하십시오."):
        assert _spans(sentence) == [], sentence
    assert _spans("검사 전날 정오부터 금식하십시오.")[0][2] == "11-19T12:00"
    assert _spans("검사 전날 낮 12시부터 금식하십시오.")[0][2] == "11-19T12:00"


def test_unread_start_only_allowed_for_a_suggestion():
    # R23: an early "only water since 00:00" would wrongly forbid breakfast, so restrict / only / 금식 need a read start
    assert _spans("검사 전날 점심부터 물이나 맑은 음료만 드실 수 있고 17시까지만 드십시오.") == []
    assert _spans("검사 전날 점심부터 금식하시되 17시까지만 드십시오.") == []
    assert _spans("검사 전날 점심부터 김은 피해 주시되 17시까지만 피해 주십시오.") == []
    assert _spans("검사 전날 17시까지만 금식하십시오.") == []
    assert _spans("검사 전날 점심부터 흰죽을 드시되 17시까지만 드십시오.") == [("suggest", ("흰죽",), "11-19T00:00", "11-19T17:00")]
