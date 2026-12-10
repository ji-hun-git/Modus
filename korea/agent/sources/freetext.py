"""Korean text no parser understands (알림톡, 의무기록 사본, OCR로 읽은 스캔, 공지) -> one note Source with no facts.

Code extracts nothing from it: the agent reads the whole text and may cite only whole lines.
"""
from __future__ import annotations

from korea.agent.model import Source

from ._common import normalize_text

TITLE_CHARS = 40


def decode(data: bytes) -> str:
    """UTF-8 (with or without BOM), else CP949 (Windows Korean ANSI); anything else is not text we can read."""
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("text is neither UTF-8 nor CP949")


def parse_freetext(raw: str, filename: str) -> list[Source]:
    text = normalize_text(raw)
    if not text.strip():
        raise ValueError(f"empty text: {filename}")
    title = next(line.strip() for line in text.split("\n") if line.strip())[:TITLE_CHARS]
    return [Source(source_id=f"file:{filename}#1", branch="note", title=title, issuer="", text=text, recorded_day="",
                   identity=("file", "freetext", filename), facts=(), raw_format="freetext")]
