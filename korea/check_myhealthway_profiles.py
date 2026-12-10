"""Validate only the three shipped synthetic search responses against HINS and HL7 R4."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import zipfile

from jsonschema.validators import validator_for

HERE = Path(__file__).resolve().parent
TYPES = ("Observation", "Procedure", "DiagnosticReport")
TX = "https://tx.fhir.org/r4"


def check(java, jar, ig, schema_zip):
    with tarfile.open(ig) as archive:
        package = json.load(archive.extractfile("package/package.json"))
    if (package["name"], package["version"]) != ("kr.mohw.myhealthway", "1.0.1"):
        raise ValueError("Expected HINS MyHealthWay IG 1.0.1")
    with zipfile.ZipFile(schema_zip) as archive:
        schema = json.loads(archive.read("fhir.schema.json"))
    validator = validator_for(schema)(schema)
    files = [HERE / "fixtures" / "myhealthway" / (name + ".json") for name in TYPES]
    results = {}
    for file in files:
        data = file.read_bytes()
        validator.validate(json.loads(data))
        results[file.name] = {"sha256": sha256(data).hexdigest(), "schemaErrors": 0}
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "operations.json"
        subprocess.run([str(java), "-Xmx2400m", "-jar", str(jar), *map(str, files),
                        "-version", "4.0.1", "-ig", str(ig), "-tx", TX, "-output", str(output)], check=True)
        entries = json.loads(output.read_text(encoding="utf-8"))["entry"]
    seen = set()
    for entry in entries:
        outcome = entry["resource"]
        ext = {e["url"].split("/")[-1]: e["valueString"] for e in outcome["extension"] if "valueString" in e}
        name = Path(ext["operationoutcome-file"]).name
        if outcome["resourceType"] != "OperationOutcome" or name not in results or name in seen:
            raise ValueError("Unexpected validation output")
        seen.add(name)
        issues = outcome["issue"]
        results[name].update(counts=dict(Counter(i["severity"] for i in issues)),
                             issues=[{"severity": i["severity"], "message": i["details"]["text"]} for i in issues])
    if seen != set(results):
        raise ValueError("Incomplete validation output")
    return {"at": datetime.now(timezone.utc).isoformat(), "synthetic": True, "fhir": "4.0.1",
            "guide": package["name"] + "#" + package["version"], "guideSha256": sha256(ig.read_bytes()).hexdigest(),
            "validator": ext["validator-version"], "terminology": TX, "files": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("java", "jar", "ig", "schema-zip"):
        parser.add_argument("--" + arg, required=True, type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    receipt = check(args.java, args.jar, args.ig, args.schema_zip)
    text = json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(text, encoding="utf-8", newline="\n")
    print({k: v["counts"] for k, v in receipt["files"].items()})
    if any(f["counts"].get(s, 0) for f in receipt["files"].values() for s in ("error", "fatal")):
        raise SystemExit("Profile validation reported errors")
