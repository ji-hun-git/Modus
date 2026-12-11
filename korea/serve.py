"""Serve the private workspace and one public reference resource on loopback."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .public_labels import Catalog
from .public_tests import TestCatalog
from .device_store import DeviceError, DeviceStore
from . import medgemma2, medical_reader, question_reader, review_agent, report_ocr


PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"  # the profile the agent's records were replayed under
CHAT_KEYS = {"conversation_id", "text", "device"}
APPROVE_KEYS = {"event_ref", "choice"}
SEND_MODE = "dry_run"  # every memo goes to a file on this computer; the board says so beside each draft
CHECKPOINTER = None  # the chat memory of this server process: in memory only, a restart forgets
KST = timezone(timedelta(hours=9))
AGENT_BRANCHES = ("hospital", "checkup", "medication", "allergy", "genetics", "food", "device", "calendar", "note")


def owner_prefix(owner):
    """The eight characters that scope a workspace's conversations inside the shared agent tree."""
    return hashlib.sha256(str(owner).encode("utf-8")).hexdigest()[:8]


def chat_checkpointer():
    """One checkpointer per server process, so turn 2 of a conversation sees turn 1. Built on first use because
    the agent package is imported only when a chat needs it."""
    global CHECKPOINTER
    if CHECKPOINTER is None:
        from langgraph.checkpoint.memory import InMemorySaver
        CHECKPOINTER = InMemorySaver()
    return CHECKPOINTER


def live_runner(model):
    """The chat runner factory for a live model: every runner it builds shares the process's one checkpointer."""
    from .agent.agent import DeepAgentRunner
    saver = chat_checkpointer()
    return lambda tree, profile: DeepAgentRunner(model, tree, profile, saver)


def configure_tracing(trace):
    """LangSmith stays off unless --trace is given; asked for, it hides inputs and outputs (they are real records).
    Returns the status line printed at startup."""
    if trace:
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        os.environ.setdefault("LANGSMITH_HIDE_INPUTS", "true")
        os.environ.setdefault("LANGSMITH_HIDE_OUTPUTS", "true")
    else:
        for name in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
            if name == "LANGSMITH_TRACING" or name in os.environ:
                os.environ[name] = "false"
    names = [n for n in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING") if n in os.environ]
    if not names or any(os.environ[n].strip().lower() != "true" for n in names):  # any off switch wins
        for n in ("LANGSMITH_TRACING", *names):  # and the environment says so too
            os.environ[n] = "false"
        return "LangSmith tracing: off"
    hidden = all(os.environ.get(n, "").strip().lower() == "true" for n in ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS"))
    return "LangSmith tracing: on (inputs and outputs %s)" % ("hidden" if hidden else "shown")


def scope_rows(rows, prefix):
    """The decision rows one workspace may see, by subject and not by row type: every proactive row, its own chat
    turns, and what was recorded about them. Hidden are rows whose chat turn belongs to another workspace (or to none,
    an older unprefixed row), rows that answer such a chat row, and every row recorded by the same event as one of
    those (an approval's code card). A visible chat turn shows the person's own conversation id."""
    own = prefix + "-"

    def foreign(r):
        chat = r["decision"].get("chat")
        if chat is None:
            return r["type"] == "chat_message"
        return not str(chat.get("conversation_id", "")).startswith(own)

    hidden_subjects = {r["decision"]["event_id"] for r in rows if foreign(r)}
    hidden = [r for r in rows if foreign(r) or r["decision"]["event_id"] in hidden_subjects]
    hidden_events = {r["event_id"] for r in hidden}
    kept = [r for r in rows if r["event_id"] not in hidden_events and not foreign(r) and r["decision"]["event_id"] not in hidden_subjects]
    for r in kept:
        chat = r["decision"].get("chat")
        if chat:
            chat["conversation_id"] = chat["conversation_id"][len(own):]
    return kept


def agent_state(path, owner):
    """The agent's health tree, decision log and per-branch summary, read without writing; no file is an empty tree.
    Chat rows are those of `owner` only, shown under the person's own conversation ids."""
    state = {"tree": {"nodes": [], "edges": []}, "decisions": [], "branches": [], "send_mode": SEND_MODE}
    if path is None or not Path(path).is_file():
        return state
    # Stdlib-only module, loaded on first use so other routes never depend on the agent package.
    from .agent.tree import SqliteTree

    class ReadOnlyTree(SqliteTree):
        def __init__(self, path):  # the base class creates tables; this reader opens the file read-only instead
            # A writer holding the file answers within a second as unavailable instead of stalling the page.
            self._db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            self._db.row_factory = sqlite3.Row
            self._db.execute("BEGIN")  # one snapshot for tree, decisions and branches while the agent may be writing

    tree = ReadOnlyTree(path)
    try:
        state["tree"], state["decisions"] = tree.graph(), tree.decisions()
        grouped, days = {}, {}
        for source in tree.sources():
            grouped.setdefault(source.branch, []).append(source)
            days["source:" + source.source_id] = source.recorded_day
    finally:
        tree.close()
    state["decisions"] = scope_rows(state["decisions"], owner_prefix(owner))
    for node in state["tree"]["nodes"]:  # current source nodes carry their recorded day (e.g. a screening case's FIT day)
        if node["id"] in days:
            node["day"] = days[node["id"]]
    order = {b: i for i, b in enumerate(AGENT_BRANCHES)}
    for branch in sorted(grouped, key=lambda b: (order.get(b, len(order)), b)):
        sources = grouped[branch]
        latest = max(enumerate(sources), key=lambda p: (p[1].recorded_day, p[0]))[1]
        state["branches"].append({"branch": branch, "count": len(sources), "latest_title": latest.title, "latest_day": latest.recorded_day})
    return state


def validate_chat(body):
    """(conversation_id, text, device, png bytes or None). The client never sends a time: any other key is refused."""
    if not isinstance(body, dict) or not CHAT_KEYS <= set(body) <= CHAT_KEYS | {"png"}:
        raise ValueError("Unexpected chat message")
    conv, text, device = body["conversation_id"], body["text"], body["device"]
    if (not isinstance(conv, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", conv) or not isinstance(text, str) or len(text) > 500
            or device not in ("phone", "glasses")):
        raise ValueError("Unexpected chat message")
    raw = report_ocr.validate({"png": body["png"]}) if "png" in body else None
    if raw is None and not "".join(ch for ch in text if unicodedata.category(ch) != "Cf").strip():
        raise ValueError("Empty chat message")  # nothing but spaces and invisible format characters (R44)
    return conv, text, device, raw


class ApprovalRefused(Exception):
    """An approval that names nothing this workspace can answer: 404 unknown, 409 already answered or superseded."""

    def __init__(self, status):
        super().__init__(status)
        self.status = status


def validate_approve(body):
    """(event_ref, choice). The client never sends a time or a text: any other key is refused."""
    if not isinstance(body, dict) or set(body) != APPROVE_KEYS:
        raise ValueError("Unexpected approval")
    ref, choice = body["event_ref"], body["choice"]
    if (not isinstance(ref, str) or not 1 <= len(ref) <= 120 or any(unicodedata.category(ch) in ("Cc", "Cf") for ch in ref)
            or choice not in ("approve", "reject")):
        raise ValueError("Unexpected approval")
    return ref, choice


def agent_pipeline(tree, make_runner, folder):
    from .agent import kakao
    from .agent.gates import load_profile
    from .agent.pipeline import Pipeline
    profile = load_profile(PERSONA / "profile.json")
    return Pipeline(tree, profile, make_runner(tree, profile), folder, folder / "trace.jsonl",
                    kakao.DryRunOutbox(folder / "outbox.jsonl"))


def approve_reply(agent_db, make_runner, packet, owner):
    """The person's answer to one waiting draft or proposal, as an approval event at the server's own KST time through
    the same pipeline as a replayed approval. The reply is the committed row's state and card, never a trace."""
    import dataclasses
    from .agent.model import Event
    from .agent.pipeline import _open_decision, decision_from_dict
    from .agent.tree import open_tree
    ref, choice = packet
    if not Path(agent_db).is_file():
        raise ApprovalRefused(404)
    prefix = owner_prefix(owner)
    tree = open_tree(agent_db)
    try:
        rows = [r["decision"] for r in scope_rows(tree.decisions(), prefix) if r["decision"]["event_id"] == ref]
        if not rows:
            raise ApprovalRefused(404)
        base = _open_decision([decision_from_dict(d) for d in rows])
        if base.approval == "superseded" or not (base.approval == "pending" or (base.proposal and base.proposal.status == "pending")):
            raise ApprovalRefused(409)
        folder = Path(agent_db).parent / "chat"
        folder.mkdir(parents=True, exist_ok=True)
        event = Event(f"approve-{uuid4().hex[:8]}", datetime.now(KST).isoformat(timespec="seconds"), "approval",
                      {"event_ref": ref, "choice": choice})
        out = agent_pipeline(tree, make_runner, folder).process(event)
    finally:
        tree.close()
    if not out:
        raise ApprovalRefused(409)  # the pipeline refused it (a stale or unverified row, or a send that failed)
    row = out[0]
    return {"approval": row.approval, "sent_via": row.sent_via, "proposal": row.proposal.status if row.proposal else "", "card": dataclasses.asdict(row.card) if row.card else None}


def chat_reply(agent_db, make_runner, message, owner):
    """One chat_message event at the server's own KST time, processed through the pipeline on the agent database.
    The conversation id is scoped to the owner inside the server (`<owner hash 8>-<id>`); the reply and the board
    show the person's own id. A photo is read here (korea/agent/photo.py) and written as a frame file the pipeline
    resolves like a persona photo; the raw picture is never kept. The reply carries no trace and no photo."""
    import dataclasses
    from .agent import photo
    from .agent.model import Event
    from .agent.tree import open_tree
    conv, text, device, raw = message
    prefix = owner_prefix(owner)
    folder = Path(agent_db).parent / "chat"
    folder.mkdir(parents=True, exist_ok=True)
    event_id = f"chat-{uuid4().hex[:8]}"
    payload = {"conversation_id": f"{prefix}-{conv}", "text": text, "device": device}
    if raw is not None:
        frame = photo.read_photo(raw, event_id)
        if frame is None:
            payload["photo_reader"] = "missing"
        else:
            (folder / (event_id + ".json")).write_text(json.dumps(
                {"frame_id": frame.frame_id, "place": frame.place, "ocr": frame.ocr,
                 "lines": [{"text": t, "conf": c} for t, c in frame.lines]}, ensure_ascii=False, indent=2), encoding="utf-8")
            payload["path"] = event_id + ".json"
    event = Event(event_id, datetime.now(KST).isoformat(timespec="seconds"), "chat_message", payload)
    tree = open_tree(agent_db)
    try:
        [decision] = agent_pipeline(tree, make_runner, folder).process(event)
    finally:
        tree.close()
    reply = dataclasses.asdict(decision)
    if reply["chat"]:
        reply["chat"]["conversation_id"] = conv
    return {"event_id": event_id, "at": event.at, **{k: reply[k] for k in ("decision", "reason_code", "card", "chat", "query")}}


class WorkspaceServer(ThreadingHTTPServer):
    # Multiple cold browser tabs open parallel connections for scripts and fonts.
    request_queue_size = 64


class Workspace(SimpleHTTPRequestHandler):
    def __init__(self, *args, catalog, test_catalog=None, excerpt_reader="hari", device=None, agent_db=None, agent_runner=None, directory=None, **kwargs):
        self.agent_db = agent_db
        self.agent_runner = agent_runner  # (tree, profile) -> runner for chat; None is the offline template runner
        self.device = device
        self.catalog = catalog
        self.test_catalog = test_catalog
        self.excerpt_reader = excerpt_reader
        super().__init__(*args, directory=directory or Path(__file__).resolve().parent, **kwargs)

    def list_directory(self, path):
        self.send_error(404)

    def end_headers(self):
        # A meta CSP cannot forbid framing, so every response refuses it here.
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        super().end_headers()

    def expected_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_POST(self):
        reader = self.path == "/medical-excerpt"
        comparison = self.path == "/question-comparison"
        selection = self.path == "/personal-evidence"
        scan = self.path in {"/report-ocr", "/report-row-reader"}
        chat = self.path == "/agent/chat"
        approve = self.path == "/agent/approve"
        device = self.path in {"/device/"+v for v in ("create","unlock","lock","save","previous")}
        if not device and not selection and not reader and not comparison and not scan and not chat and not approve and self.path != "/review-proposal":
            return self.send_error(404)
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host:
            return self.send_error(403)
        auth = self.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        try:
            if self.device is None:
                return self.send_error(503)
            owner = None
            if self.path not in {"/device/unlock","/device/create"}:
                owner = self.device.owner(token)
            length = int(self.headers.get("Content-Length", "0"))
            limit = 52*1024*1024 if self.path in {"/device/save","/device/create"} else 4096 if device else 1024 if approve else 6000000 if scan or chat else 32768 if comparison or selection else 16384 if reader else 256
            if not 1 <= length <= limit or self.headers.get_content_type() != "application/json":
                return self.send_error(400)
            body = json.loads(self.rfile.read(length))
            if device:
                return self.send_json(self.device.perform(self.path.split("/")[-1],body,token))
            packet = validate_chat(body) if chat else validate_approve(body) if approve else question_reader.validate_selection(body) if selection else report_ocr.validate(body) if scan else question_reader.validate(body) if comparison else medical_reader.validate(body) if reader else review_agent.validate(body)
        except (ValueError, UnicodeError, RecursionError):
            return self.send_error(400)
        except DeviceError as err:
            return self.send_error(err.status)
        except sqlite3.Error:
            return self.send_error(503)
        if not review_agent.SLOTS.acquire(blocking=False):
            return self.send_error(429)
        try:
            if chat:
                make_runner = self.agent_runner
                if make_runner is None:
                    from .agent.agent import TemplateRunner as make_runner
                result = chat_reply(self.agent_db, make_runner, packet, owner)
            elif approve:
                make_runner = self.agent_runner
                if make_runner is None:
                    from .agent.agent import TemplateRunner as make_runner
                result = approve_reply(self.agent_db, make_runner, packet, owner)
            elif selection:
                result = question_reader.select_evidence(packet)
            elif scan:
                result = report_ocr.recognize(packet) if self.path=="/report-ocr" else report_ocr.transcribe(packet)
            elif comparison:
                result = question_reader.compare(packet)
            elif reader:
                selector = medgemma2.select if self.excerpt_reader == "medgemma2" else medical_reader.select
                result = medical_reader.checked(*packet, selector=selector)
            else:
                result = review_agent.propose(packet)
        except ApprovalRefused as err:
            return self.send_error(err.status)
        except sqlite3.Error:
            return self.send_error(503)
        except (ValueError, OSError):
            return self.send_error(422)
        except (ImportError, RuntimeError):
            return self.send_error(503)
        finally:
            review_agent.SLOTS.release()
        self.send_json(result)

    def do_GET(self):
        # A DNS-rebinding page arrives with its own Host name; it must not read the web root or spend API quota.
        if not self.expected_host():
            return self.send_error(403)
        if self.path == "/record-terms.json":
            from backend.modus.ontology import CATALOG_VERSION, concept_terms
            return self.send_json({"version":CATALOG_VERSION,"terms":{k:concept_terms(k) for k in ("hba1c","egfr","ldl")}})
        if urlsplit(self.path).path == "/test-catalog.json":
            if self.path != "/test-catalog.json" or self.test_catalog is None:
                return self.send_error(400)
            return self.send_json(self.test_catalog.get())
        if urlsplit(self.path).path == "/agent/state":
            # The agent's record is as closed as the workspace: only a valid workspace token reads it.
            auth = self.headers.get("Authorization", "")
            try:
                if self.device is None:
                    return self.send_error(503)
                owner = self.device.owner(auth[7:] if auth.startswith("Bearer ") else "")
            except DeviceError as err:
                return self.send_error(err.status)
            if self.path != "/agent/state":
                return self.send_error(400)
            try:
                state = agent_state(self.agent_db, owner)
            except Exception as err:  # any unreadable or malformed tree fails closed; only a fixed code leaves the server
                self.log_error("agent state unavailable: %s", type(err).__name__)
                return self.send_json({"error": "agent_state_unavailable"}, status=503)
            return self.send_json(state)
        if urlsplit(self.path).path != "/labels.json":
            return super().do_GET()
        if self.path != "/labels.json":
            return self.send_error(400)
        self.send_json(self.catalog.get())

    def send_json(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8046)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--built", action="store_true", help="Serve the frontend produced by npm run build:korea")
    parser.add_argument("--device-store", type=Path, default=Path(__file__).resolve().parents[1]/"data/generated/korea/device.sqlite3")
    parser.add_argument("--agent-db", type=Path, default=Path(__file__).resolve().parents[1]/"data/generated/korea/agent.sqlite3",
                        help="Personal health agent tree shown read-only at /agent/state (with the workspace token)")
    parser.add_argument("--agent-model", default="", help="Answer chat with a live model (openai:<model> or ollama:<name>); "
                        "default is the offline template runner")
    parser.add_argument("--trace", action="store_true", help="send the live agent's traces to LangSmith (off unless asked)")
    parser.add_argument("--excerpt-reader", choices=("hari","medgemma2"), default="hari")
    args = parser.parse_args()
    port = args.port
    source = Path(__file__).resolve().parent
    directory = source / "dist" if args.built else source
    if args.built and not (directory / "demo.html").is_file():
        parser.error("Korean frontend build missing. Run npm --prefix frontend run build:korea first.")
    agent_runner = None
    if args.agent_model:
        from .agent.agent import make_model
        from .agent.replay import ReplayError, _check_model
        try:
            _check_model("deep", args.agent_model)
            chat_model = make_model(args.agent_model)
        except ReplayError as err:
            parser.error(str(err))
        except Exception as err:
            parser.error(f"cannot build model {args.agent_model!r}: {err}")
        agent_runner = live_runner(chat_model)
        print(configure_tracing(args.trace), flush=True)
    catalog = Catalog(os.getenv("MFDS_SERVICE_KEY"), offline=args.offline)
    tests = TestCatalog(os.getenv("NHIS_ODCLOUD_SERVICE_KEY"),offline=args.offline)
    if args.device_store.resolve().is_relative_to(Path(__file__).resolve().parent):
        parser.error("Store the encrypted workspace outside the static web directory")
    if args.agent_db.resolve().is_relative_to(Path(__file__).resolve().parent):
        parser.error("Store the agent tree outside the static web directory")
    server = WorkspaceServer(("127.0.0.1", port), partial(Workspace, directory=directory, catalog=catalog, test_catalog=tests, excerpt_reader=args.excerpt_reader,device=DeviceStore(args.device_store),agent_db=args.agent_db,agent_runner=agent_runner))
    print(f"http://127.0.0.1:{port}/demo.html", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
