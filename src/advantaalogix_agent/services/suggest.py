"""'What to write next time' (owner request 2026-12-08): when something the agent needs is missing, say plainly what
is missing and give one example sentence the sender can copy into the next email. Fixed wording written by Python.

An item is (key, detail). The first time a key is missing in a thread it is shown here; later replies in the thread do
not repeat it (services/memory.py records what was asked)."""
from __future__ import annotations

HINTS = {
    "TERMS": ("EXW or FOB", 'Write the terms, for example: "Terms: FOB" or "EXW Shenzhen".'),
    "TRANSPORT": ("air or sea", 'Write how it travels, for example: "By air" or "By sea".'),
    "LOAD_TYPE": ("full or shared container", 'Write "FCL" with the container type and number (for example "FCL, 1 x 40HC") '
                                              'or "LCL" with the volume (for example "LCL, 5 CBM").'),
    "RATES": ("rates", 'Attach the rate sheet, or write each rate with its unit, for example: "Ocean freight USD 3300 per container".'),
    "TRACKING_NUMBER": ("tracking number", 'Write the bill of lading, air waybill or container number, and the carrier, '
                                           'for example: "BL 123456789, Maersk".'),
    "DOCUMENTS": ("documents", "Attach the documents (PDF, Excel, Word or image) to the same email."),
}


def item_for(key: str, detail: str = "") -> tuple[str, str]:
    return key, detail


def suggestion_block(items: list[tuple[str, str]], remembered_refs: list[str]) -> list[str]:
    """The finished lines (empty when nothing is missing)."""
    seen: set[str] = set()
    lines: list[str] = []
    for key, detail in items:
        if (key, detail) in seen:
            continue
        seen.add((key, detail))
        if key in HINTS:
            what, how = HINTS[key]
            lines.append(f"- Missing: {what}. {how}")
        else:
            lines.append(f"- Missing: {detail}. Write the value together with its unit, for example: \"{detail}: 137 kg\".")
    if not lines:
        return []
    out = ["WHAT TO WRITE NEXT TIME", *lines]
    if remembered_refs:
        out.append("Once you tell me, I keep it for this shipment (" + ", ".join(remembered_refs[:3])
                   + "), so you do not need to write it again in later emails about it.")
    else:
        out.append("If you include the bill of lading, air waybill or invoice number, I keep what you tell me for that "
                   "shipment, so you do not need to write it again in later emails about it.")
    return out
