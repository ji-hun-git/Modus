"""Visit-prep note: which appointments are near, what code always puts in the note, and how the note is rendered.

Code finds the appointments (a calendar fact of a source that is not cancelled, from today up to `prep_days` ahead),
builds the schedule item and one `check` item per recorded prescription (status active/on-hold, with its issue day)
and per allergy that still counts, and renders the card and the Kakao memo. The note says "기록된 처방", never "현재
복용약": a prescription record is not what the person takes now. One note per visit: its fingerprint is
`visit_prep` + the day, the time and who the visit is with (not the file), so a booking that moves gets a new note, a
calendar twin of a proposal already noted gets none, and a cancelled one gets none. Nothing here interprets a record or advises.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

from .cards import MODEL_MARK, QUESTION, CardRenderer
from .lexicon import GLASSES_BANNED
from .model import AnswerItem, Card, Citation, Decision, Fact, NoteItem, Profile, Source, Tree
from .rules import CURRENT_PRESCRIPTION, NOT_AN_ALLERGY_NOW, document_medication_mentions, \
    screening_episodes
from .sources._common import instruction_lines, lines_with_offsets
from .verify import _on_instruction_line, ask_problems, fingerprint, item_problems, without_contacts
from .windows import date_mismatches

MAX_MODEL_ITEMS = 12
PROPOSAL_PREFIX = "agent-proposal:"
MAX_ANSWER_ITEMS = 6
OUT_OF_SCOPE = ("genetics", "device")  # never cited in a prep note
NOT_RELATED = ("calendar", "medication", "allergy", "device", "genetics")
SECTIONS = (("schedule", "일정"), ("bring", "챙길 것"), ("ask_doctor", "의사에게 물을 것"), ("check", "확인할 기록"))
_MOMENT_LINE = re.compile(r"^일시: .+$", re.MULTILINE)
_PARTY_LINE = re.compile(r"^(?:주최|장소): (.+)$", re.MULTILINE)
_CLOCK = re.compile(r"(?<!\d)(?:[01]\d|2[0-3]):[0-5]\d(?!\d)")
_TRAILING = re.compile(r"\s*\(([^()]*)\)\s*$")


@dataclass(frozen=True)
class Appointment:
    source_id: str
    quote: str       # the line that prints the moment ("일시: ..." when the source has one), so a move changes it
    day: str
    time: str
    title: str
    issuer: str
    where: str = ""  # who the visit is with, spacing removed: the issuer, or for a proposal the issuer of its document
    parties: tuple[str, ...] = ()  # who it names, spacing removed: organizer, location, summary, issuer (a proposal: its document's issuer)
    summary: str = ""  # the booking's own title as printed, parenthesis and all


def _squash(text: str) -> str:
    return "".join(text.split())


def _title(value: str, issuer: str) -> str:
    """"대장내시경 예약 (합성달빛소화기내과)" -> "대장내시경 예약" when the parenthesis only repeats the issuer."""
    m = _TRAILING.search(value)
    if m and issuer and _squash(m.group(1)) == _squash(issuer):
        return value[:m.start()].strip()
    return value.strip()


def _visit_with(source: Source, tree: Tree) -> str:
    """The issuer a visit is with, spacing removed. A proposal's own issuer is the person's confirmation, so it is the
    issuer of the document it was found in (when that is still stored)."""
    if source.raw_format == "agent-proposal":
        origin = tree.source(source.identity[1]) if len(source.identity) > 1 else None
        return _squash(origin.issuer) if origin is not None else ""
    return _squash(source.issuer)


def _appointment(source: Source, fact: Fact, tree: Tree) -> Appointment | None:
    day = fact.day or source.recorded_day
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        return None
    moment = _MOMENT_LINE.search(source.text)
    time = next(iter(_CLOCK.findall(fact.quote.text)), "") or (next(iter(_CLOCK.findall(moment.group(0))), "")
                                                              if moment else "")
    if not time and source.raw_format == "agent-proposal" and len(source.identity) > 3:
        time = source.identity[3]  # a confirmed proposal keeps its moment in its identity
    where = _visit_with(source, tree)
    parties = tuple(dict.fromkeys(p for p in (where, _squash(source.issuer), *(_squash(m) for m in _PARTY_LINE.findall(source.text)))
                                  if p))
    return Appointment(source.source_id, moment.group(0) if moment else fact.quote.text, day, time,
                       _title(fact.value, source.issuer), source.issuer, where, parties, fact.value)


def current_bookings(tree: Tree, from_day: str = "") -> list[Appointment]:
    """The person's current bookings: the appointment of every calendar source that is not cancelled (latest version), on or
    after `from_day`. The one list the visit-prep note and the instruction windows both read."""
    out: list[Appointment] = []
    for s in tree.sources("calendar"):
        if s.status == "cancelled":
            continue
        for f in s.facts:
            if f.key == "calendar.appointment":
                if (a := _appointment(s, f, tree)) is not None and a.day >= from_day:
                    out.append(a)
                break
    return out


def upcoming_appointments(tree: Tree, today: str, prep_days: int) -> list[Appointment]:
    """Bookings of calendar sources that are not cancelled, from today up to today + prep_days (both included). Bookings
    for the same day and time are one visit: the calendar source stands in for an agent-proposal one."""
    last = (date.fromisoformat(today) + timedelta(days=prep_days)).isoformat()
    out: list[Appointment] = []
    for a in current_bookings(tree, today):
        if a.day <= last:
            twin = next((i for i, o in enumerate(out) if _twins(o, a)), None)
            if twin is None:
                out.append(a)
            elif out[twin].source_id.startswith(PROPOSAL_PREFIX):
                out[twin] = a  # the calendar booking stands in for the proposal
    return out


def _twins(x: Appointment, y: Appointment) -> bool:
    """One agent-proposal booking and one calendar booking of the same visit: the same day, the same (printed) time and,
    when both carry one, the same issuer. Two calendar bookings, two proposals or untimed entries are never merged."""
    proposals = (x.source_id.startswith(PROPOSAL_PREFIX), y.source_id.startswith(PROPOSAL_PREFIX))
    return (proposals.count(True) == 1 and x.day == y.day and bool(x.time) and x.time == y.time
            and (not x.where or not y.where or x.where == y.where))


def appointment_day(tree: Tree, d: Decision) -> str:
    """The day of the booking a visit-prep decision is about (its first citation), or "" when it is not found."""
    source = tree.source(d.citations[0].source_id) if d.citations else None
    return next((a.day for f in source.facts if f.key == "calendar.appointment"
                 and (a := _appointment(source, f, tree)) is not None), "") if source is not None else ""


def source_fingerprint(a: Appointment) -> str:
    """The fingerprint older rows were marked with: the appointment's source id and its quote."""
    return fingerprint(Decision(a.source_id, "act", "visit_prep", citations=[Citation(a.source_id, a.quote)]))


def prep_fingerprint(a: Appointment) -> str:
    """One note per visit: its day, time and who it is with, not the file it came from, so a calendar twin of a visit
    already noted issues no second note and a moved visit is a new one. An untimed visit also names its source."""
    key = f"visit_prep|{a.day}|{a.time}|{a.where}" + ("" if a.time else f"|{a.source_id}|{a.quote}")
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _fact_cite(source: Source, *keys: str) -> Citation | None:
    for key in keys:
        for f in source.facts:
            if f.key == key:
                return Citation(source.source_id, f.quote.text)
    return None


def code_items(tree: Tree, a: Appointment) -> list[NoteItem]:
    """The schedule item, a check item for each instruction sheet whose printed exam day is not this booking's, and every
    recorded prescription and allergy, written by code from the record lines."""
    source = tree.source(a.source_id)
    cites = [Citation(a.source_id, a.quote)]
    if source is not None and (line := _fact_cite(source, "calendar.appointment")) is not None and line not in cites:
        cites.append(line)  # the printed title, beside the line that prints the moment
    items = [NoteItem("schedule", tuple(cites), f"{a.title}, {a.day} {a.time}".strip(), "code")]
    for m in date_mismatches(tree):     # an instruction sheet that prints another day than this booking: both lines, side by side
        if m.booking.source_id == a.source_id:
            items.append(NoteItem("check", m.citations, m.text, "code"))
    for s in tree.sources("medication"):
        if s.status in CURRENT_PRESCRIPTION and (c := _fact_cite(s, "med.ingredient", "med.product")) is not None:
            name = next((f.value for f in s.facts if f.quote.text == c.quote and f.value), "") or s.title
            issued = f" (발행일 {s.recorded_day})" if s.recorded_day else ""
            items.append(NoteItem("check", (c,), f"기록된 처방: {name}{issued}", "code"))
    for s in tree.sources("allergy"):
        if s.status in NOT_AN_ALLERGY_NOW:
            continue
        for f in s.facts:
            if f.key == "allergy.substance":
                items.append(NoteItem("check", (Citation(s.source_id, f.quote.text),), f"알레르기 기록: {f.value}", "code"))
    return items


def related_sources(tree: Tree, a: Appointment, today: str) -> list[Source]:
    """Documents that plausibly belong to this visit: the same screening episode, the same issuer (spacing aside), or
    the document an agent-proposed appointment was found in. Records of medicines, allergies, devices and genetics are
    never "related documents": code adds the first two itself."""
    own = tree.source(a.source_id)
    episode_ids = {sid for ep in screening_episodes(tree, today) if a.source_id in ep.source_ids
                   for sid in ep.source_ids}
    origin = own.identity[1] if own is not None and own.raw_format == "agent-proposal" and len(own.identity) > 1 else ""
    issuer = _squash(a.issuer)
    return [s for s in tree.sources() if s.branch not in NOT_RELATED and s.source_id != a.source_id
            and (s.source_id in episode_ids or (issuer and _squash(s.issuer) == issuer)
                 or (origin and s.source_id == origin))]


def as_of(tree: Tree) -> str:
    """The most recent recorded day among the documents that are not calendar entries."""
    return max((s.recorded_day for s in tree.sources() if s.branch != "calendar" and s.recorded_day), default="")


def _md(day: str) -> str:
    return f"{int(day[5:7])}/{int(day[8:10])}"


def _where(cards: CardRenderer, cites: tuple[Citation, ...]) -> str:
    return " / ".join(f"{cards.where(c.source_id)} '{c.quote}'" for c in cites)


def render_note(a: Appointment, items: list[NoteItem], as_of_day: str, cards: CardRenderer) -> Card:
    """Title, the four sections and the next step, all by code; each item shows the record line it rests on, and a
    sentence the model wrote is marked as the agent's."""
    lines = [f"기록 기준: 가장 최근 자료의 기록일 {as_of_day}"]
    for section, header in SECTIONS:
        lines.append(header)
        lines += [f"· {i.text}{MODEL_MARK if i.origin == 'model' else ''} — 근거: {_where(cards, i.citations)}"
                  for i in items if i.section == section]
    asks = sum(1 for i in items if i.section == "ask_doctor")
    step = f"진료 때 물을 질문 {asks}개를 챙겨 가세요." if asks else "노트의 기록을 진료 전에 확인해 보세요."
    shown = without_contacts(a.title)  # a link or phone number is not shown; nothing left: no separator (minor 9)
    return Card(f"진료 준비 노트: {shown} ({_md(a.day)})" if shown else f"진료 준비 노트 ({_md(a.day)})", "\n".join(lines), step)


def note_memo(a: Appointment, items: list[NoteItem]) -> str:
    n = {s: sum(1 for i in items if i.section == s) for s, _ in SECTIONS}
    shown = without_contacts(a.title)
    return (f"진료 준비 노트: {shown} {_md(a.day)}" if shown else f"진료 준비 노트 {_md(a.day)}") + (
        f". 일정 {n['schedule']} · 챙길 것 {n['bring']} · 질문 {n['ask_doctor']} · 확인 {n['check']}. 자세한 내용은 앱에서.")


def prep_decision(event_id: str, a: Appointment, items: list[NoteItem], card: Card, profile: Profile) -> Decision:
    cites = list(dict.fromkeys([Citation(a.source_id, a.quote), *(c for i in items for c in i.citations)]))
    kakao = profile.channel == "kakao"
    return Decision(event_id, "act", "visit_prep", gate="agent", citations=cites, card=card,
                    kakao_draft=note_memo(a, items) if kakao else "", approval="pending" if kakao else "",
                    note=tuple(items))


def template_note(tree: Tree, a: Appointment, ctx: dict) -> list[NoteItem]:
    """The code items, a question draft for each document of this visit that names a medicine on record, and the
    screening deadline when one is due. The template cannot judge which documents matter."""
    items = code_items(tree, a)
    seen = set()
    for s in ctx.get("related", []):
        for m in document_medication_mentions(tree, s.source_id):
            if (m.left, m.right) not in seen:
                seen.add((m.left, m.right))
                text = QUESTION["document_mentions_medication"].format(left=f"('{m.left.quote}')",
                                                                       right=f"('{m.right.quote}')")
                items.append(NoteItem("ask_doctor", (m.left, m.right), text, "code"))
    cards = CardRenderer(tree)
    for ep in ctx.get("episodes", []):
        if ep.stage == "closed" or ep.rule_citation is None:
            continue
        fit = tree.source(ep.source_ids[0])
        positive = [f for f in (fit.facts if fit is not None else ()) if f.key == "fit.result" and "양성" in f.value]
        cites = ([Citation(fit.source_id, positive[0].quote.text)] if fit is not None and positive else []) \
            + [ep.rule_citation]
        if cards.deadline_values(cites, ctx):  # empty unless this episode's deadline is due today
            items.append(NoteItem("schedule", tuple(cites), f"대장검진 2단계 기한: {ep.deadline}", "code"))
            break
    return items


def code_only_note(event_id: str, tree: Tree, profile: Profile, cards: CardRenderer, ctx: dict) -> Decision:
    """The whole note written by code from the prep context (the template runner)."""
    a = ctx["appointment"]
    items = template_note(tree, a, ctx)
    return prep_decision(event_id, a, items, render_note(a, items, ctx["as_of"], cards), profile)


def numbered_lines(source: Source) -> tuple[list[dict], int]:
    """The non-empty lines of a source as {"n": 1-based line number, "line": verbatim}, instruction lines left out.
    Returns the lines and how many instruction lines were removed. Numbers are the lines of the canonical text."""
    hidden = {n for n, _, _ in instruction_lines(source.text)}
    out = [{"n": n, "line": line} for n, (_, _, line) in enumerate(lines_with_offsets(source.text), 1)
           if line.strip() and n not in hidden]
    return out, len(hidden)


def citable_hits(tree, query: str, k: int) -> list:
    """Search hits (source id, fact) a model may use: no genetics or device source, no instruction-like line. `tree`
    is a Tree or the agent tools' read-only view of it."""
    out = []
    for sid, f in tree.search(query, k=20) if query.strip() else []:
        s = tree.source(sid)
        if s is None or s.branch in OUT_OF_SCOPE or _on_instruction_line(s.text, f.quote.text):
            continue
        out.append((sid, f))
    return out[:k]


def _citable(cites: list, tree: Tree) -> tuple[list[Citation], list[str]]:
    """The citations of a model item that are verbatim, in scope and not on an instruction line, and the problem
    code of each one that is not."""
    good: list[Citation] = []
    problems: list[str] = []
    for c in cites:
        source = tree.source(str(c.get("source_id", ""))) if isinstance(c, dict) else None
        quote = str(c.get("quote", "")) if isinstance(c, dict) else ""
        if source is None:
            problems.append("citation_unknown_source")
        elif source.branch in OUT_OF_SCOPE:
            problems.append("citation_out_of_scope")
        elif not quote.strip() or quote not in source.text:
            problems.append("citation_not_verbatim")
        elif _on_instruction_line(source.text, quote):
            problems.append("citation_on_instruction_line")
        else:
            good.append(Citation(source.source_id, quote))
    return good, problems


def check_note(raw: list[dict], tree: Tree, a: Appointment) -> tuple[list[NoteItem], list[str]]:
    """Code items first, then the model items that pass: a valid section, citations verbatim and not on an instruction
    line, no sentence problem (`item_problems`: the visible-text gate first, then words, results, numbers and moments
    held to the quotes), `ask_doctor` as a question that neither instructs nor judges (`ask_problems`), `schedule`
    citing the appointment. A failing item is dropped with `item:<i>:<code>` for each reason. The caller holds the note
    when no model or code schedule item remains."""
    cards = CardRenderer(tree)
    kept: list[NoteItem] = []
    dropped: list[str] = []
    seen: set[tuple[str, str]] = set()
    sections = {s for s, _ in SECTIONS}
    for i, item in enumerate(raw):
        problems: list[str] = []
        section = item.get("section") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        cites = item.get("citations") if isinstance(item, dict) else None
        if i >= MAX_MODEL_ITEMS:
            problems.append("too_many_items")
        if section not in sections:
            problems.append("bad_section")
        if not isinstance(text, str) or not text.strip():
            problems.append("empty_text")
        if not isinstance(cites, list) or not cites:
            problems.append("no_citation")
        if problems:
            dropped += [f"item:{i}:{p}" for p in problems]
            continue
        good, problems = _citable(cites, tree)
        text = text.strip()
        if not problems:
            quotes = [c.quote for c in good]
            problems += item_problems(text, quotes, labels=[cards.where(c.source_id) for c in good])
            if section == "ask_doctor" and "invisible_characters" not in problems:
                problems += ask_problems(text, quotes)
            if section == "schedule" and not any(c.source_id == a.source_id for c in good):
                problems.append("schedule_not_appointment")
        if problems:
            dropped += [f"item:{i}:{p}" for p in dict.fromkeys(problems)]
        elif (section, text) in seen:
            dropped.append(f"item:{i}:duplicate")
        else:
            seen.add((section, text))
            kept.append(NoteItem(section, tuple(good), text, "model"))
    return code_items(tree, a) + kept, dropped


def check_answer(raw: list[dict], tree: Tree, origin: str = "model") -> tuple[list[AnswerItem], list[str]]:
    """The chat-answer items that pass: every citation verbatim, in scope (never genetics or a device) and not on an
    instruction line, no duplicate, at most 6 items, and for a sentence the model wrote, none of the problems of
    `item_problems` and none of the glasses-banned words. Code's own sentences (`origin` "code", the template's) are
    never put through the model-text checks (R74). A failing item is dropped with `item:<i>:<code>` for each reason."""
    cards = CardRenderer(tree)
    if not isinstance(raw, list):
        return [], ["answer_not_a_list"]
    kept: list[AnswerItem] = []
    dropped: list[str] = []
    seen: set[tuple[str, tuple[Citation, ...]]] = set()
    for i, item in enumerate(raw):
        text = item.get("text") if isinstance(item, dict) else None
        cites = item.get("citations") if isinstance(item, dict) else None
        problems: list[str] = []
        if i >= MAX_ANSWER_ITEMS:
            problems.append("too_many_items")
        if not isinstance(text, str) or not text.strip():
            problems.append("empty_text")
        if not isinstance(cites, list) or not cites:
            problems.append("no_citation")
        if problems:
            dropped += [f"item:{i}:{p}" for p in problems]
            continue
        good, problems = _citable(cites, tree)
        text = text.strip()
        if not problems and origin == "model":
            problems += item_problems(text, [c.quote for c in good], labels=[cards.where(c.source_id) for c in good])
            shown = unicodedata.normalize("NFKC", text)
            problems += [f"banned_phrase:{w}" for w in GLASSES_BANNED
                         if w in shown and f"banned_phrase:{w}" not in problems]
        if problems:
            dropped += [f"item:{i}:{p}" for p in dict.fromkeys(problems)]
        elif (text, tuple(good)) in seen:  # the same sentence on the same lines; one sentence may rest on different lines
            dropped.append(f"item:{i}:duplicate")
        else:
            seen.add((text, tuple(good)))
            kept.append(AnswerItem(tuple(good), text, "code" if origin == "code" else "model"))
    return kept, dropped
