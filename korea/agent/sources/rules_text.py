"""Official rule excerpt (암검진 실시기준) -> one note Source with the colorectal second-stage deadline sentence.

A file whose first line starts with `확인 필요:` was not verified against the official text: it is kept as a
preliminary Source with no deadline fact, so nothing downstream can cite unverified wording.
"""
from __future__ import annotations

import re

from korea.agent.model import Source

from ._common import lines_with_offsets, make_fact, normalize_text, printed_day

UNVERIFIED = "확인 필요:"
NOTICE = re.compile(r"(?P<issuer>보건복지부)고시\s*(?P<number>제\s*\d{4}-\d+\s*호)")
EFFECTIVE = re.compile(r"\[시행\s*(?P<day>[^\]]+)\]")
SENTENCE = re.compile(r"[^.。]*?대장암[^.。]*?2단계[^.。]*?\d{1,2}월\s*말?[^.。]*?다\.")


def looks_like(text: str) -> bool:
    head = text.split("\n", 3)[:3]
    return text.startswith(UNVERIFIED) or any("실시기준" in line for line in head)


def parse(raw: str, filename: str) -> list[Source]:
    text = normalize_text(raw)
    verified = not text.startswith(UNVERIFIED)
    notice = NOTICE.search(text)
    effective = EFFECTIVE.search(text)
    issuer = notice.group("issuer") if notice else "보건복지부"
    number = issuer + "고시 " + re.sub(r"\s+", "", notice.group("number")) if notice else filename
    day = printed_day(effective.group("day")) if effective else ""
    title = "암검진 실시기준"
    facts = []
    if verified:
        for start, _, line in lines_with_offsets(text):
            article = re.match(r"^(제\d+조\([^)]*\))", line)
            for match in SENTENCE.finditer(line):
                sentence = match.group(0).strip()
                offset = start + match.start() + (len(match.group(0)) - len(match.group(0).lstrip()))
                facts.append(make_fact(text, offset, offset + len(sentence), "rule.colorectal_second_stage",
                                       "deadline", sentence))
                if article:
                    title = f"암검진 실시기준 {article.group(1)}"
        if not facts:
            raise ValueError("rule text without the colorectal second-stage sentence")
    return [Source(source_id=f"file:{filename}#1", branch="note", title=title, issuer=issuer, text=text,
                   recorded_day=day, identity=("file", "note", issuer, number),
                   status="final" if verified else "preliminary", facts=tuple(facts), raw_format="rule-text",
                   synthetic=False)]
