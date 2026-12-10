"""Checkpoint for a DRAFT bill of lading or air waybill: what the draft says, side by side with the commercial invoice
and the packing list, point by point.

Python only. Values are copied exactly as written on each document and compared with the same generic comparison
the rest of the verification uses. Nothing is corrected and nothing is guessed: a point that cannot be compared is
said so. The list of points and the word that marks a draft live in config/verification_rules.json."""
from __future__ import annotations

import re
from typing import Optional

from ..documents.types import DocumentText
from .checks_common import usable
from .checks_other import freight_said
from .checks_pairs import relation
from .docdata import DocData, DocField
from .rules import Rules, load_rules

BILL_TYPES = ("BILL_OF_LADING_HOUSE", "BILL_OF_LADING_MASTER", "HAWB", "MAWB")
AGAINST_TYPES = ("COMMERCIAL_INVOICE", "PACKING_LIST")
SAME = {"EQUAL"}
WRITTEN_DIFFERENTLY = {"FORMAT_ONLY", "ROUNDED", "SHORTENED", "TYPO", "PREFIX", "DIGITS_ONLY"}


def _is_draft_word(text: str, rules: Rules) -> bool:
    # letters on either side do not count ("redraft"), but an underscore does ("Draft_BL.pdf")
    return any(re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", text, re.I) for w in rules.draft_words)


def draft_documents(data: list[DocData], docs: list[DocumentText], subject: str = "", body: str = "",
                    rules: Optional[Rules] = None) -> dict[str, str]:
    """filename -> how the draft was recognised. Only bills of lading and air waybills can be drafts here."""
    rules = rules or load_rules()
    out: dict[str, str] = {}
    mail_says = _is_draft_word(f"{subject}\n{body}", rules)
    for d, text in zip(data, docs):
        if d.doc_type not in BILL_TYPES:
            continue
        first_page = text.pages[0].text if text.pages and text.pages[0].readable else ""
        if _is_draft_word(d.filename, rules):
            out[d.filename] = "the file name says draft"
        elif _is_draft_word(first_page, rules):
            out[d.filename] = "the document itself says draft"
        elif mail_says:
            out[d.filename] = "your email calls it a draft"
    return out


def _value(doc: DocData, fields: list[str]) -> Optional[DocField]:
    for name in fields:
        found = usable(doc, name)
        if found:
            return found[0]
    return None


def _status(kind: str, rel_kind: str, confirm_only: bool) -> str:
    if rel_kind in SAME:
        return "matches"
    if rel_kind == "UNPARSED":
        return "could not be compared (a value could not be read as a number or date)"
    if rel_kind in WRITTEN_DIFFERENTLY or confirm_only:
        return "written differently - please confirm it means the same"
    return "DIFFERS - needs correction or an explanation"


def draft_section(data: list[DocData], docs: list[DocumentText], subject: str = "", body: str = "",
                  rules: Optional[Rules] = None) -> list[str]:
    """Zero or one text block per email, ready for add_sections()."""
    rules = rules or load_rules()
    drafts = draft_documents(data, docs, subject, body, rules)
    if not drafts:
        return []
    refs = [d for d in data if d.doc_type in AGAINST_TYPES]
    out = ["DRAFT BILL OF LADING / AIR WAYBILL CHECKPOINT", ""]
    for d in data:
        if d.filename not in drafts:
            continue
        out.append(f"{rules.label(d.doc_type).capitalize()} ({d.filename}): treated as a draft because {drafts[d.filename]}.")
        if not refs:
            out += ["I could not compare it, because no commercial invoice or packing list came with this email. "
                    "Please send them in the same email and I will check every point below.", ""]
            continue
        out.append("What the draft says, next to the invoice and packing list (values copied exactly as written):")
        for item in rules.draft_checkpoint:
            concept = rules.concepts.get(item["concept"])
            if concept is None:
                continue
            mine = _value(d, concept.fields)
            if mine is None:
                out.append(f"- {concept.label.capitalize()}: {'COULD NOT BE READ from this scan or photo. Please read it from the original.' if d.scan_confidence is not None else 'NOT FOUND on the draft. Please check whether it should be shown.'}")
                continue
            parts = [f"draft says '{mine.value}'"]
            compared = 0
            for r in refs:
                theirs = _value(r, concept.fields)
                if theirs is None:
                    continue
                compared += 1
                rel = relation(concept.kind, mine, theirs)
                state = _status(concept.kind, rel.kind, bool(item.get("confirm_only")))
                parts.append(f"{rules.label(r.doc_type)} says '{theirs.value}' ({state})")
            if not compared:
                out.append(f"- {concept.label.capitalize()}: " + parts[0] + ". Not stated on the invoice or packing list, so not compared.")
            else:
                out.append(f"- {concept.label.capitalize()}: " + "; ".join(parts) + ".")
        ft = _value(d, ["FREIGHT_TERMS"])
        want = rules.freight_by_document.get(d.doc_type)
        if ft is None:
            out.append(("- Freight terms: COULD NOT BE READ from this scan or photo." if d.scan_confidence is not None else "- Freight terms: NOT FOUND on the draft.") + (f" It should say freight {want.lower()}." if want else ""))
        elif want:
            said = freight_said(ft.value)
            verdict = ("matches" if said == want else f"DIFFERS - it should say freight {want.lower()}" if said
                       else f"could not tell whether it says prepaid or collect; it should say freight {want.lower()}")
            out.append(f"- Freight terms: draft says '{ft.value}'; a {rules.label(d.doc_type)} should say freight {want.lower()} ({verdict}).")
        else:
            out.append(f"- Freight terms: draft says '{ft.value}'.")
        out.append("")
    out += ["This is a check of the draft against your invoice and packing list only. It does not check the booking or the "
            "shipping instructions. Please check the container, seal and marks details yourself and confirm every point "
            "marked above with the carrier or the shipper before the bill is finalised.", ""]
    return ["\n".join(out).rstrip()]
