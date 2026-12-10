"""Serve the private workspace and one public reference resource on loopback."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from .public_labels import Catalog
from .public_tests import TestCatalog
from .device_store import DeviceError, DeviceStore
from . import medgemma2, medical_reader, question_reader, review_agent, report_ocr


AGENT_BRANCHES = ("hospital", "checkup", "medication", "allergy", "genetics", "food", "device", "calendar", "note")


def agent_state(path):
    """The agent's health tree, decision log and per-branch summary, read without writing; no file is an empty tree."""
    state = {"tree": {"nodes": [], "edges": []}, "decisions": [], "branches": []}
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
    for node in state["tree"]["nodes"]:  # current source nodes carry their recorded day (e.g. a screening case's FIT day)
        if node["id"] in days:
            node["day"] = days[node["id"]]
    order = {b: i for i, b in enumerate(AGENT_BRANCHES)}
    for branch in sorted(grouped, key=lambda b: (order.get(b, len(order)), b)):
        sources = grouped[branch]
        latest = max(enumerate(sources), key=lambda p: (p[1].recorded_day, p[0]))[1]
        state["branches"].append({"branch": branch, "count": len(sources), "latest_title": latest.title, "latest_day": latest.recorded_day})
    return state


class WorkspaceServer(ThreadingHTTPServer):
    # Multiple cold browser tabs open parallel connections for scripts and fonts.
    request_queue_size = 64


class Workspace(SimpleHTTPRequestHandler):
    def __init__(self, *args, catalog, test_catalog=None, excerpt_reader="hari", device=None, agent_db=None, directory=None, **kwargs):
        self.agent_db = agent_db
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
        device = self.path in {"/device/"+v for v in ("create","unlock","lock","save","previous")}
        if not device and not selection and not reader and not comparison and not scan and self.path != "/review-proposal":
            return self.send_error(404)
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host:
            return self.send_error(403)
        auth = self.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        try:
            if self.device is None:
                return self.send_error(503)
            if self.path not in {"/device/unlock","/device/create"}:
                self.device.owner(token)
            length = int(self.headers.get("Content-Length", "0"))
            limit = 52*1024*1024 if self.path in {"/device/save","/device/create"} else 4096 if device else 6000000 if scan else 32768 if comparison or selection else 16384 if reader else 256
            if not 1 <= length <= limit or self.headers.get_content_type() != "application/json":
                return self.send_error(400)
            body = json.loads(self.rfile.read(length))
            if device:
                return self.send_json(self.device.perform(self.path.split("/")[-1],body,token))
            packet = question_reader.validate_selection(body) if selection else report_ocr.validate(body) if scan else question_reader.validate(body) if comparison else medical_reader.validate(body) if reader else review_agent.validate(body)
        except (ValueError, UnicodeError, RecursionError):
            return self.send_error(400)
        except DeviceError as err:
            return self.send_error(err.status)
        except sqlite3.Error:
            return self.send_error(503)
        if not review_agent.SLOTS.acquire(blocking=False):
            return self.send_error(429)
        try:
            if selection:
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
            if self.path != "/agent/state":
                return self.send_error(400)
            try:
                state = agent_state(self.agent_db)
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
                        help="Personal health agent tree shown read-only at /agent/state")
    parser.add_argument("--excerpt-reader", choices=("hari","medgemma2"), default="hari")
    args = parser.parse_args()
    port = args.port
    source = Path(__file__).resolve().parent
    directory = source / "dist" if args.built else source
    if args.built and not (directory / "demo.html").is_file():
        parser.error("Korean frontend build missing. Run npm --prefix frontend run build:korea first.")
    catalog = Catalog(os.getenv("MFDS_SERVICE_KEY"), offline=args.offline)
    tests = TestCatalog(os.getenv("NHIS_ODCLOUD_SERVICE_KEY"),offline=args.offline)
    if args.device_store.resolve().is_relative_to(Path(__file__).resolve().parent):
        parser.error("Store the encrypted workspace outside the static web directory")
    if args.agent_db.resolve().is_relative_to(Path(__file__).resolve().parent):
        parser.error("Store the agent tree outside the static web directory")
    server = WorkspaceServer(("127.0.0.1", port), partial(Workspace, directory=directory, catalog=catalog, test_catalog=tests, excerpt_reader=args.excerpt_reader,device=DeviceStore(args.device_store),agent_db=args.agent_db))
    print(f"http://127.0.0.1:{port}/demo.html", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
