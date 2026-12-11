"""Shared persona-pipeline helpers for agent tests: build a pipeline the way the eval runner stages one, replay persona
events (or `evals:` fixtures) through it, and read its trace and outbox. Offline: template runner unless a test passes
its own factory. Scripted model messages stay local to each test file."""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path
from typing import Callable

from korea.agent.agent import DeepAgentRunner, TemplateRunner
from korea.agent.evals.run import FIXTURES as EVAL_FIXTURES, _event, stage
from korea.agent.gates import load_profile
from korea.agent.kakao import DryRunOutbox
from korea.agent.model import Decision, Event, Source
from korea.agent.pipeline import Pipeline, read_events
from korea.agent.sources import load_any
from korea.agent.tree import open_tree

PERSONA = Path(__file__).resolve().parents[2] / "fixtures" / "persona"
_TIMELINE = {e.event_id: e for e in read_events(PERSONA / "events.jsonl")}


class Replay(dict):
    """Decisions keyed by the event id they decide (a list each); `pipe` is the pipeline that produced them."""

    pipe: Pipeline


def persona_pipeline(tmp_path: Path, runner_factory: Callable = TemplateRunner, **profile_overrides) -> Pipeline:
    """A pipeline over the staged persona directory (persona files plus `_evals/` fixtures), trace and dry-run outbox
    under tmp_path. The runner factory is called as factory(tree, profile)."""
    profile = dataclasses.replace(load_profile(PERSONA / "profile.json"), **profile_overrides)
    tree = open_tree(":memory:")
    root = stage(Path(tmp_path) / "fixtures")
    return Pipeline(tree, profile, runner_factory(tree, profile), root, Path(tmp_path) / "trace.jsonl",
                    DryRunOutbox(Path(tmp_path) / "outbox.jsonl"))


def run_events(pipe: Pipeline, ids: list[str]) -> Replay:
    """Process persona events by id in the order given; `evals:` paths in a payload resolve to the staged fixtures."""
    out = Replay()
    out.pipe = pipe
    for eid in ids:
        event = _event(eid, _TIMELINE, PERSONA, EVAL_FIXTURES, "helpers")
        for d in pipe.process(event):
            out.setdefault(d.event_id, []).append(d)
    return out


def run_deep(tmp_path: Path, ids: list[str], script: list) -> Replay:
    """Replay persona events through the Deep Agent runner over a scripted fake model (no network). `script` is the
    one message list the model answers from, in order, across every event that reaches it."""
    from korea.agent.tests.test_agent import FakeToolModel
    return run_events(persona_pipeline(tmp_path, lambda tree, profile: DeepAgentRunner(
        FakeToolModel(messages=iter(script)), tree, profile)), ids)


def run_more(pipe: Pipeline, events: list[Event]) -> list[Decision]:
    """Process inline events (as built by clock/approval or by hand) and return all their decisions in order."""
    return [d for event in events for d in pipe.process(event)]


def clock(eid: str, at: str) -> Event:
    return Event(eid, at, "clock", {})


# After the persona's last event (2026-12-01T10:05), so an approval never lands before the document it approves.
AFTER_PERSONA = "2026-12-02T09:00:00+09:00"


def approval(eid: str, ref: str, choice: str, text: str = "", *, at: str = AFTER_PERSONA) -> Event:
    payload = {"event_ref": ref, "choice": choice}
    if text:
        payload["text"] = text
    return Event(eid, at, "approval", payload)


def _lines(path: Path) -> list[dict]:
    p = Path(path)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def trace(tmp_path: Path, event_id: str, reason: str | None = None) -> dict:
    """The last trace line for the event (with that reason_code, when given)."""
    rows = [x for x in _lines(Path(tmp_path) / "trace.jsonl")
            if x["event_id"] == event_id and (reason is None or x["reason_code"] == reason)]
    if not rows:
        raise LookupError(f"no trace line for {event_id!r}" + (f" with reason {reason!r}" if reason else ""))
    return rows[-1]


def outbox_lines(tmp_path: Path) -> list[dict]:
    return _lines(Path(tmp_path) / "outbox.jsonl")


def load_one(path: Path) -> Source:
    [src] = load_any(Path(path))
    return src


def instruction_sheet(*sentences: str, exam: str = "2026-11-20 14:00", header: str = "", issuer: str = "합성병원",
                      sid: str = "file:synthetic-prep#1", recorded: str = "2026-11-10") -> Source:
    """A one-document sheet of numbered instruction sentences (each a `doc.instruction` fact), under the exam line
    `검사 예정일: <exam>` or, when given, the whole `header` line instead."""
    from korea.agent.model import Fact, Quote
    text, facts = header or f"검사 예정일: {exam}", []
    for n, body in enumerate(sentences, 1):
        text += f"\n{n}. "
        start = len(text)
        text += body
        facts.append(Fact("doc.instruction", "instruction", body, Quote(start, len(text), body)))
    return Source(sid, "hospital", "합성 안내문", issuer, text, recorded, (sid.split(":", 1)[-1].split("#")[0],), facts=tuple(facts))


def strip_fence(out: str) -> str:
    """The body of an untrusted fence (`untrusted_json` / `untrusted_block`), checking both delimiters carry one nonce."""
    m = re.match(r"<<<UNTRUSTED-[A-Z]+ ([0-9a-f]{8}) [^\n]*>>>\n(.*)\n<<<END-UNTRUSTED-DOCUMENT \1>>>\s*$", out, re.S)
    assert m, out[:80]
    return m.group(2)


def call(tools, name, **kw):
    return next(t for t in tools if t.name == name).invoke(kw)


def names(tools):
    return {t.name for t in tools}
