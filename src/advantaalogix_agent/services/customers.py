"""Customers and contacts.

- A customer is matched only by an EXACT identifier (GSTIN) or by the same name once capitals, punctuation
  and spacing are ignored ("KERNEX MICROSYSTEMS (INDIA) LTD." = "Kernex Microsystems India Ltd").
- A misspelt name is NEVER linked automatically: similar names are only suggested to a person.
- Identifiers that fail the strict checks are reported and not stored (never repaired).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import identifiers
from ..models.tables import Contact, Customer
from .audit import write_audit

SIMILAR_NAME_THRESHOLD = 0.85


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "").casefold()
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


@dataclass
class CustomerResult:
    customer: Customer
    created: bool
    issues: list[str] = field(default_factory=list)       # plain English: invalid identifiers, conflicts
    matched_by: str = ""                                   # "gstin" | "name" | "alias" | "new"


def _all_names(customer: Customer) -> set[str]:
    return {normalize_name(customer.name), *(normalize_name(a) for a in (customer.aliases or []))}


def find_customer(session: Session, name: str = "", gstin: str = "") -> Optional[tuple[Customer, str]]:
    if gstin:
        found = session.scalars(select(Customer).where(Customer.gstin == gstin.strip())).first()
        if found:
            return found, "gstin"
    wanted = normalize_name(name)
    if wanted:
        for customer in session.scalars(select(Customer)):
            if normalize_name(customer.name) == wanted:
                return customer, "name"
            if wanted in {normalize_name(a) for a in (customer.aliases or [])}:
                return customer, "alias"
    return None


def suggest_similar(session: Session, name: str) -> list[Customer]:
    """Customers whose names look alike (for a person to decide). Never used to link automatically."""
    wanted = normalize_name(name)
    if not wanted:
        return []
    return [c for c in session.scalars(select(Customer))
            if SequenceMatcher(None, wanted, normalize_name(c.name)).ratio() >= SIMILAR_NAME_THRESHOLD
            and normalize_name(c.name) != wanted]


def register_customer(session: Session, name: str, gstin: str = "", pan: str = "", iec: str = "",
                      actor: str = "agent") -> CustomerResult:
    issues: list[str] = []
    valid: dict[str, str] = {}
    for label, value, check in (("GSTIN", gstin, identifiers.check_gstin), ("PAN", pan, identifiers.check_pan),
                                ("IEC", iec, identifiers.check_iec)):
        if value and value.strip():
            result = check(value)
            if result.valid:
                valid[label] = result.value
            else:
                issues.append(f"{label} {result.value!r} is not valid: {result.reason}")
    if "GSTIN" in valid and "PAN" in valid and identifiers.gstin_embedded_pan(valid["GSTIN"]) != valid["PAN"]:
        issues.append(f"the PAN {valid['PAN']} does not match the PAN inside the GSTIN "
                      f"({identifiers.gstin_embedded_pan(valid['GSTIN'])})")
        del valid["PAN"]

    clean_name = " ".join((name or "").split())
    match = find_customer(session, clean_name, valid.get("GSTIN", ""))
    if match:
        customer, how = match
        if clean_name and normalize_name(clean_name) not in _all_names(customer):
            customer.aliases = [*(customer.aliases or []), clean_name]
            issues.append(f"the name {clean_name!r} differs from the name on record ({customer.name!r}); "
                          "both are kept")
            write_audit(session, actor=actor, object_type="Customer", object_id=customer.id,
                        action="alias_added", detail=f"matched by {how}")
        for label, attr in (("PAN", "pan"), ("IEC", "iec"), ("GSTIN", "gstin")):
            new = valid.get(label)
            old = getattr(customer, attr)
            if new and not old:
                setattr(customer, attr, new)
            elif new and old and new != old:
                issues.append(f"{label} {new} differs from the one on record ({old}); the one on record is kept")
        session.flush()
        return CustomerResult(customer, False, issues, how)

    if not clean_name:
        issues.append("no customer name was given, so no customer was created")
        raise ValueError("; ".join(issues))
    customer = Customer(name=clean_name, gstin=valid.get("GSTIN"), pan=valid.get("PAN"),
                        iec=valid.get("IEC"), aliases=[])
    session.add(customer)
    session.flush()
    write_audit(session, actor=actor, object_type="Customer", object_id=customer.id, action="created")
    similar = suggest_similar(session, clean_name)
    if similar:
        issues.append("a customer with a similar name exists (" + ", ".join(repr(c.name) for c in similar)
                      + "); a person should check whether they are the same")
    return CustomerResult(customer, True, issues, "new")


def add_contact(session: Session, customer: Customer, name: str = "", email: str = "") -> Contact:
    email = (email or "").strip().lower()
    if email:
        existing = session.scalars(select(Contact).where(Contact.customer_id == customer.id,
                                                         Contact.email == email)).first()
        if existing:
            if name and not existing.name:
                existing.name = name.strip()
            return existing
    contact = Contact(customer_id=customer.id, name=(name or "").strip() or None, email=email or None)
    session.add(contact)
    session.flush()
    return contact
