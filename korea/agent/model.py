"""Shared contract for the personal health agent. Plain data and interfaces, no I/O.

Every module in korea/agent builds on these types. Change them only with all callers.
Text quoted by a Fact or a Citation must appear verbatim in Source.text at [start, end).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from typing import Literal, Protocol

Branch = Literal["hospital", "checkup", "medication", "allergy", "genetics", "food", "device", "calendar", "note"]
DecisionKind = Literal["act", "silent", "hold", "ask"]
UpsertState = Literal["new", "duplicate", "revision", "supersedes"]
FactKind = Literal["result", "finding", "plan", "ingredient", "allergen", "appointment", "genotype",
                   "measurement", "instruction", "status", "medication", "condition", "deadline"]
ApprovalState = Literal["", "pending", "sending", "approved", "edited", "rejected", "send_unknown"]
Tier = Literal["", "interrupt", "digest"]
NoteSection = Literal["schedule", "bring", "ask_doctor", "check"]
QueryState = Literal["record_match", "may_contain", "label_interaction", "instruction_window", "agent_guess",
                     "instruction_suggests", "unreadable", "no_overlap_printed"]

# ---- reason-code vocabulary -------------------------------------------------------------------------
# What the agent may submit (submit_decision's reason_code enum), by decision kind. Card prose for act/ask is
# rendered by code (korea/agent/cards.py) from one of ACT_REASONS plus verified citations; the model writes none.
ACT_REASONS = ("allergy_match", "document_mentions_medication", "new_result", "correction", "deadline_near")
AGENT_SILENT_REASONS = ("on_track", "resolved", "irrelevant_branch", "already_notified")
AGENT_HOLD_REASONS = ("unverified_output",)
AGENT_REASONS = ACT_REASONS + AGENT_SILENT_REASONS + AGENT_HOLD_REASONS
# Agent-voted ask reasons: a link the agent found between documents, or an appointment it found in one. Both wait
# for a person; an appointment enters the tree only on an approval event. VOTED_REASONS are the ones sampled up to
# three times (split votes hold as split_vote).
ASK_REASONS = ("agent_link", "appointment_found")
VOTED_REASONS = ASK_REASONS
# Reasons only code writes (prep note, glasses/phone answers, the evening digest); the model cannot submit them.
CODE_REASONS = ("visit_prep", "query_answer", "chat_answer", "digest", "superseded")
# Act reasons that assert a rule relation. The verifier accepts one only when the rule engine (korea/agent/rules.py
# rule_backs) backs the cited pair: allergy_match by allergy_matches, document_mentions_medication by
# document_medication_mentions (current prescriptions only), deadline_near by a cited episode that is deadline_due
# today. Otherwise the decision is held unverified_output with verifier reason "reason_unsupported" and has no card.
RULE_BACKED_REASONS = ("allergy_match", "document_mentions_medication", "deadline_near")
# Decided in code without the model: gates (korea/agent/gates.py) and pipeline bookkeeping.
GATE_REASONS = ("first_import", "duplicate", "already_notified", "resolved", "irrelevant_branch", "on_track",
                "quiet_hours", "preference_off", "preference_changed")
# Holds a runner or the pipeline records when no checked decision exists (always verified=False):
#   unverified_output  the verifier refused the output (paraphrased/missing citation, banned wording, a rule-asserting
#                      reason the rule engine does not back: reason_unsupported, ...); recorded without card or draft,
#                      keeping only verbatim, citable citations
#   no_decision        the agent stopped (after one nudge) without calling submit_decision
#   agent_error        the model call or agent loop raised; the trace keeps only the exception type
#   load_error         a source file of the event could not be parsed; the trace keeps only the exception type
RUNNER_HOLD_REASONS = ("unverified_output", "no_decision", "agent_error", "load_error", "split_vote")
# Trace-only flags (never a reason code): instruction_line_present = an arriving document has a line that reads
# like an instruction to the reader; such lines cannot be cited (korea/agent/verify.py).
TRACE_FLAGS = ("instruction_line_present",)


def reason_fits(decision: str, reason_code: str) -> bool:
    """True when an agent-submitted reason code belongs to the submitted decision kind."""
    if decision == "act":
        return reason_code in ACT_REASONS
    if decision == "ask":  # a reason a rule backs is an act: the model cannot soften it into a question
        return reason_code in ASK_REASONS
    if decision == "silent":
        return reason_code in AGENT_SILENT_REASONS
    return decision == "hold" and reason_code in AGENT_HOLD_REASONS


def content_hash(text: str) -> str:
    """Hash of the canonical source text with line endings normalized."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Quote:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Fact:
    key: str                 # stable within a source, e.g. "fit.result", "med.ingredient"
    kind: FactKind
    value: str
    quote: Quote             # where the value is printed in Source.text
    code: str = ""           # "LOINC:2335-8", "EDI:D0319", "ATC:J01CA04", "KD:...", "rs762551", "ALLERGEN:peanut";
    #                          an allergen text naming several allergens joins their ids: "ALLERGEN:crab,shrimp" (갑각류(새우, 게))
    day: str = ""            # YYYY-MM-DD when the fact happened, if printed
    unit: str = ""


@dataclass(frozen=True)
class Source:
    source_id: str           # stable logical id: "fhir:Observation/fit-702", "file:food_label_snack.txt#1"
    branch: Branch
    title: str
    issuer: str
    text: str                # canonical text every quote refers to
    recorded_day: str        # YYYY-MM-DD the documented thing happened ("" if unknown)
    identity: tuple[str, ...]  # same identity + different text = revision; same identity + same text = duplicate
    status: str = "final"    # final | amended | corrected | cancelled | preliminary; prescriptions keep the FHIR
                             # MedicationRequest status, allergies their clinical status, or the verification status
                             # when it is refuted / entered-in-error
    facts: tuple[Fact, ...] = ()
    raw_format: str = ""     # fhir-r4 | nhis-csv | health-connect | dtc-text | mfds-json | food-text | ics | pdf-text
    synthetic: bool = True

    @property
    def content_hash(self) -> str:
        return content_hash(self.text)


@dataclass(frozen=True)
class Event:
    event_id: str
    at: str                  # ISO 8601 with offset, e.g. 2026-12-05T09:10:00+09:00
    type: str                # import_history | source_arrived | device_changes | calendar_changed
                             # | preference_changed | approval | clock
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Profile:
    name: str
    goals: tuple[str, ...]
    channel: Literal["kakao", "app"] = "app"
    quiet_hours: tuple[str, str] = ("22:00", "07:00")
    lead_days: int = 14              # remind this many days before a documented deadline
    notify_genetics: bool = False    # speak first about new genetic reports
    watch_goals: tuple[str, ...] = ()  # device data types the person asked to follow; empty = never speak about device data
    timezone: str = "Asia/Seoul"     # quiet hours are read on this wall clock, whatever offset an event carries
    prep_days: int = 3               # a visit-prep note is written this many days before an appointment
    digest_time: str = "20:00"       # the evening digest of digest-tier decisions
    max_interrupts_per_day: int = 3  # interrupt-tier cap per day; allergy_match is never counted or demoted


@dataclass(frozen=True)
class UpsertResult:
    state: UpsertState
    source_id: str
    prior_source_id: str = ""        # the source this one duplicates, revises or supersedes
    prior_version: int = 0           # its version number; a retired version stays readable as "<id>@v<n>"
    reason: str = ""                 # "older_version": a duplicate because a lower-status version arrived after an amended one


@dataclass(frozen=True)
class Citation:
    source_id: str                   # a stored source id; "<id>@v<n>" names an earlier version of that source
    quote: str                       # must appear verbatim in that source's text, never on an instruction-like line


@dataclass(frozen=True)
class Card:
    """Rendered by code from a reason code and verified citations (korea/agent/cards.py), never by a model."""
    title: str
    body: str                        # what the documents say, attributed; no advice
    next_step: str                   # a concrete, non-clinical next step (question draft, deadline, document to bring)


@dataclass(frozen=True)
class Proposal:
    """An appointment the agent found in a document; it enters the tree only when a person approves it."""
    day: str                         # YYYY-MM-DD
    time: str                        # HH:MM, "" if not printed
    title: str
    citation: Citation
    status: Literal["pending", "approved", "rejected"] = "pending"


@dataclass(frozen=True)
class NoteItem:
    """One line of a visit-prep note: model-written (origin "model") or added by code from the record."""
    section: NoteSection
    citations: tuple[Citation, ...]
    text: str
    origin: Literal["code", "model"]


@dataclass(frozen=True)
class QueryItem:
    """One line of a glasses/phone answer about a menu, label or document."""
    name: str
    line: int                        # 1-based line of the printed text
    state: QueryState
    citations: tuple[Citation, ...]
    basis: str
    next_step: str = ""
    origin: Literal["code", "model"] = "code"


@dataclass(frozen=True)
class DateMismatch:
    """An instruction sheet that prints one exam day while the person's own booking from the same issuer has another: the
    two days (YYYY-MM-DD) and the two verbatim lines (the sheet's moment line, the booking's moment line)."""
    sheet_day: str
    booking_day: str
    sheet: Citation
    booking: Citation

    @property
    def text(self) -> str:
        return f"안내문 날짜 {int(self.sheet_day[5:7])}/{int(self.sheet_day[8:10])}, 예약 {int(self.booking_day[5:7])}/{int(self.booking_day[8:10])}"

    @property
    def citations(self) -> tuple[Citation, Citation]:
        return (self.sheet, self.booking)


@dataclass(frozen=True)
class QueryAnswer:
    place: str
    place_type: str
    items: tuple[QueryItem, ...]
    hud: tuple[str, ...]             # glasses display lines
    excluded_instruction_lines: int = 0
    unreadable_lines: int = 0
    barcode_note: bool = False       # a barcode response's raw-material line was joined to an item's printed lines
    uncompared_allergies: tuple[str, ...] = ()   # recorded allergies (as written) that carry no code, so no line was compared with them
    date_mismatch: tuple[DateMismatch, ...] = ()   # instruction sheets whose printed exam day is not the day of the person's own booking
    unread_instruction_lines: int = 0            # instruction sentences naming a prep food or a time that code read into no clause


@dataclass(frozen=True)
class AnswerItem:
    """One cited sentence of a chat answer: model-written (origin "model") or written by code."""
    citations: tuple[Citation, ...]
    text: str
    origin: Literal["code", "model"]


@dataclass(frozen=True)
class ChatTurn:
    """The chat surface of a decision: which conversation and device, the glasses lines (empty on a phone) and the
    cited items of a text answer."""
    conversation_id: str
    device: Literal["phone", "glasses"]
    hud: tuple[str, ...] = ()
    answer: tuple[AnswerItem, ...] = ()


@dataclass
class Decision:
    event_id: str
    decision: DecisionKind
    reason_code: str                 # one of AGENT_REASONS, GATE_REASONS or RUNNER_HOLD_REASONS above
    gate: str = "agent"              # import | load | dedupe | branch | preference | episode | quiet_hours | clock |
                                     # notified | agent | verifier | approval
    citations: list[Citation] = field(default_factory=list)
    card: Card | None = None
    kakao_draft: str = ""
    verified: bool = False           # True only for an act/ask the verifier checked, with >=1 verbatim citation
    approval: ApprovalState = ""     # sending: written before the send, so a crash leaves a never-resend marker;
                                     # send_unknown: the send raised or its result was lost, delivery unknown; never resent
    trace_id: str = ""
    tier: Tier = ""
    proposal: Proposal | None = None
    note: tuple[NoteItem, ...] = ()
    query: QueryAnswer | None = None
    chat: ChatTurn | None = None
    source_ids: list[str] = field(default_factory=list)  # the stored sources this row decided (ids only), so a redelivery
                                                          # of one of them knows it was decided
    content_hashes: list[str] = field(default_factory=list)  # their text hashes, so a later version is a new decision
    visit_key: str = ""  # a visit-prep note: the visit it is for (prep.prep_fingerprint), so a stale approval is found
    memo_origin: Literal["code", "model", "person"] = "code"  # who wrote kakao_draft: only a model's memo meets the
                                                               # model-text gate in the verifier (R74); code's memo
                                                               # quotes records as written; a memo the person edited is
                                                               # theirs (R79) and is never blocked


@dataclass(frozen=True)
class Episode:
    """One screening case or medication course assembled from linked facts."""
    episode_id: str
    kind: Literal["colorectal_screening", "medication_course"]
    stage: str                       # fit_positive | scope_scheduled | scope_done | pathology_reported | closed
    source_ids: tuple[str, ...]
    deadline: str = ""               # YYYY-MM-DD from a cited rule, "" if none
    rule_citation: Citation | None = None


@dataclass(frozen=True)
class Match:
    """A rule-derived overlap between two records; both sides are cited."""
    kind: Literal["medication_allergy", "food_allergy", "food_may_contain", "document_mentions_medication"]
    left: Citation
    right: Citation
    basis: str                       # e.g. "ATC J01CA (페니실린계) ⊂ 알레르기 물질군 penicillins"


class Tree(Protocol):
    """Personal health tree over SQLite. Implemented in korea/agent/tree.py."""

    def upsert(self, source: Source, available_at: str) -> UpsertResult: ...
    def source(self, source_id: str) -> Source | None: ...  # "<id>@v<n>": a retired version (n < latest) only
    def sources(self, branch: Branch | None = None) -> list[Source]: ...
    def is_current(self, source_id: str) -> bool: ...  # the latest-arrived source of its identity (see tree.py)
    def graph(self) -> dict: ...                       # {"nodes": [...], "edges": [...]} for the UI
    def search(self, query: str, k: int = 5) -> list[tuple[str, Fact]]: ...
    def was_notified(self, fingerprint: str) -> bool: ...
    def mark_notified(self, fingerprint: str, decision_event: str) -> None: ...
    def record_decision(self, event: Event, decision: Decision) -> None: ...
    def transaction(self): ...                         # context manager: the writes inside commit together
    def decisions(self) -> list[dict]: ...
