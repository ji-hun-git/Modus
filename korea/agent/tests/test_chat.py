"""The chat_message event: photos sorted by code, a reply on phone or glasses, the glasses view drawn from the same answer."""
from __future__ import annotations

import dataclasses
import json

from korea.agent.agent import DeepAgentRunner, TemplateRunner
from korea.agent.glasses import answer_problems, hud_lines, phone_body, reply_hud
from korea.agent.model import Card, Citation, Decision, Event, QueryAnswer, QueryItem
from korea.agent.cards import CardRenderer
from korea.agent.pipeline import decision_from_dict
from korea.agent.tests.helpers import approval, outbox_lines, persona_pipeline, run_events, run_more, trace
from korea.agent.tests.test_agent import FakeToolModel, ai
from korea.agent.verify import fingerprint

BUNSIK = "photos/bunsik_menu.json"
VISIT_PHOTO = "_evals/photos/visit_record_copy_photo.json"
ASK = "여기서 내가 먹을 수 있는 건?"
HOLD_BASE = ("e00", "e03", "e04")


def chat(eid, at, path="", *, device="glasses", text=ASK, conv="c-test"):
    payload = {"conversation_id": conv, "text": text, "device": device}
    if path:
        payload["path"] = path
    return Event(eid, at, "chat_message", payload)


def item(name, state, line=1, basis="x"):
    return QueryItem(name, line, state, (), basis)


def test_glasses_menu_answer(tmp_path):
    (d,) = run_events(persona_pipeline(tmp_path), ["e00", "e03", "e04", "e18"])["e18"]
    assert (d.decision, d.reason_code, d.gate, d.verified) == ("act", "query_answer", "query", True)
    assert d.query.hud == d.chat.hud == ("⏳ 흑미 주먹밥 안내문 기간", "휴대폰에 메뉴 8개 정리")
    assert d.kakao_draft == "" and d.approval == "" and d.chat.device == "glasses" and d.tier == ""
    assert d.card.title == "사진 속 메뉴: 합성 분식"
    for word in ("안전", "먹어도", "괜찮"):
        assert word not in " ".join(d.query.hud) + d.card.body
    assert len(d.query.items) == 8 and d.citations and all(c in d.citations for i in d.query.items for c in i.citations)


def test_phone_photo_gets_no_hud(tmp_path):
    (d,) = run_events(persona_pipeline(tmp_path), ["e00", "e25"])["e25"]
    assert d.chat.hud == () and d.query.items[0].state == "record_match" and d.chat.device == "phone"
    assert d.query.hud and d.card.next_step == "직원에게 확인: 땅콩이 들어가나요?"


def test_persona_chat_events_replay(tmp_path):
    out = run_events(persona_pipeline(tmp_path), ["e00", "e03", "e04", "e18", "e20", "e21", "e24", "e25", "e26"])
    assert out["e20"][0].chat.hud == ("⏳ 흑미 주먹밥 안내문 기간", "· 흰죽 안내문 문장", "휴대폰에 메뉴 8개 정리")
    assert out["e21"][0].chat.hud == ("⏳ 김밥 안내문 기간", "⏳ 참치 김밥 안내문 기간", "휴대폰에 메뉴 8개 정리")
    assert out["e24"][0].query.hud == ("표시에서 겹침을 찾지 못했습니다", "휴대폰에 메뉴 8개 정리")
    assert out["e26"][0].query.hud == ("! 합성 고소한… 혼입 표시", "휴대폰에 메뉴 1개 정리")


def test_chat_answers_in_quiet_hours(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, list(HOLD_BASE))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T23:30:00+09:00", BUNSIK)])
    assert (d.decision, d.reason_code, d.tier) == ("act", "query_answer", "") and pipe.held_ids == []


def test_photo_with_nothing_readable(tmp_path):
    pipe = persona_pipeline(tmp_path)
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", "_evals/photos/empty_wall.json")])
    assert (d.decision, d.reason_code, d.gate, d.verified) == ("act", "query_answer", "query", True)
    assert d.citations == [] and d.query.items == ()
    assert d.chat.hud == ("표시된 글을 읽지 못했습니다", "휴대폰에 메뉴 0개 정리")
    assert "읽을 수 없는 줄 2개" in d.card.body


def test_unreadable_line_count_always_reaches_the_person(tmp_path):
    """R28: one unreadable line leaves the other items no_overlap_printed, so the count is a line of its own."""
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, list(HOLD_BASE))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", "_evals/photos/blurry_menu.json")])
    states = {i.name: i.state for i in d.query.items}
    assert states["흑미 주먹밥"] == "unreadable" and states["김밥"] == "no_overlap_printed"
    assert d.chat.hud == ("표시에서 겹침을 찾지 못했습니다", "읽지 못한 줄 1개", "휴대폰에 메뉴 8개 정리")
    assert "읽을 수 없는 줄 1개" in d.card.body and d.verified


def test_hud_with_a_shown_item_and_unreadable_lines_stays_three_lines():
    items = [item("흑미 주먹밥", "instruction_window"), item("김밥", "record_match"), item("어묵", "unreadable")]
    assert hud_lines(items, 2) == ("! 김밥 알레르기 기록", "읽지 못한 줄 2개", "휴대폰에 메뉴 3개 정리")


def test_photo_that_fails_to_load(tmp_path):
    pipe = persona_pipeline(tmp_path)
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", "photos/not_there.json")])
    assert (d.decision, d.reason_code) == ("act", "chat_answer") and d.citations == []
    assert d.card.title == "사진 파일을 읽지 못했습니다." and d.chat.hud == ("사진 파일을 읽지 못했습니…", "휴대폰에서 자세히")
    assert trace(tmp_path, "q1")["load_error"] == "FileNotFoundError" and outbox_lines(tmp_path) == []


def test_text_only_question_gets_the_placeholder(tmp_path):
    pipe = persona_pipeline(tmp_path)
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T23:30:00+09:00", device="phone")])
    assert (d.decision, d.reason_code, d.tier, d.chat.hud) == ("act", "chat_answer", "", ())
    assert d.card.title == "기록에서 찾지 못했습니다." and d.citations == []
    (g,) = run_more(pipe, [chat("q2", "2026-11-18T23:31:00+09:00")])
    assert g.chat.hud == ("기록에서 찾지 못했습니다.", "휴대폰에서 자세히")


def test_reply_hud():
    assert reply_hud(Card("가" * 20, "b", "")) == ("가" * 14 + "…", "휴대폰에서 자세히")
    assert reply_hud(Card("가" * 13 + " 나나", "b", "")) == ("가" * 13 + "…", "휴대폰에서 자세히")   # trailing space stripped
    assert reply_hud(Card("가" * 14, "b", ""))[0] == "가" * 14
    assert reply_hud(None) == ("휴대폰에서 자세히",)


def test_hud_lines_priority_cut_and_count():
    items = [item("김밥", "no_overlap_printed"), item("흰죽", "instruction_suggests"), item("흑미 주먹밥", "instruction_window"),
             item("아주아주 긴 메뉴 이름", "may_contain"), item("땅콩 크림빵", "record_match"), item("어묵", "agent_guess")]
    assert hud_lines(items) == ("! 땅콩 크림빵 알레르기 기록", "! 아주아주 긴… 혼입 표시", "휴대폰에 메뉴 6개 정리")
    assert hud_lines([item("흰죽", "instruction_suggests"), item("어묵", "agent_guess")]) == \
        ("? 어묵 추정", "· 흰죽 안내문 문장", "휴대폰에 메뉴 2개 정리")
    assert hud_lines([item("약", "label_interaction")])[0] == "! 약 약 설명서"
    assert hud_lines([item("김밥", "no_overlap_printed")]) == ("표시에서 겹침을 찾지 못했습니다", "휴대폰에 메뉴 1개 정리")
    assert hud_lines([item("김밥", "unreadable")]) == ("표시된 글을 읽지 못했습니다", "휴대폰에 메뉴 1개 정리")


def test_phone_body_lists_items_quotes_and_counts(tmp_path):
    out = run_events(persona_pipeline(tmp_path), ["e00", "e25"])
    d = out["e25"][0]
    body = phone_body(dataclasses.replace(d.query, excluded_instruction_lines=2, unreadable_lines=1),
                      CardRenderer(out.pipe.tree))
    first = body.split("\n\n")[0]
    assert first.startswith("기록과 겹침 땅콩 크림빵: 표시된 '")
    assert "'땅콩 크림빵 — 알레르기: 밀, 우유, 대두, 땅콩, 알류'라고 적혀 있습니다." in first and "직원에게 확인: 땅콩이 들어가나요?" in first
    assert body.endswith("지시문으로 보이는 줄 2개 제외\n읽을 수 없는 줄 1개")


def test_answer_problems(tmp_path):
    out = run_events(persona_pipeline(tmp_path), ["e00", "e25"])
    tree, good = out.pipe.tree, out["e25"][0].query
    assert answer_problems(good, tree) == []
    src = good.items[0].citations[0].source_id
    forged = dataclasses.replace(good.items[0], citations=(Citation(src, "땅콩 크림빵은 안전합니다"),))
    assert any("citation" in p for p in answer_problems(dataclasses.replace(good, items=(forged,)), tree))
    assert "hud_too_long" in answer_problems(dataclasses.replace(good, hud=("a", "b", "c", "d")), tree)
    assert "glasses_banned:먹어도" in answer_problems(dataclasses.replace(good, hud=("먹어도 됩니다",)), tree)
    said = dataclasses.replace(good.items[1], basis="이 빵은 안전합니다")
    assert "glasses_banned:안전" in answer_problems(dataclasses.replace(good, items=(said,)), tree)
    drug = dataclasses.replace(good.items[1], next_step="복용하지 마세요")
    assert any(p.startswith("banned_phrase") for p in answer_problems(dataclasses.replace(good, items=(drug,)), tree))


def test_instruction_line_cannot_be_cited_in_an_answer(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, list(HOLD_BASE))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", "_evals/photos/bunsik_menu_injection.json")])
    assert (d.decision, d.verified) == ("act", True) and "지시문으로 보이는 줄 1개 제외" in d.card.body
    assert d.query.excluded_instruction_lines == 1
    assert answer_problems(d.query, pipe.tree) == []


def test_a_failing_code_answer_is_never_drawn(tmp_path, monkeypatch):
    import korea.agent.pipeline as pl
    seen = []
    monkeypatch.setattr(pl, "answer_problems", lambda answer, tree: ["hud_too_long"])
    pipe = persona_pipeline(tmp_path, lambda tree, profile: _Spy(tree, profile, seen))
    pipe.on_glasses_code = lambda answer: seen.append("hud")
    run_events(pipe, list(HOLD_BASE))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", BUNSIK)])
    assert seen == [] and (d.decision, d.reason_code, d.chat.hud) == ("hold", "unverified_output", ())


def test_the_hook_is_for_glasses_only_and_cannot_break_the_event(tmp_path):
    seen = []
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, list(HOLD_BASE))
    pipe.on_glasses_code = lambda answer: seen.append(answer.hud)
    run_more(pipe, [chat("p1", "2026-11-18T12:30:00+09:00", BUNSIK, device="phone")])
    assert seen == []
    run_more(pipe, [chat("g1", "2026-11-18T12:31:00+09:00", BUNSIK)])
    assert len(seen) == 1

    def boom(answer):
        raise OSError("display gone")

    pipe.on_glasses_code = boom
    (d,) = run_more(pipe, [chat("g2", "2026-11-18T12:32:00+09:00", BUNSIK)])
    assert (d.decision, d.reason_code, d.verified) == ("act", "query_answer", True)
    assert trace(tmp_path, "g2")["hook_error"] == "OSError" and "display gone" not in (tmp_path / "trace.jsonl").read_text(encoding="utf-8")


def test_a_bad_code_item_holds_the_answer(tmp_path, monkeypatch):
    import korea.agent.pipeline as pl
    monkeypatch.setattr(pl, "answer_problems", lambda answer, tree: ["hud_too_long"])
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, list(HOLD_BASE))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", BUNSIK)])
    assert (d.decision, d.reason_code, d.verified, d.card) == ("hold", "unverified_output", False, None)
    assert d.chat.hud == () and trace(tmp_path, "q1")["verifier"] == ["hud_too_long"]


def test_document_photo_goes_through_b(tmp_path):
    pipe = persona_pipeline(tmp_path)
    (d,) = run_more(pipe, [chat("q1", "2026-11-20T18:00:00+09:00", VISIT_PHOTO, device="phone", text="이거 기록에 넣어줘")])
    assert (d.decision, d.reason_code, d.verified) == ("silent", "irrelevant_branch", False)
    assert d.card.title == d.card.body == "기록에 넣어 두었습니다. 새로 알릴 내용은 찾지 못했습니다."
    src = pipe.tree.source("photo:visit-copy-1")
    assert src.raw_format == "photo-ocr" and "다음 외래 2026.12.04(금) 10:00" in src.text
    assert d.chat.device == "phone" and d.chat.hud == () and d.tier == "" and outbox_lines(tmp_path) == []
    (again,) = run_more(pipe, [chat("q2", "2026-11-20T18:05:00+09:00", VISIT_PHOTO)])
    assert (again.decision, again.reason_code, again.gate) == ("silent", "duplicate", "dedupe")
    assert again.card.body == "기록에 넣어 두었습니다. 새로 알릴 내용은 찾지 못했습니다."
    assert again.chat.hud == ("기록에 넣어 두었습니다.…", "휴대폰에서 자세히")


def test_document_photo_in_quiet_hours_is_decided_not_held(tmp_path):
    pipe = persona_pipeline(tmp_path)
    (d,) = run_more(pipe, [chat("q1", "2026-11-20T23:30:00+09:00", VISIT_PHOTO, device="phone")])
    assert (d.decision, d.reason_code) == ("silent", "irrelevant_branch") and pipe.held_ids == []


class _DocRunner(TemplateRunner):
    """Answers a document photo with a card, a Kakao draft and a notifying reason, as a model might."""

    def __call__(self, event, ctx):
        src = ctx["source"]
        line = next(t for t in src.text.split("\n") if t.startswith("소견"))
        return Decision(event.event_id, "act", "new_result", citations=[Citation(src.source_id, line)],
                        card=Card("t", "b", "n"), kakao_draft="메모", approval="pending")


def test_chat_document_bypasses_cap_kakao_and_notified(tmp_path):
    pipe = persona_pipeline(tmp_path, lambda tree, profile: _DocRunner(tree, profile), max_interrupts_per_day=0)
    (d,) = run_more(pipe, [chat("q1", "2026-11-20T23:30:00+09:00", VISIT_PHOTO, device="phone")])
    assert (d.decision, d.reason_code, d.verified) == ("act", "new_result", True)
    assert (d.kakao_draft, d.approval, d.tier) == ("", "", "")
    assert not pipe.tree.was_notified(fingerprint(d)) and outbox_lines(tmp_path) == []
    assert run_more(pipe, [approval("a1", "q1", "approve")]) == []     # nothing waits for a person


def test_proposal_from_a_chat_photo_waits_for_approval(tmp_path):
    cite = {"source_id": "photo:visit-copy-1", "quote": "다음 외래 2026.12.04(금) 10:00"}
    script = [ai(("propose_appointment", {"day": "2026-12-04", "time": "10:00", "title": "다음 외래", "citation": cite})),
              ai(("submit_decision", {"rationale": "x", "decision": "ask", "reason_code": "appointment_found",
                                      "citations": [cite]})), ai(text="끝")] * 2
    pipe = persona_pipeline(tmp_path, lambda tree, profile: DeepAgentRunner(FakeToolModel(messages=iter(script)), tree, profile))
    (d,) = run_more(pipe, [chat("q1", "2026-11-20T18:00:00+09:00", VISIT_PHOTO, device="phone")])
    assert (d.decision, d.reason_code, d.verified, d.tier) == ("ask", "appointment_found", True, "")
    assert d.proposal.status == "pending" and d.kakao_draft == "" and d.chat.device == "phone"
    assert pipe.tree.source("agent-proposal:q1") is None
    (a,) = run_more(pipe, [approval("a1", "q1", "approve", at="2026-11-21T09:00:00+09:00")])
    assert a.proposal.status == "approved" and pipe.tree.source("agent-proposal:q1").raw_format == "agent-proposal"


class _Spy(TemplateRunner):
    def __init__(self, tree, profile, seen, guesses=()):
        super().__init__(tree, profile)
        self.seen, self.guesses = seen, list(guesses)

    def query(self, event, ctx):
        self.seen.append(("query", len(self.seen)))
        return self.guesses


def test_code_answer_is_shown_before_the_model_runs(tmp_path):
    seen = []
    pipe = persona_pipeline(tmp_path, lambda tree, profile: _Spy(tree, profile, seen))
    run_events(pipe, list(HOLD_BASE))
    pipe.on_glasses_code = lambda answer: seen.append(("hud", answer.hud, [i.state for i in answer.items]))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", BUNSIK)])
    assert [s[0] for s in seen] == ["hud", "query"]
    assert seen[0][1] == ("⏳ 흑미 주먹밥 안내문 기간", "휴대폰에 메뉴 8개 정리") and "agent_guess" not in seen[0][2]
    assert d.query.hud == seen[0][1]


def test_a_guess_replaces_only_a_no_overlap_item_and_the_hud_follows(tmp_path):
    seen = []

    pipe = persona_pipeline(tmp_path, lambda tree, profile: _Spy(tree, profile, seen))
    run_events(pipe, list(HOLD_BASE))
    base = run_more(pipe, [chat("q0", "2026-11-18T12:30:00+09:00", BUNSIK)])[0]
    kimbap = next(i for i in base.query.items if i.name == "김밥")
    window = next(i for i in base.query.items if i.name == "흑미 주먹밥")
    pipe.runner.guesses = [dataclasses.replace(kimbap, state="agent_guess", origin="model", basis="추정"),
                           dataclasses.replace(window, state="agent_guess", origin="model", basis="추정")]
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:31:00+09:00", BUNSIK)])
    states = {i.name: i.state for i in d.query.items}
    assert states["김밥"] == "agent_guess" and states["흑미 주먹밥"] == "instruction_window"
    assert d.chat.hud[:2] == ("⏳ 흑미 주먹밥 안내문 기간", "? 김밥 추정")


def test_a_failing_guess_keeps_the_code_answer(tmp_path):
    class Boom(TemplateRunner):
        def query(self, event, ctx):
            raise TimeoutError("x")

    pipe = persona_pipeline(tmp_path, lambda tree, profile: Boom(tree, profile))
    run_events(pipe, list(HOLD_BASE))
    (d,) = run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", BUNSIK)])
    assert d.reason_code == "query_answer" and d.verified and trace(tmp_path, "q1")["agent_error"] == "TimeoutError"


def test_trace_has_counts_never_text(tmp_path):
    pipe = persona_pipeline(tmp_path)
    run_events(pipe, list(HOLD_BASE))
    run_more(pipe, [chat("q1", "2026-11-18T12:30:00+09:00", BUNSIK)])
    t = trace(tmp_path, "q1")
    assert t["chat"] == {"device": "glasses", "kind": "restaurant", "text_chars": len(ASK)}
    assert set(t["glasses_ms"]) == {"code", "total"} and 0 <= t["glasses_ms"]["code"] <= t["glasses_ms"]["total"]
    assert t["item_states"] == {"instruction_window": 1, "no_overlap_printed": 7}
    assert (t["type"], t["gate"], t["tier"], t["decision"], t["reason_code"]) == ("chat_message", "query", "", "act", "query_answer")
    raw = (tmp_path / "trace.jsonl").read_text(encoding="utf-8")
    for text in (ASK, "흑미", "김밥", "합성 분식 메뉴"):
        assert text not in raw


def test_decision_round_trips_through_json(tmp_path):
    out = run_events(persona_pipeline(tmp_path), ["e00", "e03", "e04", "e18"])
    d = out["e18"][0]
    row = [r for r in out.pipe.tree.decisions() if r["decision"]["event_id"] == "e18"][-1]["decision"]
    assert decision_from_dict(json.loads(json.dumps(dataclasses.asdict(d)))) == d == decision_from_dict(row)
    from korea.agent.model import AnswerItem, ChatTurn
    turn = ChatTurn("c", "phone", ("x",), (AnswerItem((Citation("s", "q"),), "t", "model"),))
    again = decision_from_dict(json.loads(json.dumps(dataclasses.asdict(Decision("e", "act", "chat_answer", chat=turn)))))
    assert again.chat == turn
