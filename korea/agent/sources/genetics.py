"""Korean DTC genetic-test result sheet (plain text) -> one genetics Source.

Each result line is `GENE rsID GENOTYPE 결과구분`; the non-diagnostic notice line is kept as its own fact.
"""
from __future__ import annotations

import re

from korea.agent.model import Source

from ._common import labeled_value, lines_with_offsets, make_fact, normalize_text, printed_day

RESULT = re.compile(r"^(?P<call>(?P<gene>[A-Z0-9][A-Za-z0-9/-]*)\s+(?P<rs>rs\d+)\s+(?P<gt>[ACGTDI]{1,2}|[ACGT]/[ACGT]))\s+\S.*$")
NOTICE = re.compile(r"진단.{0,6}목적이?\s*(?:아닙니다|아님|아니)|진단을 목적으로 하지")


def looks_like(text: str) -> bool:
    return "유전자검사" in text and any(RESULT.match(line) for line in text.split("\n"))


def parse(raw: str, filename: str) -> list[Source]:
    text = normalize_text(raw)
    lines = lines_with_offsets(text)
    issuer = number = day = ""
    for _, _, line in lines:
        issuer = issuer or labeled_value(line, "검사기관") or ""
        number = number or labeled_value(line, "결과지 번호", "결과지번호", "검사번호") or ""
        day = day or printed_day(labeled_value(line, "검사일") or "")
    facts = []
    for start, end, line in lines:
        result = RESULT.match(line)
        if result:
            facts.append(make_fact(text, start, end, "dna.genotype", "genotype", result.group("call"),
                                   code=result.group("rs"), day=day))
        elif NOTICE.search(line):
            facts.append(make_fact(text, start, end, "dna.notice", "status", line, day=day))
    if not any(f.key == "dna.genotype" for f in facts):
        raise ValueError("DTC report without any `GENE rsID GENOTYPE` result line")
    title = re.sub(r"^\[합성\]\s*", "", lines[0][2]) if lines else "유전자검사 결과지"
    return [Source(source_id=f"file:{filename}#1", branch="genetics", title=title, issuer=issuer, text=text,
                   recorded_day=day, identity=("file", "genetics", issuer, number or filename),
                   facts=tuple(facts), raw_format="dtc-text", synthetic=True)]
