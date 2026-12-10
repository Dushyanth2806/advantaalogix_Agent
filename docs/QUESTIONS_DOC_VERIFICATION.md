# Document verification: expected results

> Owner decision 2026-12-05: all arithmetic is exact (no rounding). Where a figure below is written rounded (for example 200.59 kg or 223.32), the exact value in the note at the end is what the agent shows.

IMPORTANT (owner decision 2026-12-04): the reference documents are examples of formats. Future documents will differ. The checks below are generic rules, written per field and per rating. The three sets are regression samples that show the rules working; no rule may depend on a name, number or layout from them. Where a set shows a finding that the owner's brief did not list, it is marked PROPOSED until the owner confirms the rating.

Local only: the real PDFs/Excel files stay in tests/fixtures/documents/ (git-ignored, confidential, never logged). Committed tests use synthetic JSON extractions with the same structure.

Ratings: MATCH, MISMATCH, UNABLE_TO_DETERMINE, USUALLY_NORMAL_PLEASE_CONFIRM, MISSING, DUPLICATE_SUSPECTED. Severity: blocking, important, minor.
Every finding must cite document, page and field, both values with quotes, working for computed checks, why it matters, and what to do.

## Rule types the engine must support (generic)
Party names (exact differing characters), addresses (street number, spelling), identifiers (HAWB, MAWB, BL, invoice, PO, container, seal, GSTIN, IEC, PAN with checksums), goods (description, HSN, quantity, packages, weights, volume), money (line = qty x price, totals, amount in words, payment vs invoice vs PO, currency), dates and their order (PO before order before invoice before shipment before policy start), routing, freight terms (prepaid/collect), insurance (sum insured vs 110% of invoice, premium parts), HSN format and description fit (HSN skill), container type naming, number of original bills, duplicate lines, empty mandatory fields, unrelated documents in a case.

## Set A (air import from China, master + house waybill, invoice, packing list, technical write-up)
Expected MATCH: house bill number in write-up and house bill; 16 pieces; goods description; flight; consignee GSTIN and PAN consistency; master freight 25.94 x 200.0 = 5,188.00 and total prepaid 5,238.00 with AWC 50.00; dimensions 64x38x32x13 + 64x37x27x3 = 1,203,520 cm3 = 1.2035 m3; invoice lines and total USD 9,181.33; packing list quantities (1779) equal invoice quantities.
Findings:
1. Write-up gives the waybill date 15-11-2026; both waybills are 19 Nov 2026. MISMATCH.
2. Master consignee differs from house consignee (consolidator vs importer). USUALLY_NORMAL_PLEASE_CONFIRM.
3. Master freight PREPAID in CNY, house FREIGHT COLLECT in USD. USUALLY_NORMAL_PLEASE_CONFIRM; report the currency difference. (Matches the owner's AIR-IMPORT-FOB checklist.)
4. Shipper differs (agent on master, supplier on house). USUALLY_NORMAL_PLEASE_CONFIRM.
5. Volumetric weight at divisor 6000: 1,203,520 / 6000 = 200.59 kg; master chargeable 200.0 kg. UNABLE_TO_DETERMINE: "the airline's rounding rule is not known; please confirm with the airline". Do not guess.
6. All five lines HSN 85389000 including "fully assembled panels" and a plastic enclosure. HSN result PARTIAL with up to two alternative headings and the reason; not a final ruling.
7. CHANGED: the brief said invoice and packing list were not supplied; the sample folder contains them (Excel). So nothing is listed as "still needed" for them in this sample. Generic rule stays: list any referenced-but-missing document.
8. "Lightning" for "Lighting" in the write-up. MINOR.
PROPOSED (new, from the packing list; owner to confirm rating):
9. Gross weight: packing list 136.34 kg vs waybills 137.0 kg. MISMATCH, minor (working: 12.9 + 14.4 + 14.1 + 13.2 + 9.2 + 67.2 + 5.34 = 136.34).
10. Volume: packing list 1.05 CBM (sum of carton volumes 1.045245) vs waybills 1.20 CBM. MISMATCH, important (affects chargeable weight).
11. Consignee address: invoice and packing list "Banjara Hills", house bill "Tolichowki". MISMATCH, important.
12. Packing list rows show per-carton weight different from the total for a single carton (for example 12.1 vs 12.9). UNABLE_TO_DETERMINE (may include packing weight); ask supplier.
13. Spelling "Telengana" on invoice and packing list. MINOR.
14. Owner's checklist (AIR IMPORT FOB): master shipper should be the origin agent; master consignee should be the consolidator with a CAR number; house bill freight collect; master bill freight prepaid. Implemented as config rule set AIR-IMPORT-FOB.

## Set B (air import from the Netherlands: PO, invoice with delivery note and certificate, house bill, freight certificate, marine policy, SWIFT)
Expected MATCH: invoice line 2,440 x EUR 4.13 = 10,077.20, total EUR 20,154.40; PO total EUR 769,637 = 223,321 + 29,158 + 408,425.50 + 50,386 + 58,346.50 and amount in words; pallet 86x86x63 cm = 0.466 m3 vs 0.47 m3 on the house bill; 108 kg and 1 package on invoice, delivery note and house bill; beneficiary account and bank code on invoice and SWIFT; invoice number and date quoted on the policy (to be confirmed visually in the PDF).
Findings:
1. SWIFT EUR 769,637.00 (whole PO) vs invoice EUR 20,154.40; remittance text "ADVANCE PAYMENT AGAINST IMPORTS" with no invoice reference. MISMATCH, blocking for finance review.
2. Customer name varies across invoice, SWIFT, policy, freight certificate (exact differing characters shown, brackets, typos "MICOSYSTEMS", "TECHOLOGY", "HYERABAD"). MISMATCH.
3. Sum insured EUR 22,171.00 vs 110% of invoice = 22,169.84; difference 1.16. MISMATCH, minor.
4. Premium: 1,178.65 + 62.03 = 1,240.68; + 18% GST 223.32 + stamp duty 1.00 = 1,465.00; policy states 1,465.38 (difference 0.38). UNABLE_TO_DETERMINE: "the insurer's calculation could not be reproduced; please ask the insurer for the breakdown". Stamp duty 1.00 in the table vs Re. 0.5 in the footer noted.
5. Policy start 21-Jul-2026 after invoice/ship date 14-Jul-2026 and house bill 20-Jul-2026. MISMATCH (sequence), important.
6. Policy flight and AWB fields empty. MISSING.
7. House bill shipper differs from invoice seller. USUALLY_NORMAL_PLEASE_CONFIRM.
8. Invoice lines 1 and 2 identical. DUPLICATE_SUSPECTED (PO line 12,200; invoice 4,880 = 2 x 2,440).
9. Seller street number 36 on PO and SWIFT, 38 on invoice. MISMATCH, minor.
10. Freight certificate calls the master number "HBL NO" and states INR 90,000 per shipment while the house bill shows freight collect in EUR "as agreed". MISMATCH, important.
11. PO cites quotation dated 10.04.2025 but is dated 23.04.2026. MISMATCH (date), minor.
12. Invoice HS 8536 49 00 (and 8536 4900 10); policy describes goods "Electronic And White Goods". HSN check: report for confirmation.
13. Invoice terms Ex Works, "Ship via: to be determined by customer"; PO says insurance and logistics in importer's scope. Informational.
PROPOSED (new): 14. Invoice shows "Order date 15/5/2026", which is after the PO date 23.04.2026. MISMATCH, minor. 15. Scanned invoice and PO need OCR; unreadable text is reported as such.

## Set C (sea import FCL, house and master bills of lading)
Expected MATCH: three container numbers with same seals; vessel and voyage; ports; HS code; totals 16+33+10 = 59 packages, 14,125+11,665+11,120 = 36,910 kg, 55.20+52.51+58.27 = 165.98 m3; freight prepaid on both.
Findings:
1. Carrier named as "Wan Hai Lines Co., Ltd." on the house bill and "Wan Hai Lines (Singapore) Pte Ltd" (as agent) on the master bill; vessel is Interasia's. Report the disagreement; follow the carrier named on the bill; open one tracking site. UNABLE_TO_DETERMINE until confirmed.
2. Shipper differs. USUALLY_NORMAL_PLEASE_CONFIRM.
3. "(PARTIAL SHIPMENT)" on the house bill only. MISMATCH, minor.
4. Container type 40'HQ vs 40SD96. USUALLY_NORMAL_PLEASE_CONFIRM.
5. "TELENGANA" spelling in the house bill consignee address. MINOR.
6. No consignee GSTIN or IEC on the house bill. MISSING.
7. Originals: THREE on house bill, ZERO on master. USUALLY_NORMAL_PLEASE_CONFIRM.
8. Commercial invoice and packing list not supplied. List under "still needed".

## Other sample files
- certificate-M&P-1192561.pdf: marine insurance certificate for an unrelated shipment. Belongs to no case. The engine must not group it with the sets (no shared reference) and must say so. Owner to explain its purpose (question 13).
- AIR IMPORT AWB DRAFT USECASES.xlsx: the owner's checklist (rule set AIR-IMPORT-FOB above).
- Two HAWB files for Set B appear identical (same size): detected by file hash and treated as one document, version 1.

## Rules for this module
- USUALLY_NORMAL_PLEASE_CONFIRM is never reported as an error without that label.
- Working is shown for every computed check.
- Golden tests: extraction mocked from saved JSON first; then real files in dry run on the owner's machine.

## Exact values (no rounding), 2026-12-05
- Set A volumetric weight: 64x38x32x13 + 64x37x27x3 = 1,203,520 cm3; 1,203,520 / 6000 = 15,044 / 75 = 200.58666... kg. The master waybill shows 200.0 kg. The airline's rounding rule is not known, so the rating stays UNABLE_TO_DETERMINE, with this working shown.
- Set A packing list gross weight: 12.9 + 14.4 + 14.1 + 13.2 + 9.2 + 67.2 + 5.34 = 136.34 kg exactly; the waybills show 137.0 kg (difference 0.66 kg).
- Set B pallet: 86 x 86 x 63 = 465,948 cm3 = 0.465948 m3 exactly; the house bill shows 0.47 m3, so it is "Usually normal - please confirm (the document rounds its figures)".
- Set B sum insured: 110% of EUR 20,154.40 = EUR 22,169.84 exactly; the policy shows EUR 22,171.00 (difference EUR 1.16).
- Set B premium: marine 1,178.65 + war 62.03 = 1,240.68; 18% GST = 223.3224 exactly; + stamp duty 1.00 = 1,465.0024; the policy shows 1,465.38 (difference 0.3776). The insurer's calculation could not be reproduced: please ask the insurer for the breakdown.

## Phase 5 results on the real reference documents (run 2026-12-05, real Claude, nothing sent)

Set A (write-up, master and house waybill, invoice and packing list workbook): found the write-up waybill date (1), master and
house consignee, shipper, freight terms and currency as "usually normal" (2, 3, 4), the chargeable weight as undecidable with
the exact working 200.586666... kg = 15,044/75 and the airline rounding rule left open (5), the spelling "Lightning" (8), and
the invoice and packing list as supplied (7 changed). Also found: gross weight 136.34 against 137.0, volume 1.05 against 1.20,
the consignee address difference, the per-carton weights, "bottome" and "Telengana". Not done yet: the HSN opinion (6).

Set B (purchase order, invoice, house waybill, freight certificate, policy, payment): found the blocking payment mismatch with
the whole-order explanation and the missing invoice reference (1), the customer name variants with exact characters (2), the sum
insured difference EUR 1.16 exactly (3), the premium as undecidable with exact working and no GST assumed (4), cover starting after
shipment (5), the missing policy fields (6), the shipper against the seller as usually normal (7), the identical invoice lines (8),
the master number written as a house number on the freight certificate (10) and its currency INR against EUR (10), and many real
spelling mistakes. Not done yet: HSN (12). The quotation-date finding (11) depends on Claude copying the date and was not
produced in the last run.

Set C (house and master bill of lading): found the missing consignee GSTIN and Importer Exporter Code (6), the carrier named
differently as undecidable (1), the shippers (2), container type (4), and originals (7) as usually normal, the partial shipment
wording (3), and "TELENGANA" (5). The commercial invoice and packing list are listed as still needed (8).

Corrections to this document's earlier text:
- Proposed Set B finding 14 (invoice "Order date 15/5/2026" after the PO date 23.04.2026) is WITHDRAWN. A supplier's order date
  after the customer's PO date is normal.
- The premium note above that uses 18% GST is the owner's expectation only. The policy prints no GST rate, so the agent does not
  assume one: it shows the unexplained amount (INR 223.70) and that it is 18.030434... % of marine plus war, and asks the insurer
  for the breakdown.
