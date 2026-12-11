"""Deterministic domain rules over the health tree. No clinical interpretation.

Rules connect records: a screening episode (FIT -> colonoscopy -> pathology) with the official
2nd-stage deadline, medication or food versus recorded allergies, and documents that name a
medication the person takes. Every result cites a verbatim quote from each side.

Record status matters: refuted, entered-in-error, inactive or resolved allergy records are not matched; only
current prescriptions (active, on-hold) count as medications the person takes; a cancelled booking, or one after
the deadline, does not count as the colonoscopy being scheduled. The deadline's month and day come from the cited
rule sentence ("다음 연도 1월말" -> 01-31 of the year after the FIT); a sentence that does not parse gives no deadline.

A genetic report is compared with the person's earlier genetic reports item by item (rsID): which items they lack and
which they record with another genotype. What a genotype means is never stated.
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from .lexicon import PARTICLES
from .model import Citation, Episode, Fact, Match, Source, Tree
from .sources._common import code_allergen_ids

RULE_KEY = "rule.colorectal_second_stage"
UNVERIFIED = "확인 필요"
NOT_AN_ALLERGY_NOW = frozenset({"inactive", "resolved", "refuted", "entered-in-error"})
CURRENT_PRESCRIPTION = frozenset({"active", "on-hold"})
VERSIONED = re.compile(r"^(.+)@v(\d+)$")  # a retired version's id names the same document
_RULE_DEADLINE = re.compile(r"(다음|해당|당해|같은)\s*(?:연도|년도|해)\s*(\d{1,2})\s*월\s*(?:(말)|(\d{1,2})\s*일)")


def _facts(source: Source, key: str) -> list[Fact]:
    return [f for f in source.facts if f.key == key]


def _cite(source: Source, fact: Fact) -> Citation:
    return Citation(source.source_id, fact.quote.text)


def _iso(value: str) -> str:
    """Normalized ISO date, or "" when the value is not one (undated)."""
    try:
        return date.fromisoformat(value[:10]).isoformat() if len(value) >= 10 else ""
    except (ValueError, TypeError):
        return ""


def _day(s: Source, fact: Fact | None = None) -> str:
    return _iso((fact.day if fact is not None and fact.day else s.recorded_day) or "")


def _rule(sources: list[Source]) -> tuple[Source, Fact] | None:
    for s in sources:
        for f in _facts(s, RULE_KEY):
            if not f.value.startswith(UNVERIFIED) and not s.text.startswith(UNVERIFIED):
                return s, f
    return None


def rule_deadline(sentence: str, fit_day: str) -> str:
    """The deadline the rule sentence gives for a FIT on fit_day, or "" when the sentence does not say."""
    m = _RULE_DEADLINE.search(sentence)
    if m is None or not _iso(fit_day):
        return ""
    year, month = int(fit_day[:4]) + (1 if m.group(1) == "다음" else 0), int(m.group(2))
    if not 1 <= month <= 12:
        return ""
    last = calendar.monthrange(year, month)[1]
    day = last if m.group(3) else int(m.group(4))
    return date(year, month, day).isoformat() if 1 <= day <= last else ""


def screening_episodes(tree: Tree, today: str) -> list[Episode]:
    sources = tree.sources()
    order = {s.source_id: i for i, s in enumerate(sources)}
    rule = _rule(sources)
    episodes: list[Episode] = []
    for fit in sources:
        positive = [f for f in _facts(fit, "fit.result") if "양성" in f.value]
        if not positive:
            continue
        fit_day = _day(fit, positive[0])
        ids = [fit.source_id]
        stage = "fit_positive"
        deadline, citation = "", None
        if rule and fit_day:
            deadline = rule_deadline(rule[1].quote.text, fit_day)
            citation = _cite(*rule) if deadline else None

        def after_fit(s: Source, f: Fact) -> bool:
            d = _day(s, f)
            return bool(d) and bool(fit_day) and d >= fit_day

        def booked(s: Source, f: Fact) -> bool:  # a live booking on or before the deadline
            return (s.status != "cancelled" and "대장내시경" in f.value and after_fit(s, f)
                    and (not deadline or _day(s, f) <= deadline))

        cal = next((s for s in sources for f in _facts(s, "calendar.appointment") if booked(s, f)), None)
        if cal:
            ids.append(cal.source_id)
            stage = "scope_scheduled"
        scope = next((s for s in sources for f in _facts(s, "scope.finding") if after_fit(s, f)), None)
        if scope:
            ids.append(scope.source_id)
            stage = "scope_done"
            scope_day = next(_day(scope, f) for f in _facts(scope, "scope.finding") if after_fit(scope, f))
            for s in sources:
                for f in _facts(s, "path.conclusion"):
                    d = _day(s, f)
                    ok = d >= scope_day if d else order[s.source_id] > order[scope.source_id]
                    if ok and s.source_id not in ids:
                        ids.append(s.source_id)
                        stage = "closed"
                if stage == "closed":
                    break
        episodes.append(Episode(f"colorectal:{fit.source_id}", "colorectal_screening", stage, tuple(ids),
                                deadline, citation))
    return episodes


def deadline_due(episode: Episode, today: str, lead_days: int) -> bool:
    if episode.stage != "fit_positive" or not episode.deadline:
        return False
    due, now = _iso(episode.deadline), _iso(today)
    if not due or not now:
        return False
    days = (date.fromisoformat(due) - date.fromisoformat(now)).days
    return 0 <= days <= lead_days


def episode_cited(episode: Episode, cites: list[Citation]) -> bool:
    """The citations name this episode: its rule sentence or its first (FIT) record."""
    ids = {c.source_id for c in cites}
    return (episode.rule_citation is not None and episode.rule_citation in cites) or         bool(episode.source_ids and episode.source_ids[0] in ids)


def due_episode(episodes: list[Episode], cites: list[Citation], today: str, lead_days: int) -> Episode | None:
    """The first cited, open episode whose documented deadline is due today (deadline_due)."""
    return next((ep for ep in episodes if ep.stage != "closed" and episode_cited(ep, cites)
                 and deadline_due(ep, today, lead_days)), None)


def rule_backs(reason_code: str, cites: list[Citation], tree: Tree, today: str | None, lead_days: int) -> bool:
    """Whether the rule engine backs a rule-asserting reason code (model.RULE_BACKED_REASONS) for these citations.

    allergy_match / document_mentions_medication: some rule match of a cited source has both of its sides cited.
    deadline_near: a cited episode is due on `today`; without a date nothing is due. Other reasons assert no rule.
    """
    if reason_code in ("allergy_match", "document_mentions_medication"):
        find = allergy_matches if reason_code == "allergy_match" else document_medication_mentions
        return any(covers(m.left, cites) and covers(m.right, cites)
                   for sid in dict.fromkeys(c.source_id for c in cites) for m in find(tree, sid))
    if reason_code == "deadline_near":
        return bool(today) and due_episode(screening_episodes(tree, today), cites, today, lead_days) is not None
    return True


def base_id(source_id: str) -> str:
    """"<id>@v<n>" -> "<id>"; any other id unchanged."""
    m = VERSIONED.match(source_id)
    return m.group(1) if m else source_id


def told_before(tree: Tree, source_id: str) -> bool:
    """An earlier act/ask decision cited this document (any version of it): the person has heard about it."""
    base = base_id(source_id)
    return any(row["decision"].get("decision") in ("act", "ask")
               and any(base_id(str(c.get("source_id", ""))) == base for c in row["decision"].get("citations", []))
               for row in tree.decisions())


@dataclass(frozen=True)
class GeneticDiff:
    """A genetic report compared item by item (rsID) with the person's earlier genetic reports. No interpretation."""
    earlier: tuple[Source, ...] = ()
    new_items: tuple[Fact, ...] = ()                     # result lines whose rsID no earlier report has
    changed: tuple[tuple[Fact, Citation], ...] = ()      # same rsID, another genotype: this line, the earlier line


def genotype(line: str) -> str:
    """The genotype token of a `GENE rsID GENOTYPE …` line or fact value, or ""."""
    parts = line.split()
    return parts[2] if len(parts) > 2 else ""


def genetic_diff(tree: Tree, source_id: str) -> GeneticDiff:
    """Items of this genetic report that the earlier reports (other documents, not dated later) lack or record with
    another genotype. A report with no earlier one has nothing new to name."""
    src = tree.source(source_id)
    if src is None or src.branch != "genetics":
        return GeneticDiff()
    day = _iso(src.recorded_day)
    earlier = tuple(s for s in tree.sources() if s.branch == "genetics" and base_id(s.source_id) != base_id(source_id)
                    and not (day and _iso(s.recorded_day) and _iso(s.recorded_day) > day))
    if not earlier:
        return GeneticDiff()
    seen: dict[str, list[tuple[Source, Fact]]] = {}
    for s in earlier:
        for f in _facts(s, "dna.genotype"):
            seen.setdefault(f.code, []).append((s, f))
    new, changed = [], []
    for f in _facts(src, "dna.genotype"):
        other = [(s, g) for s, g in seen.get(f.code, []) if genotype(g.value) != genotype(f.value)]
        if f.code not in seen:
            new.append(f)
        elif other:
            changed.append((f, _cite(*other[0])))
    return GeneticDiff(earlier, tuple(new), tuple(changed))


def covers(side: Citation, cites: list[Citation]) -> bool:
    """A citation of the same source whose quote lies inside the rule-matched quote, or contains it.

    Models often quote part of a matched line; that still points at the fact the rule linked. A quote from another
    line of the same document does not. Verbatim-ness is checked separately by the verifier.
    """
    return any(c.source_id == side.source_id and c.quote and (c.quote in side.quote or side.quote in c.quote)
               for c in cites)


# Code dictionary (R98), no K source: the hydrate and salt suffixes a printed drug name carries after its active substance
# (아목시실린수화물, 아목시실린나트륨, 암로디핀베실산염). One of them, the longest that fits, is taken off a name before two
# names are compared, and only when at least two syllables stay, so a bare 칼슘 or 나트륨 never matches everything.
SALT_SUFFIXES = tuple(sorted((
    "수화물", "일수화물", "이수화물", "삼수화물",
    "염산염", "황산염", "인산염", "질산염", "베실산염", "말레산염", "메실산염", "푸마르산염", "타르타르산염", "시트르산염", "숙신산염",
    "아세트산염", "브롬화수소산염",
    "나트륨", "칼륨", "칼슘"), key=len, reverse=True))


# A base that is only an anion names no drug by itself: 염화나트륨 and 염화칼륨 are two substances, so a salt suffix after one
# of these is part of the name and is never stripped (a base like 아목시실린 is a drug; 인산, 염화 are not).
ANION_BASES = frozenset({"염화", "탄산", "탄산수소", "인산", "인산수소", "황산", "질산", "구연산", "아세트산", "젖산", "글루콘산",
                         "수산화", "산화", "브롬화", "요오드화", "불화"})


def _substance(name: str) -> str:
    """A substance name as compared: NFKC, no spacing, one trailing particle taken off (아스피린을 -> 아스피린), then one
    salt or hydrate suffix (SALT_SUFFIXES) taken off."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", name))
    for particle in PARTICLES:
        if text.endswith(particle) and len(text) - len(particle) >= 2:
            text = text[: -len(particle)]
            break
    for suffix in SALT_SUFFIXES:
        if text.endswith(suffix) and len(text) - len(suffix) >= 2 and text[: -len(suffix)] not in ANION_BASES:
            return text[: -len(suffix)]
    return text


def same_substance(a: str, b: str) -> bool:
    """Two printed substance names are the same substance when they are equal as _substance reads them. No code table:
    ATC files one substance under several codes (aspirin is B01AC06 and N02BA01), so the name is the identity."""
    return bool(_substance(a)) and _substance(a) == _substance(b)


def allergy_matches(tree: Tree, source_id: str) -> list[Match]:
    src = tree.source(source_id)
    if src is None:
        return []
    allergies = [(a, f) for a in tree.sources("allergy") if a.source_id != source_id
                 and a.status not in NOT_AN_ALLERGY_NOW for f in _facts(a, "allergy.substance")]
    out: list[Match] = []
    for f in _facts(src, "med.ingredient"):
        code = f.code[4:] if f.code.startswith("ATC:") else ""
        for a, af in allergies:
            if code and af.code.startswith("ATC:") and af.code[4:] and code.startswith(af.code[4:]):
                out.append(Match("medication_allergy", _cite(src, f), _cite(a, af),
                                 f"ATC {code} ⊂ {af.code[4:]}"))
            elif not code_allergen_ids(af.code) and same_substance(af.value, f.value):   # a medication allergy, whatever its ATC code
                out.append(Match("medication_allergy", _cite(src, f), _cite(a, af), f"성분명 일치: {af.value}"))
    # A declared (함유) allergen and a cross-contact (혼입) allergen are matched apart; one allergen is declared or may-contain
    # on a label, declared first. One match per allergen and kind: the first line leads, the other lines that name it follow.
    declared = {i for f in _facts(src, "food.allergen") for i in code_allergen_ids(f.code)}
    for key, kind, tail in (("food.allergen", "food_allergy", ""), ("food.may_contain", "food_may_contain", " (혼입 표시)")):
        for a, af in allergies:
            groups: dict[tuple[str, ...], list[Citation]] = {}
            for f in _facts(src, key):
                common = tuple(i for i in code_allergen_ids(f.code) if i in code_allergen_ids(af.code)
                               and (key == "food.allergen" or i not in declared))
                if common:
                    lines = groups.setdefault(common, [])
                    if _cite(src, f) not in lines:
                        lines.append(_cite(src, f))
            for common, lines in groups.items():
                out.append(Match(kind, lines[0], _cite(a, af), f"ALLERGEN {','.join(common)}{tail}", tuple(lines[1:])))
    return out


def document_medication_mentions(tree: Tree, source_id: str) -> list[Match]:
    src = tree.source(source_id)
    if src is None:
        return []
    out: list[Match] = []
    for f in _facts(src, "doc.mentions_medication"):
        if not f.code:
            continue
        for other in tree.sources("medication"):
            if other.source_id == source_id or other.status not in CURRENT_PRESCRIPTION:
                continue
            for mf in _facts(other, "med.ingredient"):
                if mf.code == f.code:
                    out.append(Match("document_mentions_medication", _cite(src, f), _cite(other, mf),
                                     f"{f.code} 문서 언급 = 복용 목록"))
    return out


def _link_once(tree: Tree, src: str, rel: str, dst: str, evidence: dict) -> None:
    for n in tree.neighbors(src):
        if n["direction"] == "out" and n["rel"] == rel and n["node"] == dst \
                and n["evidence"].get("basis") == evidence.get("basis"):
            return
    tree.link(src, rel, dst, evidence)


def record_links(tree: Tree, episodes: list[Episode], matches: list[Match]) -> None:
    for ep in episodes:
        nodes = [f"source:{sid}" for sid in ep.source_ids]
        for a, b in zip(nodes, nodes[1:]):
            _link_once(tree, a, "PRECEDES", b, {"episode": ep.episode_id})
        for n in nodes:
            _link_once(tree, n, "PART_OF", f"episode:{ep.episode_id}", {"stage": ep.stage})
    rels = {"medication_allergy": "MATCHES_ALLERGY", "food_allergy": "MATCHES_ALLERGY", "food_may_contain": "MATCHES_ALLERGY",
            "document_mentions_medication": "MENTIONS_MEDICATION"}
    for m in matches:
        ev = {"kind": m.kind, "basis": m.basis,
              "left": {"source_id": m.left.source_id, "quote": m.left.quote},
              "right": {"source_id": m.right.source_id, "quote": m.right.quote}}
        _link_once(tree, f"source:{m.left.source_id}", rels[m.kind], f"source:{m.right.source_id}", ev)
