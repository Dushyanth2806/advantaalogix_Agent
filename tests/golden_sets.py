"""Three SYNTHETIC document sets with the same structure and the same planted problems as the owner's reference
sets (air import with master and house waybills; air import with PO, invoice, insurance and payment; sea import
with house and master bills). All names, numbers and addresses are invented, so they can be committed.
Real sample files stay local; these prove the generic checks work."""
from __future__ import annotations

from advantaalogix_agent.core.identifiers import container_check_digit

from .test_identifiers import make_gstin
from .verify_factory import dim, item, make_doc

GSTIN = make_gstin()
PAN = "AAAPA1234A"


def container(owner="TSTU", serial="123456") -> str:
    return f"{owner}{serial}{container_check_digit(owner + serial)}"


def set_a():
    """Air import, master + house waybill, invoice, packing list, technical write-up."""
    writeup = make_doc("TECHNICAL_WRITEUP", [
        ("HAWB_NO", "ISCMH000111"), ("AWB_DATE", "15-11-2026"), ("INVOICE_NO", "LTD2026V1-air"), ("PACKAGES", "16"),
        ("GROSS_WEIGHT", "137.0 kg"), ("HSN_CODE", "85389000")], filename="writeup.pdf")
    writeup.spelling = [{"written": "Lightning", "suggested": "Lighting", "page": 1,
                         "snippet": "Smart Home, Automation and Lightning business"}]
    mawb = make_doc("MAWB", [
        ("MAWB_NO", "123-45678905"), ("SHIPPER", "ORIGIN AGENT CO., LTD"), ("CONSIGNEE", "CONSOL ASSOCIATES"),
        ("FLIGHT_NO", "6E9654"), ("EXECUTED_DATE", "19.NOV.2026"), ("PACKAGES", "16"), ("GROSS_WEIGHT", "137.0 K"),
        ("CHARGEABLE_WEIGHT", "200.0"), ("VOLUME", "1.20CBM"), ("RATE_PER_KG", "25.94"), ("FREIGHT_AMOUNT", "5188.00"),
        ("OTHER_CHARGES_TOTAL", "50.00"), ("TOTAL_PREPAID", "5238.00"), ("FREIGHT_TERMS", "FREIGHT PREPAID"),
        ("FREIGHT_CURRENCY", "CNY")], dims=[dim(64, 38, 32, pieces=13), dim(64, 37, 27, pieces=3)], filename="mawb.pdf")
    hawb = make_doc("HAWB", [
        ("HAWB_NO", "ISCMH000111"), ("SHIPPER", "SUPPLIER TECHNOLOGY CO., LTD."), ("CONSIGNEE", "DEMO AUTOMATION PVT. LTD."),
        ("CONSIGNEE_ADDRESS", "G-4, ROXANA ESTATE, TOLICHOWKI, HYDERABAD 500008"), ("GSTIN", GSTIN), ("PAN", PAN),
        ("IEC", PAN), ("FLIGHT_NO", "6E9654"), ("EXECUTED_DATE", "19,Nov 2026"), ("PACKAGES", "16"),
        ("GROSS_WEIGHT", "137.0"), ("FREIGHT_TERMS", "FREIGHT COLLECT"), ("FREIGHT_CURRENCY", "USD"),
        ("GOODS_DESCRIPTION", "SCM - FULLY ASSEMBLED PANELS")], filename="hawb.pdf")
    invoice = make_doc("COMMERCIAL_INVOICE", [
        ("INVOICE_NO", "LTD2026V1-air"), ("INVOICE_DATE", "04-Nov-2026"), ("SELLER", "SUPPLIER TECHNOLOGY CO., LTD."),
        ("BUYER", "DEMO AUTOMATION PVT. LTD."), ("BUYER_ADDRESS", "8-2-309/3/A, BANJARA HILLS, HYDERABAD 500034"),
        ("INVOICE_TOTAL", "USD 9,181.33"), ("CURRENCY", "USD"), ("INCOTERMS", "EXW Shenzhen"),
        ("GOODS_DESCRIPTION", "SCM - FULLY ASSEMBLED PANELS")], key="LTD2026V1AIR", filename="invoice.xlsx",
        items=[item(line_no="1", quantity="161", unit_price="8.27", amount="1331.47"),
               item(line_no="2", quantity="154", unit_price="8.27", amount="1273.58"),
               item(line_no="3", quantity="107", unit_price="8.27", amount="884.89"),
               item(line_no="4", quantity="357", unit_price="8.27", amount="2952.39"),
               item(line_no="5", quantity="1000", unit_price="2.739", amount="2739")])
    packing = make_doc("PACKING_LIST", [("PACKAGES", "16"), ("GROSS_WEIGHT", "136.34 kg"), ("VOLUME", "1.045245 CBM")],
                       filename="packing.xlsx", items=[
        item(line_no="1", count="1", unit_weight="12.1", line_weight="12.9"),
        item(line_no="2", count="10", unit_weight="6.72", line_weight="67.2"),
        item(line_no="3", count="1", unit_weight="4.55", line_weight="5.34")])
    return [writeup, mawb, hawb, invoice, packing]


def set_b():
    """Air import: purchase order, invoice, house waybill, freight certificate, marine policy, payment advice."""
    po = make_doc("PURCHASE_ORDER", [
        ("PO_NO", "PO-77001"), ("PO_DATE", "23.04.2026"), ("QUOTATION_DATE", "10.04.2025"), ("PO_TOTAL", "769,637"),
        ("AMOUNT_IN_WORDS", "Euros: Seven lakhs sixty nine thousand six hndred and thirty seven only"),
        ("BUYER", "DEMO MICROSYSTEMS (INDIA) LTD."), ("BENEFICIARY", "ACME RELAYS ASIA LTD"),
        ("BENEFICIARY_ADDRESS", "26/F CASEY HOUSE 36 HEUNG YIP ROAD HONG KONG")], key="PO77001", filename="po.pdf",
        items=[item(line_no="1", quantity="6100", unit_price="36.61", amount="223321"),
               item(line_no="2", quantity="6100", unit_price="4.78", amount="29158"),
               item(line_no="3", quantity="10675", unit_price="38.26", amount="408425.5"),
               item(line_no="4", quantity="12200", unit_price="4.13", amount="50386"),
               item(line_no="5", quantity="1525", unit_price="38.26", amount="58346.5")])
    invoice = make_doc("COMMERCIAL_INVOICE", [
        ("INVOICE_NO", "940800"), ("INVOICE_DATE", "14/7/2026"), ("SHIPMENT_DATE", "14/7/2026"),
        ("SELLER", "ACME RELAYS ASIA LTD"), ("SELLER_ADDRESS", "26/F CASEY HOUSE 38 HEUNG YIP ROAD HONG KONG"),
        ("BUYER", "DEMO MICOSYSTEMS (INDIA) LTD."), ("INVOICE_TOTAL", "EUR 20,154.40"), ("CURRENCY", "EUR"),
        ("PO_NO", "PO-77001"), ("GROSS_WEIGHT", "108.00 KGS"), ("PACKAGES", "1"), ("INCOTERMS", "Ex Works")],
        key="940800", filename="invoice.pdf", dims=[dim(86, 86, 63, pieces=1)],
        items=[item(line_no="1", part_number="338000561", description="V32 socket", hsn="8536 49 00", quantity="2,440",
                    unit_price="4.13", amount="10,077.20"),
               item(line_no="2", part_number="338000561", description="V32 socket", hsn="8536 49 00", quantity="2,440",
                    unit_price="4.13", amount="10,077.20")])
    hawb = make_doc("HAWB", [
        ("HAWB_NO", "2607202621"), ("MAWB_NO", "074-05720783"), ("SHIPPER", "ACME NETHERLANDS B.V."),
        ("CONSIGNEE", "DEMO MICROSYSTEMS (INDIA) LTD."), ("GROSS_WEIGHT", "108,0"), ("PACKAGES", "1"),
        ("VOLUME", "0.47 m3"), ("EXECUTED_DATE", "20-jul-2026"), ("FREIGHT_TERMS", "FREIGHT COLLECT"),
        ("GSTIN", GSTIN), ("IEC", PAN)], key="2607202621", filename="hawb.pdf")
    cert = make_doc("FREIGHT_CERTIFICATE", [("BL_NO", "074 0572 0783"), ("CONSIGNEE", "DEMO MICROSYSTEMS"),
                                            ("FREIGHT_AMOUNT", "INR 90,000")], filename="freight_certificate.pdf")
    policy = make_doc("INSURANCE_POLICY", [
        ("POLICY_NO", "2006/I/000123/00/000"), ("INSURED", "DEMO MICROSYSTEMS INDIA LTD"), ("SUM_INSURED", "EUR 22,171.00"),
        ("POLICY_START_DATE", "21-Jul-2026"), ("INVOICE_NO", "940800"), ("INSURANCE_BASIS", "Ex-Works + 10%"),
        ("PREMIUM_MARINE", "INR 1,178.65"), ("PREMIUM_WAR", "INR 62.03"), ("STAMP_DUTY", "1.00"),
        ("STAMP_DUTY", "Re. 0.5"), ("PREMIUM_TOTAL", "INR 1,465.38")], filename="policy.pdf")
    payment = make_doc("PAYMENT_ADVICE", [
        ("PAYMENT_AMOUNT", "EUR 769637,00"), ("VALUE_DATE", "260702"), ("ORDERING_CUSTOMER", "DEMO MICRO SYSTEMS INDIA LIMITED"),
        ("BENEFICIARY", "ACME RELAYS ASIA LTD"), ("REMITTANCE_INFO", "ADVANCE PAYMENT AGAINST IMPORTS")],
        filename="payment.pdf")
    return [po, invoice, hawb, cert, policy, payment]


def set_c():
    """Sea import, house and master bills of lading."""
    boxes = [container("TSTU", "111111"), container("TSTU", "222222"), container("TSTU", "333333")]
    rows = [dict(number=boxes[0], packages="16", gross_weight="14125.00KGS", volume="55.20CBM"),
            dict(number=boxes[1], packages="33", gross_weight="11665.00KGS", volume="52.51CBM"),
            dict(number=boxes[2], packages="10", gross_weight="11120.00KGS", volume="58.27CBM")]
    common = [("VESSEL", "SEA STAR"), ("VOYAGE_NO", "W076"), ("PACKAGES", "59"), ("GROSS_WEIGHT", "36910 KGS"),
              ("VOLUME", "165.98 CBM"), ("HSN_CODE", "84490090")]
    house = make_doc("BILL_OF_LADING_HOUSE", common + [
        ("BL_NO", "HBL-0001"), ("SHIPPER", "ZETA TRADING CO., LTD"), ("CONSIGNEE", "OMEGA FABRICS PRIVATE LIMITED"),
        ("CONSIGNEE_ADDRESS", "SY NO 275 RANGAPUR VILLAGE TELENGANA"), ("CARRIER", "WAN HAI LINES CO., LTD."),
        ("CONTAINER_TYPE", "40'HQ"), ("ORIGINALS_COUNT", "THREE"), ("PARTIAL_SHIPMENT", "(PARTIAL SHIPMENT)"),
        ("FREIGHT_TERMS", "FREIGHT PREPAID")], containers=rows, filename="house_bl.pdf")
    house.spelling = [{"written": "TELENGANA", "suggested": "TELANGANA", "page": 1, "snippet": "RANGAPUR VILLAGE TELENGANA"}]
    master = make_doc("BILL_OF_LADING_MASTER", common + [
        ("BL_NO", "MBL-9001"), ("SHIPPER", "OTHER SHIPPER TECHNOLOGY LTD"), ("CONSIGNEE", "AGENT LINES PRIVATE LIMITED"),
        ("CARRIER", "WAN HAI LINES (SINGAPORE) PTE LTD"), ("CONTAINER_TYPE", "40SD96"), ("ORIGINALS_COUNT", "ZERO (0)"),
        ("FREIGHT_TERMS", "FREIGHT PREPAID")], containers=rows, filename="master_bl.pdf")
    return [house, master]
