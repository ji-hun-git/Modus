"""NHIS 일반건강검진 CSV (건강검진정보 public-dataset columns) -> one Source per row.

Values are kept exactly as printed; the unit comes from the header's last parenthesis.
"""
from __future__ import annotations

import csv
import io
import re

from korea.agent.model import Source

from ._common import TextBuilder, normalize_text, printed_day

UNITS = {"cm", "kg", "mmHg", "mg/dL", "g/dL", "IU/L", "U/L", "%", "mL/min/1.73m²"}
# column name without unit -> (fact key suffix, LOINC)
COLUMNS = {
    "신장": ("height", "8302-2"),
    "체중": ("weight", "29463-7"),
    "허리둘레": ("waist", "8280-0"),
    "수축기혈압": ("sbp", "8480-6"),
    "이완기혈압": ("dbp", "8462-4"),
    "식전혈당(공복혈당)": ("fasting_glucose", "1558-6"),
    "식전혈당": ("fasting_glucose", "1558-6"),
    "총콜레스테롤": ("total_cholesterol", "2093-3"),
    "트리글리세라이드": ("triglycerides", "2571-8"),
    "HDL콜레스테롤": ("hdl", "2085-9"),
    "LDL콜레스테롤": ("ldl", "13457-7"),
    "혈색소": ("hemoglobin", "718-7"),
    "요단백": ("urine_protein", "20454-5"),
    "혈청크레아티닌": ("creatinine", "2160-0"),
    "혈청지오티(AST)": ("ast", "1920-8"),
    "혈청지피티(ALT)": ("alt", "1742-6"),
    "감마지티피": ("ggt", "2324-2"),
}


def split_header(header: str) -> tuple[str, str]:
    match = re.fullmatch(r"(?P<name>.+)\((?P<unit>[^()]+)\)", header.strip())
    if match and match.group("unit") in UNITS:
        return match.group("name").strip(), match.group("unit")
    return header.strip(), ""


def parse(raw: str, filename: str) -> list[Source]:
    rows = list(csv.reader(io.StringIO(normalize_text(raw))))
    if len(rows) < 2:
        raise ValueError("checkup CSV has no data rows")
    header = [h.strip() for h in rows[0]]
    if "검진기관명" not in header or "검진일자" not in header:
        raise ValueError("checkup CSV lacks 검진기관명/검진일자 columns")
    sources = []
    for number, row in enumerate(rows[1:], 1):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(header):
            raise ValueError(f"checkup CSV row {number} has {len(row)} cells for {len(header)} columns")
        cells = dict(zip(header, (cell.strip() for cell in row)))
        issuer, day = cells["검진기관명"], printed_day(cells["검진일자"])
        doc = TextBuilder()
        doc.line("일반건강검진 결과")
        for column, value in zip(header, (cell.strip() for cell in row)):
            span = doc.field(column, value)
            name, unit = split_header(column)
            if name in COLUMNS and span:
                key, loinc = COLUMNS[name]
                doc.fact(span, f"checkup.{key}", "measurement", value, code=f"LOINC:{loinc}", day=day, unit=unit)
        text, facts = doc.build()
        sources.append(Source(source_id=f"file:{filename}#{number}", branch="checkup", title="일반건강검진 결과",
                              issuer=issuer, text=text, recorded_day=day,
                              identity=("file", "checkup", issuer, f"{filename}#{number}"),
                              facts=facts, raw_format="nhis-csv", synthetic=True))
    return sources
