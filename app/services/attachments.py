from io import BytesIO
from pathlib import Path
from secrets import token_hex
import warnings

from PIL import Image
from pypdf import PdfReader

from ..db import Problem

MAX_FILE = 5 * 1024 * 1024
TYPES = {".txt": "text/plain", ".pdf": "application/pdf", ".png": "image/png"}


def store(root: Path, filename: str, content: bytes) -> tuple[Path, dict]:
    safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(safe_name).suffix.lower()
    if not content or len(content) > MAX_FILE:
        raise Problem(413, "Допустим файл размером до 5 МБ")
    if suffix not in TYPES or len(safe_name) > 120 or any(ord(c) < 32 for c in safe_name):
        raise Problem(422, "Поддерживаются вложения TXT, PDF и PNG")
    try:
        if suffix == ".txt":
            plain = content.decode("utf-8-sig")
            if any(ord(c) < 32 and c not in "\r\n\t" for c in plain):
                raise ValueError("not text")
        elif suffix == ".png":
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(content), formats=["PNG"]) as img:
                    if img.width * img.height > 24_000_000:
                        raise ValueError("too many pixels")
                    img.verify()
        else:
            if not content.startswith(b"%PDF-"):
                raise ValueError("invalid header")
            pdf = PdfReader(BytesIO(content), strict=True)
            if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 100:
                raise ValueError("unsupported PDF")
            root_object = pdf.trailer["/Root"]
            active_catalog = {"/AA", "/OpenAction", "/AcroForm", "/AF", "/Collection"}
            if (active_catalog.intersection(root_object) or "/Names" in root_object
                    or any({"/AA", "/Annots", "/AF"}.intersection(page) for page in pdf.pages)):
                raise ValueError("unsupported PDF")
    except Exception as error:
        raise Problem(422, "Содержимое файла не соответствует разрешённому формату") from error
    folder = root / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    key = token_hex(32)
    destination = folder / key
    with destination.open("xb") as file:
        file.write(content)
    return destination, {"file_key": key, "file_name": safe_name, "file_type": TYPES[suffix]}
