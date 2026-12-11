"""Loopback server boundary: only the expected Host may read, and pages cannot be framed."""
from functools import partial
import base64
from datetime import datetime, timedelta, timezone
import dataclasses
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


class QuietWorkspace(Workspace):
    def log_message(self, *args):  # the request log is noise in a test run
        pass


# Chat runs the agent pipeline, which needs the agent environment (.venv-agent); the plain service check lacks it.
AGENT = importlib.util.find_spec("langchain_core") is not None
needs_agent = unittest.skipUnless(AGENT, "chat needs the agent environment")


class ServeBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.agent_db = Path(self.tmp.name) / "agent" / "agent.sqlite3"
        self.device = DeviceStore(Path(self.tmp.name) / "device.sqlite3")
        self.device.sessions["test-token"] = ("owner", time.monotonic() + 600)
        handler = partial(QuietWorkspace, directory=Path(__file__).resolve().parent, catalog=Catalog(None, offline=True),
                          test_catalog=TestCatalog(None, offline=True), device=self.device, agent_db=self.agent_db)
        self.server = WorkspaceServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path, host, token=""):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host)
        if token:
            conn.putheader("Authorization", "Bearer " + token)
        conn.endheaders()
        response = conn.getresponse()
        response.body = response.read()
        conn.close()
        return response

    def own(self, path, token="test-token"):
        return self.get(path, "127.0.0.1:%d" % self.port, token)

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
        self.assertEqual(set(state), {"tree", "decisions", "branches", "send_mode"})
        self.assertEqual(state["send_mode"], "dry_run")  # the board says so on every draft: nothing leaves this computer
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
        self.assertEqual(json.loads(response.body), {"tree": {"nodes": [], "edges": []}, "decisions": [], "branches": [], "send_mode": "dry_run"})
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

    def test_agent_state_needs_the_workspace_token(self):
        self.write_agent_tree()
        for token in ("", "wrong"):
            response = self.own("/agent/state", token)
            self.assertEqual(response.status, 401, token)
            self.assertNotIn("합성".encode("utf-8"), response.body)
        self.assertEqual(self.own("/agent/state").status, 200)
        self.assertEqual(self.post("/device/lock", {}).status, 200)  # the owner locks the workspace
        self.assertEqual(self.own("/agent/state", "test-token").status, 401)
        self.assertEqual(self.own("/agent/state?x=1", "").status, 401)

    def other_workspace(self):
        self.device.sessions["other-token"] = ("other-owner", time.monotonic() + 600)
        return "other-token"

    @staticmethod
    def prefix(owner):
        return hashlib.sha256(owner.encode("utf-8")).hexdigest()[:8]

    @needs_agent
    def test_agent_state_shows_only_this_owners_chat_rows(self):
        self.write_agent_tree()
        other = self.other_workspace()
        mine = json.loads(self.ask(text="내 알레르기 기록이 뭐였지?").body)
        theirs = json.loads(self.post("/agent/chat", {"conversation_id": "c-1", "text": "다른 사람의 질문입니다", "device": "phone"}, other).body)
        stored = {r["event_id"]: r for r in self.stored()}
        self.assertEqual(stored[mine["event_id"]]["decision"]["chat"]["conversation_id"], self.prefix("owner") + "-c-1")
        self.assertEqual(stored[theirs["event_id"]]["decision"]["chat"]["conversation_id"], self.prefix("other-owner") + "-c-1")
        for token, event_id in (("test-token", mine["event_id"]), (other, theirs["event_id"])):
            state = json.loads(self.own("/agent/state", token).body)
            chats = [r for r in state["decisions"] if r["type"] == "chat_message"]
            self.assertEqual([r["event_id"] for r in chats], [event_id], token)
            self.assertEqual(chats[0]["decision"]["chat"]["conversation_id"], "c-1")  # the person's own id, no prefix
            self.assertEqual([r["event_id"] for r in state["decisions"] if r["type"] == "source_arrived"], ["e04"])  # persona rows stay

    def deep_server(self, model):
        from . import serve
        patch = mock.patch.object(serve, "CHECKPOINTER", None)  # a memory of this test only
        patch.start()
        self.addCleanup(patch.stop)
        self.server.RequestHandlerClass.keywords["agent_runner"] = serve.live_runner(model)

    def scripted_model(self, turns):
        from .agent.tests.test_agent import FakeToolModel, ai
        return FakeToolModel(messages=iter([ai(text="끝") for _ in range(turns)]))

    @needs_agent
    def test_second_chat_turn_sees_the_first(self):
        model = self.scripted_model(2)
        self.deep_server(model)
        self.assertEqual(self.ask(text="첫째 질문입니다").status, 200)
        self.assertEqual(self.ask(text="둘째 질문입니다").status, 200)
        flat = lambda messages: " ".join(str(m.content) for m in messages)
        self.assertEqual(len(model.seen), 2)
        self.assertIn("첫째 질문입니다", flat(model.seen[1]))
        self.assertIn("둘째 질문입니다", flat(model.seen[1]))
        self.assertNotIn("둘째 질문입니다", flat(model.seen[0]))

    @needs_agent
    def test_a_second_workspace_cannot_continue_the_first_workspaces_conversation(self):
        model = self.scripted_model(3)
        self.deep_server(model)
        other = self.other_workspace()
        self.assertEqual(self.ask(text="첫 작업 공간의 비밀 질문").status, 200)
        reply = self.post("/agent/chat", {"conversation_id": "c-1", "text": "둘째 작업 공간의 질문", "device": "phone"}, other)
        self.assertEqual(reply.status, 200)  # the same id is accepted and is a thread of its own
        self.assertEqual(json.loads(reply.body)["chat"]["conversation_id"], "c-1")
        flat = lambda messages: " ".join(str(m.content) for m in messages)
        self.assertNotIn("첫 작업 공간의 비밀 질문", flat(model.seen[1]))
        self.assertEqual(self.ask(text="첫 작업 공간의 다음 질문").status, 200)
        self.assertIn("첫 작업 공간의 비밀 질문", flat(model.seen[2]))
        self.assertNotIn("둘째 작업 공간의 질문", flat(model.seen[2]))

    def approve(self, ref, choice="approve", token="test-token", **over):
        return self.post("/agent/approve", {"event_ref": ref, "choice": choice, **over}, token)

    def outbox_lines(self):
        path = self.agent_db.parent / "chat" / "outbox.jsonl"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    @needs_agent
    def test_approve_route_sends_once_and_records_sent_via(self):
        self.write_agent_tree()
        response = self.approve("e04")
        self.assertEqual(response.status, 200)
        reply = json.loads(response.body)
        self.assertEqual(set(reply), {"approval", "sent_via", "card", "proposal"})
        self.assertEqual(reply["proposal"], "")
        self.assertEqual((reply["approval"], reply["sent_via"]), ("approved", "dry_run"))
        self.assertEqual(reply["card"]["title"], "안내문이 복용약을 언급합니다")
        [line] = [json.loads(x) for x in self.outbox_lines()]
        self.assertEqual((line["event_ref"], line["text"]), ("e04", "안내문이 아스피린을 언급합니다."))
        row = self.stored()[-1]
        self.assertEqual((row["type"], row["event_id"].startswith("approve-"), row["decision"]["sent_via"]), ("approval", True, "dry_run"))
        self.assertEqual(datetime.fromisoformat(row["at"]).utcoffset(), timedelta(hours=9))  # the server's own KST clock
        self.assertEqual(self.approve("e04").status, 409)  # answered
        self.assertEqual(len(self.outbox_lines()), 1)
        state = json.loads(self.own("/agent/state").body)
        self.assertEqual(state["decisions"][-1]["decision"]["sent_via"], "dry_run")

    @needs_agent
    def test_approve_route_reject_sends_nothing(self):
        self.write_agent_tree()
        reply = json.loads(self.approve("e04", "reject").body)
        self.assertEqual((reply["approval"], reply["sent_via"]), ("rejected", ""))
        self.assertEqual(self.outbox_lines(), [])

    @needs_agent
    def test_approve_route_refuses_unknown_answered_or_superseded_refs(self):
        from .agent.model import Decision, Event
        from .agent.tree import open_tree
        self.write_agent_tree()
        tree = open_tree(self.agent_db)
        try:  # a draft that a later row superseded, the way the pipeline records it
            first = Decision("e05", "act", "new_result", verified=True, kakao_draft="메모", approval="pending")
            tree.record_decision(Event("e05", "2026-11-10T09:10:00+09:00", "source_arrived"), first)
            tree.record_decision(Event("a-x", "2026-11-10T09:20:00+09:00", "approval"),
                                 Decision("e05", "act", "new_result", verified=True, kakao_draft="메모", approval="superseded"))
        finally:
            tree.close()
        other = self.other_workspace()
        theirs = json.loads(self.post("/agent/chat", {"conversation_id": "c-1", "text": "다른 사람의 질문입니다", "device": "phone"}, other).body)
        mine = json.loads(self.ask().body)
        self.assertEqual(self.approve("nope").status, 404)
        self.assertEqual(self.approve("e05").status, 409)  # superseded
        self.assertEqual(self.approve(theirs["event_id"]).status, 404)  # another workspace's chat row is not visible
        self.assertEqual(self.approve(mine["event_id"]).status, 409)  # a chat reply never waits for approval
        self.assertEqual(self.outbox_lines(), [])
        self.assertEqual(self.approve("e04", "approve", token="").status, 401)
        self.assertEqual(self.approve("e04", "approve", token="wrong").status, 401)
        self.assertEqual(self.outbox_lines(), [])

    @needs_agent
    def test_approve_route_rejects_client_time_and_extra_keys(self):
        self.write_agent_tree()
        before = len(self.stored())
        for over in ({"at": "2020-01-01T00:00:00+09:00"}, {"text": "내가 쓴 글"}, {"device": "phone"}):
            self.assertEqual(self.approve("e04", **over).status, 400, over)
        self.assertEqual(self.post("/agent/approve", {"event_ref": "e04"}).status, 400)
        self.assertEqual(self.post("/agent/approve", {"choice": "approve"}).status, 400)
        for bad in ({"event_ref": 4, "choice": "approve"}, {"event_ref": "", "choice": "approve"}, {"event_ref": "e04", "choice": "edit"},
                    {"event_ref": "e04", "choice": "send"}, {"event_ref": "x" * 200, "choice": "approve"}, ["e04", "approve"]):
            self.assertEqual(self.post("/agent/approve", bad).status, 400, bad)
        self.assertEqual(len(self.stored()), before)
        self.assertEqual(self.outbox_lines(), [])

    @needs_agent
    def test_approve_route_needs_the_page_origin_and_waits_for_a_free_slot(self):
        from . import review_agent
        self.write_agent_tree()
        data = json.dumps({"event_ref": "e04", "choice": "approve"}).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        host = "127.0.0.1:%d" % self.port
        conn.request("POST", "/agent/approve", body=data, headers={"Host": host, "Origin": "http://evil.example", "Content-Type": "application/json",
                                                                   "Content-Length": str(len(data)), "Authorization": "Bearer test-token"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()
        self.assertTrue(review_agent.SLOTS.acquire(blocking=False))
        try:
            self.assertEqual(self.approve("e04").status, 429)
        finally:
            review_agent.SLOTS.release()
        self.assertEqual(self.outbox_lines(), [])
        self.assertEqual(self.approve("e04").status, 200)

    def test_tracing_is_off_in_serve_unless_asked(self):
        import os
        from . import serve
        with mock.patch.dict(os.environ, {"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "x"}):
            os.environ.pop("LANGSMITH_HIDE_INPUTS", None)
            self.assertEqual(serve.configure_tracing(False), "LangSmith tracing: off")
            self.assertEqual(os.environ["LANGSMITH_TRACING"], "false")
            self.assertNotIn("LANGSMITH_HIDE_INPUTS", os.environ)
        with mock.patch.dict(os.environ, {"LANGSMITH_API_KEY": "x"}):
            for name in ("LANGSMITH_TRACING", "LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS"):
                os.environ.pop(name, None)
            self.assertEqual(serve.configure_tracing(False), "LangSmith tracing: off")
            self.assertEqual(os.environ["LANGSMITH_TRACING"], "false")
            os.environ["LANGSMITH_TRACING"] = "true"
            self.assertEqual(serve.configure_tracing(True), "LangSmith tracing: on (inputs and outputs hidden)")  # asked for
            self.assertEqual(os.environ["LANGSMITH_TRACING"], "true")
            self.assertEqual((os.environ["LANGSMITH_HIDE_INPUTS"], os.environ["LANGSMITH_HIDE_OUTPUTS"]), ("true", "true"))  # real records

    def write_chat_proposal(self, owner, chat_id="chat-aa"):
        """A chat photo of `owner` that proposed an appointment, waiting for a person's answer."""
        from .agent.model import Card, ChatTurn, Citation, Decision, Event, Fact, Proposal, Quote, Source
        from .agent.tree import open_tree
        quote = "다음 외래 2026.12.18(금) 10:30 합성 내과"
        self.photo_text = "합성 방문 사본입니다.\n" + quote + "\n"
        self.photo_source = Source(source_id="photo:" + chat_id, branch="hospital", title="합성 방문 사본", issuer="합성한빛병원",
                                   text=self.photo_text, recorded_day="2026-12-11", identity=("photo", "visit", chat_id), raw_format="photo", facts=())
        cite = Citation("photo:" + chat_id, quote)
        tree = open_tree(self.agent_db)
        try:
            tree.upsert(self.photo_source, "2026-12-11T09:00:00+09:00")
            tree.record_decision(Event(chat_id, "2026-12-11T09:00:00+09:00", "chat_message"), Decision(
                chat_id, "ask", "appointment_found", gate="chat", citations=[cite], verified=True,
                card=Card("일정 확인 요청: 합성 내과 외래 (2026-12-18 10:30)", "본문", "맞으면 보드에서 승인해 주십시오."),
                proposal=Proposal("2026-12-18", "10:30", "합성 내과 외래", cite),
                chat=ChatTurn(self.prefix(owner) + "-c-1", "phone")))
        finally:
            tree.close()
        return chat_id

    @needs_agent
    def test_a_chat_photo_proposal_is_answered_by_its_owner_and_leaves_no_trace_for_another_workspace(self):
        self.write_chat_proposal("owner")
        other = self.other_workspace()
        self.assertEqual(self.approve("chat-aa", token=other).status, 404)  # not even known to exist
        reply = json.loads(self.approve("chat-aa").body)
        self.assertEqual((reply["proposal"], reply["approval"]), ("approved", ""))
        self.assertEqual(self.approve("chat-aa", "reject").status, 409)
        self.assertEqual(self.approve("chat-aa", token=other).status, 404)  # answered, and still no oracle
        theirs = self.own("/agent/state", other)
        self.assertEqual(theirs.status, 200)
        self.assertEqual(json.loads(theirs.body)["decisions"], [])  # the tree is the shared demo tree; the decision log is not
        self.assertNotIn(self.prefix("owner").encode(), theirs.body)
        mine = self.own("/agent/state")
        self.assertNotIn(self.prefix("owner").encode(), mine.body)  # the prefix never leaves, wherever a chat turn appears
        rows = json.loads(mine.body)["decisions"]
        self.assertEqual([r["decision"]["chat"]["conversation_id"] for r in rows], ["c-1", "c-1"])
        self.assertEqual([r["decision"]["proposal"]["status"] for r in rows], ["pending", "approved"])

    @needs_agent
    def test_a_chat_photo_proposal_that_went_stale_is_superseded_for_its_owner_only(self):
        from .agent.tree import open_tree
        self.write_chat_proposal("owner")
        tree = open_tree(self.agent_db)
        try:  # the photo is read again and no longer holds the line
            tree.upsert(dataclasses.replace(self.photo_source, text="합성 방문 사본입니다.\n일정 없음\n"), "2026-12-11T09:30:00+09:00")
        finally:
            tree.close()
        other = self.other_workspace()
        reply = json.loads(self.approve("chat-aa").body)
        self.assertEqual((reply["approval"], reply["proposal"]), ("superseded", "pending"))
        mine = json.loads(self.own("/agent/state").body)["decisions"]
        self.assertEqual(len(mine), 3)  # the proposal, its superseded record and the code card
        self.assertTrue(any("합성 내과" in json.dumps(r, ensure_ascii=False) for r in mine))
        theirs = self.own("/agent/state", other)
        self.assertEqual(json.loads(theirs.body)["decisions"], [])
        self.assertNotIn("합성 내과".encode("utf-8"), theirs.body)
        self.assertEqual(self.approve("chat-aa", token=other).status, 404)

    @needs_agent
    def test_a_draft_that_went_stale_before_approval_answers_superseded(self):
        from .agent.tree import open_tree
        self.write_agent_tree()
        from .agent.model import Fact, Source
        tree = open_tree(self.agent_db)
        try:
            tree.upsert(Source(source_id="fhir:DocumentReference/prep-1", branch="hospital", title="합성 장정결 안내문", issuer="합성한빛병원",
                               text="합성 자료입니다.\n바뀐 안내문입니다.\n", recorded_day="2026-11-12",
                               identity=("fhir", "DocumentReference", "prep-1"), raw_format="fhir-r4", facts=()), "2026-11-12T09:00:00+09:00")
        finally:
            tree.close()
        response = self.approve("e04")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.body)["approval"], "superseded")
        self.assertEqual(self.outbox_lines(), [])
        self.assertEqual(self.approve("e04").status, 409)

    def test_the_agent_state_reader_needs_an_owner(self):
        from . import serve
        with self.assertRaises(TypeError):
            serve.agent_state(self.agent_db)

    def test_tracing_status_says_off_when_an_explicit_legacy_off_switch_wins(self):
        import os
        from . import serve
        with mock.patch.dict(os.environ, {"LANGCHAIN_TRACING_V2": "false"}):
            for name in ("LANGSMITH_TRACING", "LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS"):
                os.environ.pop(name, None)
            self.assertEqual(serve.configure_tracing(True), "LangSmith tracing: off")
            self.assertEqual(os.environ["LANGCHAIN_TRACING_V2"], "false")
            self.assertEqual(os.environ["LANGSMITH_TRACING"], "false")  # the environment agrees with the status line


if __name__ == "__main__":
    unittest.main()
