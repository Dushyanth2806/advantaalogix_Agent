from advantaalogix_agent.models.enums import Rating, Severity
from advantaalogix_agent.services.checks_pairs import compare_concepts

from .verify_factory import ctx, make_doc


def run(*docs):
    return compare_concepts(ctx(*docs))


def by_title(findings, text):
    return [f for f in findings if text in f.title]


def test_identical_values_report_nothing_and_single_documents_are_skipped():
    a = make_doc("COMMERCIAL_INVOICE", [("BUYER", "DEMO IMPORTERS PVT LTD"), ("GROSS_WEIGHT", "137.0 kg")])
    b = make_doc("HAWB", [("CONSIGNEE", "Demo  Importers Pvt Ltd"), ("GROSS_WEIGHT", "137.0 KGS")])
    assert run(a, b) == [] and run(a) == []


def test_name_spelled_differently_everywhere_is_one_grouped_finding_with_exact_differences():
    invoice = make_doc("COMMERCIAL_INVOICE", [("BUYER", "KERNEX MICOSYSTEMS (INDIA) LTD.")], key="INV1")
    policy = make_doc("INSURANCE_POLICY", [("INSURED", "KERNEX MICROSYSTEMS INDIA LTD")])
    swift = make_doc("PAYMENT_ADVICE", [("ORDERING_CUSTOMER", "KERNEX MICRO SYSTEMS INDIA LIMITED")])
    hawb = make_doc("HAWB", [("CONSIGNEE", "KERNEX MICROSYSTEMS (INDIA) LTD.")])
    f = by_title(run(invoice, policy, swift, hawb), "written differently")
    assert len(f) == 1
    f = f[0]
    assert f.rating is Rating.MISMATCH and f.severity is Severity.IMPORTANT
    assert {o.doc_type for o in f.observations} == {"COMMERCIAL_INVOICE", "INSURANCE_POLICY", "PAYMENT_ADVICE", "HAWB"}
    assert f.fix_to == "KERNEX MICROSYSTEMS (INDIA) LTD."                 # the house waybill is the reference
    text = " | ".join(f.differences)
    assert "commercial invoice: 'MICOSYSTEMS' and 'MICROSYSTEMS' (missing 'R')" in text
    assert "payment advice: spaced differently: 'MICRO SYSTEMS' and 'MICROSYSTEMS'" in text
    assert "insurance policy: punctuation differs" in text
    assert "importer or customer name" in f.why or "customs" in f.why


def test_punctuation_only_difference_is_minor():
    a = make_doc("COMMERCIAL_INVOICE", [("BUYER", "DEMO IMPORTERS (INDIA) LTD.")])
    b = make_doc("INSURANCE_POLICY", [("INSURED", "DEMO IMPORTERS INDIA LTD")])
    (f,) = run(a, b)
    assert f.rating is Rating.MISMATCH and f.severity is Severity.MINOR


def test_master_versus_house_differences_are_usually_normal_and_never_errors():
    mawb = make_doc("MAWB", [("SHIPPER", "ISCM CHINA CO"), ("CONSIGNEE", "MAYURI ASSOCIATES"),
                             ("FREIGHT_TERMS", "FREIGHT PREPAID"), ("FREIGHT_CURRENCY", "CNY")])
    hawb = make_doc("HAWB", [("SHIPPER", "SHENZHEN LITUODA TECHNOLOGY"), ("CONSIGNEE", "KEUS AUTOMATION PVT LTD"),
                             ("FREIGHT_TERMS", "FREIGHT COLLECT"), ("FREIGHT_CURRENCY", "USD")])
    findings = run(mawb, hawb)
    assert len(findings) == 4 and all(f.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM for f in findings)
    assert not any(f.is_error for f in findings)
    assert all(f.normal_reason for f in findings) and all(f.severity is Severity.MINOR for f in findings)
    consignee = by_title(findings, "importer or customer name")[0]
    assert "consolidator or agent" in consignee.normal_reason
    assert {o.value for o in consignee.observations} == {"MAYURI ASSOCIATES", "KEUS AUTOMATION PVT LTD"}


def test_a_difference_that_is_not_a_known_pattern_is_an_error_even_between_those_documents():
    inv = make_doc("COMMERCIAL_INVOICE", [("GROSS_WEIGHT", "137.0 kg")])
    mawb = make_doc("MAWB", [("GROSS_WEIGHT", "150.0 K")])
    (f,) = run(inv, mawb)
    assert f.rating is Rating.MISMATCH and f.severity is Severity.IMPORTANT


def test_weight_difference_is_a_mismatch_but_rounding_is_usually_normal():
    pl = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "136.34 kg"), ("VOLUME", "0.465948 m3")])
    awb = make_doc("HAWB", [("GROSS_WEIGHT", "137.0 kg"), ("VOLUME", "0.47 m3")])
    findings = run(pl, awb)
    weight = by_title(findings, "Gross weight")[0]
    assert weight.rating is Rating.MISMATCH
    volume = by_title(findings, "volume differs")[0]
    assert volume.rating is Rating.USUALLY_NORMAL_PLEASE_CONFIRM and "rounds its figures" in volume.normal_reason
    assert [w.split(": ")[1] for w in volume.working] == ["0.465948 m3", "0.47 m3"]          # all the numbers are shown


def test_dates_differ_golden_waybill_date():
    writeup = make_doc("TECHNICAL_WRITEUP", [("AWB_DATE", "15-11-2026")])
    mawb = make_doc("MAWB", [("EXECUTED_DATE", "19.NOV.2026")])
    hawb = make_doc("HAWB", [("EXECUTED_DATE", "19,Nov 2026")])
    (f,) = run(writeup, mawb, hawb)                                    # MAWB and HAWB agree with each other
    assert f.rating is Rating.MISMATCH and "Air waybill date" in f.title
    assert {o.doc_type for o in f.observations} == {"TECHNICAL_WRITEUP", "MAWB", "HAWB"}


def test_unreadable_date_is_not_called_a_mismatch_it_is_unable_to_determine_or_skipped():
    a = make_doc("COMMERCIAL_INVOICE", [("INVOICE_DATE", "soon")])
    b = make_doc("INSURANCE_POLICY", [("INVOICE_DATE", "04-Nov-2026")])
    (f,) = run(a, b)
    assert f.rating is Rating.MISMATCH or f.rating is Rating.UNABLE_TO_DETERMINE


def test_goods_description_written_differently_needs_a_person():
    inv = make_doc("COMMERCIAL_INVOICE", [("GOODS_DESCRIPTION", "V32 socket - PCB mount")])
    awb = make_doc("HAWB", [("GOODS_DESCRIPTION", "SWITCH PANELS")])
    (f,) = run(inv, awb)
    assert f.rating is Rating.UNABLE_TO_DETERMINE
    same = make_doc("HAWB", [("GOODS_DESCRIPTION", "V32 SOCKET - PCB MOUNT")])
    assert run(inv, same) == []


def test_carrier_named_differently_on_the_two_bills_is_unable_to_determine():
    house = make_doc("BILL_OF_LADING_HOUSE", [("CARRIER", "Wan Hai Lines Co., Ltd.")])
    master = make_doc("BILL_OF_LADING_MASTER", [("CARRIER", "Wan Hai Lines (Singapore) Pte Ltd")])
    (f,) = run(house, master)
    assert f.rating is Rating.UNABLE_TO_DETERMINE and "must be confirmed" in f.normal_reason


def test_container_type_and_originals_between_house_and_master_are_usually_normal():
    house = make_doc("BILL_OF_LADING_HOUSE", [("CONTAINER_TYPE", "40'HQ"), ("ORIGINALS_COUNT", "THREE")])
    master = make_doc("BILL_OF_LADING_MASTER", [("CONTAINER_TYPE", "40SD96"), ("ORIGINALS_COUNT", "ZERO (0)")])
    findings = run(house, master)
    assert len(findings) == 2 and all(f.is_normal for f in findings)


def test_partial_shipment_wording_on_one_bill_only():
    house = make_doc("BILL_OF_LADING_HOUSE", [("PARTIAL_SHIPMENT", "(PARTIAL SHIPMENT)")])
    master = make_doc("BILL_OF_LADING_MASTER", [])
    (f,) = run(house, master)
    assert f.rating is Rating.MISMATCH and f.severity is Severity.MINOR and "partial shipment" in f.title
    assert run(house, make_doc("BILL_OF_LADING_MASTER", [("PARTIAL_SHIPMENT", "PARTIAL SHIPMENT")])) == []


def test_street_number_difference_is_minor():
    po = make_doc("PURCHASE_ORDER", [("BENEFICIARY_ADDRESS", "26/F Casey House 36 Heung Yip Road")])
    inv = make_doc("COMMERCIAL_INVOICE", [("SELLER_ADDRESS", "26/F Casey House 38 Heung Yip Road")])
    (f,) = run(po, inv)
    assert f.severity is Severity.MINOR and any("'36' and '38'" in d for d in f.differences)


def test_different_currencies_are_called_out():
    a = make_doc("COMMERCIAL_INVOICE", [("INVOICE_TOTAL", "USD 100.00")])
    b = make_doc("INSURANCE_POLICY", [("INVOICE_TOTAL", "EUR 100.00")])
    (f,) = run(a, b)
    assert "different currencies" in f.title


def test_a_document_with_several_values_agrees_if_any_one_matches():
    a = make_doc("HAWB", [("GSTIN", "27AAAPA1234A1ZX"), ("GSTIN", "29BBBPB5678B1ZY")])
    b = make_doc("COMMERCIAL_INVOICE", [("GSTIN", "29BBBPB5678B1ZY")])
    assert run(a, b) == []


def test_uncertain_scan_values_are_never_compared():
    a = make_doc("COMMERCIAL_INVOICE", [("GROSS_WEIGHT", "108 kg")], uncertain=("GROSS_WEIGHT",))
    b = make_doc("HAWB", [("GROSS_WEIGHT", "999 kg")])
    assert run(a, b) == []


def test_result_does_not_depend_on_the_order_of_the_documents():
    a = make_doc("COMMERCIAL_INVOICE", [("GROSS_WEIGHT", "136.34 kg"), ("BUYER", "DEMO LTD")], key="I1")
    b = make_doc("HAWB", [("GROSS_WEIGHT", "137.0 kg"), ("CONSIGNEE", "DEMO LTD")])
    c = make_doc("PACKING_LIST", [("GROSS_WEIGHT", "136.34 kg")])
    one = sorted((f.key, f.rating.value) for f in run(a, b, c))
    two = sorted((f.key, f.rating.value) for f in run(c, b, a))
    assert one == two and one


def test_shortened_name_is_grouped_with_the_other_variants_as_written_differently():
    hawb = make_doc("HAWB", [("CONSIGNEE", "DEMO MICROSYSTEMS (INDIA) LTD.")])
    cert = make_doc("FREIGHT_CERTIFICATE", [("CONSIGNEE", "DEMO MICROSYSTEMS")])
    (f,) = run(hawb, cert)
    assert "written differently" in f.title and f.severity is Severity.IMPORTANT
    assert any("'(INDIA) LTD.' appears only in the" in d for d in f.differences)


def test_house_and_master_bill_numbers_are_never_compared():
    house = make_doc("BILL_OF_LADING_HOUSE", [("BL_NO", "HBL-0001")])
    master = make_doc("BILL_OF_LADING_MASTER", [("BL_NO", "MBL-9001")])
    assert run(house, master) == []
    other = make_doc("FREIGHT_CERTIFICATE", [("BL_NO", "HBL-0002")])
    assert len(run(house, other)) == 1                      # but a document quoting a different house number is flagged


def test_titles_always_follow_the_paper_trail_order_whatever_order_the_documents_arrive_in():
    inv = make_doc("COMMERCIAL_INVOICE", [("SELLER", "ACME RELAYS ASIA LTD")])
    awb = make_doc("HAWB", [("SHIPPER", "ACME NETHERLANDS B.V.")])
    one = [f.title for f in run(inv, awb)]
    two = [f.title for f in run(awb, inv)]
    assert one == two == ["The supplier or shipper name differs between the commercial invoice and the house air waybill"]


def test_a_port_written_with_the_country_and_a_voyage_with_a_letter_prefix_are_minor_formatting():
    house = make_doc("BILL_OF_LADING_HOUSE", [("PORT_OF_DISCHARGE", "CHENNAI"), ("VOYAGE_NO", "V.W076")])
    master = make_doc("BILL_OF_LADING_MASTER", [("PORT_OF_DISCHARGE", "CHENNAI, INDIA"), ("VOYAGE_NO", "W076")])
    findings = run(house, master)
    assert len(findings) == 2 and all(f.severity is Severity.MINOR and f.rating is Rating.MISMATCH for f in findings)
    assert all("written differently" in f.title for f in findings)


def test_ids_with_a_different_number_or_a_digit_prefix_are_still_important_errors():
    a = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "5001")])
    b = make_doc("INSURANCE_POLICY", [("INVOICE_NO", "15001")])                 # a missing digit is not a formatting variant
    (f,) = run(a, b)
    assert f.severity is Severity.IMPORTANT


def test_agent_and_importer_addresses_on_master_documents_are_usually_normal():
    house = make_doc("BILL_OF_LADING_HOUSE", [("CONSIGNEE_ADDRESS", "SY NO 275 RANGAPUR VILLAGE"),
                                              ("SHIPPER_ADDRESS", "ROOM 302 WANDA PLAZA WENZHOU")])
    master = make_doc("BILL_OF_LADING_MASTER", [("CONSIGNEE_ADDRESS", "NO.3 GAIETY PALACE CHENNAI"),
                                                ("SHIPPER_ADDRESS", "ROOM 5 HAIYAN ROAD NINGBO")])
    findings = run(house, master)
    assert len(findings) == 2 and all(f.is_normal for f in findings)
    inv = make_doc("COMMERCIAL_INVOICE", [("BUYER_ADDRESS", "8-2-309 BANJARA HILLS HYDERABAD")])
    hawb = make_doc("HAWB", [("CONSIGNEE_ADDRESS", "G-4 ROXANA ESTATE TOLICHOWKI HYDERABAD")])
    assert run(inv, hawb)[0].rating is Rating.MISMATCH                          # two non-master documents: still an error


def test_a_difference_names_the_document_that_shows_the_text_not_who_is_right():
    house = make_doc("BILL_OF_LADING_HOUSE", [("VOYAGE_NO", "V.W076")])
    master = make_doc("BILL_OF_LADING_MASTER", [("VOYAGE_NO", "W076")])
    (f,) = run(house, master)
    assert f.fix_to == "V.W076" and f.fix_source == "house bill of lading"
    from advantaalogix_agent.services.report import build_report, render_text
    from advantaalogix_agent.services.rules import load_rules
    from advantaalogix_agent.services.verification import run_checks
    from advantaalogix_agent.core.settings import Settings
    text = render_text(build_report(run_checks([house, master], Settings(_env_file=None)), load_rules(), "SC-1", 1))
    assert "it says 'W076', but the house bill of lading says 'V.W076'." in text
    assert "wrong text 'V.W076'" not in text and "correct text" not in text


def test_two_really_different_addresses_do_not_print_a_wall_of_differences_but_a_typo_does():
    a = make_doc("COMMERCIAL_INVOICE", [("BUYER_ADDRESS", "8-2-309 Banjara Hills Hyderabad 500034")])
    b = make_doc("HAWB", [("CONSIGNEE_ADDRESS", "G-4 Roxana Estate Tolichowki Hyderabad 500008")])
    (f,) = run(a, b)
    assert f.rating is Rating.MISMATCH and f.differences == []
    c = make_doc("COMMERCIAL_INVOICE", [("BUYER_ADDRESS", "Hardware Technology Park Raviryal")])
    d = make_doc("HAWB", [("CONSIGNEE_ADDRESS", "Hardware Techology Park Raviryal")])
    (g,) = run(c, d)
    assert g.severity is Severity.MINOR and any("TECHOLOGY" in x for x in g.differences)


def test_an_invoice_number_with_letters_added_is_minor_not_important():
    a = make_doc("COMMERCIAL_INVOICE", [("INVOICE_NO", "LTD20261101V106&8-air")])
    b = make_doc("TECHNICAL_WRITEUP", [("INVOICE_NO", "LTD20261101V106&8")])
    (f,) = run(a, b)
    assert f.severity is Severity.MINOR and "written differently" in f.title
