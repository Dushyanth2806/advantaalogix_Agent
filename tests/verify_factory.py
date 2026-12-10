"""Synthetic DocData for the verification tests. All names, numbers and dates are invented."""
from __future__ import annotations

from typing import Optional

from advantaalogix_agent.core.settings import Settings
from advantaalogix_agent.services.checks_common import Ctx
from advantaalogix_agent.services.docdata import DocData, DocField
from advantaalogix_agent.services.rules import load_rules


def make_doc(doc_type: str, fields=(), key: Optional[str] = None, filename: Optional[str] = None, items=(), dims=(),
             containers=(), version: int = 1, unreadable=(), uncertain: tuple[str, ...] = ()) -> DocData:
    """fields: (NAME, value) or (NAME, value, page). Names listed in `uncertain` are marked as uncertain scan readings."""
    d = DocData(filename=filename or f"{doc_type.lower()}.pdf", doc_type=doc_type, doc_key=key, version_no=version,
                sha256=(filename or doc_type).ljust(64, "0")[:64], page_count=1, unreadable=list(unreadable))
    for f in fields:
        name, value = f[0], f[1]
        page = f[2] if len(f) > 2 else 1
        d.fields.append(DocField(name, value, page, f"{name.title()}: {value}", 0.9, name in uncertain))
    d.line_items = [{"page": 1, "snippet": "", "_unverified": [], **i} for i in items]
    d.dimensions = [{"page": 1, "snippet": "", "_unverified": [], **g} for g in dims]
    d.containers = [{"page": 1, "snippet": "", "_unverified": [], **c} for c in containers]
    return d


def ctx(*docs: DocData, **settings) -> Ctx:
    return Ctx(list(docs), load_rules(), Settings(_env_file=None, **settings))


def item(**kw) -> dict:
    base = dict(line_no=None, part_number=None, description=None, hsn=None, quantity=None, unit=None,
                unit_price=None, amount=None, count=None, unit_weight=None, line_weight=None)
    return {**base, **kw}


def dim(length, width, height, unit="cm", pieces=None) -> dict:
    return dict(length=str(length), width=str(width), height=str(height), unit=unit,
                pieces=None if pieces is None else str(pieces))
