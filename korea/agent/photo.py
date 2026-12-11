"""Read one chat photo into the frame shape the glasses code works from (glasses.load_frame).

The only reader is the local Tesseract of report_ocr.recognize: no other engine and no network. When tesserocr or the
tessdata folder is missing on this machine the photo cannot be read and read_photo returns None; the caller says so.
"""
from __future__ import annotations

import hashlib

from .. import report_ocr
from .glasses import Frame


def read_photo(raw: bytes, frame_id: str) -> Frame | None:
    try:
        words = report_ocr.recognize(raw)["words"]
    except ImportError:  # tesserocr is not installed
        return None
    except RuntimeError:
        if report_ocr.DATA.is_dir():
            raise
        return None  # the tessdata folder is missing
    rows = sorted((w for w in words if str(w["s"]).strip()), key=lambda w: (w["y"], w["x"]))
    groups: list[list[dict]] = []
    for w in rows:
        if groups and abs(w["y"] - groups[-1][-1]["y"]) <= w["h"] / 2:
            groups[-1].append(w)
        else:
            groups.append([w])
    lines = tuple((" ".join(str(w["s"]).strip() for w in sorted(g, key=lambda w: w["x"])),
                   sum(w["confidence"] for w in g) / len(g) / 100) for g in groups)
    ocr = {"engine": "tesseract", "lang": "kor+eng", "image_sha256": hashlib.sha256(raw).hexdigest()}
    return Frame(frame_id, "", ocr, lines)
