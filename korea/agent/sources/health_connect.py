"""Android Health Connect getChanges result (JSON) -> one device Source per file.

Upsertions replace earlier copies of the same record (same metadata.id or same dataOrigin+clientRecordId);
the highest clientRecordVersion wins. Deletions remove by metadata.id. Steps are summed per local day using
the record's own zone offset (startZoneOffset; +09:00 when absent). Sleep sessions are attributed to the local
day they end, in whole minutes.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from korea.agent.model import Source

from ._common import KST, TextBuilder, nfc

DEVICE_TYPES = {0: "알 수 없음", 1: "시계", 2: "휴대폰", 3: "체중계", 4: "반지", 5: "머리 착용형",
                6: "피트니스 밴드", 7: "가슴 스트랩", 8: "스마트 디스플레이"}
RECORDING = {0: "알 수 없음", 1: "직접 기록", 2: "자동 기록", 3: "수동 입력"}
UPSERT = {"UpsertionChange", "upsertion", "upsert"}
DELETE = {"DeletionChange", "deletion", "delete"}


def _whole(value) -> int:
    """A whole number from an int or a printed decimal ("1234.0"; JSON decimals are read as strings)."""
    return int(Decimal(str(value)))


def _instant(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError(f"Health Connect time without offset: {value!r}")
    return moment


def _zone(value: str | None) -> timezone:
    if not value:
        return KST
    if value == "Z":
        return timezone.utc
    match = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", value)
    if not match:
        raise ValueError(f"unreadable zone offset: {value!r}")
    sign = 1 if match.group(1) == "+" else -1
    return timezone(sign * timedelta(hours=int(match.group(2)), minutes=int(match.group(3))))


def _local(record: dict, edge: str) -> datetime:
    return _instant(record[f"{edge}Time"]).astimezone(_zone(record.get(f"{edge}ZoneOffset")))


def _key(record: dict) -> tuple:
    meta = record.get("metadata") or {}
    if meta.get("clientRecordId"):
        return ("client", (meta.get("dataOrigin") or {}).get("packageName", ""), record.get("recordType"),
                meta["clientRecordId"])
    if meta.get("id"):
        return ("id", meta["id"])
    raise ValueError("Health Connect record without metadata.id or clientRecordId")


def current_records(changes: list[dict]) -> tuple[list[dict], int, int]:
    """Apply changes in order; returns (live records, upsert count, delete count)."""
    live: dict[tuple, dict] = {}
    upserts = deletes = 0
    for change in changes:
        kind = change.get("type")
        if kind in UPSERT:
            record = change["record"]
            upserts += 1
            key = _key(record)
            meta = record.get("metadata") or {}
            old = live.get(key)
            same_id = [k for k, r in live.items() if (r.get("metadata") or {}).get("id") == meta.get("id") and k != key]
            for k in same_id:
                live.pop(k)
            if old is None or _whole(meta.get("clientRecordVersion", 0)) >= _whole((old.get("metadata") or {}).get("clientRecordVersion", 0)):
                live[key] = record
        elif kind in DELETE:
            deletes += 1
            gone = change.get("recordId")
            for k in [k for k, r in live.items() if (r.get("metadata") or {}).get("id") == gone]:
                live.pop(k)
        else:
            raise ValueError(f"unknown Health Connect change type: {kind!r}")
    return list(live.values()), upserts, deletes


def parse(data: dict, filename: str) -> list[Source]:
    changes = data.get("changes")
    if not isinstance(changes, list):
        raise ValueError("Health Connect changes response without a changes list")
    records, upserts, deletes = current_records(changes)
    devices, origins, methods = [], [], []
    for record in records:
        meta = record.get("metadata") or {}
        device = meta.get("device") or {}
        label = " ".join(nfc(str(device.get(k))) for k in ("manufacturer", "model") if device.get(k))
        if label:
            label = f"{label} ({DEVICE_TYPES.get(device.get('type'), str(device.get('type')))})"
            if label not in devices:
                devices.append(label)
        origin = (meta.get("dataOrigin") or {}).get("packageName")
        if origin and origin not in origins:
            origins.append(origin)
        method = RECORDING.get(meta.get("recordingMethod"))
        if method and method not in methods:
            methods.append(method)

    steps: dict[str, int] = defaultdict(int)
    sleeps = []
    for record in records:
        if record.get("recordType") == "StepsRecord":
            steps[_local(record, "start").date().isoformat()] += _whole(record["count"])
        elif record.get("recordType") == "SleepSessionRecord":
            start, end = _local(record, "start"), _local(record, "end")
            minutes = int((end - start).total_seconds() // 60)
            sleeps.append((end.date().isoformat(), minutes, start, end, nfc(record.get("title") or "")))

    doc = TextBuilder()
    doc.line("워치 기록 변경분 (Health Connect)")
    for device in devices:
        doc.field("기기", device)
    for origin in origins:
        doc.field("데이터 출처 앱", origin)
    doc.field("기록 방식", ", ".join(methods))
    doc.field("변경", f"추가·수정 {upserts}건, 삭제 {deletes}건")
    if steps:
        doc.line("일별 걸음 수 (현지 날짜)")
    for day in sorted(steps):
        value = str(steps[day])
        span = doc.line(f"{day} 걸음 수: {value}")
        doc.fact(span, "device.steps.daily", "measurement", value, day=day, unit="steps")
    if sleeps:
        doc.line("수면 세션 (현지 시각)")
    for day, minutes, start, end, title in sorted(sleeps, key=lambda s: s[2]):
        when = f"{start:%Y-%m-%d %H:%M}–{end:%Y-%m-%d %H:%M}"
        span = doc.line(f"{day} 수면 시간(분): {minutes} ({when}{', ' + title if title else ''})")
        doc.fact(span, "device.sleep.session", "measurement", str(minutes), day=day, unit="min")
    text, facts = doc.build()
    days = [f.day for f in facts]
    issuer = devices[0].rsplit(" (", 1)[0] if devices else (origins[0] if origins else "")
    return [Source(source_id=f"file:{filename}#1", branch="device", title="워치 기록 변경분", issuer=issuer,
                   text=text, recorded_day=max(days) if days else "",
                   identity=("file", "device", issuer, filename), facts=facts,
                   raw_format="health-connect", synthetic=True)]
