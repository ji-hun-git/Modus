"""식품안전나라 Open API responses read from files ([K4]): C005 (barcode -> product report number) and C002 (report number
-> raw materials). Offline only: no address is called and no key is read. A response carries no allergy box and no
cross-contact wording, and its availability is the event that brought it (the caller's `at`), never a date inside it."""
from __future__ import annotations

from korea.agent.model import Source

from ._common import nfc

OK = "INFO-000"
SERVICE = {"c005": "C005", "c002": "C002"}
LEAD = "원재료: "
NOTE = "바코드 조회 응답의 원재료 줄에는 알레르기 표시란과 혼입 문구가 없습니다."


def _rows(data: dict, service: str) -> list[dict]:
    body = data.get(service) if isinstance(data, dict) else None
    if not isinstance(body, dict):
        raise ValueError(f"not a {service} response")
    result = body.get("RESULT")
    if not isinstance(result, dict) or result.get("CODE") != OK:
        raise ValueError(f"{service} response is not a normal service result")
    rows = body.get("row")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{service} response without rows")
    return rows


def parse_c005(data: dict) -> list[dict]:
    rows = _rows(data, "C005")
    for r in rows:
        if not r.get("BAR_CD") or not r.get("PRDLST_REPORT_NO") or not r.get("PRDLST_NM"):
            raise ValueError("C005 row without BAR_CD, PRDLST_REPORT_NO or PRDLST_NM")
    return rows


def parse_c002(data: dict) -> list[dict]:
    rows = _rows(data, "C002")
    for r in rows:
        if not r.get("PRDLST_REPORT_NO") or not r.get("PRDLST_NM") or not r.get("RAWMTRL_NM"):
            raise ValueError("C002 row without PRDLST_REPORT_NO, PRDLST_NM or RAWMTRL_NM")
    return rows


def response_source(kind: str, row: dict, frame_id: str, index: int = 1) -> Source:
    """One row as a food source. `kind` is `c005` or `c002`; the source says nothing about allergies. The row's own order
    number (RAWMTRL_ORDNO) or else its position `index` keeps rows of one report number apart."""
    if kind not in SERVICE:
        raise ValueError(f"unknown response kind {kind!r}")
    name, number = (nfc(str(row[k]).strip()) for k in ("PRDLST_NM", "PRDLST_REPORT_NO"))
    lines = [f"제품명: {name}", f"품목보고번호: {number}"]
    if kind == "c002":
        lines.append(f"{LEAD}{nfc(str(row['RAWMTRL_NM']).strip())}")
    order = str(row.get("RAWMTRL_ORDNO") or index).strip() if kind == "c002" else str(index)
    return Source(source_id=f"barcode:{frame_id}:{kind}:{number}:{order}", branch="food", title=f"식품안전나라 {SERVICE[kind]} 응답 {name}",
                  issuer="식품안전나라",
                  text="\n".join(lines), recorded_day="", identity=("barcode", frame_id, kind, number, order), facts=(),
                  raw_format=f"foodsafety-{kind}", synthetic=True)
