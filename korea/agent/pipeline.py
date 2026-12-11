"""Event pipeline: load -> upsert -> rule links -> pre_gate -> runner -> verify -> post_gate -> record -> trace.

Approval events resume a pending KakaoTalk draft; only approve/edit sends, exactly once, through the outbox.
An edited memo is the person's own text: it is sent as written, and the verifier's reasons are traced only.
A row with approval "sending" is committed before the send. A send that raises, or a crash that leaves "sending" as the
latest row, may or may not have been delivered: it is recorded as approval "send_unknown" and never resent.
"Decided", not "stored", is the idempotency key: a redelivered document whose stored text has no decided row is decided
as new (no new version); a hold of agent_error, no_decision or split_vote is not a decision. A fingerprint is marked
notified only after the decision is committed. An event that stages several documents gives each row its own subject
id `<event>:<source>`. A rule-found allergy match not yet told is never lost to the model: when the checked decision is
silent, a hold, an ask or an unverified act, code commits the TemplateRunner's card instead; beside a verified act for
another reason (a correction) it commits that card as a second row `<subject>:allergy` (trace: allergy_floor).
An approval (approve or edit, and a proposal's approve) first checks that the draft's citations still hold in the
current plain-id sources and, for a visit-prep note, that its appointment is still upcoming; if not, nothing is sent or
written, the row is recorded as approval "superseded" and a code card says so (trace: the failed check's kind only).
Quiet-hours holds (sources, and clocks that would act) wait in memory, are rebuilt from the tree on a restart (a
source's latest row is a quiet_hours hold), and are re-evaluated by the next clock event at the clock's own time. A source file that cannot be read makes its event a hold (load_error); the run goes on.
The JSONL trace never stores document text, card text or memo text: quotes are reduced to their lengths, and
errors to their exception type.
"""
from __future__ import annotations

import dataclasses
import json
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import kakao
from . import prep
from .sources import foodsafety
from .cards import ADVICE_QUESTION, CardRenderer, TemplateRunner, render_answer
from .gates import in_quiet_hours, post_gate, pre_gate
from .glasses import (answer_problems, barcode_lines, check_guess, code_states, frame_source, guess_item, guess_target, hud_lines,
                      load_frame, phone_body, photo_kind, reply_hud, uncompared_allergies, uses_barcode)
from .model import (AnswerItem, Card, ChatTurn, Citation, DateMismatch, Decision, Event, NoteItem, Profile, Proposal, QueryAnswer,
                    QueryItem, Source, Tree, UpsertResult)
from .proposals import proposal_source
from .windows import Clause, active, date_mismatches, unread_sentences
from .rules import (VERSIONED, allergy_matches, covers, document_medication_mentions, record_links,
                    screening_episodes)
from .sources import load_any
from .sources._common import INSTRUCTION_PATTERN, instruction_lines  # noqa: F401  (INSTRUCTION_PATTERN: re-export)
from .tools import build_context, profile_summary
from .tiers import build_digest, digest_due, over_cap, pending_digest, tier_of
from .verify import allergy_fingerprint, checked_citations, explain, fingerprint, verify, without_contacts

SOURCE_EVENTS = ("source_arrived", "device_changes", "calendar_changed")
APPROVAL = {"approve": "approved", "edit": "edited", "reject": "rejected"}
INSTRUCTION_FLAG = "instruction_line_present"
UNDECIDED_HOLDS = ("agent_error", "no_decision", "split_vote")  # a hold that decided nothing: a redelivery decides again
# Fixed sentences of a chat reply that code writes (the card's title and body are the same sentence).
PHOTO_UNREADABLE = "사진 파일을 읽지 못했습니다."
NO_PHOTO_READER = "이 컴퓨터에서는 사진을 읽을 수 없습니다."
FILED_NOTHING_NEW = "기록에 넣어 두었습니다. 새로 알릴 내용은 찾지 못했습니다."
STALE_DRAFT = "초안을 만든 뒤 근거 기록이 바뀌어 이 초안은 보내지 않았습니다."


def _sentence(text: str) -> Card:
    return Card(text, text, "")


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _with_guesses(items: tuple[QueryItem, ...], raw: list, src: Source, tree: Tree,
                  clauses: list[Clause]) -> tuple[tuple[QueryItem, ...], int]:
    """Each estimate that passes check_guess replaces the code item it is about, found by name among the items code left at
    `no_overlap_printed`; the item keeps its name, line and citations and gains the estimate's record citation. A second
    estimate for an item already estimated, or one that fails a check, is dropped. Returns the items and the kept count."""
    out, kept = list(items), 0
    for g in raw:
        if not isinstance(g, dict) or check_guess(g, out, src, tree, clauses):
            continue
        at = out.index(guess_target(g, out))
        out[at] = guess_item(out[at], g)
        kept += 1
    return tuple(out), kept


class _LoadFailed(Exception):
    """A source file of the event could not be read; carries only the exception type name."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class Staged:
    source_id: str
    upsert: UpsertResult
    prior: Source | None  # the earlier version under its citable "<id>@v<n>" id, only for revision/supersedes
    content_hash: str = ""  # of the text this arrival carried: a row decides that text, not just the id


def read_events(path: Path) -> list[Event]:
    return [Event(**json.loads(line)) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _citation(c: dict) -> Citation:
    return Citation(c["source_id"], c["quote"])


def _citations(items: list | None) -> tuple[Citation, ...]:
    return tuple(_citation(c) for c in items or ())


def _proposal(p: dict) -> Proposal:
    return Proposal(p["day"], p["time"], p["title"], _citation(p["citation"]), p.get("status", "pending"))


def _note_item(n: dict) -> NoteItem:
    return NoteItem(n["section"], _citations(n.get("citations")), n["text"], n["origin"])


def _query_item(q: dict) -> QueryItem:
    return QueryItem(q["name"], q["line"], q["state"], _citations(q.get("citations")), q["basis"],
                     q.get("next_step", ""), q.get("origin", "code"))


def _query(q: dict) -> QueryAnswer:
    return QueryAnswer(q["place"], q["place_type"], tuple(_query_item(i) for i in q.get("items", ())),
                       tuple(q.get("hud", ())), q.get("excluded_instruction_lines", 0), q.get("unreadable_lines", 0),
                       bool(q.get("barcode_note", False)), tuple(q.get("uncompared_allergies", ())),
                       tuple(DateMismatch(m["sheet_day"], m["booking_day"], _citation(m["sheet"]), _citation(m["booking"]))
                             for m in q.get("date_mismatch", ())), int(q.get("unread_instruction_lines", 0)))


def _answer_item(a: dict) -> AnswerItem:
    return AnswerItem(_citations(a.get("citations")), a["text"], a["origin"])


def _chat_turn(c: dict) -> ChatTurn:
    return ChatTurn(c["conversation_id"], c["device"], tuple(c.get("hud", ())),
                    tuple(_answer_item(a) for a in c.get("answer", ())))


def decision_from_dict(d: dict) -> Decision:
    """Rebuild a Decision from its JSON shape (dataclasses.asdict, tuples as lists), nested dataclasses included.
    New nested fields get one small builder above and one line here."""
    card = d.get("card")
    return Decision(event_id=d["event_id"], decision=d["decision"], reason_code=d["reason_code"],
                    gate=d.get("gate", "agent"),
                    citations=list(_citations(d.get("citations"))),
                    card=Card(card["title"], card["body"], card["next_step"]) if card else None,
                    kakao_draft=d.get("kakao_draft", ""), verified=bool(d.get("verified")),
                    approval=d.get("approval", ""), trace_id=d.get("trace_id", ""),
                    tier=d.get("tier", ""),
                    proposal=_proposal(d["proposal"]) if d.get("proposal") else None,
                    note=tuple(_note_item(n) for n in d.get("note") or ()),
                    query=_query(d["query"]) if d.get("query") else None,
                    chat=_chat_turn(d["chat"]) if d.get("chat") else None,
                    source_ids=[str(s) for s in d.get("source_ids") or ()],
                    content_hashes=[str(s) for s in d.get("content_hashes") or ()],
                    visit_key=str(d.get("visit_key") or ""),
                    memo_origin=d["memo_origin"] if d.get("memo_origin") in ("model", "person") else "code")


def _open_decision(rows: list[Decision]) -> Decision | None:
    """The decision an approval answers: the latest state of the last decision still waiting for a person (a Kakao
    draft or a proposal), else the last row. A row answered later (same reason and citations) is no longer waiting."""
    latest = {(d.reason_code, tuple(d.citations)): d for d in rows}
    waiting = [d for d in latest.values() if d.approval != "superseded"
               and (d.approval == "pending" or (d.proposal and d.proposal.status == "pending"))]
    return waiting[-1] if waiting else (rows[-1] if rows else None)


def untrusted_lines(source: Source | None) -> list[dict]:
    """Line numbers of instruction-like text in an arriving document. Such lines are never citable (verify.py);
    the trace flags their presence and nothing else changes."""
    if source is None:
        return []
    return [{"source_id": source.source_id, "line": n} for n, _, _ in instruction_lines(source.text)]


def _cites(decision: Decision | None) -> list[dict]:
    return [{"source_id": c.source_id, "quote_chars": len(c.quote)} for c in (decision.citations if decision else [])]


def _info(**over: Any) -> dict:
    return {"runner": "", "tool_calls": [], "verifier": [], "untrusted_instructions": [], "memo_dropped": "",
            "memo_citations": [], "agent_stop": {}, "usage": {}, "agent_error": "", "load_error": "", "citations_dropped": 0,
            "rationale_chars": 0, "votes": {}, "plan": {}, "note_items": {}, "plan_seed": "", "chat": {},
            "glasses_ms": {}, "item_states": {}, "hook_error": "", "guesses": {}, "allergy_floor": "", "allergy_floor_failed": False, "notify": "",
            "notify_also": [], "extra": None, **over}


def build_prep_context(tree: Tree, profile: Profile, event: Event, a: prep.Appointment, today: str) -> dict:
    """What code already knows when a visit-prep note opens: the booking, the items code always adds, the documents
    that belong to this visit, the screening cases and the day the record is current to."""
    return {"event": event, "today": today, "appointment": a, "code_items": prep.code_items(tree, a),
            "related": prep.related_sources(tree, a, today), "as_of": prep.as_of(tree),
            "episodes": screening_episodes(tree, today), "profile": profile_summary(profile), "tool_calls": []}


class Pipeline:
    def __init__(self, tree: Tree, profile: Profile, runner: Callable[[Event, dict], Decision], persona_dir: Path,
                 trace_path: Path, outbox: kakao.Outbox, today_fn: Callable[[str], str] | None = None,
                 on_glasses_code: Callable[[QueryAnswer], None] | None = None) -> None:
        self.tree, self.profile, self.runner, self.outbox = tree, profile, runner, outbox
        self.cards = CardRenderer(tree)
        self.on_glasses_code = on_glasses_code  # called with the code-only answer before runner.query runs
        self.persona_dir = Path(persona_dir).resolve()
        self.trace_path = Path(trace_path)
        self.today_fn = today_fn or (lambda at: at[:10])  # evaluation timestamp -> YYYY-MM-DD
        # None: a clock's own deadline check. Rebuilt from the tree, so a restart keeps a quiet-hours hold.
        self._held: list[tuple[Event, list[Staged | None]]] = self._restore_held()

    def _restore_held(self) -> list[tuple[Event, list[Staged | None]]]:
        """The quiet-hours holds of sources, rebuilt from the tree after a restart: a subject whose latest row is a
        quiet_hours hold of one stored source. A clock's own hold (or a prep note's) names no source: the next clock
        rechecks it, so it needs nothing here. Subjects are compared by the exact key stored on the rows."""
        latest: dict[str, dict] = {}
        for r in self.tree.decisions():
            subject = r["decision"]["event_id"]
            latest.pop(subject, None)  # a later row moves the subject to the end, so the order stays the commit order
            latest[subject] = r
        held: list[tuple[Event, list[Staged | None]]] = []
        for subject, r in latest.items():
            d = r["decision"]
            ids, hashes = d.get("source_ids") or [], d.get("content_hashes") or [""]
            if (d["decision"], d["reason_code"]) != ("hold", "quiet_hours") or len(ids) != 1 or self.tree.source(ids[0]) is None:
                continue
            up = self._redelivered(ids[0])
            held.append((Event(subject, r["at"], r["type"], {}), [Staged(ids[0], up, self._prior(up), hashes[0])]))
        return held

    @property
    def held_ids(self) -> list[str]:
        return [ev.event_id for ev, _ in self._held]

    @property
    def runner_label(self) -> str:
        return str(getattr(self.runner, "label", type(self.runner).__name__))

    def process(self, event: Event) -> list[Decision]:
        if event.type == "import_history":
            return self._import(event)
        if event.type in SOURCE_EVENTS:
            return self._arrive(event)
        if event.type == "clock":
            return self._clock(event)
        if event.type == "approval":
            return self._approval(event)
        if event.type == "preference_changed":
            return self._preference(event)
        if event.type == "chat_message":
            return self._chat(event)
        raise ValueError(f"unsupported event type: {event.type!r}")

    # ---- loading -------------------------------------------------------------------------------
    def _paths(self, event: Event) -> list[Path]:
        p = event.payload
        rels = list(p.get("paths", [])) or ([p["path"]] if "path" in p else [])
        out = []
        for rel in rels:
            path = (self.persona_dir / str(rel)).resolve()
            if not path.is_relative_to(self.persona_dir):
                raise ValueError(f"event path outside the persona directory: {rel!r}")
            out.append(path)
        return out

    def _load(self, event: Event) -> list[Source]:
        """Every path is checked, then every file parsed, before anything is stored."""
        paths = self._paths(event)  # a path outside the persona directory is refused, not a load error
        try:
            return [src for path in paths for src in load_any(path)]
        except Exception as exc:  # noqa: BLE001 - any parser failure: the event holds, the run goes on
            raise _LoadFailed(type(exc).__name__) from None

    def _decided(self, source_id: str, content_hash: str) -> bool:
        """A committed row decided this text of this stored source: anything but a hold that decided nothing. A row
        written without hashes (an older database) decides every version of its source."""
        for r in self.tree.decisions():
            d = r["decision"]
            if (source_id in (d.get("source_ids") or ()) and (content_hash in (d.get("content_hashes") or ())
                                                              or not d.get("content_hashes"))
                    and not (d["decision"] == "hold" and d["reason_code"] in UNDECIDED_HOLDS)):
                return True
        return False

    def _redelivered(self, source_id: str) -> UpsertResult:
        """What the arrival was when its text was stored: a revision or supersession keeps its prior (so a crash after
        the upsert still yields the correction), anything else is new."""
        edge = next((n for n in self.tree.neighbors(f"source:{source_id}")
                     if n["rel"] == "SUPERSEDES" and n["direction"] == "out"), None)
        if edge is None:
            return UpsertResult("new", source_id, reason="undecided_redelivery")
        node = str(edge["node"]).removeprefix("source:")
        base, sep, version = node.rpartition("@v")
        same = bool(sep) and version.isdigit() and base == source_id
        return UpsertResult(str(edge["evidence"].get("state", "revision")), source_id, source_id if same else node,
                            int(version) if same else 1, "undecided_redelivery")  # type: ignore[arg-type]

    def _stage(self, event: Event, loaded: list[Source], *, resume: bool = False) -> list[Staged]:
        """Upsert each source. `resume`: a duplicate of the current stored text that no committed row decided (a crash
        between upsert and commit, or a model failure) is decided as new, with no new version."""
        staged = []
        for src in loaded:
            up = self.tree.upsert(src, event.at)
            if (resume and up.state == "duplicate" and not up.reason
                    and not self._decided(up.source_id, src.content_hash)):
                stored = self.tree.source(up.source_id)
                if stored is not None and stored.content_hash == src.content_hash:
                    up = self._redelivered(up.source_id)
            staged.append(Staged(up.source_id, up, self._prior(up), src.content_hash))
        return staged

    def _prior(self, up: UpsertResult) -> Source | None:
        """The earlier version a revision or supersession retired, under its citable "<id>@v<n>" id; a different
        document it supersedes is still its own current version, cited by its plain id."""
        if up.state in ("revision", "supersedes") and up.prior_source_id and up.prior_version:
            return self.tree.source(f"{up.prior_source_id}@v{up.prior_version}"
                                    if up.prior_source_id == up.source_id else up.prior_source_id)
        return None

    def _load_error(self, event: Event, kind: str) -> list[Decision]:
        d = Decision(event.event_id, "hold", "load_error", gate="load")
        return [self._commit(event, event, d, at=event.at, staged=[], info=_info(load_error=kind))]

    def _link(self, staged: list[Staged], today: str) -> None:
        matches = [m for st in staged for m in allergy_matches(self.tree, st.source_id)
                   + document_medication_mentions(self.tree, st.source_id)]
        record_links(self.tree, screening_episodes(self.tree, today), matches)  # type: ignore[arg-type]

    # ---- deciding ------------------------------------------------------------------------------
    def _decide(self, event: Event, st: Staged | None, *, at: str, today: str,
                chat: bool = False) -> tuple[Decision, dict]:
        """`chat`: the person asked, so no quiet-hours hold, no notified fingerprint, no cap, no Kakao draft."""
        src = self.tree.source(st.source_id) if st else None
        up = st.upsert if st else None
        info = _info(untrusted_instructions=untrusted_lines(src))
        gate = pre_gate(event, up, src, self.profile, self.tree, today, at=at, chat=chat)
        if gate is not None:
            return gate, info
        ctx = build_context(self.tree, self.profile, event, source=src, upsert=up,
                            prior=st.prior if st else None, today=today)
        raw = dataclasses.replace(self.runner(event, ctx), event_id=event.event_id)
        subject_id = st.source_id if st else None
        info.update(runner=self.runner_label, tool_calls=list(ctx.get("tool_calls", [])),
                    rationale_chars=int(ctx.get("rationale_chars") or 0),
                    verifier=explain(raw, self.tree, today=today, lead_days=self.profile.lead_days,
                                     subject_id=subject_id),
                    memo_dropped=str(ctx.get("memo_dropped") or ""),
                    memo_citations=[{"source_id": c["source_id"], "quote_chars": len(c["quote"])}
                                    for c in ctx.get("memo_citations") or []],
                    agent_stop=dict(ctx.get("agent_stop") or {}), agent_error=str(ctx.get("agent_error") or ""),
                    usage=dict(ctx.get("usage") or {}), votes=dict(ctx.get("votes") or {}))
        checked = verify(raw, self.tree, today=today, lead_days=self.profile.lead_days, subject_id=subject_id)
        if raw.kakao_draft and checked.verified and not checked.kakao_draft:
            info["memo_dropped"] = "contact_info"  # the verifier drops a memo with a link or phone number (R47)
        fresh = [m for m in ctx.get("allergy_matches") or [] if not self.tree.was_notified(allergy_fingerprint(m))]
        if fresh and (checked.decision, checked.reason_code) != ("act", "allergy_match"):
            # a floor under what the rules found and the person has not been told: the code-written card, checked like
            # any card. Beside a verified act for another reason (a correction) it is a second row; otherwise (silence,
            # a hold, a failure, an ask, an unverified act) it replaces the decision. Kinds and reasons are traced only.
            if not chat and checked.decision == "act" and checked.verified:
                info["extra"] = self._allergy_row(event, ctx, today, subject_id, f"alongside:{checked.decision}/{checked.reason_code}")
            else:
                info["allergy_floor"] = f"{checked.decision}/{checked.reason_code}"
                raw, checked, info["verifier"] = self._floor_card(event, ctx, today, subject_id)
                info["allergy_floor_failed"] = not checked.verified  # not retried: the hold stands
                if raw.kakao_draft and checked.verified and not checked.kakao_draft:
                    info["memo_dropped"] = "contact_info"
        info["citations_dropped"] = len(raw.citations) - len(checked.citations)  # a count only, never the text
        if chat:
            return self._settle(checked, at, chat=True), info
        decision = self._settle(post_gate(checked, self.tree), at)
        self._notify(decision, ctx, info, event.event_id)
        return decision, info

    def _floor_card(self, event: Event, ctx: dict, today: str, subject_id: str | None) -> tuple[Decision, Decision, list]:
        """The TemplateRunner's decision for the event, and what the verifier makes of it."""
        raw = dataclasses.replace(TemplateRunner(self.tree, self.profile)(event, ctx), event_id=event.event_id)
        return (raw, verify(raw, self.tree, today=today, lead_days=self.profile.lead_days, subject_id=subject_id),
                explain(raw, self.tree, today=today, lead_days=self.profile.lead_days, subject_id=subject_id))

    def _allergy_row(self, event: Event, ctx: dict, today: str, subject_id: str | None, floor: str) -> tuple:
        """The code allergy card as a row of its own, `<subject>:allergy`, beside the runner's decision; a memo the
        verifier drops (R47) is traced as `memo_dropped`, as on the main row."""
        subject = dataclasses.replace(event, event_id=f"{event.event_id}:allergy")
        raw, checked, verifier = self._floor_card(subject, ctx, today, subject_id)
        decision = self._settle(post_gate(checked, self.tree), event.at)
        dropped = bool(raw.kakao_draft and checked.verified and not checked.kakao_draft)
        info = _info(runner="template", verifier=verifier, allergy_floor=floor, allergy_floor_failed=not checked.verified,
                     citations_dropped=0, memo_dropped="contact_info" if dropped else "")
        self._notify(decision, ctx, info, subject.event_id)
        return subject, decision, info

    def _notify(self, decision: Decision, ctx: dict, info: dict, ref: str) -> None:
        """What _commit marks notified together with the row: the decision's fingerprint and, for an allergy card, each
        match it covers (so a later document repeating that overlap is not told again)."""
        if decision.verified and decision.decision in ("act", "ask"):
            info["notify"] = ref
            if decision.reason_code == "allergy_match":
                info["notify_also"] = [allergy_fingerprint(m) for m in ctx.get("allergy_matches") or []
                                       if covers(m.left, decision.citations) and covers(m.right, decision.citations)]

    def _settle(self, d: Decision, at: str, chat: bool = False) -> Decision:
        """A KakaoTalk draft survives only on a verified act for a kakao profile; it then waits for a person. An ask
        never carries one. The decision's tier is set here, from its final reason code. Past the day's interrupt cap
        a non-allergy act keeps its card but loses its draft and goes to the evening digest. A chat reply is no
        notification: no draft, no tier, no cap (a proposal it carries stays pending for an approval)."""
        if chat:
            return dataclasses.replace(d, kakao_draft="", approval="", tier="")
        if d.decision == "act" and d.verified and d.kakao_draft and self.profile.channel == "kakao":
            if tier_of(d) == "interrupt" and over_cap(self.tree, d, at, self.profile):
                return dataclasses.replace(d, kakao_draft="", approval="", tier="digest")
            return dataclasses.replace(d, kakao_draft=kakao.clamp_text(d.kakao_draft), approval="pending",
                                       tier=tier_of(d))
        return dataclasses.replace(d, kakao_draft="", approval="", tier=tier_of(d))

    def _commit(self, trigger: Event, subject: Event, decision: Decision, *, at: str, staged: list[Staged],
                info: dict, decides: bool = True) -> Decision:
        """Record the row and trace it. `decides`: the row names the stored texts it decided (the allergy row beside a
        decision does not, so a crash between the two leaves the source undecided)."""
        decision = dataclasses.replace(decision, event_id=subject.event_id,
                                       trace_id=decision.trace_id or f"{trigger.event_id}:{subject.event_id}",
                                       source_ids=list(dict.fromkeys(s.source_id for s in staged)) if decides else [],
                                       content_hashes=list(dict.fromkeys(s.content_hash for s in staged
                                                                          if s.content_hash)) if decides else [])
        with self.tree.transaction():  # the row and its notified marks stand together or not at all
            self.tree.record_decision(trigger, decision)
            if info["notify"]:
                for fp in (fingerprint(decision), *info["notify_also"]):
                    self.tree.mark_notified(fp, info["notify"])
        untrusted = info["untrusted_instructions"]
        usage = {"usage": info["usage"]} if info["usage"] else {}
        votes = {"votes": info["votes"]} if info["votes"] else {}
        prep_counts = {k: info[k] for k in ("plan", "note_items", "plan_seed", "chat", "glasses_ms", "item_states", "hook_error", "guesses",
                                            "allergy_floor", "allergy_floor_failed") if info[k]}  # counts, timings and kinds only, never text
        self._trace({**usage, **votes, **prep_counts, "event_id": subject.event_id, "at": at, "type": subject.type,
                     "trigger": trigger.event_id,
                     "upsert": [{"state": s.upsert.state, "source_id": s.upsert.source_id,
                                 "prior_source_id": s.upsert.prior_source_id, **({"reason": s.upsert.reason} if s.upsert.reason else {})}
                                for s in staged],
                     "gate": decision.gate, "tier": decision.tier, "runner": info["runner"],
                     "tool_calls": info["tool_calls"], "rationale_chars": info["rationale_chars"],
                     "decision": decision.decision, "reason_code": decision.reason_code,
                     "verified": decision.verified, "approval": decision.approval, "citations": _cites(decision),
                     "citations_dropped": info["citations_dropped"],
                     "verifier": info["verifier"], "memo_dropped": info["memo_dropped"],
                     "memo_citations": info["memo_citations"], "untrusted_instructions": untrusted,
                     "flags": [INSTRUCTION_FLAG] if untrusted else [], "agent_stop": info["agent_stop"],
                     "agent_error": info["agent_error"], "load_error": info["load_error"]})
        return decision

    def _commit_with_extra(self, trigger: Event, subject: Event, d: Decision, info: dict, staged: list[Staged],
                           at: str) -> list[Decision]:
        """The decision's row, preceded by the code allergy row when one was made beside it. The allergy row goes first
        and does not mark the source decided: a crash between the two rows re-decides the source, and the allergy it
        already told is then not told twice."""
        extra = info.get("extra")
        beside = None
        if extra is not None:
            e_subject, e_d, e_info = extra
            beside = self._commit(trigger, e_subject, e_d, at=at, staged=staged, info=e_info, decides=False)
        main = self._commit(trigger, subject, d, at=at, staged=staged, info=info)
        return [main] if beside is None else [main, beside]

    def _trace(self, line: dict) -> None:
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")

    # ---- event kinds ---------------------------------------------------------------------------
    def _import(self, event: Event) -> list[Decision]:
        try:
            loaded = self._load(event)
        except _LoadFailed as exc:
            return self._load_error(event, exc.kind)
        staged = self._stage(event, loaded)
        today = self.today_fn(event.at)
        self._link(staged, today)
        gate = pre_gate(event, None, None, self.profile, self.tree, today)  # silent first_import, no runner
        if gate is None:
            raise RuntimeError("import_history must be decided by the import gate")
        untrusted = [u for st in staged for u in untrusted_lines(self.tree.source(st.source_id))]
        return [self._commit(event, event, gate, at=event.at, staged=staged,
                             info=_info(untrusted_instructions=untrusted))]

    def _arrive(self, event: Event) -> list[Decision]:
        try:
            loaded = self._load(event)
        except _LoadFailed as exc:
            return self._load_error(event, exc.kind)
        staged = self._stage(event, loaded, resume=True)
        today = self.today_fn(event.at)
        self._link(staged, today)
        if not staged:
            d, info = self._decide(event, None, at=event.at, today=today)
            return [self._commit(event, event, d, at=event.at, staged=[], info=info)]
        out: list[Decision] = []
        silent: list[tuple[Event, Staged, Decision, dict]] = []
        for st in staged:  # one event, several sources: keep what speaks or holds, else one silent row
            # each row of a multi-document event has its own subject (thread, trace id, approval ref), and is committed
            # before the next is decided, so the daily cap and the notified fingerprints see the rows before it
            subject = dataclasses.replace(event, event_id=f"{event.event_id}:{st.source_id}") if len(staged) > 1 else event
            d, info = self._decide(subject, st, at=event.at, today=today)
            if d.decision == "silent" and len(staged) > 1:
                silent.append((subject, st, d, info))
                continue
            if (d.decision, d.reason_code) == ("hold", "quiet_hours"):
                self._held.append((subject, [st]))
            out += self._commit_with_extra(event, subject, d, info, [st], event.at)
        if not out:
            subject, st, d, info = silent[0]
            out.append(self._commit(event, subject, d, at=event.at, staged=[st], info=info))
        return out

    def _clock(self, event: Event) -> list[Decision]:
        today = self.today_fn(event.at)
        out, still = [], []
        for held_event, items in self._held:  # re-evaluate holds at the clock's time
            remaining = []
            for st in items:
                d, info = self._decide(held_event, st, at=event.at, today=today)
                if (d.decision, d.reason_code) == ("hold", "quiet_hours"):
                    remaining.append(st)
                    continue
                out += self._commit_with_extra(event, held_event, d, info, [st] if st else [], event.at)
            if remaining:
                still.append((held_event, remaining))
        self._held = still
        d, info = self._decide(event, None, at=event.at, today=today)  # then the clock's own deadline check
        if (d.decision, d.reason_code) == ("hold", "quiet_hours"):
            self._held.append((event, [None]))  # it would act: wait for the next clock outside quiet hours
        out.append(self._commit(event, event, d, at=event.at, staged=[], info=info))
        out += self._prep_pass(event, today)
        rows = pending_digest(self.tree, event.at, self.profile.timezone)
        if rows and digest_due(event.at, self.profile, rows):  # one digest of what the day's asks and demoted acts left
            built = build_digest(event, rows, self.profile)
            digest = self._commit(event, dataclasses.replace(event, event_id=built.event_id), built, at=event.at,
                                  staged=[], info=_info())
            for r in rows:
                self.tree.mark_notified(f"digest:{r['decision']['trace_id']}", event.event_id)
            out.append(digest)
        return out

    def _prep_pass(self, event: Event, today: str) -> list[Decision]:
        """One visit-prep note for each booking within prep_days that has none yet. Each note has its own subject id
        (`<clock>:prep:<appointment source>`, like the digest's), so an approval of it never answers another decision
        of the same clock. In quiet hours the booking waits: nothing is fingerprinted, so the next clock retries."""
        out = []
        for a in prep.upcoming_appointments(self.tree, today, self.profile.prep_days):
            if self.tree.was_notified(prep.prep_fingerprint(a)) or self.tree.was_notified(prep.source_fingerprint(a)):
                continue
            subject = dataclasses.replace(event, event_id=f"{event.event_id}:prep:{a.source_id}")
            if in_quiet_hours(event.at, self.profile.quiet_hours, self.profile.timezone):
                hold = Decision(subject.event_id, "hold", "quiet_hours", gate="quiet_hours", trace_id=subject.event_id)
                out.append(self._commit(event, subject, hold, at=event.at, staged=[], info=_info()))
                continue
            ctx = build_prep_context(self.tree, self.profile, event, a, today)
            try:
                raw = dataclasses.replace(self.runner.prep(subject, ctx),  # type: ignore[attr-defined]
                                          event_id=subject.event_id)
            except Exception as exc:  # noqa: BLE001 - this booking holds, nothing is fingerprinted, the others go on
                hold = Decision(subject.event_id, "hold", "agent_error", gate="agent", trace_id=subject.event_id)
                out.append(self._commit(event, subject, hold, at=event.at, staged=[],
                                        info=_info(runner=self.runner_label, agent_error=type(exc).__name__)))
                continue
            info = _info(runner=self.runner_label, tool_calls=list(ctx.get("tool_calls", [])),
                         verifier=explain(raw, self.tree, today=today, lead_days=self.profile.lead_days),
                         agent_stop=dict(ctx.get("agent_stop") or {}), agent_error=str(ctx.get("agent_error") or ""),
                         usage=dict(ctx.get("usage") or {}), plan=dict(ctx.get("plan") or {}),
                         note_items=dict(ctx.get("note_items_count") or {}),
                         plan_seed=str(ctx.get("plan_seed") or ""))
            checked = verify(raw, self.tree, today=today, lead_days=self.profile.lead_days)
            info["citations_dropped"] = len(raw.citations) - len(checked.citations)
            decision = self._settle(post_gate(checked, self.tree), event.at)
            if decision.verified and decision.decision == "act":
                info["notify"] = subject.event_id  # marked after the note is committed
                info["notify_also"] = [prep.prep_fingerprint(a)]  # the visit itself, whichever file it comes from
            out.append(self._commit(event, subject, dataclasses.replace(decision, trace_id=subject.event_id,
                                                                          visit_key=prep.prep_fingerprint(a)),
                                    at=event.at, staged=[], info=info))
        return out

    def _approval(self, event: Event) -> list[Decision]:
        ref = str(event.payload.get("event_ref", ""))
        choice = str(event.payload.get("choice", ""))
        text = str(event.payload.get("text", "") or "")
        base = _open_decision([decision_from_dict(r["decision"]) for r in self.tree.decisions()
                               if r["decision"]["event_id"] == ref])
        line = {"event_id": event.event_id, "at": event.at, "type": event.type, "trigger": event.event_id,
                "event_ref": ref, "choice": choice, "upsert": [], "gate": "approval", "runner": "",
                "tool_calls": [], "decision": base.decision if base else "",
                "reason_code": base.reason_code if base else "", "verified": bool(base and base.verified),
                "approval": base.approval if base else "", "citations": _cites(base), "verifier": [],
                "untrusted_instructions": [], "flags": [], "sent": False, "edited_by_person": False,
                "edit_verifier": [], "proposal_status": base.proposal.status if base and base.proposal else ""}
        if base is not None and base.approval == "superseded":
            self._trace({**line, "note": "no_pending_draft"})  # refused as stale: a new draft is the only way forward
            return []
        if base is not None and base.proposal is not None and base.proposal.status == "pending":
            return self._answer_proposal(event, base, choice, line)
        if base is not None and base.approval == "send_unknown":
            self._trace({**line, "note": "send_unknown_refused"})  # it may have arrived: never resent automatically
            return []
        if base is not None and base.approval == "sending":
            # an earlier approval wrote "sending" and nothing after it: the send may or may not have gone out
            unknown = dataclasses.replace(base, approval="send_unknown", trace_id=f"{event.event_id}:{ref}")
            self.tree.record_decision(event, unknown)
            self._trace({**line, "approval": "send_unknown", "note": "send_unknown_interrupted"})
            return [unknown]
        if base is None or base.approval != "pending":
            self._trace({**line, "note": "no_pending_draft"})  # already answered, never drafted, or unknown
            return []
        if choice not in APPROVAL or (choice == "edit" and not text.strip()):
            self._trace({**line, "note": "invalid_choice"})
            return []
        if choice in ("approve", "edit") and (kind := self._stale(base, event)):
            return self._superseded(event, base, kind, line)
        resume = getattr(self.runner, "resume", None)
        if callable(resume):
            try:
                resume(ref, choice, text)
                ctx = getattr(self.runner, "contexts", {}).get(ref, {})
                line.update(runner=self.runner_label, tool_calls=list(ctx.get("tool_calls", [])))
                if ctx.get("resume_error"):  # the model's follow-up turn failed; the person's answer stands
                    line["resume_error"] = str(ctx["resume_error"])
            except kakao.NoPendingDraft:
                pass  # no live agent thread (e.g. after a restart): the recorded decision is the authority
            except Exception as exc:  # the approval is recorded and the draft known: answer it once anyway
                line.update(runner=self.runner_label, resume_error=type(exc).__name__)
        final_text = kakao.clamp_text(text) if choice == "edit" else base.kakao_draft
        origin = "person" if choice == "edit" else base.memo_origin  # R79: an edited memo is the person's
        if choice == "edit":  # the person's own words: never blocked, the verifier's view is trace-only
            line.update(edited_by_person=True,
                        edit_verifier=explain(dataclasses.replace(base, kakao_draft=final_text, memo_origin=origin),
                                              self.tree, today=self.today_fn(event.at),
                                              lead_days=self.profile.lead_days))
        if choice in ("approve", "edit"):
            # the marker is committed before the send: a crash after the send leaves "sending", never a pending draft
            self.tree.record_decision(event, dataclasses.replace(base, approval="sending", kakao_draft=final_text,
                                                                  memo_origin=origin,
                                                                  trace_id=f"{event.event_id}:{ref}"))
            try:
                result = self.outbox.send(final_text, event_ref=ref, at=event.at)
            except Exception as exc:  # noqa: BLE001 - e.g. a timeout after the request left: delivery unknown
                unknown = dataclasses.replace(base, approval="send_unknown", kakao_draft=final_text, memo_origin=origin,
                                              trace_id=f"{event.event_id}:{ref}")
                self.tree.record_decision(event, unknown)
                self._trace({**line, "approval": "send_unknown", "note": f"send_unknown:{type(exc).__name__}"})
                return [unknown]
            if not result.get("ok"):
                self.tree.record_decision(event, base)  # nothing was sent: the draft waits again for a later approval
                self._trace({**line, "note": "send_failed"})
                return []
            line["sent"] = True
        decision = dataclasses.replace(base, approval=APPROVAL[choice], kakao_draft=final_text,  # type: ignore[arg-type]
                                       memo_origin=origin, trace_id=f"{event.event_id}:{ref}")
        self.tree.record_decision(event, decision)
        self._trace({**line, "approval": decision.approval})
        return [decision]

    def _stale(self, base: Decision, event: Event) -> str:
        """Whether what the draft stands on changed since it was made: "" when it still holds, else the kind of check
        that failed (never text). A visit-prep note needs its appointment still upcoming; every citation (and a
        proposal's) that names a plain source id must still find its quote in that source's current text."""
        if base.reason_code == "visit_prep":
            booked = prep.upcoming_appointments(self.tree, self.today_fn(event.at), self.profile.prep_days)
            if base.visit_key:
                alive = base.visit_key in {prep.prep_fingerprint(a) for a in booked}
            else:  # a row written before notes named their visit: the source and quote it cited
                alive = fingerprint(base) in {prep.source_fingerprint(a) for a in booked}
            if not alive:
                return "appointment_moved"
        for c in [*base.citations, *([base.proposal.citation] if base.proposal else [])]:
            if VERSIONED.match(c.source_id):
                continue  # a retired version is quoted as it was: it cannot change
            current = self.tree.source(c.source_id)
            if current is None or c.quote not in current.text or not self.tree.is_current(c.source_id):
                return "citation_changed"
        return ""

    def _superseded(self, event: Event, base: Decision, kind: str, line: dict) -> list[Decision]:
        """The approval is recorded as superseded and nothing is sent or written; a short code card tells the person."""
        row = dataclasses.replace(base, approval="superseded", trace_id=f"{event.event_id}:{base.event_id}")
        self.tree.record_decision(event, row)
        self._trace({**line, "approval": "superseded", "superseded": kind, "note": "superseded"})
        title = f"보내지 않은 초안: {base.card.title}" if base.card else "보내지 않은 초안"
        card = Decision(f"{event.event_id}:superseded", "act", "superseded", gate="approval", verified=True,
                        card=Card(title, STALE_DRAFT, ""))
        subject = dataclasses.replace(event, event_id=card.event_id)
        return [row, self._commit(event, subject, card, at=event.at, staged=[], info=_info())]

    def _answer_proposal(self, event: Event, base: Decision, choice: str, line: dict) -> list[Decision]:
        """A person's answer to an appointment the agent proposed. Only an approval writes it to the tree, available
        from the approval's own time; edit is not an answer; nothing here touches the outbox."""
        p = base.proposal
        if p is None or base.reason_code != "appointment_found" or not base.verified:
            self._trace({**line, "note": "no_pending_draft"})  # only a verified, still-pending proposal is answerable
            return []
        if choice not in ("approve", "reject"):
            self._trace({**line, "note": "invalid_choice"})
            return []
        if choice == "approve" and (kind := self._stale(base, event)):
            return self._superseded(event, base, kind, line)
        if choice == "approve":
            origin = self.tree.source(p.citation.source_id)
            if origin is None:
                self._trace({**line, "note": "proposal_source_missing"})
                return []
            self.tree.upsert(proposal_source(base, origin, self.today_fn(event.at)), event.at)
        answered = dataclasses.replace(p, status=APPROVAL[choice])  # type: ignore[arg-type]
        decision = dataclasses.replace(base, proposal=answered, trace_id=f"{event.event_id}:{base.event_id}")
        self.tree.record_decision(event, decision)
        self._trace({**line, "proposal_status": answered.status})
        return [decision]

    # ---- chat ----------------------------------------------------------------------------------
    def _chat(self, event: Event) -> list[Decision]:
        """A message the person sent, with or without a photo. The person asked, so there is no quiet-hours hold, no
        cap, no Kakao draft and no notified fingerprint. A photo is sorted by code (glasses.py): a menu or label gets
        the code answer (then the model's estimates), a document goes through the ordinary decision, a photo that
        cannot be read says so. Every reply carries its glasses lines (none on a phone)."""
        started = time.perf_counter()
        p = event.payload
        conv, device = str(p.get("conversation_id", "")), "glasses" if p.get("device") == "glasses" else "phone"
        meta = {"device": device, "kind": "text", "text_chars": len(str(p.get("text", "") or ""))}
        if p.get("photo_reader") == "missing":  # the server has no OCR for this photo (korea/agent/photo.py)
            d = Decision(event.event_id, "act", "chat_answer", gate="load", verified=True, card=_sentence(NO_PHOTO_READER))
            return [self._reply(event, d, conv, device, _info(chat={**meta, "kind": "photo"}, load_error="no_photo_reader"),
                                started)]
        if not p.get("path"):
            return [self._text_answer(event, conv, device, meta, started)]
        paths = self._paths(event)  # a path outside the persona directory is refused, not a load error
        try:
            frame = load_frame(paths[0])
        except Exception as exc:  # noqa: BLE001 - any unreadable photo file: one fixed reply, the run goes on
            d = Decision(event.event_id, "act", "chat_answer", gate="load", verified=True, card=_sentence(PHOTO_UNREADABLE))
            return [self._reply(event, d, conv, device, _info(chat={**meta, "kind": "photo"}, load_error=type(exc).__name__),
                                started)]
        kind = photo_kind(frame)
        meta["kind"] = kind
        today = self.today_fn(event.at)
        src = frame_source(frame, kind)
        if kind == "document":
            st = self._stage(event, [src])[0]
            self._link([st], today)
            d, info = self._decide(event, st, at=event.at, today=today, chat=True)
            if d.decision == "silent":
                d = dataclasses.replace(d, card=_sentence(FILED_NOTHING_NEW))
            return [self._reply(event, d, conv, device, {**info, "chat": meta}, started, staged=[st])]
        self.tree.upsert(src, event.at)
        barcode = self._barcode(event, frame, paths[0], meta) if kind == "package" else []
        now = datetime.fromisoformat(event.at)
        items, excluded, unreadable = code_states(frame, kind, src, self.tree, now, barcode)
        code = QueryAnswer(frame.place, kind, tuple(items), hud_lines(items, unreadable), excluded, unreadable,
                           uses_barcode(kind, items, barcode_lines(barcode)), uncompared_allergies(self.tree),
                           tuple(date_mismatches(self.tree, now)), unread_sentences(self.tree, now))
        code_ms = _ms(started)
        info = _info(chat=meta)
        problems = answer_problems(code, self.tree)  # the code items are the ones that must hold
        if not problems and device == "glasses" and self.on_glasses_code is not None:
            try:
                self.on_glasses_code(code)  # a checked answer goes out before any model call
            except Exception as exc:  # noqa: BLE001 - a display failure never breaks the event
                info["hook_error"] = type(exc).__name__
        answer = code
        raw = [] if problems else self._guesses(event, today, src, frame, kind, code, info)
        if raw:
            merged, kept = _with_guesses(code.items, raw, src, self.tree, active(self.tree, datetime.fromisoformat(event.at)))
            better = dataclasses.replace(code, items=merged, hud=hud_lines(list(merged), unreadable))
            if (bad := answer_problems(better, self.tree)):
                info["verifier"] += [f"guesses_dropped:{x}" for x in bad]  # the code answer alone is shown
                kept = 0
            else:
                answer = better
            info["guesses"] = {"kept": kept, "dropped": len(raw) - kept}
        cites = list(dict.fromkeys(c for i in answer.items for c in i.citations))
        info["item_states"] = dict(Counter(i.state for i in answer.items))
        if problems:
            info["verifier"] += problems
            d = Decision(event.event_id, "hold", "unverified_output", gate="verifier",
                         citations=checked_citations(Decision(event.event_id, "hold", "", citations=cites), self.tree))
        else:
            step = next((i.next_step for i in answer.items if i.next_step), "")
            place = without_contacts(answer.place)  # a link or phone number in the place is not shown (R47)
            card = Card(f"사진 속 메뉴: {place or '이름 없는 곳'}", phone_body(answer, self.cards), step)
            d = Decision(event.event_id, "act", "query_answer", gate="query", citations=cites, card=card, query=answer,
                         verified=True)
        return [self._reply(event, d, conv, device, info, started, code_ms=code_ms)]

    def _barcode(self, event: Event, frame: Any, frame_path: Path, meta: dict) -> list[Source]:
        """The synthetic 식품안전나라 responses a package frame names (files beside it, never a network call), upserted at the
        event's own time. C002 rows count only for a report number that a C005 row of the frame's barcode names. A file that
        does not parse is skipped: only its error type is traced and no note is added."""
        if frame.barcode is None:
            return []
        code, names = frame.barcode
        parsed: list[tuple[str, dict]] = []
        errors: list[str] = []
        for name in names:
            try:
                path = (frame_path.parent / name).resolve()
                if not path.is_relative_to(self.persona_dir):
                    raise ValueError("response path outside the persona directory")
                data = json.loads(path.read_text(encoding="utf-8"))
                kind = "c005" if "C005" in data else "c002"
                parsed += [(kind, r) for r in (foodsafety.parse_c005 if kind == "c005" else foodsafety.parse_c002)(data)]
            except Exception as exc:  # noqa: BLE001 - the type only; the answer goes on without this response
                errors.append(type(exc).__name__)
        numbers = {r["PRDLST_REPORT_NO"] for k, r in parsed if k == "c005" and r["BAR_CD"] == code}
        out, seen = [], {"c005": 0, "c002": 0}
        for k, r in parsed:
            seen[k] += 1
            if r["PRDLST_REPORT_NO"] in numbers:
                out.append(foodsafety.response_source(k, r, frame.frame_id, seen[k]))
        for s in out:
            self.tree.upsert(s, event.at)
        if errors:
            meta["barcode_errors"] = errors
        return out

    def _text_answer(self, event: Event, conv: str, device: str, meta: dict, started: float) -> Decision:
        """A text question: the runner's cited items, every one checked by code, the card and any question draft written
        by code. A model that fails or submits nothing holds; a submission that leaves no item says nothing was found."""
        today = self.today_fn(event.at)
        ctx: dict = {"event": event, "today": today, "profile": profile_summary(self.profile), "tool_calls": []}
        answer = getattr(self.runner, "answer", None)
        raw: list = []
        error = ""
        if callable(answer):
            try:
                raw = list(answer(event, ctx))
            except Exception as exc:  # noqa: BLE001 - the type only; messages may echo document text
                error = type(exc).__name__
        info = _info(chat=meta, runner=self.runner_label if callable(answer) else "", tool_calls=list(ctx.get("tool_calls", [])),
                     agent_stop=dict(ctx.get("agent_stop") or {}), usage=dict(ctx.get("usage") or {}),
                     agent_error=error)
        if error or not ctx.get("answer_submitted", True):
            code = "agent_error" if error else "no_decision"
            return self._reply(event, Decision(event.event_id, "hold", code, gate="agent"), conv, device, info, started)
        items, dropped = prep.check_answer(raw, self.tree, origin=str(ctx.get("answer_origin") or "model"))
        info["verifier"] = dropped
        info["chat"] = {**meta, "items": {"kept": len(items), "dropped": len(raw) - len(items)}}
        advice = bool(ADVICE_QUESTION.search(str(event.payload.get("text", "") or "")))
        cites = list(dict.fromkeys(c for i in items for c in i.citations))
        d = Decision(event.event_id, "act", "chat_answer", gate="chat", citations=cites, verified=True,
                     card=render_answer(items, advice, self.cards), chat=ChatTurn(conv, device, (), tuple(items)))  # type: ignore[arg-type]
        return self._reply(event, d, conv, device, info, started)

    def _guesses(self, event: Event, today: str, src: Source, frame: Any, kind: str, code: QueryAnswer,
                 info: dict) -> list:
        """The model's raw estimates for the photo's items (runner.query); a failing model leaves the code answer alone."""
        query = getattr(self.runner, "query", None)
        if not callable(query):
            return []
        ctx = {"event": event, "today": today, "source": src, "frame": frame, "kind": kind, "answer": code,
               "profile": profile_summary(self.profile), "tool_calls": []}
        try:
            guesses = list(query(event, ctx))
        except Exception as exc:  # noqa: BLE001
            info["agent_error"] = type(exc).__name__
            guesses = []
        info.update(runner=self.runner_label, tool_calls=list(ctx.get("tool_calls", [])),
                    usage=dict(ctx.get("usage") or {}), agent_error=info["agent_error"] or str(ctx.get("agent_error") or ""))
        return guesses

    def _reply(self, event: Event, d: Decision, conv: str, device: str, info: dict, started: float, *,
               code_ms: float | None = None, staged: list[Staged] | None = None) -> Decision:
        """Attach the chat turn (the glasses lines come from the menu answer, else from the card; none on a phone),
        record the decision and trace it."""
        hud: tuple[str, ...] = ()
        if device == "glasses" and d.decision != "hold":  # a held answer shows nothing unchecked
            hud = d.query.hud if d.query is not None else reply_hud(d.card)
        d = dataclasses.replace(d, kakao_draft="", approval="", tier="",
                                chat=ChatTurn(conv, device, hud, d.chat.answer if d.chat else ()))  # type: ignore[arg-type]
        total = _ms(started)
        info = {**info, "glasses_ms": {"code": code_ms, "total": total} if code_ms is not None else {"total": total}}
        return self._commit(event, event, d, at=event.at, staged=staged or [], info=info)

    def _preference(self, event: Event) -> list[Decision]:
        names = {f.name for f in dataclasses.fields(Profile)}
        changes = {k: tuple(v) if isinstance(v, list) else v for k, v in event.payload.items() if k in names}
        self.profile = dataclasses.replace(self.profile, **changes)
        if hasattr(self.runner, "profile"):
            self.runner.profile = self.profile  # type: ignore[attr-defined]
        d = Decision(event.event_id, "silent", "preference_changed", gate="preference")
        return [self._commit(event, event, d, at=event.at, staged=[], info=_info())]
