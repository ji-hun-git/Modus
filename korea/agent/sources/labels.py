"""Product labels and personal notes: MFDS e약은요 JSON, packaged-food label text, the person's own allergy note."""
from __future__ import annotations

from html.parser import HTMLParser
import re

from korea.agent.lexicon import read_text_of, split_cross_contact, split_list, split_spans
from korea.agent.model import Source

from ._common import (TextBuilder, allergen_code, ingredient_atc, labeled_value, lines_with_offsets, make_fact, nfc,
                      normalize_text, printed_day)

# e약은요 fields in reading order, with the Korean headings this app already uses (korea/medicine.js).
MFDS_SECTIONS = (
    ("efcyQesitm", "효능"),
    ("useMethodQesitm", "사용법"),
    ("atpnWarnQesitm", "사용 전 경고"),
    ("atpnQesitm", "사용상 주의사항"),
    ("intrcQesitm", "약·음식 상호작용"),
    ("seQesitm", "이상반응"),
    ("depositMethodQesitm", "보관법"),
)
ITEM_NAME = re.compile(r"^(?P<product>.+?)\((?P<ingredient>[^()]+)\)\s*$")
DECLARATION = re.compile(r"^\s*알레르기\s*유발\s*물질\s*(?:표시)?\s*:\s*(?P<body>.+?)\s*$")
_SENTENCE_END = re.compile(r"함유\.?|\.(?=\s|$)|(?:이|본)\s*제품은")    # where a declared list ends
_FIELD = re.compile(r"\s*[^\s:,，、]{1,12}\s*:\s*")                        # a leading `제품명:`-style label
_EDGE = " \t,，、·/."                                                     # taken off both ends of a declared list


class _Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, value):
        self.parts.append(value)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("p", "div"):
            self.parts.append("\n")


def _paragraphs(value) -> list[str]:
    parser = _Paragraphs()
    parser.feed(value or "")
    parser.close()
    return [line.strip() for line in nfc("".join(parser.parts)).splitlines() if line.strip()]


def looks_like_mfds(data) -> bool:
    return isinstance(data, dict) and isinstance(data.get("header"), dict) and isinstance(data.get("body"), dict)


def parse_mfds(data: dict, filename: str) -> list[Source]:
    if str(data["header"].get("resultCode")) not in {"00", "0"}:
        raise ValueError("MFDS response is not a normal service result")
    items = data["body"].get("items")
    if isinstance(items, dict):  # XML-converted responses wrap the list as {"item": [...]}
        items = items.get("item")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or not items:
        raise ValueError("MFDS response without items")
    sources = []
    for number, item in enumerate(items, 1):
        name, maker, seq = (nfc(str(item.get(k) or "").strip()) for k in ("itemName", "entpName", "itemSeq"))
        if not name or not seq:
            raise ValueError("MFDS item without itemName or itemSeq")
        parts = ITEM_NAME.match(name)
        ingredient = parts.group("ingredient") if parts else ""
        day = printed_day(str(item.get("updateDe") or ""))
        doc = TextBuilder()
        doc.line("의약품 설명서 (e약은요)")
        product_span = doc.field("제품명", name)
        doc.field("업체명", maker)
        doc.field("품목기준코드", seq)
        ingredient_span = doc.field("주성분", ingredient)
        for key, heading in MFDS_SECTIONS:
            for i, paragraph in enumerate(_paragraphs(item.get(key))):
                doc.line(f"{heading}: {paragraph}" if i == 0 else paragraph)
        doc.field("수정일", day)
        doc.fact(product_span, "med.product", "medication", name, day=day)
        atc = ingredient_atc(ingredient) if ingredient else ""
        if atc:
            doc.fact(ingredient_span, "med.ingredient", "ingredient", ingredient, code=f"ATC:{atc}", day=day)
        text, facts = doc.build()
        sources.append(Source(source_id=f"file:{filename}#{number}", branch="medication", title=name, issuer=maker,
                              text=text, recorded_day=day, identity=("file", "medication", maker, seq),
                              facts=facts, raw_format="mfds-json", synthetic=True))
    return sources


def looks_like_food(text: str) -> bool:
    return "원재료명" in text or any(DECLARATION.match(line) for line in text.split("\n"))


def parse_food(raw: str, filename: str) -> list[Source]:
    text = normalize_text(raw)
    lines = lines_with_offsets(text)
    product = issuer = number = ""
    facts = []
    declared_first = any(DECLARATION.match(line) for _, _, line in lines)
    for start, end, line in lines:
        product = product or labeled_value(line, "제품명") or ""
        issuer = issuer or labeled_value(line, "제조원", "제조사", "제조업소", "판매원") or ""
        number = number or labeled_value(line, "품목보고번호") or ""
        # A cross-contact phrase ("… 사용한 제품과 같은 제조 시설에서 제조", "… 혼입 가능") names what MAY be in the product: its
        # words are food.may_contain facts. Every other word of the label is declared (함유), on the 알레르기 유발물질 line
        # whatever it is, on any other line when it holds an allergen word (제품명: 우유맛 쿠키; R109). One span is read one
        # way (korea/agent/lexicon.py split_cross_contact), the same way the photo path reads it. The 알레르기 line is how
        # a label is recognised: without it only the cross-contact phrases are read. Spans are found in the line as read
        # (lexicon.read_text_of: "" for a non-ingredient field, an allergen word an absence word directly follows blanked
        # with it; R120, R122); a fact's value is the printed text of its span, its code is read from the same span.
        read = read_text_of(line)
        declared_spans, cross_spans = split_cross_contact(read)
        for a, b, _ in cross_spans:
            for i, j in split_spans(read, a, b):
                if any(c.isalnum() for c in read[i:j]):
                    facts.append((1, make_fact(text, start, end, "food.may_contain", "allergen", line[i:j],
                                               code=allergen_code(read[i:j]))))
        declaration = DECLARATION.match(line)
        if not declared_first:
            continue
        for a, b in declared_spans:
            a = max(a, declaration.start("body") if declaration else 0)
            cuts = [a, *(x for m in _SENTENCE_END.finditer(read, a, b) for x in m.span()), b]
            for s, e in zip(cuts[::2], cuts[1::2]):
                if not declaration and (field := _FIELD.match(read, s, e)):
                    s = field.end()                              # 제품명: 우유맛 쿠키 -> 우유맛 쿠키
                while s < e and read[s] in _EDGE:
                    s += 1
                while e > s and read[e - 1] in _EDGE:
                    e -= 1
                for i, j in split_spans(read, s, e):
                    if any(c.isalnum() for c in read[i:j]) and (declaration or allergen_code(read[i:j])):
                        facts.append((0 if declaration else 1, make_fact(text, start, end, "food.allergen", "allergen",
                                                                        line[i:j], code=allergen_code(read[i:j]))))
    facts = [f for _, f in sorted(facts, key=lambda x: x[0])]    # the declaration line's facts lead (stable)
    if not facts:
        raise ValueError("food label without an 알레르기 유발물질 declaration")
    return [Source(source_id=f"file:{filename}#1", branch="food", title=product or "식품 표시", issuer=issuer,
                   text=text, recorded_day="", identity=("file", "food", issuer, number or filename),
                   facts=tuple(facts), raw_format="food-text", synthetic=True)]


def looks_like_note(text: str) -> bool:
    first = text.split("\n", 1)[0]
    return "본인 메모" in first


def parse_note(raw: str, filename: str) -> list[Source]:
    text = normalize_text(raw)
    lines = lines_with_offsets(text)
    day = ""
    facts = []
    for start, end, line in lines:
        day = day or printed_day(labeled_value(line, "작성일") or "")
        body = labeled_value(line, "알레르기")
        if body is None:
            continue
        for word in (w.strip() for w in split_list(body, ",，、")):    # a record ends at a comma outside parentheses (R110)
            if not word:
                continue
            atc = ingredient_atc(word)
            code = allergen_code(word) or (f"ATC:{atc}" if atc else "")
            facts.append((start, end, word, code))
    if not facts:
        raise ValueError("personal note without an 알레르기: line")
    built = tuple(make_fact(text, s, e, "allergy.substance", "allergen", w, code=c, day=day) for s, e, w, c in facts)
    return [Source(source_id=f"file:{filename}#1", branch="allergy", title="본인 메모", issuer="본인", text=text,
                   recorded_day=day, identity=("file", "allergy", "본인", filename), facts=built,
                   raw_format="note-text", synthetic=True)]
