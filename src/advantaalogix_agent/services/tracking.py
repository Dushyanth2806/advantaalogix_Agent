"""Carrier tracking (Phase 10). Follow the carrier named on the documents, open ONLY that carrier's page, read what
the live page says, compare it with the documents and write the section for the reply to the sender.

Rules kept here: one site per shipment; no guessing a carrier; a CAPTCHA, login or block stops the look-up;
a status is shown only when the live page returned it (with the retrieval time); IndiGo Cargo is reported
"Unable to verify" with the link until the owner confirms its page (config/carriers.json: verified_on_page)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from ..agents.web_reader import read_tracking
from ..core import identifiers
from ..core.exceptions import ClaudeOutputInvalid, ClaudeRefused
from ..core.llm import LLMClient
from ..core.settings import Settings
from ..documents.types import Page
from ..schemas.tracking import TrackingRead
from . import normalize
from .browser import BLOCKED, OK, PageFetcher, PageResult
from .docdata import DocData
from .guard import check_value

CARRIERS_PATH = Path(__file__).resolve().parents[3] / "config" / "carriers.json"
MATCH, MISMATCH, NOT_FOUND, UNABLE = "Match", "Mismatch", "Not found", "Unable to verify"


def load_carriers(path: Optional[Path] = None) -> list[dict]:
    return json.loads(Path(path or CARRIERS_PATH).read_text(encoding="utf-8"))["carriers"]


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", (text or "").casefold())


@dataclass
class Ref:
    value: str
    source: str            # file name


@dataclass
class ShipmentRefs:
    bl: list[Ref] = field(default_factory=list)
    booking: list[Ref] = field(default_factory=list)
    containers: list[Ref] = field(default_factory=list)
    awb: list[Ref] = field(default_factory=list)
    carriers: list[Ref] = field(default_factory=list)       # carrier names as written
    flights: list[Ref] = field(default_factory=list)        # flight numbers as written (airline code in front)
    vessel: list[Ref] = field(default_factory=list)
    voyage: list[Ref] = field(default_factory=list)
    origin: list[Ref] = field(default_factory=list)
    destination: list[Ref] = field(default_factory=list)
    eta: list[Ref] = field(default_factory=list)

    def any_reference(self) -> bool:
        return bool(self.bl or self.booking or self.containers or self.awb)


# A flight number written on the transport documents themselves is more reliable than one quoted on, say, an
# insurance certificate, so those are listed (and used to find the carrier) first.
_TRANSPORT_FIRST = {"MAWB": 0, "BILL_OF_LADING_MASTER": 0, "HAWB": 1, "BILL_OF_LADING_HOUSE": 1}


def collect_refs(data: list[DocData]) -> ShipmentRefs:
    refs = ShipmentRefs()
    flight_rank: dict[str, int] = {}
    names = {"BL_NO": refs.bl, "BOOKING_NO": refs.booking, "CARRIER": refs.carriers, "VESSEL": refs.vessel,
             "VOYAGE_NO": refs.voyage, "PORT_OF_LOADING": refs.origin, "PORT_OF_DISCHARGE": refs.destination,
             "ETA": refs.eta}
    for d in data:
        for f in d.fields:
            if f.uncertain or not f.value.strip():
                continue
            if f.name in names:
                names[f.name].append(Ref(f.value.strip(), d.filename))
            elif f.name in ("FLIGHT_NO", "VESSEL_OR_FLIGHT"):
                refs.flights.append(Ref(f.value.strip(), d.filename))
                flight_rank[d.filename] = _TRANSPORT_FIRST.get(d.doc_type, 2)
            elif f.name == "MAWB_NO" and identifiers.check_awb(f.value).valid:
                refs.awb.append(Ref(identifiers.check_awb(f.value).value, d.filename))
        for c in d.containers:
            if (c.get("number") or "").strip():
                refs.containers.append(Ref(c["number"].strip(), d.filename))
    refs.flights.sort(key=lambda r: flight_rank.get(r.source, 2))
    return refs


def _distinct(items: list[Ref]) -> list[Ref]:
    seen, out = set(), []
    for r in items:
        if _key(r.value) not in seen:
            seen.add(_key(r.value))
            out.append(r)
    return out


def _named_carriers(refs: ShipmentRefs, carriers: list[dict]) -> list[dict]:
    found: list[dict] = []
    for ref in refs.carriers:
        k = _key(ref.value)
        for c in carriers:
            if any(_key(a) and _key(a) in k for a in [c["carrier"], *c.get("aliases", [])]) and c not in found:
                found.append(c)
    for ref in refs.flights:                       # the airline's own code in front of the flight number
        k = _key(ref.value)
        for c in carriers:
            if any(k.startswith(_key(p)) for p in c.get("flight_prefixes", []) if _key(p)) and c not in found:
                found.append(c)
    return found


def _list(items: list[Ref]) -> str:
    return "; ".join(f"{r.value} (in {r.source})" for r in items)


@dataclass
class TrackingSection:
    lines: list[str]
    state: str                  # NOT_RUN, UNABLE, NEEDS_CARRIER, DISAGREE, BLOCKED, FAILED, NOT_FOUND, DONE
    carrier: str = ""
    retrieved: str = ""


def _when(result: PageResult) -> str:
    return result.retrieved_at.strftime("%d-%b-%Y %H:%M UTC") if result.retrieved_at else ""


def _compare(label: str, doc: list[Ref], page: str, kind: str, page_present: bool) -> str:
    docs = _distinct(doc)
    if not docs:
        return f"- {label}: {NOT_FOUND} in the documents (carrier page: {page or 'not shown'})"
    if not page:
        return f"- {label}: {NOT_FOUND} on the carrier page (documents: {_list(docs)})"
    results = []
    for d in docs:
        a, b = _key(d.value), _key(page)
        if kind == "date":
            pa, pb = normalize.parse_date(d.value), normalize.parse_date(page)
            if pa and pb:
                same = normalize.dates_equal(pa, pb)[0]
                results.append(MATCH if same else MISMATCH)
            else:
                results.append(MATCH if a == b else UNABLE)
        elif kind == "place":
            ok = a == b or (a and b and (a in b or b in a)) or normalize.words_contained(d.value, page) \
                or normalize.words_contained(page, d.value)
            results.append(MATCH if ok else MISMATCH)
        elif kind == "vessel":
            results.append(MATCH if a == b or (a and b and (a in b or b in a)) else MISMATCH)
        else:
            results.append(MATCH if a == b else MISMATCH)
    verdict = MATCH if all(r == MATCH for r in results) else (MISMATCH if MISMATCH in results else UNABLE)
    extra = " (the documents disagree among themselves)" if len(docs) > 1 else ""
    return f"- {label}: {verdict} - documents: {_list(docs)}; carrier page: {page}{extra}"


def _guard(read: TrackingRead, page_text: str) -> tuple[TrackingRead, list[str]]:
    pages = [Page("carrier page", 1, page_text, "text_layer")]
    notes: list[str] = []
    clean = read.model_copy()
    for name in ("reference_shown", "status", "last_event", "vessel", "voyage", "origin_port", "destination_port", "eta"):
        value = getattr(read, name).strip()
        if value and not check_value(value, pages).ok:
            notes.append(f"'{value}' ({name.replace('_', ' ')}) was not clearly on the carrier page, so it is not used.")
            value = ""
        setattr(clean, name, value)
    kept = []
    for c in read.container_numbers:
        if c.strip() and check_value(c, pages).ok:
            kept.append(c.strip())
        elif c.strip():
            notes.append(f"Container '{c.strip()}' was not clearly on the carrier page, so it is not used.")
    clean.container_numbers = kept
    return clean, notes


def _lookup_reference(refs: ShipmentRefs) -> tuple[str, str]:
    for label, items in (("BL number", refs.bl), ("booking number", refs.booking), ("container number", refs.containers),
                         ("air waybill number", refs.awb)):
        if items:
            return label, items[0].value
    return "", ""


def run_tracking(session: Optional[Session], settings: Settings, llm: LLMClient, fetcher: Optional[PageFetcher],
                 data: list[DocData], carriers: Optional[list[dict]] = None) -> Optional[TrackingSection]:
    refs = collect_refs(data)
    if not refs.any_reference():
        return None                                           # nothing to track: say nothing
    carriers = carriers or load_carriers()
    out = ["Shipment tracking"]
    for label, items in (("BL number", refs.bl), ("Booking number", refs.booking),
                         ("Container number", refs.containers), ("Air waybill number", refs.awb)):
        d = _distinct(items)
        if len(d) > 1:
            out += [f"The documents disagree on the {label.lower()}: {_list(d)}. I did not choose one, so I did not look it up.",
                    "Please tell me which is right."]
            return TrackingSection(out, "DISAGREE")
    named = _named_carriers(refs, carriers)
    if len(named) != 1:
        found = ", ".join(x for x in [_list(_distinct(refs.bl)), _list(_distinct(refs.booking)),
                                      _list(_distinct(refs.containers)), _list(_distinct(refs.awb))] if x)
        why = ("The documents name more than one carrier (" + ", ".join(c["carrier"] for c in named) + ")"
               if len(named) > 1 else "I could not tell which carrier this shipment is with from the documents")
        out += [f"{why}, so I did not open any tracking site. Numbers I found: {found}.",
                "Please tell me which carrier it is (I can check CONCOR, Interasia, Maersk, CMA CGM, Wan Hai or IndiGo Cargo)."]
        return TrackingSection(out, "NEEDS_CARRIER")
    carrier = named[0]
    by_flight = not any(any(_key(a) and _key(a) in _key(r.value) for a in [carrier["carrier"], *carrier.get("aliases", [])])
                        for r in refs.carriers)
    label, number = _lookup_reference(refs)
    url = carrier["tracking_url"]
    how = f" (taken from the flight number {refs.flights[0].value})" if by_flight and refs.flights else ""
    if not carrier.get("verified_on_page", False):
        out += [f"Carrier: {carrier['carrier']}{how}. {label.capitalize()}: {number} - {UNABLE}.",
                f"The {carrier['carrier']} tracking page has not been confirmed yet, so I did not read a status from it. "
                f"You can check it yourself at {url}"]
        return TrackingSection(out, "UNABLE", carrier["carrier"])
    if not settings.tracking_enabled or fetcher is None:
        out += [f"Carrier: {carrier['carrier']}{how}. {label.capitalize()}: {number}.",
                f"I did not look this up: live tracking is switched off. You can check it at {url}"]
        return TrackingSection(out, "NOT_RUN", carrier["carrier"])
    page = fetcher.lookup(url, number)
    head = f"Carrier: {carrier['carrier']}{how}. I looked up the {label} {number} on {url}"
    if page.outcome == BLOCKED:
        out += [head, f"I stopped: {page.reason}. I do not get past security checks or logins, so I report no status. "
                      f"Please check at {url}"]
        return TrackingSection(out, "BLOCKED", carrier["carrier"])
    if page.outcome != OK:
        out += [head, f"The page could not be read after {page.attempts} tries ({page.reason}). I report no status. "
                      f"Please check at {url}"]
        return TrackingSection(out, "FAILED", carrier["carrier"])
    when = _when(page)
    try:
        read = read_tracking(llm, session, settings, carrier["carrier"], number, page.text)
    except (ClaudeRefused, ClaudeOutputInvalid):
        out += [head, f"The page loaded at {when} but I could not read it reliably, so I report no status. Please check at {url}"]
        return TrackingSection(out, "FAILED", carrier["carrier"], when)
    clean, notes = _guard(read, page.text)
    if not read.found or not (clean.status or clean.last_event):
        out += [head + f" at {when}.", f"The carrier page showed no result for this number. {NOT_FOUND}. "
                f"I have not guessed a status. Please check at {url}"] + notes
        return TrackingSection(out, "NOT_FOUND", carrier["carrier"], when)
    out += [head + f" at {when}.", "Status from the carrier page: " + (clean.status or clean.last_event)]
    if clean.last_event and clean.last_event != clean.status:
        out.append("Latest event: " + clean.last_event)
    out += ["", "Compared with the documents:"]
    ref_doc = refs.bl or refs.booking
    out.append(_compare("BL or booking number", ref_doc, clean.reference_shown, "id", True))
    cont_docs = _distinct(refs.containers)
    if cont_docs:
        page_keys = {_key(c) for c in clean.container_numbers}
        if not clean.container_numbers:
            out.append(f"- Container numbers: {NOT_FOUND} on the carrier page (documents: {_list(cont_docs)})")
        else:
            missing = [r for r in cont_docs if _key(r.value) not in page_keys]
            extra = [c for c in clean.container_numbers if _key(c) not in {_key(r.value) for r in cont_docs}]
            verdict = MATCH if not missing and not extra else MISMATCH
            line = f"- Container numbers: {verdict} - documents: {_list(cont_docs)}; carrier page: {', '.join(clean.container_numbers)}"
            if missing:
                line += f". Not on the carrier page: {', '.join(r.value for r in missing)}"
            if extra:
                line += f". Not in the documents: {', '.join(extra)}"
            out.append(line)
    else:
        out.append(f"- Container numbers: {NOT_FOUND} in the documents (carrier page: "
                   f"{', '.join(clean.container_numbers) or 'not shown'})")
    out += [_compare("Vessel", refs.vessel, clean.vessel, "vessel", True),
            _compare("Voyage", refs.voyage, clean.voyage, "id", True),
            _compare("Port of loading", refs.origin, clean.origin_port, "place", True),
            _compare("Port of discharge", refs.destination, clean.destination_port, "place", True),
            _compare("Arrival date (ETA)", refs.eta, clean.eta, "date", True)]
    out += [""] + notes if notes else []
    return TrackingSection(out, "DONE", carrier["carrier"], when)
