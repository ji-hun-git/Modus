"""Replay a persona's event timeline through the pipeline and write the execution records."""
from __future__ import annotations

import collections
import dataclasses
import json
import os
import urllib.request
from datetime import datetime
from importlib import metadata
from pathlib import Path

from . import kakao
from .agent import DeepAgentRunner, TemplateRunner, make_model
from .gates import load_profile
from .pipeline import Pipeline, read_events
from .tree import open_tree

CHOICES = ("approve", "edit", "reject")
OUTPUTS = ("trace.jsonl", "decisions.json", "tree.json", "outbox.jsonl", "run.json")
OLLAMA_TAGS = "http://127.0.0.1:11434/api/tags"
SQLITE_MAGIC = b"SQLite format 3\x00"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROJECT = "modus-health-agent"
SYNTHETIC_PERSONA = Path(__file__).resolve().parents[1] / "fixtures" / "persona"


class ReplayError(Exception):
    """A refusal before anything is written; the CLI maps it to exit code 2."""


def _ollama_up() -> bool:
    try:
        with urllib.request.urlopen(OLLAMA_TAGS, timeout=2):
            return True
    except Exception:
        return False


def _print_glasses(answer) -> None:
    """The glasses view as it would be drawn, printed the moment code has it (before any model estimate)."""
    print("glasses: " + " | ".join(answer.hud))


def _check_model(runner: str, model: str) -> None:
    if runner not in ("template", "deep"):
        raise ReplayError(f"unknown runner {runner!r}; use template or deep")
    if runner == "template":
        return
    provider, _, name = model.partition(":")
    if not model:
        raise ReplayError("runner 'deep' requires --model openai:<model> or ollama:<name>")
    if provider == "openai" and name:
        if not os.environ.get("OPENAI_API_KEY"):
            raise ReplayError("OPENAI_API_KEY is not set; refusing a live OpenAI run")
    elif provider == "ollama" and name:
        if not _ollama_up():
            raise ReplayError(f"Ollama is not reachable at {OLLAMA_TAGS}; refusing a live run")
    else:
        raise ReplayError(f"unsupported model spec {model!r}; use openai:<model> or ollama:<name>")


TRACING_FLAGS = ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING")


def _langsmith(trace: bool = False, persona: Path | None = None) -> bool:
    """Whether this run will send traces to LangSmith, read from the current and the legacy LangChain variables.

    Tracing is opt-in. A tracing flag set to anything but true is an off switch: the answer is False and the
    environment is left untouched. Tracing turns on only with `trace` (the --trace flag): without it every present
    flag is set to false. With it, a flag already true or an API key (LANGSMITH_API_KEY or legacy LANGCHAIN_API_KEY)
    turns it on. The project
    defaults to LANGCHAIN_PROJECT, then modus-health-agent. Traces carry what the agent reads, so outside the
    synthetic persona (korea/fixtures/persona) LANGSMITH_HIDE_INPUTS and LANGSMITH_HIDE_OUTPUTS default to true.
    """
    present = [name for name in TRACING_FLAGS if name in os.environ]
    if not trace:  # no --trace, no tracing: a flag exported in the shell is switched off for this run
        for name in present:
            os.environ[name] = "false"
        return False
    if any(os.environ[name].strip().lower() != "true" for name in present):
        return False
    key = os.environ.get("LANGSMITH_API_KEY") or os.environ.get("LANGCHAIN_API_KEY")
    if not (present or key):
        return False
    if key and trace:
        os.environ["LANGSMITH_TRACING"] = "true"
    os.environ.setdefault("LANGSMITH_PROJECT", os.environ.get("LANGCHAIN_PROJECT") or DEFAULT_PROJECT)
    if persona is None or Path(persona).resolve() != SYNTHETIC_PERSONA:
        os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
        os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")
    return True


def _version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return ""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_replay(persona: Path, db: Path, out: Path, runner: str = "template", model: str = "",
               events: str = "events.jsonl", approvals: dict[str, str] | None = None,
               send_kakao: bool = False, fresh: bool = False, trace: bool = False) -> dict:
    persona, db, out = Path(persona), Path(db), Path(out)
    approvals = dict(approvals or {})
    # ---- every refusal happens before anything is written -------------------------------------
    for eid, choice in approvals.items():
        if choice not in CHOICES:
            raise ReplayError(f"--approve {eid}={choice}: choice must be one of {', '.join(CHOICES)}")
    events_path = persona / events
    if not events_path.is_file():
        raise ReplayError(f"events file not found: {events_path}")
    timeline = read_events(events_path)
    known = {e.event_id for e in timeline if e.type == "approval"}
    unknown = sorted(set(approvals) - known)
    if unknown:
        raise ReplayError(f"--approve names no approval event in {events}: {', '.join(unknown)}")
    timeline = [dataclasses.replace(e, payload={**e.payload, "choice": approvals[e.event_id]})
                if e.event_id in approvals else e for e in timeline]
    if db.exists() and not fresh:
        raise ReplayError(f"{db} already exists; pass --fresh to replace it (never appending to an old tree)")
    if db.exists() and fresh:
        if not db.is_file():
            raise ReplayError(f"--fresh refuses {db}: not a regular file")
        with db.open("rb") as fh:
            if fh.read(16) != SQLITE_MAGIC:
                raise ReplayError(f"--fresh refuses {db}: not a SQLite database")
    if out.resolve() in (REPO_ROOT, persona.resolve()):
        raise ReplayError(f"--out must not be the repository root or the persona directory: {out}")
    _check_model(runner, model)
    token = ""
    if send_kakao:
        token = os.environ.get(kakao.TOKEN_ENV, "")
        if not token:
            raise ReplayError(f"--send-kakao needs {kakao.TOKEN_ENV} in the environment")
    try:
        profile = load_profile(persona / "profile.json")
    except Exception as exc:
        raise ReplayError(f"cannot load {persona / 'profile.json'}: {type(exc).__name__}: {exc}") from exc
    chat_model = None
    if runner == "deep":
        try:
            chat_model = make_model(model)
        except Exception as exc:
            raise ReplayError(f"cannot build model {model!r}: {exc}") from exc
    # ---- start ---------------------------------------------------------------------------------
    if fresh:
        for p in (db, db.with_name(db.name + "-journal")):
            p.unlink(missing_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    for name in OUTPUTS:
        (out / name).unlink(missing_ok=True)
    langsmith = _langsmith(trace, persona)
    print(f"LangSmith tracing: {'on, project ' + os.environ['LANGSMITH_PROJECT'] if langsmith else 'off'}")
    started = _now()
    tree = open_tree(db)
    try:
        if runner == "deep":
            the_runner = DeepAgentRunner(chat_model, tree, profile)
        else:
            the_runner = TemplateRunner(tree, profile)
        if send_kakao:
            outbox: kakao.Outbox = kakao.KakaoMemoOutbox(token)
        else:
            (out / "outbox.jsonl").touch()
            outbox = kakao.DryRunOutbox(out / "outbox.jsonl")
        pipe = Pipeline(tree, profile, the_runner, persona, out / "trace.jsonl", outbox, on_glasses_code=_print_glasses)
        rows, resolutions = [], collections.Counter()
        for event in timeline:
            for d in pipe.process(event):
                if event.type == "approval":
                    resolutions[d.approval] += 1
                rows.append({"event_id": event.event_id, "type": event.type,
                             "event_ref": d.event_id if d.event_id != event.event_id else "",
                             "decision": d.decision, "reason_code": d.reason_code,
                             "verified": d.verified, "approval": d.approval})
        decisions, graph = tree.decisions(), tree.graph()
    finally:
        tree.close()
    counts = dict(collections.Counter(r["decision"] for r in rows if r["type"] != "approval"))
    approval_resolutions = {k: resolutions.get(k, 0) for k in ("approved", "edited", "rejected", "send_unknown", "superseded")}
    _json(out / "decisions.json", decisions)
    _json(out / "tree.json", graph)
    summary = {"runner": pipe.runner_label if runner == "deep" else "template", "model": model if runner == "deep" else "",
               "events": events, "started": started, "finished": _now(), "counts": counts, "approval_resolutions": approval_resolutions,
               "approvals": approvals, "langsmith": langsmith, "deepagents": _version("deepagents"),
               "kakao": "live" if send_kakao else "dry_run", "rows": rows}
    _json(out / "run.json", {k: v for k, v in summary.items() if k != "rows"})
    return summary
