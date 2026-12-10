"""Compare two Claude models on the SAME inputs, so a cheaper model is only adopted when it answers like the main one
(owner request 2026-12-10). Python makes every comparison; nobody judges by eye. Nothing here writes to the database or sends mail.

Three comparisons:
- classification: the request(s) the email makes, the type of each attachment and the references found;
- HSN: the official ICEGATE wording copied from the same page, and the MATCH / PARTIAL / MISMATCH verdict per description;
- extraction: the values and goods lines read from a document (this is the expensive one and decides whether a cheaper model
  could ever read simple documents)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..agents.classifier import classify_email
from ..agents.extractor import extract_document
from ..agents.web_reader import judge_line, read_official
from ..core.exceptions import AgentError


@dataclass
class Row:
    case: str                    # what was compared (an email, a code, a document)
    kind: str                    # classification | hsn_text | hsn_verdict | extraction
    same: bool
    a: str = ""                  # what the main model said
    b: str = ""                  # what the model under test said
    note: str = ""


@dataclass
class Report:
    rows: list[Row] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)       # a call that failed on either side (counted, never hidden)

    def summary(self) -> dict[str, tuple[int, int]]:
        out: dict[str, list[int]] = {}
        for r in self.rows:
            x = out.setdefault(r.kind, [0, 0])
            x[0] += r.same
            x[1] += 1
        return {k: (v[0], v[1]) for k, v in out.items()}


def _safe(fn, label: str, report: Report):
    try:
        return fn()
    except (AgentError, Exception) as exc:                 # one failed call must not stop the comparison
        report.errors.append(f"{label}: {type(exc).__name__}")
        return None


# ---------------------------------------------------------------- classification
def classification_view(decision, threshold) -> dict:
    return {"request": decision.use_case.value if hasattr(decision.use_case, "value") else str(decision.use_case),
            "also": sorted(getattr(i, "value", str(i)) for i, s in decision.scores.items() if s >= threshold),
            "documents": {k: getattr(t, "value", str(t)) for k, t in sorted(decision.doc_types.items())},
            "references": sorted(decision.references)}


def compare_classification(llm_a, llm_b, settings_a, settings_b, parsed, docs, label: str, report: Report) -> None:
    da = _safe(lambda: classify_email(llm_a, None, settings_a, parsed, docs), f"{label} (main model)", report)
    db = _safe(lambda: classify_email(llm_b, None, settings_b, parsed, docs), f"{label} (tested model)", report)
    if da is None or db is None:
        return
    va, vb = classification_view(da, settings_a.omni_min_confidence), classification_view(db, settings_b.omni_min_confidence)
    for key in ("request", "also", "documents", "references"):
        report.rows.append(Row(label, "classification", va[key] == vb[key], str(va[key]), str(vb[key]), key))


# ---------------------------------------------------------------- HSN
def compare_hsn(llm_a, llm_b, settings_a, settings_b, code: str, page_text: str, descriptions: list[str], report: Report) -> None:
    """The same live ICEGATE page text goes to both models; each judges the same descriptions against ITS OWN reading."""
    oa = _safe(lambda: read_official(llm_a, None, settings_a, code, page_text), f"ICEGATE {code} (main model)", report)
    ob = _safe(lambda: read_official(llm_b, None, settings_b, code, page_text), f"ICEGATE {code} (tested model)", report)
    if oa is None or ob is None:
        return
    ta = (oa.found, " ".join(oa.heading_text.split()), " ".join(oa.subheading_text.split()), " ".join(oa.item_text.split()))
    tb = (ob.found, " ".join(ob.heading_text.split()), " ".join(ob.subheading_text.split()), " ".join(ob.item_text.split()))
    report.rows.append(Row(f"code {code}", "hsn_text", ta == tb, " | ".join(map(str, ta)), " | ".join(map(str, tb)), "official wording copied from the page"))
    for desc in descriptions:
        ja = _safe(lambda: judge_line(llm_a, None, desc, code, oa), f"judge {code} (main model)", report)
        jb = _safe(lambda: judge_line(llm_b, None, desc, code, ob), f"judge {code} (tested model)", report)
        if ja is None or jb is None:
            continue
        alt_a, alt_b = sorted(a.code for a in ja.alternatives), sorted(a.code for a in jb.alternatives)
        report.rows.append(Row(f"code {code}: {desc[:60]}", "hsn_verdict", ja.result == jb.result, ja.result, jb.result,
                               "" if alt_a == alt_b else f"other codes suggested differ: {alt_a} / {alt_b}"))


# ---------------------------------------------------------------- extraction
def extraction_view(data) -> dict:
    return {"type": data.doc_type,
            "fields": sorted({(f.name, " ".join(f.value.split()).casefold()) for f in data.fields if f.value.strip()}),
            "lines": [tuple(" ".join((r.get(k) or "").split()).casefold() for k in ("description", "quantity", "unit_price", "amount", "hsn", "count", "gross_weight"))
                      for r in data.line_items],
            "containers": sorted(tuple((c.get(k) or "").strip() for k in ("number", "seal", "container_type", "packages", "gross_weight", "volume"))
                                 for c in data.containers),
            "charges": sorted(((c.get("label") or "").strip().casefold(), (c.get("amount") or "").strip()) for c in data.charges)}


def compare_extraction(llm_a, llm_b, settings_a, settings_b, doc, hint: Optional[str], label: str, report: Report) -> None:
    da = _safe(lambda: extract_document(llm_a, None, settings_a, doc, hint), f"{label} (main model)", report)
    db = _safe(lambda: extract_document(llm_b, None, settings_b, doc, hint), f"{label} (tested model)", report)
    if da is None or db is None:
        return
    va, vb = extraction_view(da), extraction_view(db)
    for key in ("type", "fields", "lines", "containers", "charges"):
        same = va[key] == vb[key]
        note = ""
        if not same and key in ("fields", "containers", "charges"):
            only_a, only_b = [x for x in va[key] if x not in vb[key]], [x for x in vb[key] if x not in va[key]]
            note = f"only the main model: {only_a[:6]}; only the tested model: {only_b[:6]}"
        elif not same and key == "lines":
            note = f"{len(va['lines'])} line(s) / {len(vb['lines'])} line(s)"
        report.rows.append(Row(label, "extraction", same, str(va[key])[:300], str(vb[key])[:300], f"{key} {note}".strip()))


def render(report: Report) -> list[str]:
    out = []
    summ = report.summary()
    names = {"classification": "classification (request, attachment types, references)", "hsn_text": "ICEGATE wording copied from the page",
             "hsn_verdict": "HSN verdict (MATCH / PARTIAL / MISMATCH)", "extraction": "document extraction (values, lines, containers, charges)"}
    out.append("RESULT: how often the tested model gave the same answer as the main model")
    for kind, (same, total) in summ.items():
        out.append(f"  {names.get(kind, kind):<62}{same}/{total} same")
    if report.errors:
        out.append(f"  calls that failed (not counted above): {len(report.errors)}: " + "; ".join(report.errors[:6]))
    diffs = [r for r in report.rows if not r.same]
    out.append("")
    out.append("DIFFERENCES" if diffs else "NO DIFFERENCES")
    for r in diffs:
        out.append(f"- [{r.kind}] {r.case} - {r.note}")
        out.append(f"    main model  : {r.a}")
        out.append(f"    tested model: {r.b}")
    return out
