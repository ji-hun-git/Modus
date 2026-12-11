"""Fetch pinned public OCR language data once. No documents or credentials are sent."""
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from .report_ocr import DATA

REVISION="87416418657359cb625c412a48b6e1d6d41c29bd"
FILES={"eng":"7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
       "kor":"6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2"}


def main():
    DATA.mkdir(exist_ok=True,parents=True)
    for lang,digest in FILES.items():
        dest=DATA/(lang+".traineddata")
        if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest()==digest:
            continue
        with urlopen(f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{REVISION}/{dest.name}",timeout=30) as r:
            blob=r.read(8_000_001)
        if hashlib.sha256(blob).hexdigest()!=digest:
            raise RuntimeError("Unexpected OCR artifact: "+lang)
        with NamedTemporaryFile(dir=DATA,delete=False) as f:
            tmp=Path(f.name)
            f.write(blob)
        try:
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
    print("Verified Korean and English OCR data.")


if __name__=="__main__":
    main()
