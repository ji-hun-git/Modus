"""Source parsers: one fixture file in a real format -> list[Source] with verbatim quote spans.

load_any() dispatches by extension, then by content. Documents are data: nothing in them is executed,
fetched or followed. Unknown extensions raise ValueError instead of being guessed; a .txt no parser accepts is read as free text. JSON decimals are read as their
printed strings, so a value is never re-printed differently from the document.
"""
from __future__ import annotations

import json
from pathlib import Path

from korea.agent.model import Source

from . import calendar, fhir, genetics, health_connect, labels, nhis, rules_text
from ._common import normalize_text
from .freetext import decode, parse_freetext

__all__ = ["load_any"]

MAX_BYTES = 2_000_000


def load_any(path: Path) -> list[Source]:
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"source file not found: {path.name}")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"source file too large: {path.name}")
    suffix = path.suffix.lower()
    data_bytes = path.read_bytes()
    raw = decode(data_bytes) if suffix == ".txt" else data_bytes.decode("utf-8-sig")
    if suffix == ".json":
        data = json.loads(raw, parse_float=str)  # decimals keep their printed form ("0.60" stays "0.60")
        if isinstance(data, dict) and "resourceType" in data:
            return fhir.parse(data)
        if isinstance(data, dict) and isinstance(data.get("changes"), list):
            return health_connect.parse(data, path.name)
        if labels.looks_like_mfds(data):
            return labels.parse_mfds(data, path.name)
    elif suffix == ".csv":
        return nhis.parse(raw, path.name)
    elif suffix == ".ics":
        return calendar.parse(raw, path.name)
    elif suffix == ".txt":
        text = normalize_text(raw)
        if rules_text.looks_like(text):
            return rules_text.parse(raw, path.name)
        if genetics.looks_like(text):
            return genetics.parse(raw, path.name)
        if labels.looks_like_food(text):
            return labels.parse_food(raw, path.name)
        if labels.looks_like_note(text):
            return labels.parse_note(raw, path.name)
        return parse_freetext(raw, path.name)
    raise ValueError(f"unsupported source format: {path.name}")
