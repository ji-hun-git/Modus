"""Tests for the SQLite health tree. Sources are built inline; no fixtures or parsers."""
from __future__ import annotations

import dataclasses

import pytest

from korea.agent.model import Card, Citation, Decision, Event, Fact, Quote, Source
from korea.agent.tree import open_tree


def make_source(source_id="fhir:Observation/fit-702", text="합성병원 FIT 결과: 양성\n검사일 2026-11-20", status="final",
                identity=("fit-702",), branch="hospital", recorded_day="2026-11-20", quote="양성", key="fit.result"):
    start = text.index(quote)
    fact = Fact(key=key, kind="result", value=quote, quote=Quote(start, start + len(quote), text[start:start + len(quote)]),
                code="EDI:D0319", day=recorded_day)
    return Source(source_id=source_id, branch=branch, title="합성 FIT 결과", issuer="합성병원", text=text,
                  recorded_day=recorded_day, identity=identity, status=status, facts=(fact,), raw_format="fhir-r4")


@pytest.fixture
def tree():
    t = open_tree(":memory:")
    yield t
    t.close()


def test_same_text_is_duplicate(tree):
    first = tree.upsert(make_source(), "2026-12-05T09:00:00+09:00")
    second = tree.upsert(make_source(), "2026-12-06T09:00:00+09:00")
    assert first.state == "new"
    assert second.state == "duplicate"
    assert second.prior_source_id == "fhir:Observation/fit-702"
    assert len(tree.sources()) == 1


def test_same_text_with_crlf_is_duplicate(tree):
    lf = make_source(text="합성병원 FIT 결과: 양성\n검사일 2026-11-20")
    crlf = make_source(text="합성병원 FIT 결과: 양성\r\n검사일 2026-11-20")
    tree.upsert(lf, "2026-12-05T09:00:00+09:00")
    assert tree.upsert(crlf, "2026-12-05T10:00:00+09:00").state == "duplicate"


def test_same_identity_new_text_is_revision(tree):
    tree.upsert(make_source(), "2026-12-05T09:00:00+09:00")
    res = tree.upsert(make_source(text="합성병원 FIT 결과: 양성 (재기재)\n검사일 2026-11-20"), "2026-12-06T09:00:00+09:00")
    assert res.state == "revision"
    assert res.prior_source_id == "fhir:Observation/fit-702"
    assert "재기재" in tree.source("fhir:Observation/fit-702").text
    assert any(e["rel"] == "SUPERSEDES" for e in tree.graph()["edges"])
    # old version is kept and reachable
    older = [n for n in tree.neighbors("source:fhir:Observation/fit-702") if n["rel"] == "SUPERSEDES"]
    assert len(older) == 1 and older[0]["direction"] == "out"


def test_amended_status_supersedes(tree):
    tree.upsert(make_source(status="final"), "2026-12-05T09:00:00+09:00")
    res = tree.upsert(make_source(text="합성병원 FIT 결과: 음성 정정\n검사일 2026-11-20", status="amended", quote="음성"),
                      "2026-12-06T09:00:00+09:00")
    assert res.state == "supersedes"
    latest = tree.source("fhir:Observation/fit-702")
    assert latest.status == "amended"
    assert latest.facts[0].value == "음성"


def test_amended_with_no_prior_is_new(tree):
    res = tree.upsert(make_source(status="amended"), "2026-12-06T09:00:00+09:00")
    assert res.state == "new"
    assert res.prior_source_id == ""
    assert tree.source("fhir:Observation/fit-702").status == "amended"


def test_graph_has_person_source_fact_edges(tree):
    tree.upsert(make_source(), "2026-12-05T09:00:00+09:00")
    g = tree.graph()
    ids = {n["id"] for n in g["nodes"]}
    assert {"person:self", "source:fhir:Observation/fit-702", "fact:fhir:Observation/fit-702#fit.result#0"} <= ids
    edges = {(e["src"], e["rel"], e["dst"]) for e in g["edges"]}
    assert ("person:self", "HAS", "source:fhir:Observation/fit-702") in edges
    assert ("source:fhir:Observation/fit-702", "ASSERTS", "fact:fhir:Observation/fit-702#fit.result#0") in edges
    fact_node = next(n for n in g["nodes"] if n["id"].startswith("fact:"))
    assert fact_node["type"] == "fact" and fact_node["branch"] == "hospital"


def test_link_and_neighbors(tree):
    tree.upsert(make_source(), "2026-12-05T09:00:00+09:00")
    tree.link("episode:crc-1", "PART_OF", "source:fhir:Observation/fit-702", {"why": "fit"})
    ns = tree.neighbors("episode:crc-1")
    assert ns[0]["rel"] == "PART_OF" and ns[0]["node"] == "source:fhir:Observation/fit-702"
    assert ns[0]["evidence"] == {"why": "fit"}
    assert any(n["id"] == "episode:crc-1" for n in tree.graph()["nodes"])


def test_search_finds_quote_by_korean_word(tree):
    tree.upsert(make_source(text="합성병원 대장내시경 소견: 용종 2개 확인\n검사일 2026-11-20", quote="용종 2개", key="scope.finding"),
                "2026-12-05T09:00:00+09:00")
    hits = tree.search("대장내시경")
    assert hits and hits[0][0] == "fhir:Observation/fit-702"
    assert hits[0][1].key == "scope.finding"
    assert tree.search("용종")[0][1].value == "용종 2개"
    assert tree.search("용종 2개")
    assert tree.search("용")  # LIKE fallback for short queries
    assert tree.search("없는말씀") == []


def test_notified_fingerprint_roundtrip(tree):
    assert tree.was_notified("fp1") is False
    tree.mark_notified("fp1", "e03")
    assert tree.was_notified("fp1") is True
    tree.mark_notified("fp1", "e04")  # idempotent
    assert tree.was_notified("fp2") is False


def test_two_clocks_kept(tree):
    tree.upsert(make_source(recorded_day="2026-11-20"), "2026-12-05T09:10:00+09:00")
    row = tree._db.execute("SELECT recorded_day, available_at FROM source").fetchone()
    assert row["recorded_day"] == "2026-11-20"
    assert row["available_at"] == "2026-12-05T09:10:00+09:00"
    assert tree.source("fhir:Observation/fit-702").recorded_day == "2026-11-20"


def test_sources_by_branch_and_roundtrip(tree):
    src = make_source()
    tree.upsert(src, "2026-12-05T09:00:00+09:00")
    tree.upsert(make_source(source_id="file:note#1", identity=("note",), branch="note", text="합성 메모 규칙", quote="규칙"),
                "2026-12-05T09:00:00+09:00")
    assert [s.source_id for s in tree.sources("note")] == ["file:note#1"]
    assert tree.source("fhir:Observation/fit-702") == src
    assert tree.source("missing") is None


def test_decisions_roundtrip(tree):
    ev = Event("e01", "2026-12-05T09:10:00+09:00", "source_arrived", {"a": 1})
    dec = Decision(event_id="e01", decision="act", reason_code="new_result",
                   citations=[Citation("s", "양성")], card=Card("제목", "본문", "다음"))
    tree.record_decision(ev, dec)
    tree.record_decision(Event("e02", "2026-12-05T10:00:00+09:00", "clock"), Decision("e02", "silent", "duplicate"))
    out = tree.decisions()
    assert [d["event_id"] for d in out] == ["e01", "e02"]
    assert out[0]["decision"]["card"]["title"] == "제목"
    assert out[0]["decision"]["citations"] == [{"source_id": "s", "quote": "양성"}]
    assert out[0]["type"] == "source_arrived" and out[0]["at"].startswith("2026-12-05")
    assert out[1]["decision"]["card"] is None


def test_retired_version_stays_readable_under_its_versioned_id(tree):
    tree.upsert(make_source(status="final"), "2026-12-05T09:00:00+09:00")
    res = tree.upsert(make_source(text="합성병원 FIT 결과: 음성 정정\n검사일 2026-11-20", status="amended", quote="음성"),
                      "2026-12-06T09:00:00+09:00")
    assert (res.state, res.prior_source_id, res.prior_version) == ("supersedes", "fhir:Observation/fit-702", 1)
    old = tree.source("fhir:Observation/fit-702@v1")
    assert old is not None and old.source_id == "fhir:Observation/fit-702@v1"
    assert "양성" in old.text and old.status == "final" and old.facts[0].value == "양성"
    assert "음성 정정" in tree.source("fhir:Observation/fit-702").text  # the current version only by its plain id
    assert tree.source("fhir:Observation/fit-702@v3") is None and tree.source("fhir:Observation/nope@v1") is None
    assert [s.source_id for s in tree.sources()] == ["fhir:Observation/fit-702"]  # listings stay latest-only
    node = {n["id"] for n in tree.graph()["nodes"]}
    assert "source:fhir:Observation/fit-702@v1" in node  # the UI resolves the same id


def test_only_a_retired_version_has_a_citable_versioned_id(tree):
    from korea.agent.verify import explain, verify
    tree.upsert(make_source(status="final"), "2026-12-05T09:00:00+09:00")
    tree.upsert(make_source(text="합성병원 FIT 결과: 음성 정정\n검사일 2026-11-20", status="amended", quote="음성"),
                "2026-12-06T09:00:00+09:00")
    once = make_source(source_id="file:once.txt#1", identity=("once",), text="합성 메모: 한 번만 온 기록 양성")
    tree.upsert(once, "2026-12-06T09:00:00+09:00")
    assert tree.source("fhir:Observation/fit-702@v2") is None  # the current version is cited by its plain id only
    assert tree.source("file:once.txt#1@v1") is None  # a never-revised document has no @v id
    assert tree.source("fhir:Observation/fit-702@v1") is not None

    def act(sid, quote):
        return Decision("e1", "act", "correction", citations=[Citation(sid, quote)], card=Card("제목", "본문", "다음"))
    for sid, quote in [("fhir:Observation/fit-702@v2", "FIT 결과: 음성 정정"), ("file:once.txt#1@v1", "한 번만 온 기록"),
                       ("fhir:Observation/fit-702@v7", "FIT 결과: 양성")]:
        d = act(sid, quote)
        assert f"unknown_source:{sid}" in explain(d, tree) and verify(d, tree).decision == "hold", sid
    assert verify(act("fhir:Observation/fit-702@v1", "FIT 결과: 양성"), tree).verified is True


def test_available_at_never_goes_backwards(tree):
    tree.upsert(make_source(), "2026-12-05T09:10:00+09:00")
    later_file_earlier_stamp = make_source(source_id="file:note.txt#1", identity=("note",), text="합성 메모: 양성 아님 기록")
    tree.upsert(later_file_earlier_stamp, "2026-11-01T09:00:00+09:00")  # an events file cannot backdate availability
    rows = {r["source_id"]: r["available_at"] for r in tree._db.execute("SELECT source_id, available_at FROM source")}
    assert rows["file:note.txt#1"] == "2026-12-05T09:10:00+09:00"
    third = make_source(source_id="file:n2.txt#1", identity=("n2",), text="합성 메모 둘: 양성 표시")
    tree.upsert(third, "2026-12-05T01:00:00+00:00")  # 10:00 KST: later instant in another offset wins as written
    assert tree._db.execute("SELECT available_at FROM source WHERE source_id='file:n2.txt#1'").fetchone()[0] == \
        "2026-12-05T01:00:00+00:00"

def test_an_older_version_arriving_late_is_a_duplicate_not_a_revision(tree):
    sid = "fhir:DiagnosticReport/path-1"
    original = make_source(source_id=sid, identity=("path-1",), status="final", quote="0.6 cm", key="path.conclusion",
                           text="합성병원 병리 결과: 용종 0.6 cm" + chr(10) + "검사일 2026-11-20")
    amended = make_source(source_id=sid, identity=("path-1",), status="amended", quote="0.8 cm", key="path.conclusion",
                          text="합성병원 병리 결과: 용종 0.8 cm" + chr(10) + "검사일 2026-11-20")
    assert tree.upsert(original, "2026-12-01T09:00:00+09:00").state == "new"
    assert tree.upsert(amended, "2026-12-01T10:00:00+09:00").state == "supersedes"
    late = tree.upsert(original, "2026-12-01T11:00:00+09:00")
    assert late.state == "duplicate"
    assert "0.8 cm" in tree.source(sid).text
    assert sum(e["rel"] == "SUPERSEDES" for e in tree.graph()["edges"]) == 1
    assert tree._latest_version(sid) == 2


def test_a_lower_status_with_new_text_never_replaces_an_amended_version(tree):
    tree.upsert(make_source(), "2026-12-05T09:00:00+09:00")
    tree.upsert(make_source(status="amended", text="합성병원 FIT 결과: 양성 (정정)" + chr(10) + "검사일 2026-11-20"),
                "2026-12-05T10:00:00+09:00")
    for status in ("registered", "preliminary", "final"):
        late = tree.upsert(make_source(status=status, text=f"합성병원 FIT 결과: 양성 ({status})" + chr(10) + "검사일 2026-11-20"),
                           "2026-12-05T11:00:00+09:00")
        assert (late.state, late.reason) == ("duplicate", "older_version")
    assert "(정정)" in tree.source("fhir:Observation/fit-702").text
    assert len(tree.sources()) == 1
