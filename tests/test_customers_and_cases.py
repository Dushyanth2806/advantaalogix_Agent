import pytest
from sqlalchemy import select

from advantaalogix_agent.models.enums import CaseStatus
from advantaalogix_agent.models.status import transition
from advantaalogix_agent.models.tables import (Attachment, CaseReference, Contact, Customer, Document,
                                               EmailRecord, ProcessingLog, ShipmentCase)
from advantaalogix_agent.services.cases import (find_case, link_references, new_case, norm_ref,
                                                register_document, version_history)
from advantaalogix_agent.services.customers import (add_contact, normalize_name, register_customer,
                                                    suggest_similar)

from .test_identifiers import make_gstin


# ---------------- customers ----------------
def test_new_customer_with_valid_identifiers(session):
    gstin = make_gstin()
    r = register_customer(session, "Demo Importers Pvt Ltd", gstin=gstin, pan="AAAPA1234A", iec="AAAPA1234A")
    c = r.customer
    assert r.created and r.matched_by == "new" and r.issues == []
    assert (c.gstin, c.pan, c.iec) == (gstin, "AAAPA1234A", "AAAPA1234A")


def test_invalid_identifiers_are_reported_and_not_stored(session):
    r = register_customer(session, "Demo Importers", gstin="27AAAPA1234A1Z5X", pan="BAD", iec="123")
    assert r.created and (r.customer.gstin, r.customer.pan, r.customer.iec) == (None, None, None)
    text = " ".join(r.issues)
    assert "GSTIN '27AAAPA1234A1Z5X' is not valid: a GSTIN has exactly 15 characters; this one has 16" in text
    assert "PAN 'BAD'" in text and "IEC '123'" in text


def test_pan_that_disagrees_with_the_gstin_is_reported(session):
    r = register_customer(session, "Demo Importers", gstin=make_gstin(), pan="ZZZPZ9999Z")
    assert r.customer.pan is None and any("does not match the PAN inside the GSTIN" in i for i in r.issues)


def test_same_name_ignoring_case_and_punctuation_is_the_same_customer(session):
    a = register_customer(session, "KERNEX MICROSYSTEMS (INDIA) LTD.").customer
    r = register_customer(session, "Kernex Microsystems India Ltd")
    assert not r.created and r.customer.id == a.id and r.matched_by == "name" and r.issues == []
    assert normalize_name("A.B. & Co.,  Ltd") == "a b co ltd"


def test_gstin_match_adds_the_other_spelling_as_an_alias_and_says_so(session):
    gstin = make_gstin()
    a = register_customer(session, "Keus Automation Pvt Ltd", gstin=gstin).customer
    r = register_customer(session, "KEUS AUTOMATION PRIVATE LIMITED", gstin=gstin)
    assert not r.created and r.customer.id == a.id and r.matched_by == "gstin"
    assert r.customer.aliases == ["KEUS AUTOMATION PRIVATE LIMITED"]
    assert any("differs from the name on record" in i for i in r.issues)
    again = register_customer(session, "keus automation private limited")          # now matches the alias
    assert again.matched_by == "alias" and again.issues == []


def test_misspelt_names_are_never_linked_automatically_only_suggested(session):
    register_customer(session, "Kernex Microsystems India Ltd")
    r = register_customer(session, "Kernex Micosystems India Ltd")                  # typo
    assert r.created                                                                # a separate record
    assert any("similar name exists" in i for i in r.issues)
    assert [c.name for c in suggest_similar(session, "Kernex Microsystem India Ltd")]  # offered to a person
    assert suggest_similar(session, "Completely Different Name") == []


def test_conflicting_identifier_on_record_is_kept(session):
    g1, g2 = make_gstin(entity="1"), make_gstin(entity="2")
    a = register_customer(session, "Demo Importers", gstin=g1).customer
    r = register_customer(session, "Demo Importers", gstin=g2)
    assert r.customer.id == a.id and a.gstin == g1 and any("differs from the one on record" in i for i in r.issues)


def test_customer_without_a_name_is_refused(session):
    with pytest.raises(ValueError):
        register_customer(session, "   ")


def test_contacts_are_deduplicated_by_email(session):
    c = register_customer(session, "Demo Importers").customer
    a = add_contact(session, c, "", "Buyer@Demo.example")
    b = add_contact(session, c, "Priya Buyer", "buyer@demo.example")
    assert a.id == b.id and b.name == "Priya Buyer" and b.email == "buyer@demo.example"
    assert len(session.scalars(select(Contact)).all()) == 1


# ---------------- case grouping ----------------
def test_norm_ref_ignores_layout_and_case():
    assert norm_ref("074-0572 0783") == norm_ref("07405720783") == "07405720783"
    assert norm_ref("inv/2026-77") == "INV202677"


def test_first_documents_create_a_case_and_later_ones_join_it(session):
    m1 = link_references(session, [("HAWB", "ISC-12345"), ("INVOICE", "INV/2026-77"), ("MAWB", "123-45678905")])
    assert m1.created and m1.case.reference_code == f"SC-{m1.case.id:06d}" and len(m1.added) == 3
    assert (m1.case.hawb, m1.case.invoice_no, m1.case.mawb) == ("ISC-12345", "INV/2026-77", "123-45678905")
    m2 = link_references(session, ["inv 2026 77", ("PO", "PO-25279"), ("CONTAINER", "CSQU3054383")])
    assert not m2.created and m2.case.id == m1.case.id and sorted(m2.added) == ["CSQU3054383", "PO-25279"]
    assert m2.case.po == "PO-25279"
    assert find_case(session, "isc12345").id == m1.case.id and find_case(session, "NOTHING-1") is None


def test_unrelated_references_make_a_separate_case(session):
    a = link_references(session, ["ISC-12345"]).case
    b = link_references(session, ["XYZ-98765"]).case
    assert a.id != b.id


def test_too_short_references_are_ignored_for_grouping(session):
    m = link_references(session, ["16", "A1", "ISC-12345"])
    assert m.ignored == ["16", "A1"] and len(m.added) == 1
    none = link_references(session, ["16", " ", "AB"])
    assert none.case is None and none.ignored == ["16", "AB"]


def test_references_pointing_at_two_cases_are_a_conflict_nothing_is_merged(session):
    a = link_references(session, ["ISC-12345"]).case
    b = link_references(session, ["XYZ-98765"]).case
    m = link_references(session, ["ISC-12345", "XYZ-98765", "NEW-55555"])
    assert m.conflict and m.case is None and m.conflict_case_ids == sorted([a.id, b.id])
    assert "NEW-55555" not in {r.value for r in session.scalars(select(CaseReference))}
    assert any(l.action == "reference_conflict" for l in session.scalars(select(ProcessingLog)))


def test_cases_start_open_and_reference_codes_are_unique(session):
    cases = [new_case(session) for _ in range(3)]
    assert len({c.reference_code for c in cases}) == 3 and all(c.status is CaseStatus.OPEN for c in cases)


# ---------------- documents and versions ----------------
def _attachment(session, name):
    e = session.scalars(select(EmailRecord)).first() or EmailRecord(gmail_id="g", message_id="<m@x>")
    session.add(e)
    session.flush()
    a = Attachment(email_id=e.id, filename=name, sha256=name.ljust(64, "0"))
    session.add(a)
    session.flush()
    return a


def test_first_document_is_version_1(session):
    case = new_case(session)
    reg = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="a" * 64, doc_key="INV-77")
    assert reg.version_no == 1 and reg.superseded is None and not reg.duplicate_file and case.version_no == 1


def test_same_file_again_is_not_a_new_version(session):
    case = new_case(session)
    first = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="a" * 64, doc_key="INV-77")
    again = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="a" * 64, doc_key="INV-77")
    assert again.duplicate_file and again.document.id == first.document.id
    assert len(session.scalars(select(Document)).all()) == 1 and case.version_no == 1


def test_corrected_document_becomes_the_next_version_and_history_is_kept(session):
    case = new_case(session)
    a1 = _attachment(session, "invoice_v1.pdf")
    a2 = _attachment(session, "invoice_v2.pdf")
    v1 = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="a" * 64, doc_key="INV/77", attachment_id=a1.id)
    v2 = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="b" * 64, doc_key="inv 77", attachment_id=a2.id)
    assert v2.version_no == 2 and v2.superseded.id == v1.document.id and v2.document.supersedes_id == v1.document.id
    assert case.version_no == 2                                  # the case moves to its second round
    history = version_history(session, case)
    assert [(h.version_no, h.filename, h.current) for h in history] == [(1, "invoice_v1.pdf", False),
                                                                        (2, "invoice_v2.pdf", True)]
    assert any(l.action == "document_version" for l in session.scalars(select(ProcessingLog)))


def test_different_document_numbers_are_not_versions_of_each_other(session):
    case = new_case(session)
    a = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="a" * 64, doc_key="INV-77")
    b = register_document(session, case, doc_type="COMMERCIAL_INVOICE", sha256="b" * 64, doc_key="INV-78")
    assert a.version_no == 1 and b.version_no == 1 and case.version_no == 1


def test_documents_without_their_own_number_never_supersede_each_other(session):
    case = new_case(session)
    a = register_document(session, case, doc_type="PACKING_LIST", sha256="a" * 64)
    b = register_document(session, case, doc_type="PACKING_LIST", sha256="b" * 64)
    assert a.version_no == 1 and b.version_no == 1 and b.superseded is None


def test_same_number_in_another_case_is_independent(session):
    c1, c2 = new_case(session), new_case(session)
    register_document(session, c1, doc_type="COMMERCIAL_INVOICE", sha256="a" * 64, doc_key="INV-77")
    other = register_document(session, c2, doc_type="COMMERCIAL_INVOICE", sha256="b" * 64, doc_key="INV-77")
    assert other.version_no == 1
