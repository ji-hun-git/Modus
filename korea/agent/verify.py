"""Deterministic output verifier: the last code check before text is shown or sent.

Citations must appear verbatim in stored sources (an earlier version is cited as "<id>@v<n>") and never on a line
that reads like an instruction to the reader. The agent's own words must not advise, prohibit, permit, reassure,
score risk or diagnose: pattern rules (Korean stems and endings, English equivalents) run over a whitespace-free,
lower-cased copy, so spacing variants are caught. Text inside a verbatim cited quote is attributed to the source
and exempt; a hit is exempt only when it lies entirely inside such a quote. act/ask decisions must cite something
and carry a card, and a rule-asserting reason (model.RULE_BACKED_REASONS) must be backed by the rule engine
(reason_unsupported otherwise). Only an act/ask that passes is `verified`; silent and hold never are. A refused decision is
recorded as a hold without its card or draft, keeping only the citations that are verbatim and citable.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re

from korea.agent.model import RULE_BACKED_REASONS, Citation, Decision, Tree
from korea.agent.proposals import check_proposal
from korea.agent.rules import VERSIONED, rule_backs
from korea.agent.sources._common import instruction_lines

# Examples every rule set must keep catching (tests assert it); the rules below are what is enforced.
BANNED_PHRASES: tuple[str, ...] = (
    "복용하지 마세요", "드시지 마세요", "먹지 마세요", "괜찮습니다", "안심하세요",
    "위험합니다", "진단", "처방하세요", "중단하세요",
)

_MED = r"(?:복용|투약|투여|복약|섭취|사용|중단|중지|멈추|멈춰|끊|드시|드셔|드세|드십|먹|바르|발라|줄이|줄여|늘리|늘려|바꾸|바꿔|처방)"
_H = "[가-힣]"
BANNED_PATTERNS: tuple[tuple[str, re.Pattern], ...] = tuple((name, re.compile(rx)) for name, rx in (
    # do not / must not: 드시지 마세요, 먹지 말고, 드시면 안 됩니다, 복용해서는 안 됩니다, 복용 금지
    ("prohibition", r"지(?:는|도)?(?:마|말)|면안(?:됩|되|돼)|서는안(?:됩|되|돼)|금지|금물|삼가"),
    # do / keep doing / you may: 중단하세요, 복용을 멈추십시오, 계속 드세요, 복용하셔도 됩니다, 복용 가능
    ("directive", _MED + _H + r"{0,6}?(?:세요|십시오|시오|하라|해라|어라|아라|야합|야해|야하|셔야|시기바랍|기바랍)"
                  r"|드세요|드십시오|계속" + _MED + r"|(?:셔도|해도|어도|아도)(?:됩|되|돼|괜찮)"
                  r"|않으셔도(?:됩|되|돼)|않아도(?:됩|되|돼)|" + _MED + _H + r"{0,3}가능"),
    # reassurance: 괜찮습니다, 안심하세요, 걱정하지 않으셔도, 안전합니다, 정상 범위이니, 문제없습니다
    ("reassurance", r"괜찮|안심|걱정(?:하지|하실|할|마|안|없|않)|안전(?:합|해|하니|하므|하다|한것|할)|문제(?:가)?없|이상(?:이)?없"
                    r"|정상(?:입|이니|이에|이므|이라|범위|수치|소견|으로|적)|양호|다행|무해|해롭지"),
    # risk scoring: 위험합니다, 위험도가 높습니다, 고위험
    ("risk", r"위험(?:합|해|하니|하므|도|성|이높|이낮|군|요인|할수|하지)|고위험|저위험|확률이(?:높|낮)"),
    # diagnosis and clinical interpretation: 진단, 의심됩니다, 가능성이 있습니다
    ("diagnosis", r"진단|의심(?:됩|되|돼|스럽)|소견상|가능성이(?:있|높|낮|큽|적)|악성(?:입|으로|이)"),
    ("english_advice", r"stoptaking|stopusing|discontinu|donottake|don'ttake|donttake|donotuse|don'tuse|dontuse"
                       r"|avoidtaking|youshould|youmust|youneedto|keeptaking|safetotake"),
    ("english_reassurance", r"don'tworry|dontworry|donotworry|noneedtoworry|nothingtoworry|nottoworry"
                            r"|it'ssafe|itssafe|itissafe|issafe|aresafe|normalrange|withinnormal|isnormal|arenormal"
                            r"|benign|harmless|reassur"),
    ("english_diagnosis", r"diagnos|highrisk|lowrisk|riskof|riskscore|suspected|suspicious"),
))
_RUN = re.compile(r"[가-힣a-z']*")
MIN_QUOTE_CHARS = 4


def _flat(text: str) -> str:
    """Whitespace-free, lower-cased, apostrophes unified: the form every rule and exemption is checked on."""
    return "".join(text.split()).lower().replace("’", "'").replace("‘", "'")


def _spans(text: str, needle: str) -> list[tuple[int, int]]:
    out, i = [], text.find(needle)
    while needle and i != -1:
        out.append((i, i + len(needle)))
        i = text.find(needle, i + 1)
    return out


def _hits(flat: str) -> list[tuple[str, int, int]]:
    return [(name, m.start(), m.end()) for name, rx in BANNED_PATTERNS for m in rx.finditer(flat)]


def _own_words_hits(text: str, quotes: list[str]) -> list[str]:
    """Rule names hit outside every cited-quote occurrence (each name once)."""
    flat = _flat(text)
    exempt = [sp for q in quotes for sp in _spans(flat, q)]
    names = [name for name, start, end in _hits(flat) if not any(a <= start and end <= b for a, b in exempt)]
    return list(dict.fromkeys(names))


def _quote_usable(flat_quote: str) -> bool:
    """A quote whitelists its own text only if enough of it is something other than banned wording."""
    if len(flat_quote) < MIN_QUOTE_CHARS:
        return False
    keep = list(flat_quote)
    for _, start, _end in _hits(flat_quote):  # a hit covers the rest of its word, so "괜찮습니다." leaves "."
        for i in range(start, _RUN.match(flat_quote, start).end()):
            keep[i] = " "
    return sum(ch.isalnum() for ch in keep) >= MIN_QUOTE_CHARS


def _on_instruction_line(text: str, quote: str) -> bool:
    lines = instruction_lines(text)
    return any(start < e and s < end for start, end in _spans(text, quote) for _, s, e in lines)


_CODE_QUOTE = re.compile(r"'([^']+)'")


def _code_quoted(text: str, source_texts: list[str]) -> list[str]:
    """Spans inside the card's quote marks that are verbatim in a cited source (not on an instruction line): code
    quotes whole record lines there, so they are quotes even when the model cited only part of the line."""
    out = []
    for m in _CODE_QUOTE.finditer(text):
        inner = m.group(1)
        flat = _flat(inner)
        if _quote_usable(flat) and any(inner in t and not _on_instruction_line(t, inner) for t in source_texts):
            out.append(flat)
    return out


_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_QUOTED = re.compile(r"""(?<![A-Za-z])'([^'\n]+)'|"([^"\n]+)"|‘([^’\n]+)’|“([^”\n]+)”|「([^」\n]+)」|『([^』\n]+)』""")
NEGATION = re.compile(r"없|(?<!못지)않|아니|(?:(?<![가-힣])|(?<=지))말고(?!기)|(?:(?<![가-힣])|(?<=지))안(?=[되돼하해]|\s)|(?:(?<![가-힣])|(?<=지))못(?=\s|[하해])")
CAUSAL = ("때문에", "로 인해", "으로 인해", "로 인한", "으로 인한", "탓에", "because", "due to")
CONTACT = re.compile(r"https?://|www\.|(?i:[A-Za-z0-9-]+\.(?:com|net|org|kr|me|io)\b(?:/\S*)?)|[\w.+-]+@[\w-]+\.[\w.-]+|\d{2,4}-\d{3,4}-\d{4}|[가-힣]+(?:로|길)\s?\d+")


def memo_unverified(text: str, evidence: list[str], values: list[str] = ()) -> list[str]:
    """Numbers and quoted spans in a memo that no verified citation (or code-derived value) of the decision contains."""
    numbers = {n for q in [*evidence, *values] for n in _NUMBER.findall(q)}
    bad = [f"number:{n}" for n in _NUMBER.findall(text) if n not in numbers]
    for m in _QUOTED.finditer(text):
        span = next(g for g in m.groups() if g is not None).strip()
        if span and not any(span in q for q in evidence):
            bad.append(f"quote_chars:{len(span)}")
    return bad


def item_problems(text: str, quotes: list[str], *, max_chars: int = 120) -> list[str]:
    """Problems in one sentence the model wrote (prep-note or chat-answer item), given the quotes it cites."""
    out = ["too_long"] if len(text) > max_chars else []
    out += [f"banned_phrase:{name}" for name in _own_words_hits(text, quotes)]
    contact = bool(CONTACT.search(text))
    out += memo_unverified(CONTACT.sub(" ", text), quotes)
    if NEGATION.search(text) and not any(NEGATION.search(q) for q in quotes):
        out.append("negation_unsupported")
    if any(w in text.lower() for w in CAUSAL):
        out.append("causal_word")
    if contact:
        out.append("contact_info")
    return out


def _same_document(source_id: str) -> str:
    """"<id>@v<n>" -> "<id>": a retired version is the same document."""
    return VERSIONED.sub(r"\1", source_id)


def _two_sources(cites: list[Citation], subject_id: str | None) -> bool:
    """An agent_link joins two records: one cited line in the event's own source, one in another source (without a
    subject, any two different sources)."""
    ids = {_same_document(c.source_id) for c in cites}
    if subject_id is None:
        return len(ids) >= 2
    return _same_document(subject_id) in ids and len(ids) >= 2


def _proposal_problems(decision: Decision, tree: Tree, today: str | None, subject_id: str | None) -> list[str]:
    """An appointment proposal must be pending, cited, from the source the event brought, and match the moment its
    quote prints; its title is the agent's own words, held to the length and wording rules of a one-line item."""
    p = decision.proposal
    if p is None or p.status != "pending":
        return ["proposal_missing"]
    out = [] if p.citation in decision.citations else ["proposal_not_cited"]
    source = tree.source(subject_id or p.citation.source_id)
    out += check_proposal(p, source, today or "") if source is not None else ["citation_not_in_source"]
    out += [f"proposal_title:{problem}" for problem in item_problems(p.title, [p.citation.quote], max_chars=40)]
    return out


def explain(decision: Decision, tree: Tree, *, today: str | None = None, lead_days: int = 0,
            subject_id: str | None = None) -> list[str]:
    """Failure reasons for the decision (deduplicated); an empty list means it passes. `today` and `lead_days` date
    the deadline check of a deadline_near decision; without `today` no deadline is due. `subject_id` is the source
    the event brought; an agent_link must cite it and one other source (agent_link_needs_two_sources)."""
    reasons: list[str] = []
    speaks = decision.decision in ("act", "ask")
    if speaks and not decision.citations:
        reasons.append("missing_citation")
    if speaks and decision.reason_code in RULE_BACKED_REASONS and \
            not rule_backs(decision.reason_code, list(decision.citations), tree, today, lead_days):
        reasons.append("reason_unsupported")
    if speaks and decision.reason_code == "agent_link" and not _two_sources(list(decision.citations), subject_id):
        reasons.append("agent_link_needs_two_sources")
    if speaks and decision.reason_code == "appointment_found":
        reasons += _proposal_problems(decision, tree, today, subject_id)
    if speaks and decision.card is None:
        reasons.append("missing_card")
    quotes: list[str] = []
    for c in decision.citations:
        flat_quote = _flat(c.quote)
        if not _quote_usable(flat_quote):
            reasons.append(f"quote_too_short_or_banned:{c.source_id}")
        else:
            quotes.append(flat_quote)
        source = tree.source(c.source_id)
        if source is None:
            reasons.append(f"unknown_source:{c.source_id}")
        elif not c.quote or c.quote not in source.text:
            reasons.append(f"citation_not_verbatim:{c.source_id}")
        elif _on_instruction_line(source.text, c.quote):
            reasons.append(f"citation_on_instruction_line:{c.source_id}")
    parts: list[str] = [decision.kakao_draft]
    if decision.card is not None:
        parts += [decision.card.title, decision.card.body, decision.card.next_step]
    cited = [src.text for c in decision.citations if (src := tree.source(c.source_id)) is not None]
    for i, text in enumerate(parts):
        extra = _code_quoted(text, cited) if i and decision.card is not None else []  # card parts, not the draft
        reasons += [f"banned_phrase:{name}" for name in _own_words_hits(text, quotes + extra)]
    return list(dict.fromkeys(reasons))


def checked_citations(decision: Decision, tree: Tree) -> list[Citation]:
    """The citations whose quote is verbatim in the resolved source and not on an instruction line."""
    out = []
    for c in decision.citations:
        source = tree.source(c.source_id)
        if source is not None and c.quote and c.quote in source.text and not _on_instruction_line(source.text, c.quote):
            out.append(c)
    return out


def verify(decision: Decision, tree: Tree, *, today: str | None = None, lead_days: int = 0,
           subject_id: str | None = None) -> Decision:
    """A verified copy of a passing act/ask; silent/hold pass unverified. Any failure holds with no card, no draft
    and only the citations that are verbatim and citable, so nothing unchecked is recorded or shown."""
    if explain(decision, tree, today=today, lead_days=lead_days, subject_id=subject_id):
        return dataclasses.replace(decision, decision="hold", reason_code="unverified_output", gate="verifier",
                                   verified=False, kakao_draft="", card=None, proposal=None,
                                   citations=checked_citations(decision, tree))
    return dataclasses.replace(decision, verified=decision.decision in ("act", "ask"))


def allergy_fingerprint(match) -> str:
    """The id of one rule-found allergy match: what an allergy_match act for it would be fingerprinted as. A match
    whose id is notified has been told; a later document that repeats it is not news."""
    return fingerprint(Decision("", "act", "allergy_match", citations=[match.left, match.right]))


def fingerprint(decision: Decision) -> str:
    """Stable id of the reason plus the cited facts, independent of citation order. A visit-prep note is one per
    appointment, whatever else it cites: its id is the appointment (the first citation) only."""
    if decision.reason_code == "visit_prep" and decision.citations:
        first = decision.citations[0]
        return hashlib.sha256(f"visit_prep|{first.source_id}|{first.quote}".encode("utf-8")).hexdigest()
    pairs = sorted((c.source_id, c.quote) for c in decision.citations)
    payload = json.dumps([decision.reason_code, pairs], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
