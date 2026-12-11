"""Photo frames and the code stage. A phone photo or a glasses frame arrives as already-read text lines; code (not the
device, not a model) decides what kind of photo it is and, item by item, whether a printed menu/label line overlaps the
person's own allergy records or the time windows of their own prep instructions (windows.py). Genetics are never read.
Lines read below the confidence threshold are never quoted, matched or cited; instruction-like lines are data."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from .lexicon import CROSS_CONTACT, norm, tokens
from .model import Citation, QueryItem, Source, Tree
from .rules import NOT_AN_ALLERGY_NOW
from .sources._common import ALLERGENS, instruction_lines
from .windows import active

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


@dataclass(frozen=True)
class MenuItem:
    name: str
    line: int                        # 1-based position in Frame.lines (the photo's own lines, readable or not)
    printed: tuple[int, ...]         # 1-based Frame.lines positions of the readable, non-instruction lines printed for it


def load_frame(path: Path) -> Frame:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    lines = tuple((unicodedata.normalize("NFC", str(x["text"])).strip(), None if x.get("conf") is None else float(x["conf"]))
                  for x in raw["lines"])
    return Frame(str(raw["frame_id"]), str(raw.get("place", "")), dict(raw.get("ocr", {})), lines)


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


def josa_iga(word: str) -> str:
    last = word[-1:]
    return "이" if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 else "가"


def _person_allergens(tree: Tree) -> dict[str, tuple[str, Citation]]:
    """Active allergy ids from the person's own allergy records -> (printed word, citation of that record)."""
    out: dict[str, tuple[str, Citation]] = {}
    for a in tree.sources("allergy"):
        if a.status in NOT_AN_ALLERGY_NOW:
            continue
        for fact in a.facts:
            if fact.key == "allergy.substance" and fact.code.startswith("ALLERGEN:") and fact.quote.text:
                out.setdefault(fact.code[9:], (fact.value, Citation(a.source_id, fact.quote.text)))
    return out


def _hit(text: str, ids: dict) -> tuple[str, str] | None:
    """(the person's recorded allergen word, the printed token holding it). A token holds the word when it contains it:
    2+ syllable words anywhere in the token (땅콩버터빵), 1-syllable words (게, 굴, 잣, 밀) only at its start, so 가게 and
    맛있게 never match 게. Only the person's own allergen words are read this way, never the prep foods."""
    words = sorted((w for w, i in ALLERGENS.items() if i in ids), key=len, reverse=True)
    for t in tokens(text):
        for w in words:
            if (w in t) if len(w) >= 2 else t.startswith(w):
                return w, t
    return None


def _origin_start(f: Frame) -> int | None:
    return next((i for i, (t, _) in enumerate(f.lines, 1) if t and not _is_instruction(t) and t.startswith("원산지")), None)


def code_states(f: Frame, kind: str, src: Source, tree: Tree, at: datetime) -> tuple[list[QueryItem], int, int]:
    """(items, excluded instruction lines, unreadable lines). Per item the first match wins: record_match, may_contain,
    (label_interaction: Task 18, not yet), instruction_window, instruction_suggests, else no_overlap_printed. An item whose own
    line was read below the threshold is `unreadable` first: its text cannot be quoted, so nothing can be matched on it."""
    excluded = sum(1 for t, c in f.lines if _readable(c) and _is_instruction(t))
    unreadable = sum(1 for _, c in f.lines if not _readable(c))
    if kind not in ("restaurant", "franchise_bakery", "package"):
        return [], excluded, unreadable
    allergens = _person_allergens(tree)
    clauses = active(tree, at)
    good = set(_good(f))
    # lines that could belong to an item but were not read: any for a package; the origin section's for a menu
    lost = [i for i, (t, c) in enumerate(f.lines, 1) if t and not _readable(c)]
    header = _origin_start(f)
    lost_origin = [i for i in lost if header is not None and i > header and not _PRICE.search(f.lines[i - 1][0])]

    def cite(n: int) -> Citation | None:
        text = f.lines[n - 1][0]
        return Citation(src.source_id, text) if n in good and text in src.text else None

    items: list[QueryItem] = []
    for m in menu_items(f, kind):
        if m.line not in good:
            items.append(QueryItem(m.name, m.line, "unreadable", (), "사진에서 이 줄을 읽지 못했습니다"))
            continue
        own = [m.line, *(n for n in m.printed if n != m.line)]
        texts = {n: f.lines[n - 1][0] for n in own}
        crossing = {n: next((p.search(t) for p in CROSS_CONTACT if p.search(t)), None) for n, t in texts.items()}
        found = next(((n, h) for n in own if crossing[n] is None and (h := _hit(texts[n], allergens))), None)
        if found:
            n, (word, token) = found
            cites = [cite(m.line)] + ([cite(n)] if n != m.line else []) + [allergens[ALLERGENS[word]][1]]
            items.append(QueryItem(m.name, m.line, "record_match", tuple(c for c in cites if c),
                                   f"표시된 '{token}'에 기록된 알레르기 낱말 '{word}'{josa_iga(word)} 들어 있습니다",
                                   f"직원에게 확인: {word}{josa_iga(word)} 들어가나요?"))
            continue
        found = next(((n, h) for n in own if crossing[n] and (h := _hit(crossing[n].group("w"), allergens))), None)
        if found:
            n, (word, token) = found
            cites = [cite(n), allergens[ALLERGENS[word]][1]]
            items.append(QueryItem(m.name, m.line, "may_contain", tuple(c for c in cites if c),
                                   f"같은 제조 시설 문구의 '{token}'에 기록된 알레르기 낱말 '{word}'{josa_iga(word)} 들어 있습니다",
                                   f"직원에게 확인: {word}{josa_iga(word)} 들어가나요?"))
            continue
        toks = [t for n in own for t in tokens(texts[n])]
        named = lambda c: any(norm(t, c.foods) in c.foods for t in toks)
        clause = next((c for c in clauses if c.direction == "restrict" and named(c)), None)             or next((c for c in clauses if c.direction == "only" and not named(c)), None)
        state = "instruction_window"
        if clause is None:
            state, clause = "instruction_suggests", next((c for c in clauses if c.direction == "suggest" and named(c)), None)
        if clause is None and kind == "package" and lost:
            items.append(QueryItem(m.name, m.line, "unreadable", (), "표시 줄 일부를 읽지 못했습니다"))
        elif clause is None and kind == "restaurant" and lost_origin:
            items.append(QueryItem(m.name, m.line, "unreadable", (), "원산지 표시 줄 일부를 읽지 못했습니다"))
        elif clause is None:
            items.append(QueryItem(m.name, m.line, "no_overlap_printed", (cite(m.line),), _NO_OVERLAP))
        else:
            items.append(QueryItem(m.name, m.line, state, (cite(m.line), Citation(clause.source_id, clause.quote)),
                                   f"안내문: '{clause.quote}'"))
    return items, excluded, unreadable
