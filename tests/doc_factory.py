"""Synthetic documents for tests (all invented). Real sample files are never committed."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def text_pdf(path: Path, pages: list[list[str]], font_size: int = 11, encrypt: str | None = None) -> Path:
    from reportlab.lib.pdfencrypt import StandardEncryption
    c = canvas.Canvas(str(path), pagesize=A4,
                      encrypt=StandardEncryption(encrypt) if encrypt else None)
    for lines in pages:
        c.setFont("Helvetica", font_size)
        y = 800
        for line in lines:
            c.drawString(40, y, line)
            y -= font_size + 2
            if y < 30:
                break
        c.showPage()
    c.save()
    return path


def render_text_image(lines: list[str], size: int = 44, width: int = 1800) -> Image.Image:
    font = ImageFont.load_default(size=size)
    height = (size + 24) * (len(lines) + 2)
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    y = 30
    for line in lines:
        d.text((40, y), line, fill="black", font=font)
        y += size + 24
    return img


def scanned_pdf(path: Path, lines: list[str]) -> Path:
    render_text_image(lines).save(str(path), "PDF", resolution=200.0)
    return path


def png_bytes(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    render_text_image(lines).save(buf, "PNG")
    return buf.getvalue()


def ocr_available() -> bool:
    try:
        from advantaalogix_agent.core.settings import Settings
        from advantaalogix_agent.documents.ocr import OcrUnavailable, _tesseract
        _tesseract(Settings(_env_file=".env"))
        return True
    except Exception:
        return False
