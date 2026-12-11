"""SQLite health tree: sources with versions, facts with quote spans, typed edges, FTS5 search, decisions.

An older version never becomes current again: text this source (or its identity) already held is a duplicate, and so is a
final, preliminary or registered version that arrives after an amended, corrected or appended one.

Two clocks: Source.recorded_day (the day the document records) is stored apart from available_at (the processing
clock when the tree first held that version). Nothing here derives one from the other. available_at never goes
backwards: a version is stamped with max(the event's time, the latest available_at already stored), so an events
file cannot backdate availability. A retired version stays readable as "<source_id>@v<n>".
"""
from __future__ import annotations

import contextlib
import dataclasses
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .model import Decision, Event, Fact, Quote, Source, UpsertResult

PERSON = "person:self"
FIRST_STATUSES = ("registered", "preliminary", "final")  # a document's status before any change to it
CHANGED_STATUSES = ("amended", "corrected", "appended")
KST = timezone(timedelta(hours=9))
_VERSIONED = re.compile(r"^(.+)@v(\d+)$")


def _instant(stamp: str) -> datetime | None:
    try:
        t = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=KST)  # a naive stamp is read as KST

_SCHEMA = """
CREATE TABLE IF NOT EXISTS source(
    source_id TEXT NOT NULL, version INTEGER NOT NULL, branch TEXT NOT NULL, title TEXT NOT NULL,
    issuer TEXT NOT NULL, text TEXT NOT NULL, recorded_day TEXT NOT NULL, available_at TEXT NOT NULL,
    identity TEXT NOT NULL, status TEXT NOT NULL, raw_format TEXT NOT NULL, synthetic INTEGER NOT NULL,
    content_hash TEXT NOT NULL, PRIMARY KEY(source_id, version));
CREATE INDEX IF NOT EXISTS source_identity ON source(identity);
CREATE TABLE IF NOT EXISTS fact(
    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, version INTEGER NOT NULL, n INTEGER NOT NULL,
    key TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, code TEXT NOT NULL, day TEXT NOT NULL,
    unit TEXT NOT NULL, quote_start INTEGER NOT NULL, quote_end INTEGER NOT NULL, quote_text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS fact_source ON fact(source_id, version);
CREATE TABLE IF NOT EXISTS edge(
    id INTEGER PRIMARY KEY, src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS edge_src ON edge(src);
CREATE INDEX IF NOT EXISTS edge_dst ON edge(dst);
CREATE TABLE IF NOT EXISTS notified(fingerprint TEXT PRIMARY KEY, decision_event TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decision(
    id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, at TEXT NOT NULL, type TEXT NOT NULL, body TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS search_idx USING fts5(
    body, source_id UNINDEXED, fact_id UNINDEXED, tokenize='trigram');
"""


# s is a source row; true when a latest version of another source id with the same identity arrived after it
# (ordered by available_at, then rowid)
_SUPERSEDED = ("EXISTS (SELECT 1 FROM source t WHERE t.identity=s.identity AND t.source_id<>s.source_id"
               " AND t.version=(SELECT MAX(version) FROM source WHERE source_id=t.source_id)"
               " AND (t.available_at>s.available_at OR (t.available_at=s.available_at AND t.rowid>s.rowid)))")


def _fact_node(source_id: str, key: str, n: int, version: int | None = None) -> str:
    at = f"@v{version}" if version is not None else ""
    return f"fact:{source_id}{at}#{key}#{n}"


def _source_node(source_id: str, version: int | None = None) -> str:
    return f"source:{source_id}" + (f"@v{version}" if version is not None else "")


class SqliteTree:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self._db = sqlite3.connect(str(path))
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._depth = 0

    def close(self) -> None:
        self._db.close()

    @contextlib.contextmanager
    def _tx(self):
        """One transaction; nested uses join the outermost, which commits (or rolls back) them together."""
        if self._depth:
            yield
            return
        self._depth += 1
        try:
            with self._db:
                yield
        finally:
            self._depth -= 1

    def transaction(self):
        """Group several writes (a decision and its notified marks) so a crash leaves all of them or none."""
        return self._tx()

    # ---- sources -------------------------------------------------------------------------------
    def _monotonic(self, available_at: str) -> str:
        """The later of the given stamp and the latest stamp already stored (kept as originally written)."""
        best, best_t = available_at, _instant(available_at)
        for (stamp,) in self._db.execute("SELECT DISTINCT available_at FROM source"):
            t = _instant(stamp)
            if t is not None and (best_t is None or t > best_t):
                best, best_t = stamp, t
        return best

    def upsert(self, source: Source, available_at: str) -> UpsertResult:
        available_at = self._monotonic(available_at)
        ident = json.dumps(list(source.identity), ensure_ascii=False)
        prior = self._db.execute(
            "SELECT source_id, version, content_hash, status FROM source WHERE identity=? ORDER BY available_at DESC, rowid DESC LIMIT 1",
            (ident,)).fetchone()
        if prior is None:
            state, prior_id, version = "new", "", 1
            existing = self._db.execute("SELECT MAX(version) FROM source WHERE source_id=?", (source.source_id,)).fetchone()[0]
            if existing:  # same logical id arriving under a different identity: keep as a new version
                version = existing + 1
        elif prior["content_hash"] == source.content_hash:
            return UpsertResult("duplicate", prior["source_id"], prior["source_id"], prior["version"])
        else:
            seen = self._db.execute(  # the same text held earlier (a late or redelivered older version) never revises
                "SELECT source_id, version FROM source WHERE (source_id=? OR identity=?) AND content_hash=? "
                "ORDER BY version DESC, rowid DESC LIMIT 1", (source.source_id, ident, source.content_hash)).fetchone()
            if seen is not None:
                return UpsertResult("duplicate", seen["source_id"], seen["source_id"], seen["version"])
            if source.status in FIRST_STATUSES and prior["status"] in CHANGED_STATUSES:
                # an earlier-stage version of a document already amended: not stored, the amended one stays current
                return UpsertResult("duplicate", prior["source_id"], prior["source_id"], prior["version"], "older_version")
            state = "supersedes" if source.status in ("amended", "corrected") else "revision"
            prior_id = prior["source_id"]
            version = (self._db.execute("SELECT MAX(version) FROM source WHERE source_id=?",
                                        (source.source_id,)).fetchone()[0] or 0) + 1
        with self._tx():
            old_version = self._latest_version(source.source_id) if version > 1 else None
            if old_version is not None:
                self._retire(source.source_id, old_version)
            self._insert(source, version, available_at, ident)
            if state in ("revision", "supersedes"):
                if prior_id == source.source_id:
                    old = _source_node(prior_id, prior["version"])
                else:
                    old = _source_node(prior_id)
                self._add_edge(_source_node(source.source_id), "SUPERSEDES", old,
                               {"state": state, "available_at": available_at})
        return UpsertResult(state, source.source_id, prior_id, prior["version"] if prior is not None else 0)

    def _latest_version(self, source_id: str) -> int | None:
        return self._db.execute("SELECT MAX(version) FROM source WHERE source_id=?", (source_id,)).fetchone()[0]

    def _retire(self, source_id: str, version: int) -> None:
        """Rename the old version's own nodes to versioned ids; drop it from search."""
        new_src = _source_node(source_id, version)
        cur = _source_node(source_id)
        self._db.execute("UPDATE edge SET dst=? WHERE rel='HAS' AND dst=?", (new_src, cur))
        self._db.execute("UPDATE edge SET src=? WHERE rel IN ('ASSERTS','SUPERSEDES') AND src=?", (new_src, cur))
        for f in self._db.execute("SELECT key, n FROM fact WHERE source_id=? AND version=?", (source_id, version)):
            self._db.execute("UPDATE edge SET dst=? WHERE rel='ASSERTS' AND dst=?",
                             (_fact_node(source_id, f["key"], f["n"], version), _fact_node(source_id, f["key"], f["n"])))
        self._db.execute("DELETE FROM search_idx WHERE source_id=?", (source_id,))

    def _insert(self, s: Source, version: int, available_at: str, ident: str) -> None:
        self._db.execute(
            "INSERT INTO source VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (s.source_id, version, s.branch, s.title, s.issuer, s.text, s.recorded_day, available_at, ident,
             s.status, s.raw_format, int(s.synthetic), s.content_hash))
        node = _source_node(s.source_id)
        self._add_edge(PERSON, "HAS", node, {})
        self._db.execute("INSERT INTO search_idx(body, source_id, fact_id) VALUES(?,?,0)", (s.text, s.source_id))
        counts: dict[str, int] = {}
        for f in s.facts:
            n = counts.get(f.key, 0)
            counts[f.key] = n + 1
            cur = self._db.execute(
                "INSERT INTO fact(source_id, version, n, key, kind, value, code, day, unit, quote_start, quote_end, quote_text)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (s.source_id, version, n, f.key, f.kind, f.value, f.code, f.day, f.unit,
                 f.quote.start, f.quote.end, f.quote.text))
            self._add_edge(node, "ASSERTS", _fact_node(s.source_id, f.key, n),
                           {"start": f.quote.start, "end": f.quote.end, "quote": f.quote.text})
            self._db.execute("INSERT INTO search_idx(body, source_id, fact_id) VALUES(?,?,?)",
                             (f"{f.quote.text} {f.value}", s.source_id, cur.lastrowid))

    def _build(self, row: sqlite3.Row) -> Source:
        facts = tuple(
            Fact(key=f["key"], kind=f["kind"], value=f["value"], quote=Quote(f["quote_start"], f["quote_end"], f["quote_text"]),
                 code=f["code"], day=f["day"], unit=f["unit"])
            for f in self._db.execute("SELECT * FROM fact WHERE source_id=? AND version=? ORDER BY id",
                                      (row["source_id"], row["version"])))
        return Source(source_id=row["source_id"], branch=row["branch"], title=row["title"], issuer=row["issuer"],
                      text=row["text"], recorded_day=row["recorded_day"], identity=tuple(json.loads(row["identity"])),
                      status=row["status"], facts=facts, raw_format=row["raw_format"], synthetic=bool(row["synthetic"]))

    def _latest_rows(self, branch: str | None = None) -> list[sqlite3.Row]:
        # a calendar source that a source with the same identity arrived after is no longer current (a moved booking that
        # arrived as a new file); its own id still reads as a source, so old citations resolve
        sql = ("SELECT s.* FROM source s WHERE s.version=(SELECT MAX(version) FROM source WHERE source_id=s.source_id)"
               f" AND NOT (s.branch='calendar' AND {_SUPERSEDED})"
               + (" AND s.branch=?" if branch else "") + " ORDER BY s.rowid")
        return self._db.execute(sql, (branch,) if branch else ()).fetchall()

    def is_current(self, source_id: str) -> bool:
        """The plain id names the latest version of a source and no source with the same identity (under another id)
        arrived after it: among the current sources of one identity only the latest-arrived is current."""
        return self._db.execute(
            "SELECT 1 FROM source s WHERE s.source_id=? AND s.version=(SELECT MAX(version) FROM source WHERE source_id=s.source_id)"
            f" AND NOT {_SUPERSEDED}", (source_id,)).fetchone() is not None

    def source(self, source_id: str) -> Source | None:
        """The latest version of a source by its plain id, or with "<id>@v<n>" a retired version (n below the latest),
        returned under that same id. The current version has no @v id and a never-revised source has none at all."""
        row = self._db.execute("SELECT * FROM source WHERE source_id=? ORDER BY version DESC LIMIT 1", (source_id,)).fetchone()
        if row:
            return self._build(row)
        m = _VERSIONED.match(source_id)
        if m is None:
            return None
        base, version = m.group(1), int(m.group(2))
        latest = self._latest_version(base)
        if latest is None or version >= latest:
            return None
        row = self._db.execute("SELECT * FROM source WHERE source_id=? AND version=?", (base, version)).fetchone()
        return dataclasses.replace(self._build(row), source_id=source_id) if row else None

    def sources(self, branch: str | None = None) -> list[Source]:
        return [self._build(r) for r in self._latest_rows(branch)]

    # ---- graph ---------------------------------------------------------------------------------
    def _add_edge(self, src: str, rel: str, dst: str, evidence: dict) -> None:
        self._db.execute("INSERT INTO edge(src, rel, dst, evidence) VALUES(?,?,?,?)",
                         (src, rel, dst, json.dumps(evidence, ensure_ascii=False)))

    def link(self, src: str, rel: str, dst: str, evidence: dict) -> None:
        with self._tx():
            self._add_edge(src, rel, dst, evidence)

    def neighbors(self, node_id: str) -> list[dict]:
        out = []
        for e in self._db.execute("SELECT * FROM edge WHERE src=? ORDER BY id", (node_id,)):
            out.append({"rel": e["rel"], "direction": "out", "node": e["dst"], "evidence": json.loads(e["evidence"])})
        for e in self._db.execute("SELECT * FROM edge WHERE dst=? ORDER BY id", (node_id,)):
            out.append({"rel": e["rel"], "direction": "in", "node": e["src"], "evidence": json.loads(e["evidence"])})
        return out

    def graph(self) -> dict:
        nodes: dict[str, dict] = {PERSON: {"id": PERSON, "type": "person", "label": "나", "branch": ""}}
        for r in self._db.execute("SELECT * FROM source ORDER BY rowid"):
            latest = r["version"] == self._latest_version(r["source_id"])
            nid = _source_node(r["source_id"]) if latest else _source_node(r["source_id"], r["version"])
            nodes[nid] = {"id": nid, "type": "source", "label": r["title"], "branch": r["branch"]}
            for f in self._db.execute("SELECT * FROM fact WHERE source_id=? AND version=? ORDER BY id",
                                      (r["source_id"], r["version"])):
                fid = _fact_node(r["source_id"], f["key"], f["n"], None if latest else r["version"])
                nodes[fid] = {"id": fid, "type": "fact", "label": f["value"], "branch": r["branch"]}
        edges = []
        for e in self._db.execute("SELECT src, rel, dst FROM edge ORDER BY id"):
            edges.append({"src": e["src"], "rel": e["rel"], "dst": e["dst"]})
            for nid in (e["src"], e["dst"]):
                if nid not in nodes:
                    nodes[nid] = {"id": nid, "type": nid.split(":", 1)[0], "label": nid.split(":", 1)[-1], "branch": ""}
        return {"nodes": list(nodes.values()), "edges": edges}

    # ---- search --------------------------------------------------------------------------------
    def search(self, query: str, k: int = 5) -> list[tuple[str, Fact]]:
        q = query.strip()
        if not q:
            return []
        if len(q) >= 3:
            fts_q = '"' + q.replace('"', '""') + '"'
            rows = self._db.execute(
                "SELECT source_id, fact_id FROM search_idx WHERE search_idx MATCH ? ORDER BY rank", (fts_q,)).fetchall()
            candidates = [(r["source_id"], int(r["fact_id"])) for r in rows]
        else:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            candidates = [(r["source_id"], r["fact_id"]) for r in self._db.execute(
                "SELECT s.source_id AS source_id, f.id AS fact_id FROM fact f JOIN source s "
                "ON s.source_id=f.source_id AND s.version=f.version "
                "WHERE s.version=(SELECT MAX(version) FROM source WHERE source_id=s.source_id) "
                "AND (f.quote_text LIKE ? ESCAPE '\\' OR f.value LIKE ? ESCAPE '\\') ORDER BY f.id", (like, like))]
            candidates += [(r["source_id"], 0) for r in self._db.execute(
                "SELECT source_id FROM source s WHERE s.version=(SELECT MAX(version) FROM source WHERE source_id=s.source_id)"
                " AND text LIKE ? ESCAPE '\\' ORDER BY rowid", (like,))]
        results: list[tuple[str, Fact]] = []
        seen: set[int] = set()
        for source_id, fact_id in candidates:
            if fact_id == 0:  # source-text hit: map to the fact whose quote covers the hit, else the first fact
                fact_id = self._fact_for_text_hit(source_id, q)
                if fact_id is None:
                    continue
            if fact_id in seen:
                continue
            seen.add(fact_id)
            f = self._db.execute("SELECT * FROM fact WHERE id=?", (fact_id,)).fetchone()
            results.append((source_id, Fact(key=f["key"], kind=f["kind"], value=f["value"],
                                            quote=Quote(f["quote_start"], f["quote_end"], f["quote_text"]),
                                            code=f["code"], day=f["day"], unit=f["unit"])))
            if len(results) >= k:
                break
        return results

    def _fact_for_text_hit(self, source_id: str, q: str) -> int | None:
        row = self._db.execute("SELECT text, version FROM source WHERE source_id=? ORDER BY version DESC LIMIT 1",
                               (source_id,)).fetchone()
        facts = self._db.execute("SELECT id, quote_start, quote_end FROM fact WHERE source_id=? AND version=? ORDER BY id",
                                 (source_id, row["version"])).fetchall()
        if not facts:
            return None
        pos = row["text"].lower().find(q.lower())
        for f in facts:
            if pos >= 0 and f["quote_start"] <= pos < f["quote_end"]:
                return f["id"]
        return facts[0]["id"]

    # ---- notifications and decisions -----------------------------------------------------------
    def was_notified(self, fingerprint: str) -> bool:
        return self._db.execute("SELECT 1 FROM notified WHERE fingerprint=?", (fingerprint,)).fetchone() is not None

    def mark_notified(self, fingerprint: str, decision_event: str) -> None:
        with self._tx():
            self._db.execute("INSERT OR IGNORE INTO notified VALUES(?,?)", (fingerprint, decision_event))

    def record_decision(self, event: Event, decision: Decision) -> None:
        body = json.dumps(dataclasses.asdict(decision), ensure_ascii=False)
        with self._tx():
            self._db.execute("INSERT INTO decision(event_id, at, type, body) VALUES(?,?,?,?)",
                             (event.event_id, event.at, event.type, body))

    def decisions(self) -> list[dict]:
        return [{"event_id": r["event_id"], "at": r["at"], "type": r["type"], "decision": json.loads(r["body"])}
                for r in self._db.execute("SELECT * FROM decision ORDER BY id")]


def open_tree(path: str | Path) -> SqliteTree:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    return SqliteTree(path)
