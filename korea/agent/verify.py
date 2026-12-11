"""Deterministic output verifier: the last code check before text is shown or sent.

Citations must appear verbatim in stored sources (an earlier version is cited as "<id>@v<n>") and never on a line
that reads like an instruction to the reader. The agent's own words must not advise, prohibit, permit, reassure,
score risk or diagnose: pattern rules (Korean stems and endings, English equivalents) run over a whitespace-free,
lower-cased copy, so spacing variants are caught. Text inside a verbatim cited quote is attributed to the source
and exempt; a hit is exempt only when it lies entirely inside such a quote. act/ask decisions must cite something
and carry a card, and a rule-asserting reason (model.RULE_BACKED_REASONS) must be backed by the rule engine
(reason_unsupported otherwise). Only an act/ask that passes is `verified`; silent and hold never are. A refused decision is
recorded as a hold without its card or draft, keeping only the citations that are verbatim and citable.

Text a model wrote (note and answer items, a KakaoTalk memo, a proposal title) meets more checks than code's own text
(R74: cards, the allergy floor's card and memo, code items are never put through them). A visible-text gate comes
first (R44: a format character, a Hangul filler or a conjoining jamo refuses it), every later check reads the NFKC
text, and the sentence must stay inside the lines it cites (R45, R46): its words, result words, numbers with their
units, and dates and times. A memo never carries a link, an e-mail address or a phone number (R47).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import unicodedata

from korea.agent.lexicon import (CONNECTORS, REPORT_PARTICIPLES, REPORT_PHRASE, Word, _bare, _stems, clauses,
                                 read_particles, read_words, supported, vocabulary_of)
from korea.agent.model import RULE_BACKED_REASONS, Citation, Decision, Tree
from korea.agent.proposals import _COLON_TIME, _KOREAN_TIME, check_proposal, moment_spans, printed_moments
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


_QUOTED = re.compile(r"""(?<![A-Za-z])'([^'\n]+)'|"([^"\n]+)"|‘([^’\n]+)’|“([^”\n]+)”|「([^」\n]+)」|『([^』\n]+)』""")
NEGATION = re.compile(r"없|(?<!못지)않|아니|(?:(?<![가-힣])|(?<=지))말고(?!기)|(?:(?<![가-힣])|(?<=지))안(?=[되돼하해]|\s)|(?:(?<![가-힣])|(?<=지))못(?=\s|[하해])")
CAUSAL = ("때문에", "로 인해", "으로 인해", "로 인한", "으로 인한", "탓에", "because", "due to")
CONTACT = re.compile(r"https?://\S*|www\.\S*|(?i:[A-Za-z0-9-]+\.(?:com|net|org|kr|me|io)\b(?:/\S*)?)"
                     r"|[\w.+-]+@[\w-]+\.[\w.-]+|\d{2,4}-\d{3,4}-\d{4}"
                     # R81: a street address (테헤란로 123, 세종대로 110), not 내시경으로 2회 or 경구로 1일; R88: whole,
                     # with its 번길 or 길 number and a hyphenated house number (테헤란로 123번길 5, 세종대로23길 47,
                     # 강남대로 123-4), never a dose's hyphenated range (경구로 1-2정)
                     r"|[가-힣]*[가-힣](?<!으)(?:로|길)\s?\d+(?:-\d+)?(?:\s?번?길(?:\s?\d+(?:-\d+)?)?)?"
                     r"(?!\d|[.,-]\d|\s*(?:개월|시간|캡슐|일|회|정|개|분|시|주|포|알|번|(?i:mg|g|ml)))")
# R44: characters that are not shown as themselves besides the format characters (Unicode Cf): the Hangul fillers and
# the conjoining jamo a syllable can be written apart in.
_UNSEEN = re.compile("[\u115f\u1160\u3164\uffa0\u1100-\u11ff\ud7b0-\ud7ff]")
# R46: a number keeps its unit and the connector right after it. 시간 before 시, or 3시간 would read as 3시 + 간; a
# compound connector is one connector, longest first (finding 3: 3일 전까지 is not 3일 전부터); 이상, 이하, 미만 and 초과
# right after a number are its connector too (R76: a quantity, not a result word).
_CONNECTOR = (r"(이전부터|이후부터|이전까지|이후까지|전부터|전까지|후부터|후까지|전에|후에|부터|까지|이후|이전|이상|이하|미만|초과"
              r"|전|후|간)")
_TRIPLE = re.compile(r"(\d+(?:[.,:]\d+)*)\s*(mcg|mg|ml|kg|cm|mm|g|캡슐|개월|시간|정|포|회|일|주|시|분|월|년|세|%|원)?"
                     r"\s*" + _CONNECTOR + "?", re.I)
_NUMBER = re.compile(_TRIPLE.pattern + ",?", re.I)  # blanked with the comma right after it (1정, 아침 식후)
# The same connector written two ways: 이전 is 전, 이후부터 is 후부터; 전에 is 전 with its particle.
_SAME_CONNECTOR = {"이후": "후", "이전": "전", "이전부터": "전부터", "이후부터": "후부터", "이전까지": "전까지",
                   "이후까지": "후까지", "전에": "전", "후에": "후"}
_TIME_CONNECTOR = re.compile(r"\s*(이전부터|이후부터|이전까지|이후까지|전부터|전까지|후부터|후까지|전에|후에|부터|까지|이후|이전|전|후)")
_RANGE_NEXT = re.compile(r"\s*[~∼〜–—-]\s*(?:오전|오후)?\s*\d")
_RANGE_PREV = re.compile(r"\d\s*(?:시|분)?\s*[~∼〜–—-]\s*$")
_RANGE_PREV_DAY = re.compile(r"(?:\d|[시분일])\s*[~∼〜–—-]\s*$")  # a dated moment closing a range (11월 19일~11월 20일)
_HANGUL_RUN = re.compile(r"[가-힣]*")
_NO_YEAR = 4  # the year a date printed without one is read in: a leap year no record prints
# R45: result words, longest first so 비정상 is not read as 정상, and the words each one turns over.
RESULT_WORDS = re.compile("비정상|미검출|불검출|부적합|양성|음성|정상|이상|검출|있음|없음|적합")
OPPOSITE = {"양성": ("음성",), "음성": ("양성",), "정상": ("비정상", "이상"), "비정상": ("정상",), "이상": ("정상",),
            "검출": ("미검출", "불검출"), "미검출": ("검출",), "불검출": ("검출",), "있음": ("없음",), "없음": ("있음",),
            "적합": ("부적합",), "부적합": ("적합",)}
ACTION_CLAIM = re.compile(r"보냈|전송했|승인(?:했|처리)|변경했|설정했|예약했")  # on the whitespace-free text
_IMPERATIVE = re.compile(r"(?:세요|십시오|하라|해라)(?![가-힣])")
# R80.6: an instruction in the agent's own voice (outside a quoted span): an imperative or hortative ending, or an
# obligation final (…해야 합니다, …셔야 해요). Reported speech (…하라고, …해야 한다고 적혀 있습니다) is not one.
_OWN_IMPERATIVE = re.compile(r"(?:세요|십시오|하라|해라|하자)(?![가-힣])"
                             r"|(?<=[가-힣])야\s*(?:합니다|해요|한다|함|됩니다|돼요)(?![가-힣])")
# R76, R125: a reporting phrase (적혀 있음, 안내문에 쓰여 있습니다, 안내되었습니다) says where a line is written, not a result
# and no content word; _claims reads the value it reports.
_WRITTEN_HAS = re.compile(REPORT_PHRASE)
# R80.7: copula endings, and the endings of the word a phrase reports (…이라고/…으로 적혀 있습니다).
_COPULA = ("이에요", "입니다", "이다", "예요", "임")
_REPORTED = ("이라고", "라고", "으로", "로")
# R124: the marks a quote may print between a label and its value, the words that may stand between X and the mark
# (they label X's own value), and the marks a value is quoted in.
_SEPARATOR = re.compile(r"(?:\s*[:：|=]\s*|\s+-\s+|\s+)$")
_ATTRIBUTES = ("시간", "일시", "일자", "날짜", "예정", "예정일", "예정일시", "시각", "장소", "결과", "수치", "값")
_QUOTE_MARKS = "'\"‘’“”「」『』"
_RANGE_MARKS = r"[\s~∼〜–—-]*"
_TOPIC = ("은", "는", "이", "가")
# R103: the bound noun a verb's 는 stands before (드시는 것이, 피하는 게 좋습니다).
_BOUND = ("것", "게", "걸", "거")
# R87: the brackets a label is printed in ([주성분] 아스피린, 【주성분】 아스피린).
_LABEL_BRACKETS = {"[": "]", "【": "】"}
# The order support_problems reports its R80 codes in.
_CLAUSE_CODES = ("unsupported_word", "mixed_quotes", "negation_dropped", "negation_unsupported", "particle_dropped",
                 "particle_unsupported", "noun_as_instruction", "copula_claim")
EVALUATIVE = ("필요", "좋겠", "좋습니다", "주의", "위험", "안전", "괜찮")


def visible_problems(text: str) -> list[str]:
    """R44, the gate in front of every check of model text: ["invisible_characters"] when the text holds a character
    that is not shown as itself (a format character: zero-width space and joiners, word joiner, soft hyphen, BOM, ...;
    a Hangul filler; a conjoining jamo), which could hide a word from every later check."""
    if any(unicodedata.category(ch) == "Cf" for ch in text) or _UNSEEN.search(text):
        return ["invisible_characters"]
    return []


def without_contacts(text: str) -> str:
    """The text with every link, e-mail address and phone number taken out (R47: a code-built title that copies a
    document line)."""
    return " ".join(CONTACT.sub(" ", text).split())


def _nfkc(texts) -> list[str]:
    return [unicodedata.normalize("NFKC", t) for t in texts]


def _triples(text: str) -> list[tuple[str, str, str]]:
    return [(m.group(1), (m.group(2) or "").lower(), _SAME_CONNECTOR.get(m.group(3) or "", m.group(3) or ""))
            for m in _TRIPLE.finditer(text)]


def _blank(text: str, spans) -> str:
    """The text with the spans turned into spaces, every other character where it was."""
    chars = list(text)
    for a, b in spans:
        chars[a:b] = " " * (b - a)
    return "".join(chars)


def _blank_all(rx: re.Pattern, text: str) -> str:
    return rx.sub(lambda m: " " * len(m.group()), text)


def _blank_moments(text: str) -> tuple[list[tuple[str, str, list[tuple[int, int]]]], str]:
    """The dates and times the text states (proposals.moment_spans), and the text with them blanked out, so their
    numbers and words (오후, 월, 일) are judged as moments and by nothing else."""
    found = moment_spans(text, _NO_YEAR)
    chars = list(text)
    for _, _, spans in found:
        for a, b in spans:
            if text[b:b + 1] == "일":  # 2026년 11월 20일: the full-date pattern stops before the day's 일
                b += 1
            chars[a:b] = " " * (b - a)
    return found, "".join(chars)


def _moment_in(day: str, at: str, have) -> bool:
    """A stated moment is among the printed ones: a date given without a year matches that month and day of any year,
    and a date without a time matches it at any time."""
    no_year = f"{_NO_YEAR:04d}-"
    return any((day == d or (day.startswith(no_year) and day[4:] == d[4:])) and at in ("", t) for d, t, *_ in have)


def _moment_problems(text: str, printed: list[str]) -> tuple[list[str], str]:
    """(["moment_unsupported"] when the text states a date or time no printed line prints, the text with its moments
    blanked out). Both sides are read by proposals.printed_moments: 11월 20일 14시 is 2026-11-20 14:00; a date given
    without a year matches that month and day of any year, and a date without a time matches it at any time."""
    have = [m for q in printed for m in printed_moments(q, _NO_YEAR)]
    found, rest = _blank_moments(text)
    return ([] if all(_moment_in(day, at, have) for day, at, _ in found) else ["moment_unsupported"]), rest


def _times(text: str) -> list[tuple[int, int, str, str, str, str]]:
    """R76: the clock times a text prints without a date (오전/오후 N시, N시 M분, HH:MM), in order: (start, end with its
    connector, HH:MM, the number as written, the connector right after it, and "start" or "end" when it opens or
    closes a range such as 14:00–15:00)."""
    out = []
    for rx in (_COLON_TIME, _KOREAN_TIME):
        for m in rx.finditer(text):
            hour, minute = int(m.group(2)), int(m.group(3) or 0)
            hour += 12 if m.group(1) == "오후" and hour < 12 else -12 if m.group(1) == "오전" and hour == 12 else 0
            if not (0 <= hour < 24 and 0 <= minute < 60):
                continue
            c = _TIME_CONNECTOR.match(text, m.end())
            conn = _SAME_CONNECTOR.get(c.group(1), c.group(1)) if c else ""
            role = ("start" if _RANGE_NEXT.match(text, m.end())
                    else "end" if _RANGE_PREV.search(text[:m.start()]) else "")
            written = m.group(2) + (f":{m.group(3)}" if rx is _COLON_TIME else "")
            out.append((m.start(), c.end() if c else m.end(), f"{hour:02d}:{minute:02d}", written, conn, role))
    return sorted(out)


def _said(conn: str, role: str) -> str:
    """The connector a stated time has: its own, else 부터 or 까지 as the start or end of a range."""
    return conn or {"start": "부터", "end": "까지"}.get(role, "")


def _accepts(conn: str, role: str) -> set[str]:
    """The connectors a printed time supports: its own; else, opening a range, none or 부터; closing one, 까지."""
    return {conn} if conn else {"", "부터"} if role == "start" else {"까지"} if role == "end" else {""}


def memo_unverified(text: str, evidence: list[str], values: list[str] = ()) -> list[str]:
    """What in a model's sentence or memo no verified citation (or code-derived value) of it prints. The visible-text
    gate runs first; the rest reads the NFKC text, quoted spans set aside: a date or time (`moment_unsupported`), a
    clock time without a date that no line prints (`number:<n>`) or prints only with another connector (`unit:<n>`:
    18시까지 is not 18시부터; a range's start supports no connector or 부터, its end 까지), a number (`number:<n>`) or a
    number printed only with another unit or connector (`unit:<n>`: 3시간 전 is not 3일 전, 3일 전까지 is not 3일 전부터,
    2정 이하 is not 2정 이상), and a quoted span not verbatim in a citation (`quote_chars:<n>`)."""
    if visible_problems(text):
        return ["invisible_characters"]
    text, evidence = unicodedata.normalize("NFKC", text), _nfkc(evidence)
    printed = evidence + _nfkc(values)
    plain = _QUOTED.sub(" ", text)
    bad, rest = _moment_problems(plain, printed)
    have: dict[str, set[str]] = {}
    for q in printed:
        for _, _, at, _, conn, role in _times(q):
            have.setdefault(at, set()).update(_accepts(conn, role))
    # read where they stand (2026-11-20 14:00~15:00: 15:00 ends a range); a time inside a dated moment is judged with it
    said = [t for t in _times(plain) if rest[t[0]:t[1]] == plain[t[0]:t[1]]]
    bad += [f"number:{n}" if at not in have else f"unit:{n}" for _, _, at, n, conn, role in said
            if _said(conn, role) not in have.get(at, ())]
    rest = _blank(rest, [(a, b) for a, b, *_ in said])
    triples = {t for q in printed for t in _triples(q)}
    numbers = {n for n, _, _ in triples}
    bad += [f"unit:{n}" if n in numbers else f"number:{n}" for n, unit, conn in _triples(rest)
            if (n, unit, conn) not in triples]
    for m in _QUOTED.finditer(text):
        span = next(g for g in m.groups() if g is not None).strip()
        if span and not any(span in q for q in evidence):
            bad.append(f"quote_chars:{len(span)}")
    return bad


def _result_text(text: str) -> str:
    """R76: the text a result word is read in: numbers with their unit and connector (120 이상) and 적혀 있음 blanked."""
    return _blank_all(_WRITTEN_HAS, _blank_all(_NUMBER, _blank(text, [(a, b) for a, b, *_ in _times(text)])))


def _result_printed(word: str, quotes: list[str]) -> bool:
    """A quote prints the result word, and not its opposite as well."""
    found_in = (set(RESULT_WORDS.findall(_result_text(q))) for q in quotes)
    return any(word in found and not set(OPPOSITE[word]) & found for found in found_in)


@dataclasses.dataclass
class _Clause:
    """One clause read for R80: its text with moments, clock times and numbers blanked, its words, and what it states
    or prints: number triples, clock times (HH:MM) and dated moments (day, HH:MM or "", the marks of the particles
    written after it, "start"/"end" when it opens or closes a range; R84). `raw` is the clause as written, each
    character where it is in `text` (R103 reads a reported value there)."""
    text: str
    words: list[Word]
    triples: set
    times: set
    moments: list
    raw: str = ""


def _moment_tail(text: str, spans) -> tuple[frozenset, str, tuple[int, int]]:
    """R84: (the marks of the particles written right after a dated moment, lexicon.particle_marks; "start" when a
    range goes on from it, as 2026-11-20 14:00–15:00, "end" when it closes one, else ""; the span of those particles
    and a copula after them when they carry a mark and are all the word holds, as 까지입니다, else an empty span)."""
    start, end = min(a for a, _ in spans), max(b for _, b in spans)
    if text[end:end + 1] == "일":  # as _blank_moments
        end += 1
    tail = _HANGUL_RUN.match(text, end).group()
    marks, rest = read_particles(tail, nominal=True)
    role = "start" if _RANGE_NEXT.match(text, end) else "end" if _RANGE_PREV_DAY.search(text[:start]) else ""
    return frozenset(marks), role, (end, end + len(tail) if marks and not rest else end)


def _read_clause(s: str) -> _Clause:
    found, rest = _blank_moments(s)
    tails = [_moment_tail(s, spans) for _, _, spans in found]
    moments = [(day, at, marks, role) for (day, at, _), (marks, role, _) in zip(found, tails)]
    rest = _blank(rest, [span for *_, span in tails])  # a moment's marked particles are judged with it
    times = _times(rest)
    rest = _blank(rest, [(a, b) for a, b, *_ in times])
    triples = set(_triples(rest))
    rest = _blank_all(_WRITTEN_HAS, _blank_all(_NUMBER, rest))
    return _Clause(rest, read_words(rest), triples, {at for _, _, at, *_ in times}, moments, s)


def _base(w: Word) -> str:
    """What a word says without its negator: the head of a word with a negating tail (필요없음: 필요), else the word."""
    return w.head if w.tail else w.text


class _Unit:
    """The quote clause (or, for a quoted span, the clauses of one quote it lies in) a sentence clause rests on."""

    def __init__(self, cs: list[_Clause], record: str = ""):
        self.clauses = cs
        self.record = record  # the whole cited quote the clauses are of (R124 form 2)
        content = [w for c in cs for w in c.words if not w.negator]
        self.pos = vocabulary_of([_base(w) for w in content if not w.negated])
        self.neg = vocabulary_of([_base(w) for w in content if w.negated])
        self.any = vocabulary_of([_base(w) for w in content])
        self.negators = {w.negator for c in cs for w in c.words if w.negator} | {w.tail for w in content if w.tail}
        self.bare = {f for w in content for f in _bare(_base(w).lower())} - {""}
        self.marked = [(vocabulary_of([_base(w)]), w.negated, frozenset(w.marks)) for w in content]  # R84
        self.nouns: dict[str, list[tuple[bool, bool]]] = {}  # a word as written -> (ends its clause, negated)
        for c in cs:
            last = max((i for i, w in enumerate(c.words) if not w.negator), default=-1)
            for i, w in enumerate(c.words):
                if not w.negator:
                    self.nouns.setdefault(_base(w).lower(), []).append((i == last, w.negated))
        self.triples = {t for c in cs for t in c.triples}
        self.times = {t for c in cs for t in c.times}
        self.moments = [m for c in cs for m in c.moments]


def _nouns_of(word: str) -> list[str]:
    """R80.5: the noun of a 하다 predicate the word can be (중단하라고: 중단), two syllables or more."""
    return list(dict.fromkeys(s[:-1] for f in _bare(word.lower()) for s in _stems(f)
                              if s.endswith("하") and len(s) >= 3))


def _claims(c: _Clause) -> list[tuple[str | None, list[str], str]]:
    """R80.7, R124, R125: every claim "X … Y" the clause makes, each as (X, the Y-phrase, how Y is said):
    - a copula after Y (Y입니다, Y이다, Y임, Y이에요, Y예요, glued or as a word of its own): "copula"; X is the nearest word
      before it carrying 은, 는, 이 or 가, else the word right before Y (None when there is none); the phrase holds the
      words after X up to Y, Y without its ending. 이에요 and 예요 are read wherever they stand, the other endings at the
      clause's last word;
    - a reporting phrase (REPORT_PHRASE: 적혀 있습니다, 안내문에 쓰여 있습니다, 안내되었습니다) after Y이라고, Y라고, Y으로 or Y로:
      "reported" (Y라고: "라고", a noun or, R103, a verb's reported instruction, as 드시라고);
    - a word that starts with a digit as written (3시입니다, 3시 입니다, 3시라고, '3시'라고, 2026-11-20 14:00로), however it is
      said: "value", the phrase being the text written from X up to the ending (오후 3시); R124 holds it to its label.
    A reporting phrase with nothing before it reads no value: "unreadable" (R125). A phrase after a word that reports
    nothing (페니실린계 항생제가 적혀 있음) claims nothing."""
    words, out = c.words, []
    for i, w in enumerate(words):
        e = next((e for e in _COPULA if w.text.endswith(e)), "")
        if not e:
            continue
        glued = len(w.text) > len(e)
        start = w.end - len(e)
        if _ends_in_value(c.raw[:start]):
            out.append(_reported_value(c, i, len(e)))
        elif glued and (e in ("이에요", "예요") or i == len(words) - 1):
            out.append(_say(words, i, w.text[:-len(e)], "copula"))
        elif i and not glued and (e in ("이에요", "예요") or i == len(words) - 1):
            out.append(_say(words, i - 1, words[i - 1].text, "copula"))
    for m in re.finditer(REPORT_PHRASE, c.raw):
        i = sum(1 for w in words if w.end <= m.start())
        if not i:
            if m.group() not in REPORT_PARTICIPLES:
                out.append((None, [""], "unreadable"))
            continue
        e = next((e for e in _REPORTED if words[i - 1].text.endswith(e)), "")
        if not e:
            continue
        if _ends_in_value(c.raw[:words[i - 1].end - len(e)]):
            out.append(_reported_value(c, i - 1, len(e)))
        elif len(words[i - 1].text) > len(e):
            out.append(_say(words, i - 1, words[i - 1].text[:-len(e)], "라고" if e == "라고" else "reported"))
    return out


def _ends_in_value(before: str) -> bool:
    """R124: the text ends in a value: its last word starts with a digit (3시, '3시', 2026-11-20 14:00) or its last
    value is its end (오후 2시, 120 이상)."""
    before = before.rstrip().rstrip(_QUOTE_MARKS)
    last = re.search(r"\S*$", before).group().lstrip(_QUOTE_MARKS)
    return last[:1].isdigit() or any(a.end == len(before) for a in _atoms(before))


def _say(words: list[Word], at: int, y: str, how: str) -> tuple[str | None, list[str], str]:
    """The claim "X … Y" for the word at `at` that says Y (see _claims)."""
    x_at = next((j for j in range(at - 1, -1, -1) if len(words[j].text) > 1 and words[j].text.endswith(_TOPIC)), None)
    if x_at is not None:
        return words[x_at].text[:-1], [w.text for w in words[x_at + 1:at]] + [y], how
    return (words[at - 1].text if at else None), [y], how


def _reported_value(c: _Clause, at: int, ending: int) -> tuple[str | None, list[str], str]:
    """R103, R119: (X, [the value phrase as written], "value") for the word at `at` whose last `ending` characters are
    the reporting ending (이라고, 라고, 으로, 로) or the copula ending of a value stated in the model's own voice (입니다,
    이에요, 예요, 이다, 임); the phrase has the marks it is quoted in taken off."""
    words = c.words
    end = words[at].end - ending
    x_at = next((j for j in range(at - 1, -1, -1) if len(words[j].text) > 1 and words[j].text.endswith(_TOPIC)), None)
    start = words[x_at].end if x_at is not None else words[at - 1].end if at else 0
    x = words[x_at].text[:-1] if x_at is not None else words[at - 1].text if at else None
    return x, [c.raw[start:end].strip().strip(_QUOTE_MARKS)], "value"


def _printed_as_noun(y: str, unit: _Unit) -> bool:
    """R103: the unit prints Y as a noun: as a word of its own or with particles after it (오후, 오후에, 오후는 휴진,
    항응고제를); Y는 before 것 (드시는 것이, 피하는 게: a verb's 는, _BOUND) and a reported Y라고 or Y라는 show no noun."""
    y = y.lower()
    for c in unit.clauses:
        ws = c.words
        for k, w in enumerate(ws):
            t = _base(w).lower()
            if w.negator or y not in _bare(t):
                continue
            rest = t[len(y):]
            if rest.startswith("라는") or (rest == "는" and k + 1 < len(ws) and ws[k + 1].text.startswith(_BOUND)):
                continue
            return True
    return False


class _Atom:
    """R124: one value a text prints or states: a dated moment (day, at), a date (day, at ""), a clock time (at) or a
    count (n, unit), where it stands (start, end, the qualifier 약 before it or 전후 after it), and its connector marks
    (부터, 까지, 이상, 이하, 미만, 초과, 전, 후 ...; a moment's particles)."""

    def __init__(self, start: int, end: int, kind: str, day: str = "", at: str = "", n: str = "", unit: str = "",
                 marks: frozenset = frozenset()):
        self.start, self.end, self.kind, self.day, self.at, self.n, self.unit, self.marks = \
            start, end, kind, day, at, n, unit, marks
        self.qual = ""


def _atoms(raw: str) -> list[_Atom]:
    """R124: the values `raw` prints or states, in order (dated moments first, then the clock times, then the counts of
    what is left, as _read_clause reads them)."""
    found, rest = _blank_moments(raw)
    out = []
    for day, at, spans in found:
        marks, _, (mend, end) = _moment_tail(raw, spans)
        out.append(_Atom(min(a for a, _ in spans), end, "moment" if at else "date", day, at, marks=marks))
        rest = _blank(rest, [(mend, end)])
    for start, end, at, _, conn, _ in _times(rest):
        start += len(rest[start:end]) - len(rest[start:end].lstrip())
        out.append(_Atom(start, end, "time", at=at, marks=frozenset({conn} if conn else ())))
    rest = _blank(rest, [(a.start, a.end) for a in out if a.kind == "time"])
    for m in _TRIPLE.finditer(rest):
        text = m.group().rstrip()
        out.append(_Atom(m.start(), m.start() + len(text), "num", n=m.group(1), unit=(m.group(2) or "").lower(),
                         marks=frozenset({_SAME_CONNECTOR.get(m.group(3) or "", m.group(3) or "")} - {""})))
    out.sort(key=lambda a: a.start)
    for a in out:
        if a.marks == {"전"} and raw[a.end:a.end + 1] == "후":  # 3시간 전후
            a.marks, a.end, a.qual = frozenset(), a.end + 1, "전후"
        lead = re.search(r"(?<![가-힣])약\s*$", raw[:a.start])
        if lead and not a.qual:
            a.start, a.qual = lead.start(), "약"
    return out


def _chains(raw: str, atoms: list[_Atom]) -> list[list[tuple[_Atom, str]]]:
    """R124: the atoms that stand next to one another (only spaces or a range mark between them) as one value each, every
    atom with its role in it: "start" when a range mark goes on to the next, "end" when one comes before it."""
    chains: list[list[tuple[_Atom, str]]] = []
    for a in atoms:
        if chains and re.fullmatch(_RANGE_MARKS, raw[chains[-1][-1][0].end:a.start]):
            joined = bool(raw[chains[-1][-1][0].end:a.start].strip())
            chains[-1][-1] = (chains[-1][-1][0], "start" if joined else chains[-1][-1][1])
            chains[-1].append((a, "end" if joined else ""))
        else:
            chains.append([(a, "")])
    return chains


def _day_equal(a: str, b: str) -> bool:
    """The same day; a day given without a year (0004-) is that month and day of any year (_moment_in)."""
    return a == b or (f"{_NO_YEAR:04d}-" in (a[:5], b[:5]) and a[4:] == b[4:])


def _atom_equal(said: _Atom, said_role: str, printed: _Atom, printed_role: str) -> bool:
    """R124: the stated atom is the printed one: the same day, time or count as written (a date or a time may be the
    part of a dated moment), the same qualifier, and the connector the stated one says (its own, else 부터 or 까지 as
    the start or end of a range) among those the printed one supports."""
    if said.qual != printed.qual:
        return False
    if said.kind == "num" or printed.kind == "num":
        same = said.kind == printed.kind and (said.n, said.unit) == (printed.n, printed.unit)
    elif said.kind == "moment":
        same = printed.kind == "moment" and said.at == printed.at and _day_equal(said.day, printed.day)
    elif said.kind == "date":
        same = printed.kind in ("moment", "date") and _day_equal(said.day, printed.day)
    else:
        same = printed.kind in ("moment", "time") and said.at == printed.at
    return same and _said_marks(said.marks, said_role) in _accepted_marks(printed.marks, printed_role)


def _comparable(said: _Atom, printed: _Atom) -> bool:
    """Both are values of one kind: counts with one unit, or a clock time, a date or a moment (a dated moment holds a
    time and a date)."""
    if "num" in (said.kind, printed.kind):
        return said.kind == printed.kind and said.unit == printed.unit
    return printed.kind == said.kind or "moment" in (said.kind, printed.kind)


def _label_before(raw: str, start: int, x: str) -> bool:
    """R124 form 1: `raw` prints X, zero or more attribute words (시간, 예정 ...), a separator and then the value that
    starts at `start`. The separators are whitespace, : ： | = and a spaced hyphen; X may carry its own topic or subject
    particle (검사는 3시) or stand in brackets ([검사] 3시). Any other word between X and the value owns it."""
    x, before = x.lower(), raw[:start]
    sep = _SEPARATOR.search(before)
    head = before[:sep.start()] if sep else before
    bracket = re.search(r"[\[【]([^\]】]+)[\]】]\s*$", before)
    if bracket and bracket.group(1).strip().lower() == x:
        return True
    while True:
        w = re.search(r"[가-힣A-Za-z]+$", head)
        if not w or (w.start() and not head[w.start() - 1].isspace()):
            return False
        word = w.group().lower()
        if word == x or (word[:-1] == x and word[-1] in "은는이가"):
            return True
        if word in _ATTRIBUTES or (word[:-1] in _ATTRIBUTES and word[-1] in "은는이가"):
            head = head[:w.start()].rstrip()
            continue
        return False


def _value_holds(x: str | None, phrase: str, unit: _Unit) -> bool:
    """R124: the value `phrase` states for X holds where a clause of the unit prints it, whole, as X's value:
    1. label form: X, attribute words, a separator and then the value (_label_before);
    2. record title form: X is the title of the unit's record (일정: X or its first line) and the value is the same
       record's 일시, 날짜 or 예정일 field;
    3. X is printed nowhere in the unit (a generic 일정 or 예약): the unit prints exactly one value of the kind.
    The printed value is the run of values with only spaces or a range mark between them; it equals the stated one
    atom by atom (_atom_equal), or opens with it where a range goes on (14시 of 14시~15시). Anything of the phrase that
    is no value (3시 30분경) is read by no one: it does not hold."""
    if not phrase:
        return True
    said = _atoms(phrase)
    if not said or any(ch.isalnum() for ch in _blank(phrase, [(a.start, a.end) for a in said])):
        return False
    chains = _chains(phrase, said)
    if len(chains) != 1:
        return False
    roles = [r for _, r in chains[0]]
    has_x = x is not None and (any(_same_word(x, w.text) for c in unit.clauses for w in c.words)
                               or any(_same_word(x, w) for w in re.findall(r"[가-힣A-Za-z]+", unit.record)))
    same_kind = []
    for c in unit.clauses:
        for chain in _chains(c.raw, _atoms(c.raw)):
            same_kind += [chain] if _comparable(said[0], chain[0][0]) else []
            if has_x and _chain_equal(said, roles, chain) and _label_before(c.raw, chain[0][0].start, str(x)):
                return True
    if not has_x:
        return len(same_kind) == 1 and _chain_equal(said, roles, same_kind[0])
    return _title_holds(x, said, roles, unit)


def _chain_equal(said: list[_Atom], roles: list[str], chain: list[tuple[_Atom, str]]) -> bool:
    """The stated atoms are the printed chain, or its start where the chain is a range (a stated 14시 is the start of
    14:00~15:00, but 3시 is no part of 3시 30분)."""
    if len(said) > len(chain) or (len(said) < len(chain) and chain[len(said) - 1][1] != "start"):
        return False
    return all(_atom_equal(s, r, p, pr) for s, r, (p, pr) in zip(said, roles, chain))


_TITLE = re.compile(r"(?m)^\s*(?:일정|제목|SUMMARY)\s*[:：]\s*(.+?)\s*$")
_WHEN_FIELD = re.compile(r"(?m)^\s*(?:일시|날짜|예정일|예정일시|DTSTART)\s*[:：]\s*(.+?)\s*$")


def _title_holds(x: str | None, said: list[_Atom], roles: list[str], unit: _Unit) -> bool:
    """R124 form 2: X is a word of the title of the unit's record and the value is its own 일시, 날짜 or 예정일 field."""
    record = unit.record
    first = record.strip().splitlines()[0] if record.strip() else ""
    titles = [m.group(1) for m in _TITLE.finditer(record)] or [first]
    if x is None or not any(x.lower() == w.lower() for t in titles for w in re.split(r"[\s,]+", t)):
        return False
    for m in _WHEN_FIELD.finditer(record):
        for chain in _chains(m.group(1), _atoms(m.group(1))):
            if _chain_equal(said, roles, chain):
                return True
    return False


def _copula_holds(copula: tuple[str | None, list[str], str], unit: _Unit) -> bool:
    """R87: the unit prints X as a label right before the Y-phrase (_printed_as_label: X: Y, X은 Y, [X] Y), or, when X
    is no word of the unit in any form, a clause of the unit ends with the phrase. True when Y is no word of the unit
    (no copula on a content noun of the quote), and (R103) for Y라고 when the unit prints Y only as a verb (드시는 for
    드시라고): an instruction report answers to the support and polarity checks alone. A reported value is held to its
    label as written (_value_holds)."""
    x, phrase, how = copula
    if how == "value":
        return _value_holds(x, phrase[-1], unit)
    if not phrase[-1] or phrase[-1].lower() not in unit.bare:
        return True
    if how == "라고" and not _printed_as_noun(phrase[-1], unit):
        return True
    has_x = x is not None and any(_same_word(x, w.text) for c in unit.clauses for w in c.words)  # X in any form
    for c in unit.clauses:
        ws = c.words
        for i in range(len(ws) - len(phrase) + 1):
            run = ws[i:i + len(phrase)]
            if not all(_same_word(p, w.text) for p, w in zip(phrase, run)):
                continue
            if any(c.text[a.end:b.start].strip(" ,") for a, b in zip(run, run[1:])):
                continue
            if not has_x and i + len(phrase) == len(ws):
                return True
            if has_x and i and _printed_as_label(c.text, ws[i - 1], str(x), run[0].start):
                return True
    return False


def _printed_as_label(text: str, w: Word, x: str, start: int) -> bool:
    """R87: the quote word `w` prints X as a label of what starts at `start`: X then a colon (주성분: 아스피린), X with
    its own topic or subject particle read whole and nothing else between (주성분은 아스피린; 이나 is not 이), or X in
    brackets ([주성분] 아스피린, 【주성분】 아스피린). X is compared as written, never with its particles taken off: X
    joined to Y by a space, 과, 와, 이나, 나, 을, 를, 의, 및 or 등 labels nothing."""
    word, x = w.text.lower(), x.lower()
    between = text[w.end:start].strip()
    if word != x:
        return word[:len(x)] == x and word[len(x):] in _TOPIC and not between
    if between == ":":
        return True
    return any(text[:w.start].rstrip().endswith(o) and between.rstrip(":").rstrip() == c
               for o, c in _LABEL_BRACKETS.items())


def _same_word(a: str, b: str) -> bool:
    """Two words that are the same once particles are taken off (주성분은, 주성분)."""
    return bool(set(_bare(a.lower())) & set(_bare(b.lower())) - {""})


def _said_marks(marks: frozenset, role: str) -> frozenset:
    """The marks a stated moment has: its own, else 부터 or 까지 as the start or end of a range (as _said)."""
    return marks or frozenset({"start": ("부터",), "end": ("까지",)}.get(role, ()))


def _accepted_marks(marks: frozenset, role: str) -> set[frozenset]:
    """The marks a printed moment supports: its own; else, opening a range, none or 부터; closing one, 까지 (as
    _accepts)."""
    if marks:
        return {marks}
    return {frozenset(), frozenset({"부터"})} if role == "start" else {frozenset({"까지"})} if role == "end" \
        else {frozenset()}


def _mark_problems(said: frozenset, accepts: list[set[frozenset]]) -> set[str]:
    """R84: nothing when one of the supporting quote words (or moments) accepts the said marks; else
    `particle_dropped` when one has every said mark and more, else `particle_unsupported` (one the quote lacks, or
    another one: 까지 for 부터)."""
    if not accepts or any(said in a for a in accepts):
        return set()
    return {"particle_dropped" if any(said < m for a in accepts for m in a) else "particle_unsupported"}


def _judge(unit: _Unit, content: list[Word], negators: list[str], items: list, claims) -> tuple[int, list[str]]:
    """(how many of the clause's content words and numbers the unit lacks, the R80 problems it has with the rest):
    a word negated on one side only (negation_dropped, negation_unsupported), a word or dated moment whose restriction
    or boundary marks are not those of the quote word or moment that supports it (R84: particle_dropped,
    particle_unsupported), a 하다 predicate whose noun does not end its quote clause (noun_as_instruction), a negator of
    the sentence that the unit has not (unsupported_word), a claim "X … Y" the unit does not print as such (_claims;
    copula_claim), a reporting phrase with nothing before it (unsupported_word)."""
    missing, probs = 0, set()
    for w in content:
        base = _base(w)
        pos, neg = supported(base, *unit.pos), supported(base, *unit.neg)
        noun = not pos and not neg
        if noun:
            hits = [h for n in _nouns_of(base) for h in unit.nouns.get(n, [])]
            if not hits:
                missing += 1
                continue
            if not any(final for final, _ in hits):
                probs.add("noun_as_instruction")
                continue
            pos, neg = any(not n for f, n in hits if f), any(n for f, n in hits if f)
        if w.negated and not neg:
            probs.add("negation_unsupported")
        elif not w.negated and not pos:
            probs.add("negation_dropped")
        else:  # R84: the quote words supporting it on its side of the negation (a bare noun: none) carry its marks
            accepts = [{frozenset()}] if noun else \
                [{m} for v, n, m in unit.marked if n == w.negated and supported(base, *v)]
            probs |= _mark_problems(frozenset(w.marks), accepts)
    for kind, item in items:
        if kind == "moment":
            same = [m for m in unit.moments if _moment_in(item[0], item[1], [m])]
            if same:
                probs |= _mark_problems(_said_marks(*item[2:]), [_accepted_marks(*m[2:]) for m in same])
            else:
                missing += 1
        elif not (item in unit.triples if kind == "triple" else item in unit.times):
            missing += 1
    if any(n not in unit.negators for n in negators):
        probs.add("unsupported_word")
    for claim in claims or ():
        if claim[2] == "unreadable":
            probs.add("unsupported_word")
        elif not _copula_holds(claim, unit):
            probs.add("copula_claim")
    return missing, sorted(probs, key=_CLAUSE_CODES.index)


def _clause_verdict(sentence: _Clause, units: list[_Unit], every: list[_Unit], free, printed) -> list[str]:
    """R80.2: what one sentence clause says beyond the one quote clause it must rest on. Its content words (not a
    connector, label or value word, unless negated), its negators, and its numbers, clock times and moments that a
    cited line prints (and no code value does) must all come from one unit, with the same negation; no unit has them
    all but the cited lines together do: `mixed_quotes`; nothing has them: `unsupported_word`."""
    content = [w for w in sentence.words if not w.negator and (w.negated or w.tail or not free(w.text))]
    negators = [w.negator for w in sentence.words if w.negator] + [w.tail for w in sentence.words if w.tail]
    items = ([("triple", t) for t in sentence.triples if printed("triple", t)]
             + [("time", t) for t in sentence.times if printed("time", t)]
             + [("moment", m) for m in sentence.moments if printed("moment", m)])
    claims = _claims(sentence)
    if not (content or negators or items or claims):
        return []
    best = None
    for unit in units:
        missing, probs = _judge(unit, content, negators, items, claims)
        if missing:
            continue
        if not probs:
            return []
        best = probs if best is None or len(probs) < len(best) else best
    if best is not None:
        return best
    covered = all(any(_judge(u, [w], [], [], None)[0] == 0 for u in every) for w in content) and \
        all(any(_judge(u, [], [], [i], None)[0] == 0 for u in every) for i in items)
    return ["mixed_quotes"] if covered and (content or items) else ["unsupported_word"]


def _span_units(text: str, spans, quotes: list[str], read: list[list[tuple[list, _Clause]]]) -> list[_Unit]:
    """R80.2: for a sentence clause holding quoted spans, one unit per cited quote a span lies in: the clauses of that
    quote the span's occurrences overlap."""
    units = []
    for q, cs in zip(quotes, read):
        picked = []
        for _, _, span in spans:
            for o in _occurrences(q, span):
                picked += [i for i, (ranges, _) in enumerate(cs) if any(a < o + len(span) and o < b for a, b in ranges)]
        if picked:
            units.append(_Unit([cs[i][1] for i in sorted(set(picked))], q))
    return units


def _occurrences(text: str, part: str) -> list[int]:
    out, i = [], text.find(part)
    while part and i >= 0:
        out.append(i)
        i = text.find(part, i + 1)
    return out


def _span_keeps_negation(quote: str, a: int, b: int) -> bool:
    """R80.8: the occurrence quote[a:b] of a quoted span starts at a word's start, ends at a word's end (or leaves
    only particles of it), and no word it covers is turned over by a negator outside it (the 마십시오 after 중단하지,
    the 없습니다 after 드실 수, a standalone 안 or 못 before it)."""
    words = read_words(quote)
    inside = [i for i, w in enumerate(words) if w.start < b and w.end > a]
    if not inside:
        return True
    first, last = words[inside[0]], words[inside[-1]]
    if first.start < a or (last.end > b and quote[last.start:b] not in _bare(last.text)):
        return False
    return not any(words[i].negated and words[i].by not in inside for i in inside)


def _spans_cut_negation(spans, quotes: list[str]) -> bool:
    """A quoted span that occurs in a cited quote only where it cuts a word or a negation off (R80.8)."""
    for _, _, span in spans:
        hits = [(q, o) for q in quotes for o in _occurrences(q, span)]
        if hits and not any(_span_keeps_negation(q, o, o + len(span)) for q, o in hits):
            return True
    return False


def support_problems(text: str, quotes: list[str], labels: list[str] = (), values: list[str] = ()) -> list[str]:
    """R45 and R80, what a model sentence or memo says beyond the lines it cites, in this order:
    - `action_claim`: it claims something was sent, approved, changed, set or booked;
    - `imperative`: outside a quoted span, a word ending in 세요, 십시오, 하라, 해라 or 하자, or an obligation final
      (…야 합니다/해요/한다/함/됩니다/돼요); reported speech (…하라고, …해야 한다고 적혀 있습니다) is allowed;
    - `polarity_unsupported`: a result word (양성/음성, 정상/비정상/이상, 검출/미검출/불검출, 있음/없음, 적합/부적합) that no
      cited quote prints without its opposite; a number's 이상/이하 and 적혀 있음 are no result words (R76);
    - `span_cuts_negation`: a quoted span that cuts a quote word or leaves its negation outside (R80.8);
    - then clause by clause (lexicon.clauses; a span's clause rests on the clauses of a quote the span lies in): every
      content word (lexicon.read_words, matched by lexicon.supported, prefix only), negator, number, clock time and
      moment of the clause must come from one quote clause with the same negation (`unsupported_word` when nothing
      has a word or a negator, `mixed_quotes` when only several lines together do, `negation_dropped`,
      `negation_unsupported`); each content word and dated moment carries the restriction (만, 뿐, 밖에) and boundary
      (부터, 까지) marks of the quote word or moment supporting it (R84, lexicon.particle_marks; no mark matches no
      mark; a range's start says 부터 or nothing, its end 까지): `particle_dropped` when the quote's mark is missing,
      `particle_unsupported` when the sentence adds one or swaps it; a 하다 predicate rests on a bare noun only where
      that noun ends its quote clause (`noun_as_instruction`); a copula claim "X … Y입니다" needs X printed right
      before Y (`copula_claim`);
    - `negation_dropped` too for a connector or label word said plainly where every cited clause negates it.
    Words of lexicon.CONNECTORS, of the cited sources' labels (CardRenderer.where) and code values are no content
    words unless negated. Numbers and clock times without a date keep R46 (memo_unverified); contacts are taken out
    first."""
    text, quotes, labels, values = (unicodedata.normalize("NFKC", text), _nfkc(quotes), _nfkc(labels),
                                    _nfkc(values))
    out = ["action_claim"] if ACTION_CLAIM.search(_flat(text)) else []
    spans = [(m.start(), m.end(), next(g for g in m.groups() if g is not None).strip()) for m in _QUOTED.finditer(text)]
    own = _blank(_blank_all(CONTACT, text), [(a, b) for a, b, _ in spans])
    if _OWN_IMPERATIVE.search(own):
        out.append("imperative")
    _, plain = _blank_moments(own)
    if not all(_result_printed(w, quotes) for w in RESULT_WORDS.findall(_result_text(plain))):
        out.append("polarity_unsupported")
    if _spans_cut_negation(spans, quotes):
        out.append("span_cuts_negation")
    read = []
    for q in quotes:
        qc = _blank_all(CONTACT, q)
        read.append([(r, _read_clause("".join(qc[a:b] for a, b in r))) for r in clauses(qc)])
    every = [_Unit([c], q) for q, cs in zip(quotes, read) for _, c in cs]
    whole = _Unit([c for cs in read for _, c in cs])
    shown = [_read_clause(v) for v in values]
    words_free = vocabulary_of(list(labels) + list(CONNECTORS))

    def free(word: str) -> bool:
        return supported(word, *words_free)

    def printed(kind: str, item) -> bool:
        if kind == "triple":
            return item in whole.triples and not any(item in v.triples for v in shown)
        if kind == "time":
            return item in whole.times and not any(item in v.times for v in shown)
        day, at = item[:2]
        return _moment_in(day, at, whole.moments) and not any(_moment_in(day, at, v.moments) for v in shown)

    found: list[str] = []
    said = []
    for r in clauses(own, [(a, b) for a, b, _ in spans]):
        sentence = _read_clause("".join(own[a:b] for a, b in r))
        sentence.raw = "".join(text[a:b] for a, b in r)  # a quoted value is read where it stands (R124)
        said.append(sentence)
        mine = [s for s in spans if any(a <= s[0] < b for a, b in r)]
        units = _span_units(text, mine, quotes, read) if mine else every
        found += _clause_verdict(sentence, units, every, free, printed)
    for sentence in said:
        for w in sentence.words:
            if not w.negator and not w.negated and not w.tail and free(w.text):
                matched = [(supported(w.text, *u.pos), supported(w.text, *u.neg)) for u in every]
                if any(n for _, n in matched) and not any(p for p, _ in matched):
                    found.append("negation_dropped")
    return out + sorted(set(found), key=_CLAUSE_CODES.index)


def ask_problems(text: str, quotes: list[str]) -> list[str]:
    """R45, the form of an ask_doctor item: a question (`ask_not_question` unless it ends in '?'), never an instruction
    (`ask_imperative`: a word ending in 세요, 십시오, 하라 or 해라) and no judgement its quotes do not print
    (`ask_evaluative`: 필요, 좋겠, 좋습니다, 주의, 위험, 안전, 괜찮). Quoted spans are the document's words, not the question's."""
    text = unicodedata.normalize("NFKC", text).strip()
    own = _QUOTED.sub(" ", text)
    flat_quotes = [_flat(q) for q in _nfkc(quotes)]
    out = [] if text.endswith("?") else ["ask_not_question"]
    if _IMPERATIVE.search(own):
        out.append("ask_imperative")
    if any(w in _flat(own) and not any(w in q for q in flat_quotes) for w in EVALUATIVE):
        out.append("ask_evaluative")
    return out


def memo_problems(text: str, evidence: list[str], labels: list[str] = (), values: list[str] = ()) -> list[str]:
    """Why a KakaoTalk memo the model drafted cannot be drafted ([] when it can), the first one the reason traced: a
    character that is not shown (R44), a link, e-mail address or phone number anywhere, even inside a quote (R47,
    `contact_info`), a number, unit, moment or quoted span its citations or code's values do not print (R46,
    `unverified`), a banned phrase in its own words (R83, `banned_phrase:<name>`, read as explain reads a model memo:
    NFKC, the text of a usable cited quote exempt), then what it says beyond its citations (R45 and R80,
    support_problems). The runner drops a memo with any of these and the decision stands without it (R83: a model memo
    never holds a decision for its wording); only a memo with a character that is not shown is handed on, for the
    verifier to hold (R44)."""
    if visible_problems(text):
        return ["invisible_characters"]
    plain = unicodedata.normalize("NFKC", text)
    out = ["contact_info"] if CONTACT.search(plain) else []
    out += ["unverified"] if memo_unverified(text, evidence, values) else []
    out += [f"banned_phrase:{name}" for name in _own_words_hits(plain, [q for q in map(_flat, evidence)
                                                                        if _quote_usable(q)])]
    return out + support_problems(text, evidence, labels, values)


def item_problems(text: str, quotes: list[str], *, labels: list[str] = (), max_chars: int = 120) -> list[str]:
    """Problems in one sentence the model wrote (prep-note or chat-answer item, proposal title), given the quotes it
    cites and the labels of their sources. The visible-text gate refuses it before any other check; the others read the
    NFKC text: length, banned phrases, R46 (memo_unverified), R45 and R80 (support_problems), a negating word no quote
    has (`negation_unsupported`, unless support_problems already found one), a causal word, contact information."""
    if visible_problems(text):
        return ["invisible_characters"]
    text, quotes = unicodedata.normalize("NFKC", text), _nfkc(quotes)
    out = ["too_long"] if len(text) > max_chars else []
    out += [f"banned_phrase:{name}" for name in _own_words_hits(text, quotes)]
    contact = bool(CONTACT.search(text))
    plain = CONTACT.sub(" ", text)
    out += memo_unverified(plain, quotes)
    out += support_problems(plain, quotes, labels)
    if NEGATION.search(text) and not any(NEGATION.search(q) for q in quotes) and "negation_unsupported" not in out:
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
    labels = [source.title, source.issuer] if source is not None else []
    out += [f"proposal_title:{problem}" for problem in item_problems(p.title, [p.citation.quote], labels=labels,
                                                                     max_chars=40)]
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
    model_memo = decision.memo_origin == "model"  # R74: only a memo the model drafted meets the model-text gate
    if model_memo:
        reasons += visible_problems(decision.kakao_draft)
    parts: list[str] = [unicodedata.normalize("NFKC", decision.kakao_draft) if model_memo else decision.kakao_draft]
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
    and only the citations that are verbatim and citable, so nothing unchecked is recorded or shown. A memo, code's or
    the model's, that carries a link, an e-mail address or a phone number anywhere is dropped and the decision and its
    card stay (R47)."""
    if explain(decision, tree, today=today, lead_days=lead_days, subject_id=subject_id):
        return dataclasses.replace(decision, decision="hold", reason_code="unverified_output", gate="verifier",
                                   verified=False, kakao_draft="", card=None, proposal=None,
                                   citations=checked_citations(decision, tree))
    checked = dataclasses.replace(decision, verified=decision.decision in ("act", "ask"))
    if CONTACT.search(unicodedata.normalize("NFKC", checked.kakao_draft)):
        return dataclasses.replace(checked, kakao_draft="", approval="")
    return checked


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
