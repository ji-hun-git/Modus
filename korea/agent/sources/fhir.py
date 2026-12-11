"""FHIR R4 (HINS MyHealthWay IG 1.0.1) resources and searchset Bundles -> Source objects.

Canonical text is a deterministic Korean `label: value` rendering in the style of korea/myhealthway.js read().
It is built only from clinical fields (never meta), so a re-delivered resource with different key order,
whitespace or meta renders to the same text and hash. One Source per entry resource.
"""
from __future__ import annotations

import base64
import binascii
import re

from korea.agent.model import Source

from ._common import TextBuilder, allergen_code, find_ingredients, ingredient_atc, kst_day, nfc

EDI_PROC = "http://www.hl7korea.or.kr/CodeSystem/hira-edi-procedure"
EDI_MED = "http://www.hl7korea.or.kr/CodeSystem/hira-edi-medication"
ATC = "http://www.whocc.no/atc"
CONTEXT_TYPES = {"Patient", "Organization", "Practitioner", "PractitionerRole", "Encounter", "Endpoint", "OperationOutcome"}
REPORT_STATUS = {"final": "최종", "amended": "정정", "corrected": "정정", "appended": "추가", "preliminary": "예비",
                 "partial": "부분", "registered": "접수", "cancelled": "취소", "entered-in-error": "입력 오류"}
RX_STATUS = {"active": "진행 중", "completed": "완료", "stopped": "중단됨", "on-hold": "보류", "cancelled": "취소",
             "draft": "초안", "entered-in-error": "입력 오류", "unknown": "알 수 없음"}
ALLERGY_CATEGORY = {"medication": "약물", "food": "식품", "environment": "환경", "biologic": "생물학적 제제"}
CLINICAL = {"active": "활성", "inactive": "비활성", "resolved": "해소"}
VERIFICATION = {"confirmed": "확인됨", "unconfirmed": "미확인", "refuted": "반박됨", "entered-in-error": "입력 오류"}
PRODUCT = re.compile(r"^(?P<product>[^()]+?)\((?P<ingredient>[^()]+)\)(?:_\((?P<strength>[^()]+)\))?$")
NUMBERED = re.compile(r"^\s*\d{1,2}[.)]\s+(?P<body>\S.*)$")
PLAN = re.compile(r"^\s*(?:향후 계획|추후 계획|계획|권고)\s*:\s*(?P<body>\S.*)$")


def parse(data: dict) -> list[Source]:
    if not isinstance(data, dict) or "resourceType" not in data:
        raise ValueError("not a FHIR resource")
    if data["resourceType"] != "Bundle":
        return [read_resource(data)]
    sources = []
    for entry in data.get("entry") or []:
        resource = entry.get("resource")
        if not isinstance(resource, dict):
            raise ValueError("Bundle entry without resource")
        if (entry.get("search") or {}).get("mode") == "outcome" or resource.get("resourceType") in CONTEXT_TYPES:
            continue
        sources.append(read_resource(resource))
    return sources


def read_resource(r: dict) -> Source:
    kind = r.get("resourceType")
    reader = READERS.get(kind)
    if reader is None:
        raise ValueError(f"unsupported FHIR resource type: {kind}")
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", str(r.get("id") or "")):
        raise ValueError(f"{kind} without a valid id")
    identifier = _identifier(r)
    issuer = nfc(((identifier.get("assigner") or {}).get("display") or "").strip())
    doc = TextBuilder()
    title, branch, day, status = reader(r, doc, issuer, identifier["value"])
    text, facts = doc.build()
    return Source(source_id=f"fhir:{kind}/{r['id']}", branch=branch, title=title, issuer=issuer, text=text,
                  recorded_day=day, identity=("fhir", kind, identifier["system"], identifier["value"]),
                  status=status, facts=facts, raw_format="fhir-r4", synthetic=True)


def _identifier(r: dict) -> dict:
    for identifier in r.get("identifier") or []:
        if isinstance(identifier, dict) and identifier.get("system") and identifier.get("value"):
            return identifier
    raise ValueError(f"{r.get('resourceType')}/{r.get('id')} has no identifier with system and value")


def _coding(concept: dict | None, system: str) -> dict | None:
    for coding in (concept or {}).get("coding") or []:
        if coding.get("system") == system and coding.get("code"):
            return coding
    return None


def _code_name(concept: dict | None, system: str, fallback: str) -> tuple[str, str]:
    coding = _coding(concept, system) or {}
    name = coding.get("display") or (concept or {}).get("text") or fallback
    return coding.get("code", ""), name


def _attachment_lines(attachment: dict) -> list[str]:
    content_type = (attachment.get("contentType") or "").lower()
    if not content_type.startswith("text/plain"):
        raise ValueError(f"attachment is not text/plain: {content_type or 'missing'}")
    if "data" not in attachment:
        raise ValueError("attachment has no inline data (URLs are never fetched)")
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", attachment["data"]), validate=True)
        text = raw.decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise ValueError("attachment data is not base64 UTF-8 text") from exc
    lines = [line.rstrip() for line in nfc(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _observation(r, doc, issuer, number):
    code, name = _code_name(r.get("code"), EDI_PROC, "검사")
    fit = code == "D0319"
    title = "분변잠혈검사 결과지" if fit else "검사 결과지"
    day = kst_day(r.get("effectiveDateTime"))
    doc.line(title)
    doc.field("발행기관", issuer)
    doc.field("검진번호" if fit else "검사번호", number)
    doc.field("검사일", day)
    doc.field("발행일", kst_day(r.get("issued")))
    doc.field("검사명", f"{name} (EDI {code})" if code else name)
    value = _observation_value(r)
    span = doc.field("분변잠혈검사 결과" if fit else "검사 결과", value)
    if fit:
        doc.fact(span, "fit.result", "result", value, code="EDI:D0319", day=day)
    return title, "hospital", day, r.get("status", "")


def _observation_value(r: dict) -> str:
    if "valueString" in r:
        return str(r["valueString"])
    if "valueQuantity" in r:
        q = r["valueQuantity"]
        return f"{q.get('value', '')} {q.get('unit', '')}".strip()
    if "valueCodeableConcept" in r:
        concept = r["valueCodeableConcept"]
        return concept.get("text") or next((c.get("display", "") for c in concept.get("coding") or []), "")
    return ""


def _procedure(r, doc, issuer, number):
    code, name = _code_name(r.get("code"), EDI_PROC, "시술")
    scope = code == "E7660"
    title = "대장내시경 결과지" if scope else "시술 기록"
    day = kst_day(r.get("performedDateTime") or (r.get("performedPeriod") or {}).get("start"))
    doc.line(title)
    doc.field("발행기관", issuer)
    doc.field("검사번호", number)
    doc.field("검사일", day)
    doc.field("검사명", f"{name} (EDI {code})" if code else name)
    for note in r.get("note") or []:
        value = note.get("text", "")
        span = doc.field("내시경 소견" if scope else "소견", value)
        if scope:
            doc.fact(span, "scope.finding", "finding", value, code="EDI:E7660", day=day)
    return title, "hospital", day, r.get("status", "")


def _diagnostic_report(r, doc, issuer, number):
    code, name = _code_name(r.get("code"), EDI_PROC, "검사 보고서")
    pathology = code == "C1561"
    title = "조직병리 보고서" if pathology else "검사 보고서"
    day = kst_day(r.get("effectiveDateTime"))
    status = r.get("status", "")
    doc.line(title)
    doc.field("발행기관", issuer)
    doc.field("병리번호" if pathology else "보고서 번호", number)
    doc.field("검사 유효일", day)
    doc.field("발행일", kst_day(r.get("issued")))
    doc.field("보고 상태", f"{REPORT_STATUS.get(status, status)} ({status})")
    doc.field("검사명", f"{name} (EDI {code})" if code else name)
    contained = {c.get("id"): c for c in r.get("contained") or [] if c.get("resourceType") == "Specimen"}
    for ref in r.get("specimen") or []:
        specimen = contained.get((ref.get("reference") or "").lstrip("#"))
        if specimen:
            doc.field("검체 채취일", kst_day((specimen.get("collection") or {}).get("collectedDateTime")))
            doc.field("검체", (specimen.get("type") or {}).get("text"))
    conclusion = r.get("conclusion", "")
    span = doc.field("병리 결과" if pathology else "결론", conclusion)
    if pathology:
        doc.fact(span, "path.conclusion", "finding", conclusion, code="EDI:C1561", day=day)
    for form in r.get("presentedForm") or []:
        doc.line("첨부 원문:")
        for line in _attachment_lines(form):
            span = doc.line(line)
            plan = PLAN.match(line)
            if pathology and plan:
                doc.fact(span, "path.plan", "plan", plan.group("body"), day=day)
    return title, "hospital", day, status


def _medication_request(r, doc, issuer, number):
    concept = r.get("medicationCodeableConcept") or {}
    edi = _coding(concept, EDI_MED) or {}
    atc = _coding(concept, ATC) or {}
    display = edi.get("display") or concept.get("text") or ""
    parts = PRODUCT.match(display)
    product = parts.group("product") if parts else display
    ingredient = parts.group("ingredient") if parts else atc.get("display", "")
    day = kst_day(r.get("authoredOn"))
    status = r.get("status", "")
    title = "처방 기록"
    doc.line(title)
    doc.field("발행기관", issuer)
    doc.field("처방번호", number)
    doc.field("처방일", day)
    product_span = doc.field("약품명", product)
    ingredient_span = doc.field("주성분", ingredient)
    doc.field("규격", parts.group("strength") if parts else "")
    doc.field("약품코드", f"{edi['code']} (HIRA EDI)" if edi else "")
    doc.field("ATC 코드", atc.get("code"))
    for dosage in r.get("dosageInstruction") or []:
        doc.field("용법", dosage.get("text"))
    supply = ((r.get("dispenseRequest") or {}).get("expectedSupplyDuration") or {})
    if supply.get("value") is not None:
        doc.field("처방 일수", f"{supply['value']}{supply.get('unit', '')}")
    doc.field("처방 상태", f"{RX_STATUS.get(status, status)} ({status})")
    if edi:
        doc.fact(product_span, "med.product", "medication", product, code=f"KD:{edi['code']}", day=day)
    atc_code = atc.get("code") or (ingredient_atc(ingredient) if ingredient else "")
    if atc_code and ingredient:
        doc.fact(ingredient_span, "med.ingredient", "ingredient", ingredient, code=f"ATC:{atc_code}", day=day)
    return title, "medication", day, status


def _allergy(r, doc, issuer, number):
    concept = r.get("code") or {}
    atc = _coding(concept, ATC) or {}
    substance = concept.get("text") or atc.get("display", "")
    day = kst_day(r.get("recordedDate"))
    clinical = ((_first_coding(r.get("clinicalStatus")) or {}).get("code") or "")
    verification = ((_first_coding(r.get("verificationStatus")) or {}).get("code") or "")
    title = "알레르기 기록"
    doc.line(title)
    doc.field("발행기관", issuer)
    doc.field("기록번호", number)
    doc.field("기록일", day)
    doc.field("분류", ", ".join(ALLERGY_CATEGORY.get(c, c) for c in r.get("category") or []))
    span = doc.field("알레르기 물질", substance)
    doc.field("물질 코드", f"ATC {atc['code']}" if atc else "")
    for reaction in r.get("reaction") or []:
        for manifestation in reaction.get("manifestation") or []:
            doc.field("반응", manifestation.get("text") or (_first_coding(manifestation) or {}).get("display"))
    doc.field("발생 시기", r.get("onsetString") or kst_day(r.get("onsetDateTime")))
    doc.field("임상 상태", f"{CLINICAL.get(clinical, clinical)} ({clinical})" if clinical else "")
    doc.field("확인 상태", f"{VERIFICATION.get(verification, verification)} ({verification})" if verification else "")
    # every record keeps its fact with the text as written; the code is "" when no table word is in the text (갑각류(새우, 게) codes as 게 and 새우)
    code = f"ATC:{atc['code']}" if atc else allergen_code(substance)
    if not code and substance and (ingredient := ingredient_atc(substance)):    # a drug named in the text, as parse_note reads it
        code = f"ATC:{ingredient}"
    if substance:
        doc.fact(span, "allergy.substance", "allergen", substance, code=code, day=day)
    # refuted / entered-in-error records are not allergies at all; otherwise the clinical status (active, inactive,
    # resolved) decides whether rules may match against the record (korea/agent/rules.py)
    status = verification if verification in ("refuted", "entered-in-error") else clinical or "unknown"
    return title, "allergy", day, status


def _first_coding(concept: dict | None) -> dict | None:
    codings = (concept or {}).get("coding") or []
    return codings[0] if codings else None


def _document_reference(r, doc, issuer, number):
    kind = (r.get("type") or {}).get("text") or (_first_coding(r.get("type")) or {}).get("display", "")
    title = r.get("description") or kind or "문서"
    day = kst_day(r.get("date"))
    instructions = (_coding(r.get("type"), "http://loinc.org") or {}).get("code") == "69730-0"
    doc.line("안내문" if instructions else "진료 문서")
    doc.field("발행기관", issuer)
    doc.field("문서번호", number)
    doc.field("작성일", day)
    doc.field("문서 종류", kind)
    for content in r.get("content") or []:
        doc.line("첨부 원문:")
        for line in _attachment_lines(content.get("attachment") or {}):
            span = doc.line(line)
            numbered = NUMBERED.match(line)
            if numbered:
                doc.fact(span, "doc.instruction", "instruction", numbered.group("body"), day=day)
            for name, atc in find_ingredients(line):
                doc.fact(span, "doc.mentions_medication", "medication", name, code=f"ATC:{atc}", day=day)
    return title, "hospital", day, r.get("status", "")


READERS = {
    "Observation": _observation,
    "Procedure": _procedure,
    "DiagnosticReport": _diagnostic_report,
    "MedicationRequest": _medication_request,
    "AllergyIntolerance": _allergy,
    "DocumentReference": _document_reference,
}
