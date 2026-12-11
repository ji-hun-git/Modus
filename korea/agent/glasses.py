"""Photo frames and the code stage. A phone photo or a glasses frame arrives as already-read text lines; code (not the
device, not a model) decides what kind of photo it is and, item by item, whether a printed menu/label line overlaps the
person's own allergy records or the time windows of their own prep instructions (windows.py). Genetics are never read.
Lines read below the confidence threshold are never quoted, matched or cited; instruction-like lines are data."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
import dataclasses
from datetime import datetime
from pathlib import Path
from typing import Literal

from .cards import MODEL_MARK, CardRenderer
from .sources.foodsafety import LEAD, NOTE
from .lexicon import GLASSES_BANNED, LABEL_FOOD_WORDS, norm, split_cross_contact, tokens
from .model import Card, Citation, QueryAnswer, QueryItem, Source, Tree
from .rules import NOT_AN_ALLERGY_NOW
from .sources._common import ALLERGENS, ALLERGEN_TABLE, code_allergen_ids, instruction_lines, lines_with_offsets, token_allergens
from .verify import _flat, _on_instruction_line, _own_words_hits, visible_problems
from .windows import Clause, active

THRESHOLD = 0.6                      # OCR confidence below this is unreadable
PhotoKind = Literal["restaurant", "franchise_bakery", "package", "document", "unreadable"]

# [K2] which printed origin subject covers which dishes (밥·죽·누룽지 are 쌀 dishes, 배추김치 is a 김치, 두부류·콩비지·콩국수 are 콩 dishes);
# any other subject (돼지고기, 오징어, ...) attaches to items whose name contains it.
ORIGIN_USE = {"쌀": ("밥", "죽", "누룽지"), "배추김치": ("김치",), "콩": ("두부", "콩비지", "콩국수")}

# comma-grouped number with an optional 원 / ₩ (5,500 / 5,500원 / 5,500 원 / ₩5,500 / ₩ 5,500) or digits + 원; never a bare 4+ digit number (a year)
_PRICE = re.compile(r"(?:^|\s|(?=[₩￦]))(?:[₩￦]\s?)?(?:\d{1,3}(?:,\d{3})+(?:\s?원)?|\d+\s?원)$")
_NO_OVERLAP = "표시된 내용에서는 기록과 겹치는 것을 찾지 못했습니다(표시는 빠질 수 있습니다)"


@dataclass(frozen=True)
class Frame:
    frame_id: str
    place: str
    ocr: dict
    lines: tuple[tuple[str, float | None], ...]
    barcode: tuple[str, tuple[str, ...]] | None = None    # (13-digit code, response file names beside the frame file)


@dataclass(frozen=True)
class MenuItem:
    name: str
    line: int                        # 1-based position in Frame.lines (the photo's own lines, readable or not)
    printed: tuple[int, ...]         # 1-based Frame.lines positions of the readable, non-instruction lines printed for it


def load_frame(path: Path) -> Frame:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    lines = tuple((unicodedata.normalize("NFC", str(x["text"])).strip(), None if x.get("conf") is None else float(x["conf"]))
                  for x in raw["lines"])
    code = raw.get("barcode")
    barcode = (str(code["code"]), tuple(str(r) for r in code["responses"])) if isinstance(code, dict) else None
    return Frame(str(raw["frame_id"]), str(raw.get("place", "")), dict(raw.get("ocr", {})), lines, barcode)


def _readable(conf: float | None) -> bool:
    return conf is not None and conf >= THRESHOLD     # a line with no confidence is not trusted


def _is_instruction(text: str) -> bool:
    return bool(instruction_lines(text))


def _good(f: Frame) -> list[int]:
    """1-based positions of lines that can be read and are not instruction-like."""
    return [i for i, (t, c) in enumerate(f.lines, 1) if t and _readable(c) and not _is_instruction(t)]


def photo_kind(f: Frame) -> PhotoKind:
    if not any(_readable(c) for _, c in f.lines):
        return "unreadable"
    text = [f.lines[i - 1][0] for i in _good(f)]
    if any("— 알레르기:" in t for t in text):
        return "franchise_bakery"
    if any(t.startswith(("원재료명", "알레르기 유발물질")) for t in text):
        return "package"
    if any(_PRICE.search(t) or t.startswith("원산지") for t in text):
        return "restaurant"
    return "document"


def frame_source(f: Frame, kind: str) -> Source:
    text = "\n".join(t for t, c in f.lines if t and _readable(c))
    menu = kind in ("restaurant", "franchise_bakery", "package")
    return Source(source_id=f"photo:{f.frame_id}", branch="food" if menu else "note", title=f.place or f"사진 {f.frame_id}",
                  issuer=f.place, text=text, recorded_day="", identity=("photo", f.frame_id),
                  raw_format="photo-frame" if menu else "photo-ocr", facts=())


def _subject(text: str) -> str:
    return re.split(r"[:(（]", text)[0].strip()


def menu_items(f: Frame, kind: str) -> list[MenuItem]:
    clean = [i for i, (t, _) in enumerate(f.lines, 1) if t and not _is_instruction(t)]   # unreadable lines can still name an item
    good = set(_good(f))
    if kind == "restaurant":
        header = _origin_start(f)
        priced = [(i, _PRICE.sub("", f.lines[i - 1][0]).strip()) for i in clean if _PRICE.search(f.lines[i - 1][0])]
        origin = [i for i in good if header is not None and i > header and not _PRICE.search(f.lines[i - 1][0])]
        out = []
        for i, name in priced:
            attached = []
            for o in origin:
                subject = _subject(f.lines[o - 1][0])
                uses = ORIGIN_USE.get(subject)
                if (uses and any(u in name for u in uses)) or (not uses and subject and subject in name):
                    attached.append(o)
            out.append(MenuItem(name, i, tuple(attached)))
        return out
    if kind == "franchise_bakery":
        return [MenuItem(f.lines[i - 1][0].split("—")[0].strip(), i, (i,) if i in good else ())
                for i in clean if "— 알레르기:" in f.lines[i - 1][0]]
    if kind == "package":
        for i in clean:
            m = re.match(r"^제품명\s*:\s*(.+)$", f.lines[i - 1][0])
            if m:
                return [MenuItem(m.group(1).strip(), i, tuple(j for j in good if j != i))]
    return []


def josa(word: str, with_final: str, without_final: str) -> str:
    """The particle for a word: `with_final` after a final consonant, else `without_final` (은/는, 과/와, 이/가)."""
    last = word[-1:]
    return with_final if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 else without_final


def josa_iga(word: str) -> str:
    return josa(word, "이", "가")


def josa_ro(word: str) -> str:
    last = word[-1:]
    return "로" if not ("가" <= last <= "힣") or (ord(last) - 0xAC00) % 28 in (0, 8) else "으로"


def _person_allergens(tree: Tree) -> dict[str, tuple[str, Citation]]:
    """Active allergy ids from the person's own allergy records -> (printed word, citation of that record)."""
    out: dict[str, tuple[str, Citation]] = {}
    for a in tree.sources("allergy"):
        if a.status in NOT_AN_ALLERGY_NOW:
            continue
        for fact in a.facts:
            if fact.key == "allergy.substance" and fact.quote.text:
                for allergen_id in code_allergen_ids(fact.code):
                    out.setdefault(allergen_id, (fact.value, Citation(a.source_id, fact.quote.text)))
    return out


def uncompared_allergies(tree: Tree) -> tuple[str, ...]:
    """The person's own active allergy records that carry no code, as written: the code stage cannot compare them."""
    out = [f.value for a in tree.sources("allergy") if a.status not in NOT_AN_ALLERGY_NOW
           for f in a.facts if f.key == "allergy.substance" and not f.code and f.value]
    return tuple(dict.fromkeys(out))


@dataclass(frozen=True)
class Hit:
    """One recorded allergen found in a printed line: which, the person's own record text, the table word found in the
    printed token, that token, the line, and whether the line declares it (`contains`) or only names it as cross-contact
    (`may`, `phrase` is the index in lexicon.CROSS_CONTACT)."""
    allergen_id: str
    recorded: str
    found: str
    token: str
    line: int = 0
    kind: Literal["contains", "may"] = "contains"
    phrase: int = 0


def _hits(text: str, ids: dict) -> list[Hit]:
    """The recorded allergens a text holds, one per id. A token holds an allergen word by the one table of
    sources/_common.py (token_allergens): the longest word wins (밀크티 is 밀크, not 밀), 2+ syllable words are read anywhere
    in a token (땅콩버터빵), 1-syllable words (게, 굴, 잣, 밀) only at its start, and masked substrings (굴비, 스크랩) never
    match, so 가게 and 맛있게 never match 게. Only the person's own allergens are read this way, never the prep foods."""
    out: list[Hit] = []
    for t in tokens(text):
        for word, hit in token_allergens(t):
            out += [Hit(i, str(ids[i][0]), word, t) for i in hit if i in ids and all(i != o.allergen_id for o in out)]
    return out


def _hit_id(text: str, ids: dict) -> Hit | None:
    """The first of _hits, or None."""
    return next(iter(_hits(text, ids)), None)


def _hit(text: str, ids: dict) -> tuple[str, str] | None:
    """(the table word found, the printed token holding it); see _hits."""
    found = _hit_id(text, ids)
    return (found.found, found.token) if found else None


def read_lines(texts: dict[int, str], ids: dict) -> list[Hit]:
    """Every recorded allergen the printed lines name, once each: declared (`contains`) first, then those only named as
    cross-contact (`may`). A line is split by lexicon.split_cross_contact, the span before and after a cross-contact
    phrase is read as a declaration and the words the phrase names as cross-contact, never both; an allergen both declared
    and cross-contact reads as declared."""
    declared: list[Hit] = []
    cross: list[Hit] = []
    for n, text in texts.items():
        spans, words = split_cross_contact(text)
        for a, b in spans:
            declared += [dataclasses.replace(h, line=n, kind="contains") for h in _hits(text[a:b], ids)]
        for a, b, which in words:
            cross += [dataclasses.replace(h, line=n, kind="may", phrase=which) for h in _hits(text[a:b], ids)]
    out: list[Hit] = []
    for h in [*declared, *cross]:
        if all(h.allergen_id != o.allergen_id for o in out):
            out.append(h)
    return out


def label_kinds(lines: list[str], tree: Tree) -> dict[str, str]:
    """{recorded allergen id: `contains` or `may`} for printed label lines, read as the photo path reads them."""
    return {h.allergen_id: h.kind for h in read_lines(dict(enumerate(lines, 1)), _person_allergens(tree))}


def _says(h: Hit, place: str) -> str:
    """What the printed line says about one match, in words that never claim the label prints the recorded word: when the
    word found in the token is the record's own text it says so, else it names the printed word, how the code dictionary
    maps it and the record it meets."""
    own = re.sub(r"\(.*?\)", "", h.recorded).strip()
    if h.found == own:
        return f"{place} '{h.token}'에 기록된 알레르기 낱말 '{h.found}'{josa_iga(h.found)} 들어 있습니다"
    std = next(w for w, i in ALLERGENS.items() if i == h.allergen_id)
    printed = f"'{h.found}'" if h.token == h.found else f"'{h.token}'의 '{h.found}'"
    return (f"{place} {printed}{josa(h.found, '은', '는')} 코드 사전에서 {std}{josa_ro(std)} 대조되어 "
            f"기록된 알레르기 '{h.recorded}'{josa(h.recorded, '과', '와')} 겹칩니다")


def label_lines(tree: Tree) -> list[tuple[Citation, frozenset[str]]]:
    """Lines of the person's own drug-label sources (medication, e약은요 JSON) whose wording names a LABEL_FOOD_WORDS key,
    verbatim, with the menu words they cover. A key counts only at the start of a token of the line (음주하지, 술을; never
    수술, 기술). Instruction-like lines are never returned."""
    out: list[tuple[Citation, frozenset[str]]] = []
    for s in tree.sources("medication"):
        if s.raw_format != "mfds-json":
            continue
        skip = {n for n, _, _ in instruction_lines(s.text)}
        for n, (_, _, line) in enumerate(lines_with_offsets(s.text), 1):
            covered = frozenset(w for t in tokens(line) for k, ws in LABEL_FOOD_WORDS.items() if t.startswith(k) for w in ws)
            if covered and n not in skip:
                out.append((Citation(s.source_id, line), covered))
    return out


def _origin_start(f: Frame) -> int | None:
    return next((i for i, (t, _) in enumerate(f.lines, 1) if t and not _is_instruction(t) and t.startswith("원산지")), None)


def barcode_lines(sources: tuple[Source, ...] | list[Source]) -> list[Citation]:
    """The `원재료:` line of each C002 response source, each cited from its own source. Instruction-like lines are data."""
    out = []
    for s in sources:
        line = next((l for l in s.text.split("\n") if l.startswith(LEAD)), "") if s.raw_format == "foodsafety-c002" else ""
        if line and not _is_instruction(line):
            out.append(Citation(s.source_id, line))
    return out


def uses_barcode(kind: str, items: list[QueryItem], extra: list[Citation]) -> bool:
    """Whether a C002 line joined the printed lines of a package item that was read: any state but `unreadable`, so a
    `no_overlap_printed` answer carries the caveat too."""
    return bool(extra) and kind == "package" and any(i.state != "unreadable" for i in items)


_UNIT = re.compile(r"(?:ml|㎖|l|ℓ|cc|g|kg|개|잔|병|컵|팩|캔|oz)", re.I)
_WATER = ("생수", "먹는샘물", "정수", "미네랄워터")


def _name_tokens(name: str) -> list[str]:
    """The tokens of an item's name without its quantities ("500ml", "500 ml", "2잔", "1.5L")."""
    toks, out, i = tokens(name), [], 0
    while i < len(toks):
        t = toks[i]
        if re.fullmatch(r"\d+(?:\.\d+)?(?:ml|㎖|l|ℓ|cc|g|kg|개|잔|병|컵|팩|캔|oz)", t, re.I):
            i += 1
        elif re.fullmatch(r"\d+(?:\.\d+)?", t) and i + 1 < len(toks) and _UNIT.fullmatch(toks[i + 1]):
            i += 2
        else:
            out.append(t)
            i += 1
    return out


def _allowed_word(token: str, allowed) -> bool:
    return norm(token, allowed) in allowed or ("물" in allowed and norm(token, _WATER) in _WATER)


def code_states(f: Frame, kind: str, src: Source, tree: Tree, at: datetime,
                barcode: tuple[Source, ...] | list[Source] = ()) -> tuple[list[QueryItem], int, int]:
    """(items, excluded instruction lines, unreadable lines). Per item the first match wins: record_match, may_contain,
    label_interaction (a menu drink or milk word against the person's own drug-label wording), instruction_window, instruction_suggests, else no_overlap_printed. An item whose own
    line was read below the threshold is `unreadable` first: its text cannot be quoted, so nothing can be matched on it."""
    excluded = sum(1 for t, c in f.lines if _readable(c) and _is_instruction(t))
    unreadable = sum(1 for _, c in f.lines if not _readable(c))
    if kind not in ("restaurant", "franchise_bakery", "package"):
        return [], excluded, unreadable
    allergens = _person_allergens(tree)
    labels = label_lines(tree)
    clauses = active(tree, at)
    good = set(_good(f))
    # lines that could belong to an item but were not read: any for a package; the origin section's for a menu
    lost = [i for i, (t, c) in enumerate(f.lines, 1) if t and not _readable(c)]
    header = _origin_start(f)
    lost_origin = [i for i in lost if header is not None and i > header and not _PRICE.search(f.lines[i - 1][0])]

    extra = barcode_lines(barcode) if kind == "package" else []      # printed lines of the package that sit in a response source

    def cite(n: int) -> Citation | None:
        if n < 0:
            return extra[-n - 1]
        text = f.lines[n - 1][0]
        return Citation(src.source_id, text) if n in good and text in src.text else None

    items: list[QueryItem] = []
    menu = menu_items(f, kind)
    for m in menu:
        if m.line not in good:
            items.append(QueryItem(m.name, m.line, "unreadable", (), "사진에서 이 줄을 읽지 못했습니다"))
            continue
        own = [m.line, *(n for n in m.printed if n != m.line), *(-k for k in range(1, len(extra) + 1) if kind == "package")]
        texts = {n: (extra[-n - 1].quote if n < 0 else f.lines[n - 1][0]) for n in own}
        # every recorded allergen the lines name, each read once: declared (함유) before cross-contact (혼입), see read_lines
        hits = read_lines(texts, allergens)
        declared = [h for h in hits if h.kind == "contains"]
        maybe = [h for h in hits if h.kind == "may"]
        mixed = {n for n, t in texts.items() if split_cross_contact(t)[1]}
        if declared or maybe:
            if declared:
                basis = "; ".join(_says(h, "표시된 함유" if h.line in mixed else "표시된") for h in declared)
                if maybe:
                    basis += "; 혼입 표시: " + ", ".join(dict.fromkeys(h.found for h in maybe))
            else:
                basis = "; ".join(_says(h, "같은 제조 시설 문구의" if h.phrase == 0 else "혼입 가능 문구의") for h in maybe)
            cites = [c for h in hits for c in (cite(h.line), allergens[h.allergen_id][1])]
            if declared:
                cites = [cite(m.line), *cites]       # the item's own line leads, as it always has
            first = (declared or maybe)[0]
            items.append(QueryItem(m.name, m.line, "record_match" if declared else "may_contain",
                                   tuple(dict.fromkeys(c for c in cites if c)), basis,
                                   f"직원에게 확인: {first.found}{josa_iga(first.found)} 들어가나요?"))
            continue
        label = min(((c, w) for c, w in labels if any(norm(t, w) in w for t in tokens(texts[m.line]))), key=lambda cw: len(cw[0].quote), default=None)
        if label:     # several lines can match; the shortest is quoted, no ranking of what they say
            items.append(QueryItem(m.name, m.line, "label_interaction", tuple(c for c in (cite(m.line), label[0]) if c), "약 설명서 문구"))
            continue
        toks = [t for n in own for t in tokens(texts[n])]
        named = lambda c: any(norm(t, c.foods) in c.foods for t in toks)
        # an `only` clause (clear liquids only, fast) holds for the item unless every token of its own name is an allowed word
        # (a quantity such as 500ml or 2잔 is no token of the name; 생수, 먹는샘물, 정수 and 미네랄워터 are 물 when 물 is allowed)
        name_tokens = _name_tokens(m.name)
        outside = lambda c: not (c.foods and name_tokens and all(_allowed_word(t, c.foods) for t in name_tokens))
        # per instruction sheet, the clause that holds for this item: a restriction naming it, else an `only` window it is outside of,
        # else a suggestion naming it; a window beats a suggestion within one sheet
        found: list[Clause] = []
        for sid in dict.fromkeys(c.source_id for c in clauses):
            mine = [c for c in clauses if c.source_id == sid]
            pick = (next((c for c in mine if c.direction == "restrict" and named(c)), None)
                    or next((c for c in mine if c.direction == "only" and outside(c)), None)
                    or next((c for c in mine if c.direction == "suggest" and named(c)), None))
            if pick is not None:
                found.append(pick)
        clause = found[0] if found else None
        state = "instruction_suggests" if found and all(c.direction == "suggest" for c in found) else "instruction_window"
        # sheets that hold different things for the item (another direction or another window) are all quoted; the window shows
        disagree = len({(c.direction, c.start, c.end) for c in found}) > 1
        if clause is None and kind == "package" and lost:
            items.append(QueryItem(m.name, m.line, "unreadable", (), "표시 줄 일부를 읽지 못했습니다"))
        elif clause is None and kind == "restaurant" and lost_origin:
            items.append(QueryItem(m.name, m.line, "unreadable", (), "원산지 표시 줄 일부를 읽지 못했습니다"))
        elif clause is None:
            items.append(QueryItem(m.name, m.line, "no_overlap_printed", (cite(m.line),), _NO_OVERLAP))
        elif disagree:
            quotes = list(dict.fromkeys(c.quote for c in found))
            items.append(QueryItem(m.name, m.line, state, (cite(m.line), *(Citation(c.source_id, c.quote) for c in found)),
                                   "안내문끼리 다릅니다: " + " / ".join(f"'{q}'" for q in quotes)))
        else:
            items.append(QueryItem(m.name, m.line, state, (cite(m.line), Citation(clause.source_id, clause.quote)),
                                   f"안내문: '{clause.quote}'"))
    # [K2] an origin-board line can name recorded allergens and belong to no dish: it becomes an item of its own, naming each
    attached = {o for m in menu for o in m.printed}
    for o in (sorted(good) if kind == "restaurant" and header is not None else ()):
        if o > header and o not in attached and not _PRICE.search(f.lines[o - 1][0]) and (found := _hits(f.lines[o - 1][0], allergens)):
            named = ", ".join(f"'{h.token}'" for h in found)
            plain = ", ".join(h.token for h in found)
            items.append(QueryItem(f"원산지 {found[0].token}", o, "record_match",
                                   tuple(dict.fromkeys(c for c in (cite(o), *(allergens[h.allergen_id][1] for h in found)) if c)),
                                   f"원산지 표시에 {named}{josa_iga(found[-1].token)} 있습니다",
                                   f"직원에게 확인: 어느 메뉴에 {plain}{josa_iga(found[-1].token)} 들어가나요?"))
    return items, excluded, unreadable


# ---- agent_guess: the model's menu-name estimate (the model picks item, ingredient and two citations; code writes the words)
def guess_target(g: dict, items: list[QueryItem]) -> QueryItem | None:
    """The code item an estimate is about: the first item of that exact name that code left at `no_overlap_printed`."""
    name = g.get("item")
    return next((i for i in items if i.name == name and i.state == "no_overlap_printed"), None) if isinstance(name, str) else None


def _span(quote: str, whole: str) -> bool:
    """`quote` is a token-bounded span of `whole`: a substring whose tokens are a run of whole's own tokens."""
    q, w = tokens(quote), tokens(whole)
    return bool(q) and quote in whole and any(w[i:i + len(q)] == q for i in range(len(w) - len(q) + 1))


def _recorded_words(tree: Tree) -> set[str]:
    """The allergen words of the person's own active allergy facts: the table words whose ids are all recorded, and the
    tokens of the records that carry no code (키위), so an estimate may name those too."""
    ids = _person_allergens(tree)
    return {w for w, i in ALLERGEN_TABLE.items() if set(i) <= set(ids)} | {t for v in uncompared_allergies(tree) for t in tokens(v)}


def _record_words(source_id: str, quote: str, tree: Tree, clauses: list[Clause]) -> set[str]:
    """The words an estimate may name for this record-side quote ({} when the quote is not a record line): the parsed foods
    of an active restrict or suggest clause holding it as a token-bounded span, or the person's recorded allergen words
    when it is a token-bounded span of one of their active allergy facts."""
    words: set[str] = set()
    for c in clauses:
        if c.source_id == source_id and c.direction in ("restrict", "suggest") and _span(quote, c.quote):
            words |= set(c.foods)
    src = tree.source(source_id)
    if src is not None and src.branch == "allergy" and src.status not in NOT_AN_ALLERGY_NOW and             any(f.key == "allergy.substance" and f.quote.text and _span(quote, f.quote.text) for f in src.facts):
        words |= _recorded_words(tree)
    return words


def _guess_words(word: str) -> tuple[str, str]:
    """(basis, next step), written here from the checked ingredient word."""
    iga = josa_iga(word)
    return f"메뉴 이름으로 보아 {word}{iga} 들어갈 수 있음(표시 없음, 에이전트 추정)", f"직원에게 확인: {word}{iga} 들어가나요?"


def check_guess(g: dict, items: list[QueryItem], src: Source, tree: Tree, clauses: list[Clause]) -> list[str]:
    """Why an estimate cannot stand ([] when it can): the item is not one code left at `no_overlap_printed` (`not_open`);
    exactly one citation is the item's own printed line (`not_item_line`); the other is a token-bounded span of an active
    restrict or suggest clause or of the person's recorded allergy line (`not_record`); the ingredient is a whole token of
    that quote and one of the clause's parsed foods or the person's recorded allergen words (`ingredient_not_in_record`);
    the words code would show for it hold no glasses-banned word or banned phrase (`banned_word`). Each guess stands alone.
    The model's own strings (item and ingredient) meet the visible-text gate first (`invisible_characters`, R44)."""
    if any(isinstance(v, str) and visible_problems(v) for v in (g.get("item"), g.get("ingredient"))):
        return ["invisible_characters"]
    item = guess_target(g, items)
    if item is None:
        return ["not_open"]
    raw = g.get("citations")
    cites = [(str(c.get("source_id", "")), str(c.get("quote", ""))) for c in raw if isinstance(c, dict)]         if isinstance(raw, list) else []
    own = [c for c in cites if c[0] == src.source_id and item.citations and c[1] == item.citations[0].quote]
    if len(cites) != 2 or len(own) != 1:
        return ["not_item_line"]
    other = cites[1 - cites.index(own[0])]
    allowed = _record_words(other[0], other[1], tree, clauses)
    if not allowed:
        return ["not_record"]
    word = g.get("ingredient")
    if not isinstance(word, str) or word not in allowed or not any(norm(t, {word}) == word for t in tokens(other[1])):
        return ["ingredient_not_in_record"]
    shown = " ".join(_guess_words(word))
    for q in sorted({other[1], item.name, item.citations[0].quote}, key=len, reverse=True):
        shown = shown.replace(q, " ")
    if any(w in shown for w in GLASSES_BANNED) or _own_words_hits(shown, [_flat(other[1]), _flat(item.name)]):
        return ["banned_word"]
    return []


def guess_item(item: QueryItem, g: dict) -> QueryItem:
    """The checked estimate as the item's replacement: same name, line and citations plus the record-side citation; every
    sentence is written here from the checked ingredient word."""
    own = item.citations[0] if item.citations else None
    other = next(Citation(str(c["source_id"]), str(c["quote"])) for c in g["citations"]
                 if own is None or (c["source_id"], c["quote"]) != (own.source_id, own.quote))
    basis, step = _guess_words(str(g["ingredient"]))
    return dataclasses.replace(item, state="agent_guess", origin="model", citations=(*item.citations, other),
                               basis=basis, next_step=step)


# ---- the glasses view and the phone text, drawn from the same items ---------------------------------
# HUD: at most 3 lines and 2 items, in this priority; a symbol, the item name (6 characters at most) and a basis word.
HUD_ORDER = ("record_match", "may_contain", "label_interaction", "instruction_window", "agent_guess", "instruction_suggests")
HUD_SYMBOL = {"record_match": "!", "may_contain": "!", "label_interaction": "!", "instruction_window": "⏳",
              "agent_guess": "?", "instruction_suggests": "·"}
HUD_BASIS = {"record_match": "알레르기 기록", "may_contain": "혼입 표시", "label_interaction": "약 설명서",
             "instruction_window": "안내문 기간", "agent_guess": "추정", "instruction_suggests": "안내문 문장"}
STATE_LABEL = {"record_match": "기록과 겹침", "may_contain": "혼입 표시", "label_interaction": "약 설명서",
               "instruction_window": "안내문 기간", "agent_guess": "추정", "instruction_suggests": "안내문 문장",
               "unreadable": "읽지 못함", "no_overlap_printed": "표시에서 겹침 못 찾음"}
NAME_CHARS, MAX_HUD_LINES, MAX_HUD_ITEMS, TITLE_CHARS = 6, 3, 2, 14
MORE_ON_PHONE = "휴대폰에서 자세히"


def _short(name: str) -> str:
    return name if len(name) <= NAME_CHARS else name[:NAME_CHARS] + "…"


def hud_lines(items: list[QueryItem], unreadable: int = 0) -> tuple[str, ...]:
    """The glasses lines: up to 2 item lines by priority, then the count line. Lines the photo printed but code could not
    read get a line of their own (`읽지 못한 줄 n개`) whenever there are any, because such a line can leave every other
    item at `no_overlap_printed`; with one, only 1 item line is shown so the view stays within 3 lines."""
    shown = sorted((i for i in items if i.state in HUD_ORDER), key=lambda i: HUD_ORDER.index(i.state))
    # a photo with no menu items at all already says it could not be read; its unreadable lines add no line
    lost = [f"읽지 못한 줄 {unreadable}개"] if unreadable and items else []
    lines = [f"{HUD_SYMBOL[i.state]} {_short(i.name)} {HUD_BASIS[i.state]}" for i in shown[:MAX_HUD_ITEMS - len(lost)]]
    if not lines:
        lines = ["표시에서 겹침을 찾지 못했습니다" if any(i.state != "unreadable" for i in items) else "표시된 글을 읽지 못했습니다"]
    return (*lines, *lost, f"휴대폰에 메뉴 {len(items)}개 정리")


def reply_hud(card: Card | None) -> tuple[str, ...]:
    title = ""
    if card is not None:
        title = card.title if len(card.title) <= TITLE_CHARS else card.title[:TITLE_CHARS].rstrip() + "…"
    return ((title,) if title else ()) + (MORE_ON_PHONE,)


def phone_body(answer: QueryAnswer, cards: CardRenderer) -> str:
    """One paragraph per item (state, name, basis, marked when it is the agent's estimate, each cited line as the
    document says it, the next step), then the counts of lines code set aside or could not read."""
    paragraphs = []
    for i in answer.items:
        mark = MODEL_MARK if i.origin == "model" else ""
        parts = [f"{STATE_LABEL[i.state]} {i.name}: {i.basis}{mark}", *(cards.said(c) for c in i.citations)]
        paragraphs.append(" ".join(parts + ([i.next_step] if i.next_step else [])))
    notes = [" ".join([f"{m.text}.", *(cards.said(c) for c in m.citations)]) for m in answer.date_mismatch]
    notes += [f"안내문 문장 {answer.unread_instruction_lines}개는 읽지 못해 표시에 반영하지 않았습니다."] if answer.unread_instruction_lines else []
    notes += ([NOTE] if answer.barcode_note else []) + \
             ([f"지시문으로 보이는 줄 {answer.excluded_instruction_lines}개 제외"] if answer.excluded_instruction_lines else []) + \
             ([f"읽을 수 없는 줄 {answer.unreadable_lines}개"] if answer.unreadable_lines else []) + \
            [f"기록된 알레르기 '{text}'{josa(text, '은', '는')} 대조 낱말이 아니어서 코드로 대조하지 못했습니다." for text in answer.uncompared_allergies]
    return "\n\n".join(paragraphs) + ("\n" if paragraphs and notes else "") + "\n".join(notes)


def answer_problems(answer: QueryAnswer, tree: Tree) -> list[str]:
    """Why an answer must not be shown: a citation that is not verbatim or sits on an instruction-like line, a HUD of
    more than 3 lines, or wording of the agent's own (outside the quotes and printed names) that the glasses never say
    or that advises, reassures or diagnoses."""
    out: list[str] = []
    quotes: list[str] = []
    cited = [c for i in answer.items for c in i.citations] + [c for m in answer.date_mismatch for c in m.citations]
    for c in cited:
        src = tree.source(c.source_id)
        if src is None or not c.quote or c.quote not in src.text:
            out.append(f"citation_not_verbatim:{c.source_id}")
        elif _on_instruction_line(src.text, c.quote):
            out.append(f"citation_on_instruction_line:{c.source_id}")
        else:
            quotes.append(c.quote)
    if len(answer.hud) > MAX_HUD_LINES:
        out.append("hud_too_long")
    names = [n for i in answer.items for n in (i.name, _short(i.name))] + list(answer.uncompared_allergies)
    cards = CardRenderer(tree)
    own = [*answer.hud, phone_body(answer, cards)]
    # where a cited document came from is a label, not the agent's words: the exact `where` strings are set aside like quotes
    wheres = [cards.where(c.source_id) for c in cited]
    for text in own:
        for q in sorted(set(quotes + names + wheres), key=len, reverse=True):
            text = text.replace(q, " ")
        out += [f"glasses_banned:{w}" for w in GLASSES_BANNED if w in text]
    flat_quotes = [_flat(q) for q in quotes + names + wheres]
    for text in own:
        out += [f"banned_phrase:{name}" for name in _own_words_hits(text, flat_quotes)]
    return list(dict.fromkeys(out))
