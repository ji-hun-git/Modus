"""Loopback server boundary: only the expected Host may read, and pages cannot be framed."""
from functools import partial
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import importlib.util
import threading
import time
from unittest import mock
import unittest

from .device_store import DeviceStore
from .public_labels import Catalog
from .public_tests import TestCatalog
from .serve import Workspace, WorkspaceServer


# Chat runs the agent pipeline, which needs the agent environment (.venv-agent); the plain service check lacks it.
AGENT = importlib.util.find_spec("langchain_core") is not None
needs_agent = unittest.skipUnless(AGENT, "chat needs the agent environment")


class ServeBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.agent_db = Path(self.tmp.name) / "agent" / "agent.sqlite3"
        self.device = DeviceStore(Path(self.tmp.name) / "device.sqlite3")
        self.device.sessions["test-token"] = ("owner", time.monotonic() + 600)
        handler = partial(Workspace, directory=Path(__file__).resolve().parent, catalog=Catalog(None, offline=True),
                          test_catalog=TestCatalog(None, offline=True), device=self.device, agent_db=self.agent_db)
        self.server = WorkspaceServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path, host):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host)
        conn.endheaders()
        response = conn.getresponse()
        response.body = response.read()
        conn.close()
        return response

    def own(self, path):
        return self.get(path, "127.0.0.1:%d" % self.port)

    def write_agent_tree(self):
        """One synthetic source and one recorded decision, written the way the agent writes them."""
        from .agent.model import Card, Citation, Decision, Event, Fact, Quote, Source
        from .agent.tree import open_tree
        text = "합성 자료입니다.\n합성한빛병원 장정결 안내문\n아스피린을 복용 중이면 미리 의료진과 상의하세요.\n"
        quote = "아스피린을 복용 중이면 미리 의료진과 상의하세요."
        start = text.index(quote)
        tree = open_tree(self.agent_db)
        try:
            tree.upsert(Source(source_id="fhir:DocumentReference/prep-1", branch="hospital", title="합성 장정결 안내문",
                               issuer="합성한빛병원", text=text, recorded_day="2026-11-10",
                               identity=("fhir", "DocumentReference", "prep-1"), raw_format="fhir-r4",
                               facts=(Fact(key="doc.mentions_medication", kind="medication", value="아스피린",
                                           quote=Quote(start, start + 4, "아스피린"), code="ATC:B01AC06"),)),
                        "2026-11-10T09:10:00+09:00")
            tree.record_decision(
                Event("e04", "2026-11-10T09:10:00+09:00", "source_arrived"),
                Decision(event_id="e04", decision="act", reason_code="document_mentions_medication",
                         citations=[Citation("fhir:DocumentReference/prep-1", quote)],
                         card=Card("안내문이 복용약을 언급합니다", "안내문 원문을 그대로 옮깁니다.", "상담 때 물어볼 질문 초안"),
                         kakao_draft="안내문이 아스피린을 언급합니다.", verified=True, approval="pending", trace_id="t-e04"))
        finally:
            tree.close()

    def test_rebound_host_cannot_read_the_web_root(self):
        for path in ("/demo.html", "/serve.py", "/labels.json"):
            self.assertEqual(self.get(path, "attacker.example:%d" % self.port).status, 403, path)

    def test_expected_host_reads_pages_that_refuse_framing(self):
        response = self.get("/demo.html", "127.0.0.1:%d" % self.port)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy") or "")

    def test_agent_state_returns_tree_decisions_and_branches_without_changing_the_file(self):
        self.write_agent_tree()
        before = hashlib.sha256(self.agent_db.read_bytes()).hexdigest()
        response = self.own("/agent/state")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
        state = json.loads(response.body)
        self.assertEqual(set(state), {"tree", "decisions", "branches"})
        nodes = {n["id"]: n for n in state["tree"]["nodes"]}
        self.assertEqual(nodes["source:fhir:DocumentReference/prep-1"],
                         {"id": "source:fhir:DocumentReference/prep-1", "type": "source", "label": "합성 장정결 안내문", "branch": "hospital",
                          "day": "2026-11-10"})
        self.assertNotIn("day", nodes["person:self"])
        self.assertIn({"src": "person:self", "rel": "HAS", "dst": "source:fhir:DocumentReference/prep-1"}, state["tree"]["edges"])
        self.assertEqual(state["branches"], [{"branch": "hospital", "count": 1, "latest_title": "합성 장정결 안내문", "latest_day": "2026-11-10"}])
        [row] = state["decisions"]
        self.assertEqual((row["event_id"], row["at"], row["type"]), ("e04", "2026-11-10T09:10:00+09:00", "source_arrived"))
        self.assertEqual(row["decision"]["approval"], "pending")
        self.assertEqual(row["decision"]["citations"],
                         [{"source_id": "fhir:DocumentReference/prep-1", "quote": "아스피린을 복용 중이면 미리 의료진과 상의하세요."}])
        self.assertEqual(row["decision"]["card"]["next_step"], "상담 때 물어볼 질문 초안")
        self.assertEqual(hashlib.sha256(self.agent_db.read_bytes()).hexdigest(), before)
        self.assertEqual(self.own("/agent/state?branch=hospital").status, 400)

    def test_missing_agent_tree_is_an_empty_state_and_is_not_created(self):
        response = self.own("/agent/state")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.body), {"tree": {"nodes": [], "edges": []}, "decisions": [], "branches": []})
        self.assertFalse(self.agent_db.exists())
        self.assertFalse(self.agent_db.parent.exists())

    def test_unreadable_agent_tree_fails_closed(self):
        self.agent_db.parent.mkdir(parents=True)
        self.agent_db.write_bytes(b"not a database, just bytes" * 64)
        self.assertUnavailable(self.own("/agent/state"))

    def assertUnavailable(self, response):
        """503 with a fixed JSON code: no record text, path or exception message leaves the server."""
        self.assertEqual(response.status, 503)
        self.assertEqual(response.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(json.loads(response.body), {"error": "agent_state_unavailable"})

    def test_malformed_stored_row_fails_closed_without_record_text(self):
        import sqlite3
        self.write_agent_tree()
        with sqlite3.connect(self.agent_db) as db:  # an identity that is JSON but not a list breaks Source rebuilding
            db.execute("UPDATE source SET identity='5'")
        db.close()
        response = self.own("/agent/state")
        self.assertUnavailable(response)
        self.assertNotIn("합성".encode("utf-8"), response.body)

    def test_locked_agent_tree_answers_quickly_instead_of_hanging(self):
        import sqlite3
        import time
        self.write_agent_tree()
        writer = sqlite3.connect(self.agent_db, isolation_level=None)
        try:
            writer.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            response = self.own("/agent/state")
            elapsed = time.monotonic() - started
        finally:
            writer.execute("ROLLBACK")
            writer.close()
        self.assertUnavailable(response)
        self.assertLess(elapsed, 3.0)
        self.assertEqual(self.own("/agent/state").status, 200)

    def test_server_never_creates_tables_in_another_database(self):
        import sqlite3
        self.agent_db.parent.mkdir(parents=True)
        with sqlite3.connect(self.agent_db) as db:
            db.execute("CREATE TABLE unrelated(x TEXT)")
        db.close()
        before = hashlib.sha256(self.agent_db.read_bytes()).hexdigest()
        self.assertEqual(self.own("/agent/state").status, 503)
        self.assertEqual(hashlib.sha256(self.agent_db.read_bytes()).hexdigest(), before)
        with sqlite3.connect(self.agent_db) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.close()
        self.assertEqual(tables, {"unrelated"})

    def test_rebound_host_cannot_read_agent_state(self):
        self.write_agent_tree()
        response = self.get("/agent/state", "attacker.example:%d" % self.port)
        self.assertEqual(response.status, 403)
        self.assertNotIn("합성 장정결 안내문".encode("utf-8"), response.body)

    PNG = base64.b64encode(bytes.fromhex("89504e470d0a1a0a0000000d49484452") + (64).to_bytes(4, "big") * 2 + bytes.fromhex("0802000000")).decode()

    def post(self, path, body, token="test-token"):
        data = json.dumps(body).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        host = "127.0.0.1:%d" % self.port
        headers = {"Host": host, "Origin": "http://" + host, "Content-Type": "application/json", "Content-Length": str(len(data))}
        if token:
            headers["Authorization"] = "Bearer " + token
        conn.request("POST", path, body=data, headers=headers)
        response = conn.getresponse()
        response.body = response.read()
        conn.close()
        return response

    def ask(self, **over):
        return self.post("/agent/chat", {"conversation_id": "c-1", "text": "내 알레르기 기록이 뭐였지?", "device": "phone", **over})

    def stored(self):
        from .agent.tree import open_tree
        tree = open_tree(self.agent_db)
        try:
            return tree.decisions()
        finally:
            tree.close()

    @needs_agent
    def test_text_chat_is_answered_with_the_servers_own_clock(self):
        self.assertEqual(self.ask(text="가" * 500).status, 200)  # the longest allowed text
        response = self.ask(device="glasses")
        self.assertEqual(response.status, 200)
        reply = json.loads(response.body)
        self.assertEqual(set(reply), {"event_id", "at", "decision", "reason_code", "card", "chat", "query"})
        self.assertEqual((reply["decision"], reply["reason_code"]), ("act", "chat_answer"))
        self.assertEqual(reply["chat"]["conversation_id"], "c-1")
        self.assertEqual(reply["chat"]["device"], "glasses")
        row = self.stored()[-1]
        self.assertEqual(row["type"], "chat_message")
        self.assertTrue(row["event_id"].startswith("chat-"))
        stamp = datetime.fromisoformat(row["at"])
        self.assertEqual(stamp.utcoffset(), timedelta(hours=9))
        self.assertLess(abs(datetime.now(timezone.utc) - stamp), timedelta(seconds=30))

    def test_a_client_cannot_set_the_event_time(self):
        self.assertEqual(self.ask(at="2020-01-01T00:00:00+09:00").status, 400)
        self.assertEqual(self.stored(), [])

    def test_chat_needs_the_workspace_token_and_the_page_origin(self):
        body = {"conversation_id": "c-1", "text": "안녕", "device": "phone"}
        self.assertEqual(self.post("/agent/chat", body, token="").status, 401)
        self.assertEqual(self.post("/agent/chat", body, token="wrong").status, 401)

    def test_chat_rejects_malformed_bodies(self):
        for over in ({"conversation_id": "a b"}, {"conversation_id": "x" * 41}, {"conversation_id": ""}, {"text": "가" * 501},
                     {"text": ""}, {"device": "watch"}, {"text": 5}, {"png": 5}, {"extra": 1}):
            self.assertEqual(self.ask(**over).status, 400, over)

    def test_a_message_of_only_invisible_characters_is_refused(self):
        for text in ("\u200b", "\u200b \ufeff\u2060", " \u00ad "):
            self.assertEqual(self.ask(text=text).status, 400, ascii(text))
        self.assertEqual(self.stored(), [])

    def test_a_png_field_that_is_not_a_png_is_refused(self):
        self.assertEqual(self.ask(png=base64.b64encode(b"GIF89a not a png at all, long enough").decode()).status, 400)
        self.assertEqual(self.ask(png="not base64!").status, 400)
        self.assertEqual(self.stored(), [])

    def test_a_second_request_while_one_is_running_is_busy(self):
        from . import review_agent
        self.assertTrue(review_agent.SLOTS.acquire(blocking=False))
        try:
            self.assertEqual(self.ask().status, 429)
        finally:
            review_agent.SLOTS.release()

    @needs_agent
    def test_a_photo_with_no_reader_on_this_machine_says_so(self):
        from .agent import photo
        seen = []
        with mock.patch.object(photo, "read_photo", lambda raw, frame_id: seen.append(frame_id) and None):
            response = self.ask(text="", png=self.PNG, device="glasses")
        self.assertEqual(response.status, 200)
        reply = json.loads(response.body)
        self.assertEqual((reply["decision"], reply["reason_code"], reply["card"]["title"]),
                         ("act", "chat_answer", "이 컴퓨터에서는 사진을 읽을 수 없습니다."))
        self.assertEqual(len(seen), 1)

    @needs_agent
    def test_a_read_photo_is_written_as_a_frame_and_answered_from_it(self):
        from .agent import photo
        from .agent.glasses import Frame
        lines = (("합성 분식", .9), ("김밥 3,500", .9), ("원산지 쌀 국내산", .9))
        with mock.patch.object(photo, "read_photo", lambda raw, frame_id: Frame(frame_id, "", {"engine": "tesseract"}, lines)):
            response = self.ask(text="", png=self.PNG)
        self.assertEqual(response.status, 200)
        reply = json.loads(response.body)
        self.assertEqual(reply["reason_code"], "query_answer")
        self.assertIsNotNone(reply["query"])
        [row] = self.stored()
        frame = json.loads((self.agent_db.parent / "chat" / (row["event_id"] + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(frame["frame_id"], row["event_id"])
        self.assertEqual(frame["lines"][1], {"text": "김밥 3,500", "conf": .9})
        self.assertNotIn("png", json.dumps(reply))


if __name__ == "__main__":
    unittest.main()
