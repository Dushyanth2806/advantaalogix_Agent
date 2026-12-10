"""One entry point: read_document(path, settings) -> DocumentText. Never raises, never logs content."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from ..core.logger import get_logger
from ..core.settings import Settings
from .office_readers import read_csv, read_excel, read_image, read_word
from .pdf_reader import read_pdf
from .types import DocumentText

log = get_logger("advantaalogix.documents")

_READERS = {
    "pdf": read_pdf,
    "xlsx": read_excel, "xlsm": read_excel, "xls": read_excel,
    "csv": read_csv,
    "docx": read_word,
    "jpg": read_image, "jpeg": read_image, "png": read_image, "tif": read_image, "tiff": read_image,
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_document(path: Path, settings: Settings, filename: Optional[str] = None) -> DocumentText:
    path = Path(path)
    name = filename or path.name
    ext = path.suffix.lower().lstrip(".")
    try:
        digest = sha256_of(path)
    except OSError:
        return DocumentText(name, error="the file could not be opened")
    reader = _READERS.get(ext)
    if reader is None:
        return DocumentText(name, digest, error=f"files of type '.{ext}' are not supported")
    try:
        doc = reader(path, settings, name)
    except Exception as exc:  # corrupt file, library error: report plainly, keep going
        log.warning("could not read a document (%s)", type(exc).__name__)
        return DocumentText(name, digest, error=f"the file could not be read ({type(exc).__name__}); "
                                                "it may be damaged. Please send it again")
    doc.sha256 = digest
    return doc
