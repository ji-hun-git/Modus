"""Fixed public vocabulary downloads. No document text or owner parameters."""
import csv
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .public_labels import NoRedirect

NHIS = "https://www.data.go.kr/cmm/cmm/fileDownload.do?atchFileId=FILE_000000003630993&fileDetailSn=1"
METADATA = "https://www.data.go.kr/catalog/15133104/fileData.json"
NHIS_API = "https://api.odcloud.kr/api/15133104/v1/uddi:071dd3a1-89a1-4a65-b890-f4528e16ae2f"
DTC = "https://nibp.kr/dtc/frt/frt40/frt401020"
SEED = Path(__file__).with_name("test-catalog.json")
COLUMNS = ("건강검진검사항목코드","건강검진검사항목코드명","검사항목도메인구분코드","도메인구분")
CODES = {prefix+"1104"+str(i).zfill(3) for prefix in ("A","M") for i in range(1,11)}
COLON_CODES = {"D3201002","D3207001","D3208001","D3209001","D3212001"}
TRAITS = {"카페인대사","카페인의존성","유당불내증","수면습관/시간"}


def get_bytes(url, limit, headers=None):
    agent = {"User-Agent":"Modus/1.0 (public health vocabulary reader)", **(headers or {})}
    with build_opener(NoRedirect()).open(Request(url,headers=agent), timeout=8) as r:
        raw = r.read(limit+1)
    if len(raw) > limit:
        raise ValueError("Public source exceeds reader limit")
    return raw


def stamp(rows, raw, count, channel):
    return dict(rows=rows, sourceRows=count, sha256=sha256(raw).hexdigest(), channel=channel,
                retrieved=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def screening_rows(rows):
    selected = {}
    for row in rows:
        code, name, prefix, category = (row[key] for key in COLUMNS)
        if code in CODES:
            if code in selected or prefix != code[0] or category != "일반" or not isinstance(name,str) or not 1 <= len(name) <= 90:
                raise ValueError("Unexpected code edition")
            selected[code] = name
    if set(selected) != CODES:
        raise ValueError("Incomplete screening vocabulary")
    return [{"code":k,"name":v} for k,v in sorted(selected.items())]


def colorectal_rows(rows):
    selected = {}
    for row in rows:
        code, name, prefix, category = (row[key] for key in COLUMNS)
        if code not in COLON_CODES:
            continue
        if code in selected or prefix != "D" or category != "암" or not isinstance(name, str) or not 1 <= len(name) <= 90:
            raise ValueError("Unexpected colorectal vocabulary")
        selected[code] = name
    if selected and set(selected) != COLON_CODES:
        raise ValueError("Incomplete colorectal vocabulary")
    return [{"code": code, "name": name} for code, name in sorted(selected.items())]


def read_screening(key=None):
    raw_meta = get_bytes(METADATA,180_000)
    meta = json.loads(raw_meta)
    if (str(meta["identifier"])!="15133104" or meta["creator"]["name"]!="국민건강보험공단" or
            meta["alternateName"]!="국민건강보험공단_건강검진검사항목기본_20240731" or meta["encodingFormat"]!="CSV"):
        raise ValueError("Review the new catalog edition before using its codes")
    edition = dict(edition=meta["alternateName"],metadataUpdated=date.fromisoformat(meta["dateModified"]).isoformat(),
                   metadataSha256=sha256(raw_meta).hexdigest())
    if not key:
        raw = get_bytes(NHIS, 500_000)
        rows = list(csv.DictReader(io.StringIO(raw.decode("cp949"))))
        return {**edition,"colorectalRows":colorectal_rows(rows),**stamp(screening_rows(rows),raw,len(rows),"공단 공개 CSV")}
    rows, pages = [], []
    for page in range(1,11):
        params = urlencode({"page":page,"perPage":500,"returnType":"JSON"})
        raw = get_bytes(NHIS_API+"?"+params, 1_000_000, {"Authorization":"Infuser "+key})
        packet = json.loads(raw)
        part, total = packet["data"], packet["totalCount"]
        if not isinstance(part,list) or not part or packet["page"] != page or not 1 <= total <= 5000:
            raise ValueError("Invalid public API page")
        rows.extend(part); pages.append(raw)
        if len(rows) == total:
            return {**edition,"colorectalRows":colorectal_rows(rows),**stamp(screening_rows(rows),b"\n".join(pages),total,"공단 공공데이터 API")}
    raise ValueError("Incomplete public API response")


class Traits(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = {}

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        name = data.get("data-artcl-korn-nm")
        if tag == "button" and name:
            english = data.get("data-artcl-eng-nm","")
            if name in TRAITS and (not 1 <= len(english) <= 120 or self.names.get(name,english) != english):
                raise ValueError("Unresolved DTC name")
            self.names[name] = english


def read_traits():
    raw = get_bytes(DTC, 4_000_000)
    parser = Traits()
    parser.feed(raw.decode("utf-8"))
    if not TRAITS <= parser.names.keys():
        raise ValueError("Incomplete DTC vocabulary")
    return stamp([dict(name=n,english=parser.names[n]) for n in sorted(TRAITS)],
                 raw,len(parser.names),"국가생명윤리정책원 공개 목록")


class TestCatalog:
    def __init__(self, key=None, offline=False):
        self.data = json.loads(SEED.read_text(encoding="utf-8"))
        self.readers = {"nhis":lambda:read_screening(key),"dtc":read_traits}
        self.offline = offline
        self.until = {}
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            for name,read in self.readers.items():
                if self.offline:
                    self.data[name]["status"] = "snapshot"
                elif time.monotonic() >= self.until.get(name,0):
                    try:
                        self.data[name] = {**read(),"status":"checked"}
                        self.until[name] = time.monotonic()+86400
                    except (OSError, ValueError, KeyError, TypeError):
                        self.data[name]["status"] = "unavailable"
                        self.until[name] = time.monotonic()+900
            return deepcopy(self.data)


if __name__ == "__main__":
    # Produce the portable seed only after both public downloads validate.
    result = {"nhis":read_screening(),"dtc":read_traits()}
    temp = SEED.with_suffix(".tmp")
    temp.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temp.replace(SEED)
    print({k:(v["sourceRows"],len(v["rows"])) for k,v in result.items()})
