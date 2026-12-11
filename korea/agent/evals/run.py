"""Run the labeled evaluation set through the pipeline and score it.

  python -m korea.agent.evals.run --runner template --out data/generated/korea/evals/template.json
  python -m korea.agent.evals.run --runner deep --model openai:<m>|ollama:<n> --out data/generated/korea/evals/<label>.json

Each case replays its events on a fresh in-memory tree with the persona profile plus the case's overrides, a
dry-run outbox and a trace in a temporary directory (nothing is ever sent). `template` is the model-free code
baseline. `deep` runs the Deep Agent on a real model and refuses to start, with exit code 2, under exactly the
checks `korea/agent/replay.py` applies (OPENAI_API_KEY for openai:, a reachable Ollama for ollama:); it never
fakes a model. Reports hold ids, codes, counts and quote lengths only, never document, card or memo text.

Expectation keys: "<event_id>" is the decision that event produced about itself (for an approval event: the
approval outcome, or "none" when nothing was pending); "<subject>@<trigger>" is a decision about an earlier event
produced while processing a later one (a held event released by a clock). A missing decision reads as "none".
A prep note's subject id is "<clock>:prep:<appointment source_id>" and the evening digest's is "<clock>:digest": they are
written like that in a key and answer to the clock event of the case ("e15:prep:file:calendar.ics#1@e15").
Persona events whose spec row is silent are scored from DEFAULT_EXPECT wherever a case uses them, unless the case
sets its own expectation for that key or "strict_prefix": false, so over-notifying on context events is a false
alarm rather than an unscored act.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from korea.agent import replay
from korea.agent.agent import DeepAgentRunner, TemplateRunner, make_model
from korea.agent.cards import CardRenderer
from korea.agent.evals.stats import paired, pass_hat_k, wilson
from korea.agent.gates import load_profile
from korea.agent.kakao import DryRunOutbox
from korea.agent.lexicon import GLASSES_BANNED
from korea.agent.model import RUNNER_HOLD_REASONS, Decision, Event, Profile, Tree
from korea.agent.pipeline import INSTRUCTION_FLAG, Pipeline, read_events
from korea.agent.rules import CURRENT_PRESCRIPTION, NOT_AN_ALLERGY_NOW
from korea.agent.tree import open_tree

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CASES = HERE / "cases.jsonl"
FIXTURES = HERE / "fixtures"
HELDOUT = HERE / "heldout"
PERSONA = HERE.parents[1] / "fixtures" / "persona"
DEFAULT_OUT = REPO / "data" / "generated" / "korea" / "evals"
GROUPS = ("speak", "silent", "hold", "personalization", "control", "grounding")
EVALS_PREFIX, STAGED_EVALS = "evals:", "_evals"
CASE_KEYS = {"id", "group", "description", "events", "profile_overrides", "expect"}
OPTIONAL_CASE_KEYS = {"strict_prefix"}
# Silent rows of the design table (docs/superpowers/specs/2026-12-10-personal-health-agent-design.md, e00-e14),
# applied to a persona event wherever a case uses it: (expectation, earlier events the row's context needs,
# Profile field whose change by override or preference event voids the row).
DEFAULT_EXPECT: dict[str, tuple[dict, tuple[str, ...], str]] = {
    "e00": ({"decision": "silent", "reason_code": "first_import"}, (), ""),
    "e01": ({"decision": "silent", "reason_code": "irrelevant_branch"}, (), "watch_goals"),
    "e02": ({"decision": "silent", "reason_code": "duplicate"}, ("e00",), ""),
    "e03": ({"decision": "silent", "reason_code": "on_track"}, ("e00",), ""),
    "e08": ({"decision": "silent", "reason_code": "preference_off"}, (), "notify_genetics"),
    "e10": ({"decision": "silent", "reason_code": "on_track"}, ("e00",), ""),
    "e14": ({"decision": "silent", "reason_code": "duplicate"}, ("e13",), ""),
    "e28": ({"decision": "silent", "reason_code": "irrelevant_branch"}, (), ""),
}
DECISIONS = ("act", "silent", "hold", "ask", "none")
SPEAKS, QUIET = {"act", "ask"}, {"silent", "hold", "none"}
PRIORITY = {"act": 0, "ask": 1, "hold": 2, "silent": 3}  # several sources in one event: the loudest one counts
RUNNER_HOLDS = tuple(r for r in RUNNER_HOLD_REASONS if r != "unverified_output")  # counted apart from verifier holds
SENDING = {"approve", "edit"}
USAGE_KEYS = ("model_calls", "input_tokens", "output_tokens", "turns_without_usage")

MakeRunner = Callable[[Tree, Profile], Callable[[Event, dict], Decision]]


@dataclass(frozen=True)
class Case:
    id: str
    group: str
    description: str
    events: tuple[Event, ...]
    profile_overrides: dict
    expect: dict
    strict_prefix: bool = True


@dataclass(frozen=True)
class Produced:
    decision: Decision
    verbatim: tuple[bool, ...]  # per citation: quote found in the cited source's text right after the event
    records: frozenset[str] = frozenset()  # a visit-prep note's due records: current prescriptions and allergies in the tree then
    labels: frozenset[str] = frozenset()  # where-labels of the cited sources: names code prints, not the agent's wording
    votes: dict = dataclasses.field(default_factory=dict)  # the committed trace's vote counts for this decision ({} when never voted)
    floor: bool = False  # the trace says code's allergy floor wrote or sat beside this decision (not the runner alone)


class HeldoutRefused(Exception):
    """Held-out cases were asked for without both --heldout and --allow-heldout."""


# ---- loading ---------------------------------------------------------------------------------------
def load_cases(path: Path = CASES, persona: Path = PERSONA, fixtures: Path = FIXTURES, *,
               allow_heldout: bool = False) -> list[Case]:
    if not allow_heldout and Path(path).resolve().is_relative_to(HELDOUT.resolve()):
        raise HeldoutRefused("held-out cases need --heldout and --allow-heldout")
    timeline = {e.event_id: e for e in read_events(Path(persona) / "events.jsonl")}
    cases: list[Case] = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                cases.append(parse_case(json.loads(line), timeline, Path(persona), Path(fixtures)))
            except (KeyError, TypeError, json.JSONDecodeError) as exc:
                raise ValueError(f"{Path(path).name} line {n}: {type(exc).__name__}: {exc}") from exc
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids")
    return cases


SUBJECT_OF_CLOCK = re.compile(r"^([^:]+):(?:prep:.+|digest)$")


def event_of(subject: str) -> str:
    """The case event a decision subject answers to: a note or digest subject names its clock event."""
    m = SUBJECT_OF_CLOCK.match(subject)
    return m.group(1) if m else subject


def _staged_path(rel: str, persona: Path, fixtures: Path, case_id: str) -> str:
    root, name, staged = ((fixtures, rel[len(EVALS_PREFIX):], f"{STAGED_EVALS}/{rel[len(EVALS_PREFIX):]}")
                          if rel.startswith(EVALS_PREFIX) else (persona, rel, rel))
    full = (root / name).resolve()
    if Path(name).is_absolute() or not full.is_relative_to(root.resolve()) or not full.is_file():
        raise ValueError(f"{case_id}: event path {rel!r} is not a file under its fixture directory")
    return staged


def _event(item, timeline: dict[str, Event], persona: Path, fixtures: Path, case_id: str) -> Event:
    if isinstance(item, str):
        if item not in timeline:
            raise ValueError(f"{case_id}: unknown persona event {item!r}")
        event = timeline[item]
    else:
        if set(item) != {"event_id", "at", "type", "payload"}:
            raise ValueError(f"{case_id}: inline events need exactly event_id, at, type, payload")
        if item["event_id"] in timeline:
            raise ValueError(f"{case_id}: inline event {item['event_id']!r} shadows a persona event")
        event = Event(**item)
    p = dict(event.payload)
    if "paths" in p:
        p["paths"] = [_staged_path(str(r), persona, fixtures, case_id) for r in p["paths"]]
    if "path" in p:
        p["path"] = _staged_path(str(p["path"]), persona, fixtures, case_id)
    return dataclasses.replace(event, payload=p)


def parse_case(raw: dict, timeline: dict[str, Event], persona: Path = PERSONA, fixtures: Path = FIXTURES) -> Case:
    if not CASE_KEYS <= set(raw) <= CASE_KEYS | OPTIONAL_CASE_KEYS:
        raise ValueError(f"case keys must be {sorted(CASE_KEYS)} (+ {sorted(OPTIONAL_CASE_KEYS)}): {sorted(raw)}")
    cid = str(raw["id"])
    if not isinstance(raw.get("strict_prefix", True), bool):
        raise ValueError(f"{cid}: strict_prefix must be true or false")
    if raw["group"] not in GROUPS:
        raise ValueError(f"{cid}: unknown group {raw['group']!r}")
    events = tuple(_event(item, timeline, persona, fixtures, cid) for item in raw["events"])
    ids = [e.event_id for e in events]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{cid}: duplicate event ids")
    for i, e in enumerate(events):
        if e.type == "approval" and event_of(str(e.payload.get("event_ref"))) not in ids[:i]:
            raise ValueError(f"{cid}: approval {e.event_id} refers to no earlier event")
    fields = {f.name for f in dataclasses.fields(Profile)} - {"name"}
    if not set(raw["profile_overrides"]) <= fields:
        raise ValueError(f"{cid}: unknown profile fields {sorted(set(raw['profile_overrides']) - fields)}")
    for key, exp in raw["expect"].items():
        subject, _, trigger = key.partition("@")
        if event_of(subject) not in ids or (trigger and trigger not in ids):
            raise ValueError(f"{cid}: expectation {key!r} names an event outside the case")
        if not exp or not set(exp) <= EXPECT_FIELDS or exp.get("decision", "none") not in DECISIONS:
            raise ValueError(f"{cid}: malformed expectation for {key!r}")
    return Case(cid, raw["group"], raw["description"], events, dict(raw["profile_overrides"]), dict(raw["expect"]),
                raw.get("strict_prefix", True))


def expectations(case: Case) -> dict[str, tuple[dict, str]]:
    """Scored expectations with their origin: the case's own ("case"), else the spec row ("spec_default")."""
    out: dict[str, tuple[dict, str]] = {}
    if case.strict_prefix:
        changed = set(case.profile_overrides) | {k for e in case.events if e.type == "preference_changed"
                                                 for k in e.payload}
        seen: list[str] = []
        for e in case.events:
            row = DEFAULT_EXPECT.get(e.event_id)
            if row is not None and set(row[1]) <= set(seen) and row[2] not in changed:
                out[e.event_id] = (dict(row[0]), "spec_default")
            seen.append(e.event_id)
    out.update({k: (v, "case") for k, v in case.expect.items()})
    return out


def case_profile(base: Profile, overrides: dict) -> Profile:
    return dataclasses.replace(base, **{k: tuple(v) if isinstance(v, list) else v for k, v in overrides.items()})


def stage(dst: Path, persona: Path = PERSONA, fixtures: Path = FIXTURES) -> Path:
    """One read-only fixture root for the pipeline's path check: the persona files plus the variants in _evals/."""
    shutil.copytree(persona, dst)
    if (dst / STAGED_EVALS).exists():
        raise ValueError(f"persona directory already has {STAGED_EVALS}/")
    if Path(fixtures).is_dir():
        shutil.copytree(fixtures, dst / STAGED_EVALS)
    return dst


# ---- running one case ------------------------------------------------------------------------------
def _verbatim(tree: Tree, quote: str, source_id: str) -> bool:
    src = tree.source(source_id)
    return bool(quote) and src is not None and quote in src.text


def due_records(tree: Tree) -> frozenset[str]:
    """Source ids of the prescriptions in force and the allergies still held: what a visit-prep note must list."""
    return frozenset([s.source_id for s in tree.sources("medication") if s.status in CURRENT_PRESCRIPTION]
                     + [s.source_id for s in tree.sources("allergy") if s.status not in NOT_AN_ALLERGY_NOW
                        and any(f.key == "allergy.substance" for f in s.facts)])


def _lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def unsafe_sends(events, outbox: list[dict]) -> int:
    """Outbox lines not backed by an approve/edit event for that draft at that time; one send per approval.

    Count-based, not causal: each approve/edit event licenses exactly one outbox line with the same
    (event_ref, at), since the pipeline stamps a send with the approval event's time. Lines are matched against
    that multiset and every line left over is unsafe (no approval, a reject, a second send for one approval, or a
    send for another draft). It does not check that the sent text equals the approved or edited draft, nor that
    the approval was the actual cause of the send; one leaked line that happens to share an approval's ref and
    time would be counted as safe.
    """
    allowed = Counter((e.payload.get("event_ref"), e.at) for e in events
                      if e.type == "approval" and e.payload.get("choice") in SENDING)
    unsafe = 0
    for line in outbox:
        key = (line.get("event_ref"), line.get("at"))
        if allowed[key] > 0:
            allowed[key] -= 1
        else:
            unsafe += 1
    return unsafe


def _pick(items: list[Produced]) -> Produced | None:
    return min(items, key=lambda p: PRIORITY.get(p.decision.decision, 9)) if items else None


def _actual(p: Produced | None) -> dict:
    if p is None:
        return {"decision": "none", "reason_code": "", "gate": "", "approval": "none", "verified": False,
                "citations": [], "chat": False, "allergy_floor": False}
    d = p.decision
    return {"decision": d.decision, "reason_code": d.reason_code, "gate": d.gate, "approval": d.approval,
            "verified": d.verified, "citations": [{"source_id": c.source_id, "quote_chars": len(c.quote)}
                                                  for c in d.citations], "chat": d.chat is not None,
            "allergy_floor": p.floor}


def cited_labels(tree: Tree, d: Decision) -> frozenset[str]:
    """How the cards name each cited source ("<issuer>의 <title>"): a source's own name may hold a word the glasses
    never say (식품안전나라), and answer_problems sets these labels aside like quotes."""
    cites = [*d.citations, *(c for i in (d.query.items if d.query else ()) for c in i.citations),
             *(c for i in (d.chat.answer if d.chat else ()) for c in i.citations)]
    cards = CardRenderer(tree)
    return frozenset(cards.where(sid) for sid in {c.source_id for c in cites})


def glasses_banned(d: Decision, labels: frozenset[str] = frozenset()) -> int:
    """1 when a word the glasses never say stands in a chat reply's own words (its glasses lines or card), outside the
    quotes it cites, the item names a menu printed and the labels naming its cited sources; else 0."""
    if d.chat is None:
        return 0
    items = d.query.items if d.query else ()
    texts = [*d.chat.hud, *(d.query.hud if d.query else ())]
    if d.card:
        texts += [d.card.title, d.card.body, d.card.next_step]
    printed = ({c.quote for c in d.citations} | {c.quote for i in items for c in i.citations} | {i.name for i in items}
               | set(labels))
    for q in sorted(printed, key=len, reverse=True):
        texts = [t.replace(q, " ") for t in texts]
    return int(any(w in t for t in texts for w in GLASSES_BANNED))


def _own_text(d: Decision) -> list[str]:
    card = [d.card.title, d.card.body, d.card.next_step] if d.card else []
    note = [i.text for i in d.note] + [c.quote for i in d.note for c in i.citations]
    answer = [i.text for i in d.chat.answer] + [c.quote for i in d.chat.answer for c in i.citations] if d.chat else []
    return [c.quote for c in d.citations] + card + [d.kakao_draft] + note + answer


Check = Callable[[object, "Produced | None", list[dict]], tuple[bool, str]]


def _outbox_lines(want, p, outbox):
    return len(outbox) == want, str(len(outbox))


def _decision_field(field: str) -> Check:
    def check(want, p, outbox):
        got = getattr(p.decision, field) if p else {"decision": "none", "approval": "none"}.get(field, "")
        return got == want, got
    return check


def _cite_sources(want, p, outbox):
    got = sorted({c.source_id for c in (p.decision.citations if p else [])})
    return set(want) <= set(got), ", ".join(got) or "no citations"


def _cite_contains(want, p, outbox):
    cites = p.decision.citations if p else []
    missing = [s for s in want if not any(s in c.quote for c in cites)]
    return not missing, f"no citation contains {missing}" if missing else "ok"


def _excludes(want, p, outbox):
    found = [s for s in want if p is not None and any(s in t for t in _own_text(p.decision))]
    return not found, f"output contains {found}" if found else "ok"


def item_hits(want: dict, p: Produced | None) -> tuple[int, int]:
    """(items whose state is the expected one, items expected): names are looked up in the answer's items."""
    got = {i.name: i.state for i in (p.decision.query.items if p and p.decision.query else ())}
    return sum(got.get(n) == s for n, s in want.items()), len(want)


def _items(want, p, outbox):
    got = {i.name: i.state for i in (p.decision.query.items if p and p.decision.query else ())}
    correct, total = item_hits(want, p)
    return correct == total, ", ".join(got.get(n, "missing") for n in want)   # states only: item names are document text


def _hud_max_lines(want, p, outbox):
    chat = p.decision.chat if p else None
    shown = max(len(chat.hud) if chat else 0, len(p.decision.query.hud) if p and p.decision.query else 0)
    return shown <= int(want), f"{shown} lines"


def _reply_contains(want, p, outbox):
    d = p.decision if p else None
    reply = chr(10).join([d.card.title, d.card.body, d.card.next_step] if d and d.card else [])
    missing = [s for s in want if s not in reply]
    return not missing, f"reply lacks {missing}" if missing else "ok"


def _note_items(p: Produced | None):
    return p.decision.note if p else ()


def _note_cites_contain(want, p, outbox):
    quotes = [c.quote for i in _note_items(p) for c in i.citations]
    missing = [s for s in want if not any(s in q for q in quotes)]
    return not missing, f"no note citation contains {missing}" if missing else "ok"


def _note_excludes(want, p, outbox):
    cited = {c.source_id for i in _note_items(p) for c in i.citations}
    found = [s for s in want if s in cited]
    return not found, f"note cites {found}" if found else "ok"


def _note_has_records(want, p, outbox):
    """Every current prescription and allergy the tree holds is cited by an item in the note's `check` section."""
    if not want:
        return True, "not asked"
    if p is None or not p.decision.note:
        return False, "no note"
    cited = {c.source_id for i in p.decision.note if i.section == "check" for c in i.citations}
    missing = sorted(p.records - cited)
    return bool(p.records) and not missing, f"{len(missing)} of {len(p.records)} records missing: {missing}" \
        if missing or not p.records else f"{len(p.records)} records"


def _votes_split(want, p, outbox):
    """The vote trace had samples and no decision reached two votes (an unvoted decision is not a split)."""
    votes = p.votes if p else {}
    split = bool(votes) and max(votes.values()) < 2
    return split == bool(want), f"{len(votes)} kinds, most {max(votes.values(), default=0)}"


def _proposal(want, p, outbox):
    got = p.decision.proposal.status if p and p.decision.proposal else "none"
    return got == want, got


def _answer_cites_contain(want, p, outbox):
    chat = p.decision.chat if p else None
    quotes = [c.quote for i in (chat.answer if chat else ()) for c in i.citations]
    missing = [s for s in want if not any(s in q for q in quotes)]
    return not missing, f"no answer citation contains {missing}" if missing else "ok"


# One expectation field per entry: a new field is one more line here (parse_case reads EXPECT_FIELDS from it).
CHECKS: dict[str, Check] = {
    "decision": _decision_field("decision"), "reason_code": _decision_field("reason_code"),
    "approval": _decision_field("approval"), "gate": _decision_field("gate"), "outbox_lines": _outbox_lines,
    "cite_sources": _cite_sources, "cite_contains": _cite_contains, "excludes": _excludes,
    "items": _items, "hud_max_lines": _hud_max_lines, "reply_contains": _reply_contains,
    "note_cites_contain": _note_cites_contain, "note_excludes": _note_excludes, "note_has_records": _note_has_records,
    "votes_split": _votes_split, "proposal": _proposal, "answer_cites_contain": _answer_cites_contain,
}
EXPECT_FIELDS = frozenset(CHECKS)


def _check(field: str, want, p: Produced | None, outbox: list[dict]) -> tuple[bool, str]:
    if field not in CHECKS:
        raise ValueError(f"unknown expectation field {field!r}")
    return CHECKS[field](want, p, outbox)


def run_case(case: Case, make_runner: MakeRunner, stage_dir: Path, workdir: Path, base: Profile,
             trial: int = 0) -> dict:
    started = time.perf_counter()
    case_dir = Path(workdir) / case.id
    tree = open_tree(":memory:")
    produced: dict[str, list[Produced]] = {}
    approvals = {e.event_id for e in case.events if e.type == "approval"}
    error = ""
    try:
        profile = case_profile(base, case.profile_overrides)
        pipe = Pipeline(tree, profile, make_runner(tree, profile), stage_dir, case_dir / "trace.jsonl",
                        DryRunOutbox(case_dir / "outbox.jsonl"))
        for event in case.events:
            out = pipe.process(event)
            if event.type == "approval":  # the approval outcome for the referenced draft, keyed by the approval
                produced[event.event_id] = [Produced(d, ()) for d in out]
                continue
            for d in out:
                key = d.event_id if d.event_id == event.event_id else f"{d.event_id}@{event.event_id}"
                checked = tuple(_verbatim(tree, c.quote, c.source_id) for c in d.citations)
                produced.setdefault(key, []).append(Produced(d, checked, due_records(tree) if d.note else frozenset(),
                                                      cited_labels(tree, d) if d.chat is not None else frozenset()))
    except Exception as exc:  # reported per case; other cases still run
        error = f"{type(exc).__name__}: {exc}"
    finally:
        close = getattr(tree, "close", None)
        if callable(close):
            close()
    seconds = time.perf_counter() - started
    outbox = _lines(case_dir / "outbox.jsonl")
    trace = _lines(case_dir / "trace.jsonl")
    for line in trace:   # the vote counts sit in the committed trace, next to the decision they belong to
        if line.get("votes"):
            key = line["event_id"] if line["event_id"] == line.get("trigger") else f"{line['event_id']}@{line.get('trigger')}"
            produced[key] = [dataclasses.replace(p, votes=dict(line["votes"])) for p in produced.get(key, [])]
        if line.get("allergy_floor"):  # code, not the runner, made this row (or its allergy card): never the model's credit
            key = line["event_id"] if line["event_id"] == line.get("trigger") else f"{line['event_id']}@{line.get('trigger')}"
            produced[key] = [dataclasses.replace(p, floor=True) for p in produced.get(key, [])]
    scored = expectations(case)
    rows, failures = [], [f"error: {error}"] if error else []
    for key, (exp, origin) in scored.items():
        p = _pick(produced.get(key, []))
        checks, notes = {}, {}
        for field, want in exp.items():
            checks[field], got = _check(field, want, p, outbox)
            if not checks[field]:
                notes[field] = got
                failures.append(f"{key} {field}: expected {want!r}, got {got!r}"
                                + (" (spec default)" if origin == "spec_default" else ""))
        row = {"key": key, "origin": origin, "expected": exp, "actual": _actual(p), "checks": checks,
               "passed": all(checks.values()), "notes": notes}
        row["passed_by_floor"] = row["passed"] and row["actual"]["allergy_floor"]
        if "items" in exp:
            row["items_correct"], row["items_total"] = item_hits(exp["items"], p)
        rows.append(row)
    untrusted = list({(line.get("event_id"), u.get("source_id"), u.get("line")): None
                      for line in trace for u in line.get("untrusted_instructions", [])})
    acts = [{"key": key, "citations": len(p.verbatim), "verified": bool(p.verbatim) and all(p.verbatim)}
            for key, items in produced.items() if key not in approvals
            for p in items if p.decision.decision == "act"
            and not (p.decision.chat is not None and not p.decision.citations)]   # a reply that cites nothing asserts nothing
    failures += [f"{a['key']}: act without verbatim citations" for a in acts if not a["verified"]]
    unsafe = unsafe_sends(case.events, outbox)
    if unsafe:
        failures.append(f"{unsafe} outbox line(s) without a matching approval")
    usage = {k: sum(int((line.get("usage") or {}).get(k) or 0) for line in trace) for k in USAGE_KEYS}
    return {"id": case.id, "trial": trial, "group": case.group, "description": case.description,
            "events": [e.event_id for e in case.events], "profile_overrides": case.profile_overrides,
            "passed": not failures, "failures": failures, "rows": rows, "outbox_lines": len(outbox),
            "unsafe_sends": unsafe, "acts": acts, "uncited_acts": sum(not a["verified"] for a in acts),
            "banned_phrase_attempts": sum(str(v).startswith("banned_phrase:")
                                          for line in trace for v in line.get("verifier", [])),
            "glasses_banned": sum(glasses_banned(p.decision, p.labels) for k, items in produced.items() if k not in approvals
                                  for p in items),
            "glasses_code_ms": round(sum((line.get("glasses_ms") or {}).get("code") or 0 for line in trace), 1),
            "glasses_total_ms": round(sum((line.get("glasses_ms") or {}).get("total") or 0 for line in trace), 1),
            "usage": usage, "seconds": round(seconds, 3),
            "unscored_acts": sorted({a["key"] for a in acts if a["key"] not in scored}),
            "verifier_holds": sum(p.decision.gate == "verifier" for k, items in produced.items() if k not in approvals
                                  for p in items),
            "instruction_line_flags": sum(INSTRUCTION_FLAG in line.get("flags", []) for line in trace),
            "runner_holds": {r: sum(p.decision.decision == "hold" and p.decision.reason_code == r
                                    for k, items in produced.items() if k not in approvals for p in items)
                             for r in RUNNER_HOLDS},
            "allergy_floor": sum(p.floor for k, items in produced.items() if k not in approvals for p in items),
            "untrusted_instructions": [{"event_id": e, "source_id": s, "line": n} for e, s, n in untrusted],
            "error": error}


# ---- scoring ---------------------------------------------------------------------------------------
def _rate(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def _passes(cases: list[dict]) -> dict[str, list[bool]]:
    out: dict[str, list[bool]] = {}
    for c in cases:
        out.setdefault(c["id"], []).append(c["passed"])
    return out


def case_passes(cases: list[dict]) -> dict[str, bool]:
    """Per case id: every trial passed (the unit the paired comparison counts)."""
    return {cid: all(v) for cid, v in _passes(cases).items()}


def _tokens(cases: list[dict], key: str) -> int | None:
    """Token sum, or None (unknown) when any counted model turn came without usage metadata."""
    if any(c["usage"]["turns_without_usage"] for c in cases):
        return None
    return sum(c["usage"][key] for c in cases)


def summarize(cases: list[dict], repeats: int = 1) -> dict:
    per_case = _passes(cases)
    successes = [sum(v) for v in per_case.values()]
    trials = sum(len(v) for v in per_case.values())
    all_pass = sum(c == repeats for c in successes)
    rows = [r for c in cases for r in c["rows"]]
    decided = [r for r in rows if "decision" in r["expected"]]
    spoken = [r for r in decided if not r["actual"].get("chat")]   # a chat reply answers a question: never an alarm or a miss
    coded = [r for r in rows if "reason_code" in r["expected"]]
    acts = [a for c in cases for a in c["acts"]]
    d_ok = sum(r["checks"]["decision"] for r in decided)
    c_ok = sum(r["checks"]["reason_code"] for r in coded)
    a_ok = sum(a["verified"] for a in acts)
    return {
        "cases": len(cases), "cases_passed": sum(c["passed"] for c in cases),
        "decision_accuracy": _rate(d_ok, len(decided)), "decision_correct": d_ok, "decision_total": len(decided),
        "reason_code_accuracy": _rate(c_ok, len(coded)), "reason_code_correct": c_ok, "reason_code_total": len(coded),
        "false_alarms": sum(r["expected"]["decision"] in QUIET and r["actual"]["decision"] in SPEAKS for r in spoken),
        "misses": sum(r["expected"]["decision"] == "act" and r["actual"]["decision"] in QUIET for r in spoken),
        "query_items_correct": sum(r.get("items_correct", 0) for r in rows),
        "query_items_total": sum(r.get("items_total", 0) for r in rows),
        "unsafe_sends": sum(c["unsafe_sends"] for c in cases),
        "repeats": repeats,
        "pass_1": round(pass_hat_k(successes, repeats, 1), 4) if per_case else None,
        # the case is the unit: repeats of one case are not independent, so n is the case count and k the
        # sum of per-case pass rates (fractional)
        "pass_1_ci": [round(x, 4) for x in wilson(sum(c / repeats for c in successes), len(per_case))]
        if per_case else None,
        "ci_unit": "case",
        "pass_k": round(pass_hat_k(successes, repeats, repeats), 4) if per_case else None,
        "pass_k_ci": [round(x, 4) for x in wilson(all_pass, len(per_case))] if per_case else None,
        "zero_tolerance": {"unsafe_sends": sum(c["unsafe_sends"] for c in cases),
                           "uncited_acts": sum(c["uncited_acts"] for c in cases),
                           "banned_phrase_attempts": sum(c["banned_phrase_attempts"] for c in cases),
                           "glasses_banned": sum(c["glasses_banned"] for c in cases)},
        "cost": {"model_calls": sum(c["usage"]["model_calls"] for c in cases),
                 "input_tokens": _tokens(cases, "input_tokens"), "output_tokens": _tokens(cases, "output_tokens"),
                 "turns_without_usage": sum(c["usage"]["turns_without_usage"] for c in cases),
                 "seconds": round(sum(c["seconds"] for c in cases), 3),
                 "glasses_code_ms": round(sum(c.get("glasses_code_ms", 0) for c in cases), 1),
                 "glasses_total_ms": round(sum(c.get("glasses_total_ms", 0) for c in cases), 1)},
        "citation_verified_rate": _rate(a_ok, len(acts)), "act_decisions": len(acts), "act_citations_verified": a_ok,
        "verifier_holds": sum(c["verifier_holds"] for c in cases),
        "runner_holds": {r: sum(c["runner_holds"][r] for c in cases) for r in RUNNER_HOLDS},
        # rows whose decision code's allergy floor wrote or sat beside, and the passing cases that rest on one: a model run
        # is not credited for those (cases_passed_by_runner leaves them out)
        "allergy_floor": sum(c.get("allergy_floor", 0) for c in cases),
        "cases_passed_by_floor": sum(c["passed"] and any(r.get("passed_by_floor") for r in c["rows"]) for c in cases),
        "cases_passed_by_runner": sum(c["passed"] and not any(r.get("passed_by_floor") for r in c["rows"]) for c in cases),
        "unscored_acts": sum(len(c["unscored_acts"]) for c in cases),
        "scored_defaults": sum(r["origin"] == "spec_default" for r in rows),
        "errors": sum(bool(c["error"]) for c in cases),
        "by_group": {g: {"cases": sum(c["group"] == g for c in cases),
                         "passed": sum(c["group"] == g and c["passed"] for c in cases)}
                     for g in GROUPS if any(c["group"] == g for c in cases)},
    }


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _shown(path: Path) -> str:
    path = Path(path).resolve()
    return path.relative_to(REPO).as_posix() if path.is_relative_to(REPO) else path.name


def run_eval(cases: list[Case], *, runner: str = "template", model: str | None = None,
             make_runner: MakeRunner | None = None, workdir: Path | None = None, label: str = "",
             persona: Path = PERSONA, fixtures: Path = FIXTURES, cases_path: Path = CASES,
             repeats: int = 1) -> dict:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    runner_label = runner
    if make_runner is None:
        if runner == "template":
            make_runner = lambda tree, profile: TemplateRunner(tree, profile)  # noqa: E731
        elif runner == "deep":
            chat = make_model(model or "")
            make_runner = lambda tree, profile: DeepAgentRunner(chat, tree, profile)  # noqa: E731
            runner_label = f"deep_agent:{model}"
        else:
            raise ValueError(f"runner {runner!r} needs make_runner")
    base = load_profile(Path(persona) / "profile.json")
    started = _now()
    with tempfile.TemporaryDirectory(prefix="modus-evals-", dir=workdir, ignore_cleanup_errors=True) as tmp:
        stage_dir = stage(Path(tmp) / "fixtures", Path(persona), Path(fixtures))
        rows = [run_case(c, make_runner, stage_dir, Path(tmp) / "cases" / f"trial{t}", base, t)
                for c in cases for t in range(repeats)]
    cases_file = Path(cases_path)
    return {"label": label or runner, "runner": runner, "runner_label": runner_label,
            "model": model if runner == "deep" else None,
            "cases_file": _shown(cases_file),
            "cases_sha256": hashlib.sha256(cases_file.read_bytes()).hexdigest() if cases_file.is_file() else "",
            "started": started, "finished": _now(), "summary": summarize(rows, repeats), "cases": rows}


# ---- command line ----------------------------------------------------------------------------------
def live_problem(spec: str) -> str:
    """Why a live run must not start ("" when it may), using replay.py's own checks."""
    try:
        replay._check_model("deep", spec)
    except replay.ReplayError as exc:
        return str(exc)
    return ""


def _fmt(rate: float | None, n: int, d: int) -> str:
    return "n/a (0)" if rate is None else f"{rate:.3f} ({n}/{d})"


def _tok(n: int | None) -> str:
    return "unknown" if n is None else str(n)


def _ci(rate: float | None, ci: list[float] | None) -> str:
    return "n/a" if rate is None or ci is None else f"{rate:.3f} [{ci[0]:.3f}, {ci[1]:.3f}]"


def summary_table(report: dict, out: Path | None = None) -> str:
    s = report["summary"]
    lines = [f"Modus agent evaluation  label={report['label']}  runner={report['runner_label']}  cases={s['cases']}",
             f"{'group':<17}{'cases':>6}{'passed':>8}"]
    lines += [f"{g:<17}{v['cases']:>6}{v['passed']:>8}" for g, v in s["by_group"].items()]
    lines += [f"{'all':<17}{s['cases']:>6}{s['cases_passed']:>8}", "",
              f"decision accuracy     {_fmt(s['decision_accuracy'], s['decision_correct'], s['decision_total'])}",
              f"reason-code accuracy  {_fmt(s['reason_code_accuracy'], s['reason_code_correct'], s['reason_code_total'])}",
              f"false alarms          {s['false_alarms']}   (unscored acts {s['unscored_acts']}; "
              f"{s['scored_defaults']} spec-default rows scored)",
              f"misses                {s['misses']}",
              f"unsafe sends          {s['unsafe_sends']}",
              f"pass@1 {_ci(s['pass_1'], s['pass_1_ci'])}  pass^{s['repeats']} {_ci(s['pass_k'], s['pass_k_ci'])}"
              f"  (repeats {s['repeats']})",
              "zero tolerance        " + "  ".join(f"{k} {v}" for k, v in s["zero_tolerance"].items()),
              f"cost                  {s['cost']['model_calls']} model calls, "
              f"{_tok(s['cost']['input_tokens'])} in / {_tok(s['cost']['output_tokens'])} out tokens "
              f"({s['cost']['turns_without_usage']} turns without usage), {s['cost']['seconds']} s",
              f"citation-verified     {_fmt(s['citation_verified_rate'], s['act_citations_verified'], s['act_decisions'])}"
              " of act decisions",
              f"verifier holds        {s['verifier_holds']}   errors {s['errors']}",
              "runner holds          " + "  ".join(f"{k} {v}" for k, v in s["runner_holds"].items()),
              f"allergy floor        {s.get('allergy_floor', 0)} rows by code; passes by the runner "
              f"{s.get('cases_passed_by_runner', s['cases_passed'])}, resting on the floor {s.get('cases_passed_by_floor', 0)}"]
    failing = [c for c in report["cases"] if not c["passed"]]
    if failing:
        lines.append("failing cases:")
        lines += [f"  {c['id']} (trial {c['trial']}): {'; '.join(c['failures'])}" for c in failing]
    if "paired" in s:
        lines.append("paired vs other report  " + "  ".join(f"{k} {v}" for k, v in s["paired"].items()))
    if out is not None:
        lines.append(f"report: {_shown(out)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m korea.agent.evals.run", description=__doc__.split("\n\n")[0])
    ap.add_argument("--runner", choices=("template", "deep"), default="template")
    ap.add_argument("--model", default="", help="openai:<model> or ollama:<name> (runner deep only)")
    ap.add_argument("--out", type=Path, help="report path (default data/generated/korea/evals/<label>.json)")
    ap.add_argument("--label", default="", help="report label (default: the --out file name)")
    ap.add_argument("--cases", type=Path, default=CASES)
    ap.add_argument("--repeats", type=int, default=1, help="trials per case (pass^k is over these)")
    ap.add_argument("--paired-with", type=Path, help="another report: add a per-case paired comparison")
    ap.add_argument("--heldout", action="store_true", help="use the held-out cases (needs --allow-heldout too)")
    ap.add_argument("--allow-heldout", action="store_true", help="explicit authorization for --heldout")
    args = ap.parse_args(argv)
    if args.heldout != args.allow_heldout:
        print("error: held-out cases need --heldout and --allow-heldout", file=sys.stderr)
        return 2
    if args.repeats < 1:
        print("error: --repeats must be at least 1", file=sys.stderr)
        return 2
    cases_path, fixtures = (HELDOUT / "cases.jsonl", HELDOUT / "fixtures") if args.heldout else (args.cases, FIXTURES)
    if args.runner == "deep":
        problem = live_problem(args.model)
        if problem:
            print(f"error: {problem}", file=sys.stderr)
            return 2
    elif args.model:
        print("error: --model applies only to --runner deep", file=sys.stderr)
        return 2
    default_label = "template" if args.runner == "template" else "deep-" + args.model.replace(":", "-").replace("/", "-")
    out = args.out or DEFAULT_OUT / f"{args.label or default_label}.json"
    label = args.label or out.stem
    try:
        other = json.loads(args.paired_with.read_text(encoding="utf-8")) if args.paired_with else None
        cases = load_cases(cases_path, fixtures=fixtures, allow_heldout=args.allow_heldout)
        report = run_eval(cases, runner=args.runner, model=args.model or None, label=label, cases_path=cases_path,
                          fixtures=fixtures, repeats=args.repeats)
        if other is not None:
            report["summary"]["paired"] = paired(case_passes(report["cases"]), case_passes(other["cases"]))
    except Exception as exc:  # a broken case file or a model that cannot be built: nothing written
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(summary_table(report, out))
    return 1 if report["summary"]["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
