"""Compare each field group across every pair of documents.

For every concept (importer name, gross weight, invoice date ...) the same value is looked for on every document.
- Equal: nothing to report.
- Different but a known legitimate difference (master versus house consignee, prepaid versus collect ...):
  USUALLY_NORMAL_PLEASE_CONFIRM, shown separately and never as an error.
- A figure that is our exact value shown with fewer decimals: also "usually normal" (the document rounds).
- Anything else: MISMATCH. Documents that disagree with each other are grouped into ONE finding that lists
  every document's value and the exact differing characters.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional

from ..models.enums import Rating, Severity
from .cases import norm_ref
from .checks_common import Ctx, ident, obs, usable
from .docdata import DocData, DocField
from .exact import compare_printed, currency_code, format_exact, parse_number
from .findings import Finding, Observation
from .normalize import (address_relation, canonical_name, dates_equal, describe_difference, name_relation, raw_words,
                        parse_date, parse_volume_m3, parse_weight_kg, words_contained)
from .rules import Concept, Rules

# strength of a difference, weakest first, used to pick the combination of values that best describes two documents
_ORDER = ["EQUAL", "FORMAT_ONLY", "ROUNDED", "TYPO", "SHORTENED", "DIGITS_ONLY", "PREFIX", "UNPARSED", "CURRENCY", "DIFFERENT"]


@dataclass
class Rel:
    kind: str
    differences: list[str] = field(default_factory=list)
    note: str = ""


def _rank(rel: Rel) -> int:
    return _ORDER.index(rel.kind)


_AWB_WITH_ORIGIN = re.compile(r"^(\d{3})[A-Z]{3}(\d{8})$")


def _id_relation(va: str, vb: str) -> Rel:
    na, nb = norm_ref(va), norm_ref(vb)
    na, nb = (_AWB_WITH_ORIGIN.sub(r"\1\2", n) for n in (na, nb))      # "312 KMG 93428661" = "312-93428661"
    if na == nb:
        return Rel("EQUAL")
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    diffs = list(describe_difference(va, vb))
    # one is the other with letters added in front ("V.W076", "KMIL PUR MS 25279") or at the end ("-air"): a variant
    if len(short) >= 4 and long_ != short:
        for extra, ok in ((long_[: len(long_) - len(short)], long_.endswith(short)),
                          (long_[len(short):], long_.startswith(short))):
            if ok and extra.isalpha() and (len(extra) <= 3 or short.isdigit()):
                return Rel("SHORTENED", diffs)
    return Rel("DIFFERENT", diffs)


def relation(kind: str, a: DocField, b: DocField) -> Rel:
    va, vb = a.value, b.value
    if kind == "NAME":
        r = name_relation(va, vb)
        return Rel("EQUAL" if r.kind == "IDENTICAL" else r.kind, list(r.differences))
    if kind == "ADDRESS":
        r = address_relation(va, vb)
        return Rel("EQUAL" if r.kind == "IDENTICAL" else r.kind, list(r.differences))
    if kind == "ID":
        return _id_relation(va, vb)
    if kind == "CURRENCY":
        ca, cb = currency_code(va), currency_code(vb)
        if ca and cb:
            return Rel("EQUAL") if ca == cb else Rel("DIFFERENT", [f"'{va}' and '{vb}'"])
    if kind == "DATE":
        da, db = parse_date(va), parse_date(vb)
        if da is None or db is None:
            return Rel("UNPARSED")
        equal, note = dates_equal(da, db)
        return Rel("EQUAL", note=note) if equal else Rel("DIFFERENT")
    if kind == "COUNT":
        na, nb = parse_number(va), parse_number(vb)
        if na is None or nb is None:
            return Rel("UNPARSED")
        return Rel("EQUAL") if na.value == nb.value else Rel("DIFFERENT")
    if kind in ("WEIGHT", "VOLUME"):
        parse = parse_weight_kg if kind == "WEIGHT" else parse_volume_m3
        qa, qb = parse(va), parse(vb)
        if qa is None or qb is None:
            return Rel("UNPARSED")
        if qa.value == qb.value:
            return Rel("EQUAL")
        # one document may simply show the other with fewer decimals
        if compare_printed(va, qb.value) == "ROUNDED" or compare_printed(vb, qa.value) == "ROUNDED":
            return Rel("ROUNDED")
        return Rel("DIFFERENT")
    if kind == "MONEY":
        na, nb = parse_number(va), parse_number(vb)
        if na is None or nb is None:
            return Rel("UNPARSED")
        if na.currency and nb.currency and na.currency != nb.currency:
            return Rel("CURRENCY")
        return Rel("EQUAL") if na.value == nb.value else Rel("DIFFERENT")
    if kind == "CODE":
        da, db = "".join(c for c in va if c.isdigit()), "".join(c for c in vb if c.isdigit())
        if da == db and da:
            return Rel("EQUAL")
        if da and db and (da.startswith(db) or db.startswith(da)):
            return Rel("PREFIX")
        return Rel("DIFFERENT")
    # TEXT
    if " ".join(va.upper().split()) == " ".join(vb.upper().split()) or (raw_words(va) and raw_words(va) == raw_words(vb)):
        return Rel("EQUAL")                                               # only capitals, spaces or punctuation differ: "CHENNAI,INDIA" and "CHENNAI, INDIA"
    if words_contained(va, vb):                                           # "CHENNAI" and "CHENNAI, INDIA"
        return Rel("SHORTENED", list(describe_difference(va, vb)))
    return Rel("DIFFERENT", list(describe_difference(va, vb)))


def _best_pair(kind: str, fa: list[DocField], fb: list[DocField]) -> tuple[Rel, DocField, DocField]:
    best = None
    for a in fa:
        for b in fb:
            rel = relation(kind, a, b)
            if best is None or _rank(rel) < _rank(best[0]):
                best = (rel, a, b)
    return best


def _doc_rank(rules: Rules, doc_type: str) -> int:
    order = rules.doc_order
    return order.index(doc_type) if doc_type in order else len(order)


def _types_match(pattern_types: list[str], ta: str, tb: str) -> bool:
    x, y = pattern_types
    return (x in ("*", ta) and y in ("*", tb)) or (x in ("*", tb) and y in ("*", ta))


def _normal_reason(rules: Rules, concept: str, ta: str, tb: str) -> Optional[str]:
    for p in rules.usually_normal:
        if p.concept == concept and _types_match(p.doc_types, ta, tb):
            return p.reason
    return None


def _override(rules: Rules, concept: str, ta: str, tb: str):
    for p in rules.rating_overrides:
        if p.concept == concept and _types_match(p.doc_types, ta, tb):
            return p
    return None


def _quote(f: DocField) -> str:
    return f"'{f.value}'"


def _title(concept: Concept, rel_kinds: set[str]) -> str:
    label = concept.label[0].upper() + concept.label[1:]
    if "CURRENCY" in rel_kinds:
        return f"The {concept.label} is in different currencies on the documents"
    if rel_kinds and rel_kinds <= {"FORMAT_ONLY", "TYPO", "SHORTENED"} and concept.kind in ("NAME", "ADDRESS", "TEXT", "ID"):
        return f"The {concept.label} is written differently on the documents"
    return f"{label} is not the same on all documents"


def _reference_index(members: list[DocData], concept: Concept) -> int:
    for t in concept.priority:
        for i, d in enumerate(members):
            if d.doc_type == t:
                return i
    return 0


def compare_concepts(ctx: Ctx) -> list[Finding]:
    rules, findings = ctx.rules, []
    for cname, concept in rules.concepts.items():
        per_doc: list[tuple[DocData, list[DocField]]] = []
        for d in sorted(ctx.docs, key=lambda x: _doc_rank(rules, x.doc_type)):    # paper-trail order, always the same
        
            fields = [f for n in concept.fields for f in usable(d, n)]
            if fields:
                per_doc.append((d, fields))
        if len(per_doc) < 2:
            continue
        edges: list[tuple[int, int, Rel, DocField, DocField]] = []
        normals: list[Finding] = []
        for i in range(len(per_doc)):
            for j in range(i + 1, len(per_doc)):
                (da, fa), (db, fb) = per_doc[i], per_doc[j]
                if any(n.concept == cname and _types_match(n.doc_types, da.doc_type, db.doc_type) for n in rules.never_compare):
                    continue
                rel, a, b = _best_pair(concept.kind, fa, fb)
                if rel.kind == "EQUAL":
                    continue
                override = _override(rules, cname, da.doc_type, db.doc_type)
                if override is not None and override.only_relations and rel.kind not in override.only_relations:
                    override = None
                reason = _normal_reason(rules, cname, da.doc_type, db.doc_type)
                if rel.kind == "ROUNDED":
                    reason = "the document rounds its figures (both numbers are shown)"
                if override is not None:
                    normals.append(_pair_finding(ctx, cname, concept, da, db, a, b, rel, override.rating,
                                                 Severity.IMPORTANT, override.reason))
                elif reason is not None:
                    normals.append(_pair_finding(ctx, cname, concept, da, db, a, b, rel,
                                                 Rating.USUALLY_NORMAL_PLEASE_CONFIRM, Severity.MINOR, reason))
                else:
                    edges.append((i, j, rel, a, b))
        findings += _merge_normals(ctx, cname, concept, normals)
        findings += _group_errors(ctx, cname, concept, per_doc, edges)

    for pp in rules.presence_pairs:
        have = [d for d in ctx.docs if d.doc_type in pp.doc_types]
        types_present = {d.doc_type for d in have}
        if len(types_present) < 2:
            continue
        with_field = [d for d in have if usable(d, pp.field)]
        without = [d for d in have if not d.all(pp.field)]
        if with_field and without:
            w, wo = with_field[0], without[0]
            f = usable(w, pp.field)[0]
            findings.append(Finding(
                key=f"PRESENCE|{pp.concept}|{ident(w)}|{ident(wo)}", check="PAIR", group="routing",
                title=f"{pp.label[0].upper() + pp.label[1:]} appear on the {ctx.label(w)} but not on the {ctx.label(wo)}",
                rating=Rating.MISMATCH, severity=rules.severity_for(pp.concept, "TEXT", "DIFFERENT"),
                observations=[obs(w, f)], why=pp.why,
                action=f"Ask {ctx.issuer(wo)} whether the {ctx.label(wo)} should say the same.", corrects=ctx.issuer(wo)))
    return findings


def _pair_finding(ctx: Ctx, cname: str, concept: Concept, da: DocData, db: DocData, a: DocField, b: DocField,
                  rel: Rel, rating: Rating, severity: Severity, reason: str) -> Finding:
    la, lb = ctx.label(da), ctx.label(db)
    note = f" {rel.note}." if rel.note else ""
    title = f"The {concept.label} differs between the {la} and the {lb}"
    working: list[str] = []
    if rel.kind == "ROUNDED":
        working = [f"{la}: {a.value}", f"{lb}: {b.value}"]
    return Finding(
        key=f"PAIR|{cname}|{ident(da)}|{ident(db)}", check="PAIR", group=concept.group, title=title, rating=rating,
        severity=severity, observations=[obs(da, a), obs(db, b)], why=concept.why + note,
        action=f"Please confirm with {ctx.issuer(da) if da.doc_type != 'PURCHASE_ORDER' else ctx.issuer(db)}.",
        differences=rel.differences, normal_reason=reason, working=working)


def _merge_normals(ctx: Ctx, cname: str, concept: Concept, normals: list[Finding]) -> list[Finding]:
    """Several 'usually normal' pairs that all involve the same document ("the house waybill shipper differs from
    the invoice, the payment and the order") become ONE point to confirm instead of one per pair."""
    by_ident = {ident(d): d for d in ctx.docs}
    groups: dict[Rating, list[Finding]] = {}
    for f in normals:
        groups.setdefault(f.rating, []).append(f)
    out: list[Finding] = []
    for rating, items in groups.items():
        pairs = [tuple(f.key.split("|")[2:4]) for f in items]
        common = set(pairs[0]).intersection(*map(set, pairs[1:])) if len(items) > 1 else set()
        if len(items) >= 2 and len(common) != 1 and rating is Rating.UNABLE_TO_DETERMINE:
            seen_o, merged_obs = set(), []
            for f in items:
                for o in f.observations:
                    k = (o.filename, o.field, o.value)
                    if k not in seen_o:
                        seen_o.add(k)
                        merged_obs.append(o)
            merged_obs.sort(key=lambda o: _doc_rank(ctx.rules, o.doc_type))
            out.append(Finding(
                key=f"PAIR|{cname}|open|" + "|".join(sorted({i for p in pairs for i in p})), check="PAIR", group=concept.group,
                title=f"The {concept.label} is written differently on the documents", rating=rating, severity=items[0].severity,
                observations=merged_obs, why=items[0].why, action="Please confirm with the issuers of these documents.",
                normal_reason=items[0].normal_reason))
            continue
        if len(items) < 2 or len(common) != 1:
            out += items
            continue
        odd_id = next(iter(common))
        odd = by_ident[odd_id]
        others = sorted({i for p in pairs for i in p if i != odd_id}, key=lambda i: _doc_rank(ctx.rules, by_ident[i].doc_type))
        seen, observations, differences, working = set(), [], [], []
        for f in items:
            for o in f.observations:
                k = (o.filename, o.field, o.value)
                if k not in seen:
                    seen.add(k)
                    observations.append(o)
            differences += [d for d in f.differences if d not in differences]
            working += [w for w in f.working if w not in working]
        observations.sort(key=lambda o: _doc_rank(ctx.rules, o.doc_type))
        names = [f"the {ctx.label(by_ident[i])}" for i in others]
        joined = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
        out.append(Finding(
            key=f"PAIR|{cname}|normal|{odd_id}|" + "|".join(others), check="PAIR", group=concept.group,
            title=f"The {concept.label} on the {ctx.label(odd)} differs from {joined}", rating=rating,
            severity=items[0].severity, observations=observations, why=items[0].why,
            action=f"Please confirm with {ctx.issuer(odd)}.", differences=differences,
            normal_reason=items[0].normal_reason, working=working))
    return out


def _group_errors(ctx: Ctx, cname: str, concept: Concept, per_doc, edges) -> list[Finding]:
    if not edges:
        return []
    parent = list(range(len(per_doc)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j, *_ in edges:
        parent[find(i)] = find(j)
    groups: dict[int, list] = {}
    for edge in edges:
        groups.setdefault(find(edge[0]), []).append(edge)

    out = []
    for edge_list in groups.values():
        members_idx = sorted({k for i, j, *_ in edge_list for k in (i, j)})
        members = [per_doc[k][0] for k in members_idx]
        ref_pos = _reference_index(members, concept)
        ref_doc = members[ref_pos]
        # the value of each member that is part of an edge (first one found)
        chosen: dict[int, DocField] = {}
        for i, j, rel, a, b in edge_list:
            chosen.setdefault(i, a)
            chosen.setdefault(j, b)
        ref_field = chosen[members_idx[ref_pos]]
        rel_kinds = {rel.kind for _, _, rel, _, _ in edge_list}
        severities = [ctx.rules.severity_for(cname, concept.kind, rel.kind) for _, _, rel, _, _ in edge_list]
        severity = min(severities, key=lambda s: ["BLOCKING", "IMPORTANT", "MINOR"].index(s.value))
        differences, others = [], []
        for k in members_idx:
            doc, f = per_doc[k][0], chosen[k]
            if doc is ref_doc or relation(concept.kind, f, ref_field).kind == "EQUAL":
                continue          # already says what the reference says
            others.append(doc)
            # described from the point of view of the document that differs: "'MICOSYSTEMS' ... missing 'R'"
            different_place = concept.kind == "ADDRESS" and relation(concept.kind, f, ref_field).kind == "DIFFERENT"
            for line in describe_difference(f.value, ref_field.value) if (concept.kind in ("NAME", "ADDRESS", "ID", "TEXT") and not different_place) else []:
                differences.append(f"{ctx.label(doc)}: {line}")
        out.append(Finding(
            key=f"PAIR|{cname}|" + "|".join(sorted(ident(d) for d in members)), check="PAIR", group=concept.group,
            title=_title(concept, rel_kinds), rating=Rating.MISMATCH, severity=severity,
            observations=[obs(per_doc[k][0], chosen[k]) for k in members_idx], why=concept.why,
            action=f"Correct the {concept.label} on: " + "; ".join(f"the {ctx.label(d)} ({ctx.issuer(d)})" for d in others) +
                   ", or explain the difference in writing.",
            differences=differences, fix_to=ref_field.value, fix_source=ctx.label(ref_doc), corrects=", ".join(dict.fromkeys(ctx.issuer(d) for d in others))))
    return out
