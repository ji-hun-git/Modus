"""Fixed-catalog MFDS public reference reader. No owner or model inputs."""
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import threading
import time
from xml.etree import ElementTree
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener

SEED = Path(__file__).with_name("labels.json")
ENDPOINT = "https://apis.data.go.kr/1471000/DrbEasyDrugInfoService/getDrbEasyDrugList"
FIELDS = ("intrcQesitm", "atpnWarnQesitm", "atpnQesitm")
HEADINGS = {
    "intrcQesitm": "이 약을 사용하는 동안 주의해야 할 약 또는 음식은 무엇입니까?",
    "atpnWarnQesitm": "이 약을 사용하기 전에 반드시 알아야 할 내용은 무엇입니까?",
    "atpnQesitm": "이 약의 사용상 주의사항은 무엇입니까?",
}
DAY = 86400


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, value):
        self.parts.append(value)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("p", "div"):
            self.parts.append("\n")


def paragraphs(value):
    parser = Paragraphs()
    parser.feed(value or "")
    parser.close()
    return [line.strip() for line in "".join(parser.parts).splitlines() if line.strip()]


def download(item_seq, key):
    query = urlencode({"serviceKey": key, "type": "json", "itemSeq": item_seq, "numOfRows": 2, "pageNo": 1})
    with build_opener(NoRedirect()).open(ENDPOINT + "?" + query, timeout=6) as response:
        raw = response.read(256_001)
    if len(raw) > 256_000:
        raise ValueError("Response too large")
    return json.loads(raw)


def read_xml(code):
    url = "https://nedrug.mfds.go.kr/pbp/cmn/xml/drb/" + code + "/NN"
    with build_opener(NoRedirect()).open(url, timeout=5) as response:
        if f"drb_{code}_NN.xml" not in response.headers.get("Content-Disposition", ""):
            raise ValueError("Unexpected document identity")
        raw = response.read(256_001)
    if len(raw) > 256_000 or b"<!DOCTYPE" in raw.upper():
        raise ValueError("Unexpected XML format")
    root = ElementTree.fromstring(raw)
    if root.tag != "DOC" or root.get("type") != "NN" or root.get("title") != "e약은요 정보":
        raise ValueError("Unexpected document type")
    articles = {a.get("title"): a for a in root.findall(".//ARTICLE")}
    sections = {key: [line.strip() for p in articles[title].findall("PARAGRAPH")
                      for line in "".join(p.itertext()).splitlines() if line.strip()]
                for key, title in HEADINGS.items()}
    if not any(sections.values()):
        raise ValueError("No readable sections")
    return sections, sha256(raw).hexdigest()


def read_label(product, payload):
    if str(payload["header"]["resultCode"]) not in {"00", "0"}:
        raise ValueError("Source unavailable")
    body = payload["body"]
    items = body["items"]
    if int(body["totalCount"]) != 1 or not isinstance(items, list) or len(items) != 1:
        raise ValueError("Unexpected item count")
    item = items[0]
    if str(item["itemSeq"]) != product["id"] or item["itemName"].strip() != product["name"]:
        raise ValueError("Item identity changed")
    if item["entpName"].strip() != product["maker"]:
        raise ValueError("Product registration changed")
    updated = date.fromisoformat(item["updateDe"][:10])
    if updated < date.fromisoformat(product["updated"]):
        raise ValueError("Older source revision")
    if any(k not in item or not isinstance(item[k], (str, type(None))) for k in FIELDS):
        raise ValueError("Missing label fields")
    sections = {k: paragraphs(item[k]) for k in FIELDS}
    if not any(sections.values()):
        raise ValueError("No readable sections")
    return {**product, "sections": sections, "updated": updated.isoformat()}


class Catalog:
    def __init__(self, key=None, reader=download, clock=time.monotonic, xml_reader=read_xml, offline=False):
        self.data = json.loads(SEED.read_text(encoding="utf-8"))
        self.key, self.reader, self.clock = key, reader, clock
        self.xml_reader, self.offline = xml_reader, offline
        self.next_check = 0
        self.status = "snapshot"
        self.lock = threading.Lock()

    def refresh(self, product):
        if self.key:
            return read_label(product, self.reader(product["id"], self.key))
        sections, digest = self.xml_reader(product["id"])
        # The XML download has no revision date. Preserve it only for identical bytes.
        updated = product["updated"] if digest == product["xmlHash"] else None
        return {**product, "sections": sections, "updated": updated, "xmlHash": digest}

    def get(self):
        with self.lock:
            if self.offline:
                return {**self.data, "sync": "snapshot"}
            if self.clock() >= self.next_check:
                try:
                    products = [self.refresh(p) for p in self.data["products"]]
                    self.data = {**self.data, "products": products, "source": "api" if self.key else "xml",
                                 "retrieved": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                    self.status = "updated"
                    self.next_check = self.clock() + DAY
                except Exception:
                    # Network exceptions may contain the credential-bearing URL.
                    self.status = "unavailable"
                    self.next_check = self.clock() + 900
            return {**deepcopy(self.data), "sync": self.status}
