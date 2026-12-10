"""OCR with Tesseract (a separate program; see README). Two image variants per page.

Why two passes: photographed tables read badly with one setting. We read the page twice (plain and
black-and-white), keep the more confident reading, and mark any number the two readings disagree on as
UNCERTAIN. Uncertain numbers must never be used as verified values; they are shown as "Unable to verify".
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from ..core.settings import Settings

_NUMBER = re.compile(r"\d[\d.,/\-]*\d|\d")


class OcrUnavailable(RuntimeError):
    """Tesseract is not installed or not configured."""


@dataclass
class OcrResult:
    text: str
    mean_confidence: float
    uncertain_numbers: tuple[str, ...]
    languages: str


def _tesseract(settings: Settings):
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise OcrUnavailable("the OCR library is not installed") from exc
    if settings.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd
    try:
        pytesseract.get_tesseract_version()
    except Exception as exc:
        raise OcrUnavailable("Tesseract is not installed or TESSERACT_CMD is wrong") from exc
    return pytesseract


def _arg_path(path: Path) -> str:
    """A path safe to put inside pytesseract's config string. On Windows quotes are NOT removed by the
    argument splitter, so a path with spaces is converted to its space-free short form instead."""
    text = path.resolve().as_posix()
    if " " not in text:
        return text
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(str(path.resolve()), buf, 1024):
            return buf.value.replace("\\", "/")
        raise OcrUnavailable("the OCR language folder path contains spaces and could not be shortened")
    return shlex.quote(text)


def _languages_and_config(settings: Settings) -> tuple[str, str]:
    tessdata = Path(settings.tessdata_dir)
    wanted = [l for l in settings.ocr_languages.split("+") if l]
    if tessdata.is_dir():
        have = [l for l in wanted if (tessdata / f"{l}.traineddata").exists()]
        if have:
            return "+".join(have), f"--tessdata-dir {_arg_path(tessdata)}"
    return "eng", ""


def _numbers(text: str) -> set[str]:
    return {m.group(0).replace(",", "") for m in _NUMBER.finditer(text)}


def _read(pt, image, lang: str, config: str, psm: int) -> tuple[str, float]:
    cfg = f"{config} --psm {psm}".strip()
    data = pt.image_to_data(image, lang=lang, config=cfg, output_type=pt.Output.DICT)
    words, confs = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        if txt.strip():
            words.append(txt)
            try:
                c = float(conf)
            except ValueError:
                continue
            if c >= 0:
                confs.append(c)
    text = pt.image_to_string(image, lang=lang, config=cfg)
    return text, (sum(confs) / len(confs) if confs else 0.0)


def ocr_image(image, settings: Settings) -> OcrResult:
    from PIL import ImageOps
    pt = _tesseract(settings)
    lang, config = _languages_and_config(settings)
    gray = image.convert("L")
    variant_a = gray
    variant_b = ImageOps.autocontrast(gray).point(lambda p: 255 if p > 150 else 0)
    text_a, conf_a = _read(pt, variant_a, lang, config, 3)
    text_b, conf_b = _read(pt, variant_b, lang, config, 6)
    (text, conf, other) = (text_a, conf_a, text_b) if conf_a >= conf_b else (text_b, conf_b, text_a)
    uncertain = sorted(_numbers(text) ^ _numbers(other))
    # a number only one reading found is uncertain; one both found is not
    uncertain = tuple(n for n in uncertain if n in _numbers(text) or n in _numbers(other))
    return OcrResult(text=text, mean_confidence=conf, uncertain_numbers=uncertain, languages=lang)
