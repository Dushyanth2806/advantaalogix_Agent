"""The hallucination guard for document extraction.

Every value Claude returns must literally appear on a page of the document. A value that does not is dropped
and reported as "unable to verify". A number read from a scan whose two OCR readings disagreed is kept but
marked uncertain and never used in a comparison. The snippet stored with a value is a line copied from the
document by Python, not text from Claude.
"""
from __future__ import annotations

from typing import Optional

from ..documents.types import DocumentText, Page
from ..schemas.classification import DocType
from ..schemas.extraction import ExtractedDocument, FieldName
from .cases import norm_ref
from .docdata import DocData, DocField
from .findings import field_phrase
from .guard import check_value, find_snippet, literal_in_source, loose_in_source
from .quantity_columns import fix_quantity_columns

_ITEM_TEXT = ("part_number", "description", "hsn", "quantity", "unit", "unit_price", "amount", "count",
              "unit_weight", "line_weight", "net_weight", "gross_weight", "line_no")
_DIM_TEXT = ("length", "width", "height", "pieces", "unit")
_CHARGE_TEXT = ("label", "amount")
_CONTAINER_TEXT = ("number", "container_type", "seal", "packages", "gross_weight", "volume")
_SNIPPET_ORDER = ("amount", "part_number", "number", "description", "length", "quantity")


def _pages_with(value: str, pages: list[Page]) -> list[Page]:
    return [p for p in pages if p.readable and (literal_in_source(value, [p.text]) or loose_in_source(value, p.text))]


def _verified(value: Optional[str], page: int, pages: dict[int, Page], missing: list[str]) -> Optional[str]:
    """The value if it is literally on the stated page (or any page); otherwise None and a note."""
    if value is None or not str(value).strip():
        return None
    value = str(value).strip()
    page_obj = pages.get(page)
    ok = (page_obj is not None and page_obj.readable and check_value(value, [page_obj]).ok) or \
         any(check_value(value, [p]).ok for p in pages.values())
    if not ok:
        missing.append(value)
        return None
    return value


def _clean_rows(rows: list[dict], keys: tuple[str, ...], pages: dict[int, Page], dropped: list[str],
                what: str) -> list[dict]:
    out = []
    for row in rows:
        page = int(row.get("page") or 1)
        missing: list[str] = []
        clean = {k: _verified(row.get(k), page, pages, missing) for k in keys}
        if not any(v for v in clean.values()):
            continue
        source = pages.get(page)
        snippet = ""
        for k in _SNIPPET_ORDER:
            if clean.get(k) and source is not None:
                snippet = find_snippet(clean[k], source.text)
                if snippet:
                    break
        clean.update(page=page, snippet=snippet, _unverified=missing)
        if missing:
            dropped.append(f"{what} on page {page}: {', '.join(repr(m) for m in missing)} not found in the document, "
                           "so not used (unable to verify)")
        out.append(clean)
    return out


def guard_extraction(extracted: ExtractedDocument, doc: DocumentText) -> DocData:
    pages = {p.page: p for p in doc.pages}
    data = DocData(filename=doc.filename, doc_type=extracted.doc_type.value, sha256=doc.sha256,
                   page_count=len(doc.pages))
    seen: set[tuple[str, str, int]] = set()
    allowed = {n.value for n in FieldName}
    for fv in extracted.fields:
        value = fv.value.strip()
        if not value:
            continue
        name = getattr(fv.name, "value", fv.name)
        if name not in allowed:
            data.dropped.append(f"'{value}' was given under a field name I do not use ({name}), so it was not used (unable to verify)")
            continue
        found = _pages_with(value, doc.pages)
        if not found:
            data.dropped.append(f"the {field_phrase(name)} '{value}' was not found in the document, so it was not used "
                                "(unable to verify)")
            continue
        page = next((p for p in found if p.page == fv.page), found[0])
        key = (name, norm_ref(value), page.page)
        if key in seen:
            continue
        seen.add(key)
        uncertain = check_value(value, [page]).reason == "uncertain_ocr"
        if uncertain:
            data.dropped.append(f"the {field_phrase(name)} '{value}' on page {page.page} was read from a scan and could not be "
                                "confirmed (unable to verify)")
        from_image = page.source == "vision" and not (page.ocr_text and literal_in_source(value, [page.ocr_text]))
        data.fields.append(DocField(name, value, page.page, find_snippet(value, page.text),
                                    max(0.0, min(1.0, float(fv.confidence))), uncertain, from_image=from_image))
    data.line_items = _clean_rows([i.model_dump() for i in extracted.line_items], _ITEM_TEXT, pages, data.dropped,
                                  "Line item")
    reading_notes = fix_quantity_columns(data.line_items, pages)       # a quantity copied from the description is read again by position
    data.dimensions = _clean_rows([d.model_dump() for d in extracted.dimensions], _DIM_TEXT, pages, data.dropped,
                                  "Dimensions")
    data.charges = _clean_rows([c.model_dump() for c in extracted.charges], _CHARGE_TEXT, pages, data.dropped, "Charge")
    data.containers = _clean_rows([c.model_dump() for c in extracted.containers], _CONTAINER_TEXT, pages,
                                  data.dropped, "Container")
    known_types = {t.value for t in DocType}
    data.includes = [t for t in dict.fromkeys(extracted.includes) if t in known_types and t != extracted.doc_type.value
                     and t != DocType.OTHER.value]
    for issue in extracted.spelling:
        found = _pages_with(issue.written.strip(), doc.pages)
        if found and issue.suggested.strip() and norm_ref(issue.suggested) != norm_ref(issue.written):
            page = next((p for p in found if p.page == issue.page), found[0])
            data.spelling.append({"written": issue.written.strip(), "suggested": issue.suggested.strip(),
                                  "page": page.page, "snippet": find_snippet(issue.written.strip(), page.text)})
    if not any(f.name == "CONTAINER_TYPE" for f in data.fields):
        types = list(dict.fromkeys(c["container_type"] for c in data.containers if c.get("container_type")))
        if types:
            first = next(c for c in data.containers if c.get("container_type"))
            data.fields.append(DocField("CONTAINER_TYPE", ", ".join(types), first["page"], first.get("snippet", ""), 0.8, False))
    if extracted.document_number and _pages_with(extracted.document_number.strip(), doc.pages):
        data.doc_key = norm_ref(extracted.document_number)
    data.notes = reading_notes + [" ".join(n.split())[:300] for n in extracted.notes if n and n.strip()][:10]
    data.unreadable = [f"page {p.page}: {p.problem}" for p in doc.pages if not p.readable]
    if doc.error:
        data.unreadable.append(doc.error)
    return data
