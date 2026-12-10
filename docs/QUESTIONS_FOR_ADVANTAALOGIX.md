# Questions for AdvantaaLogix

Written so it can be sent to the company without the project chat. Each question shows the default the agent will use until it is answered. Status: OPEN unless marked.

## Decided (recorded with date)
- 2026-12-04: Email only, Gmail only. No WhatsApp, phone, UI or Outlook.
- 2026-12-04: Rates come from the sender's email body, its attachments and earlier messages in the same thread. They are temporary and apply only to that shipment. There is no fixed rate, discount or stored rate sheet.
- 2026-12-04: Sample documents show typical formats only. Real documents will vary and the agent must not depend on a layout.
- 2026-12-04: Funds management is on hold.

## A. Contradictions found between the company's skills: ANSWERED 2026-12-05
1. **Auto-send versus approval.** ANSWER: no approval is needed. The reply goes straight back to the person (the sender) whose email it answers. Applied: approval flags are off by default; the agent never mails customers (CUSTOMER_RECIPIENT_RULE=disabled), so employees forward anything for a customer themselves.
2. **Who receives the cost calculation.** ANSWER: the person who sent the email.
3. **Carriers.** ANSWER: six for now (CONCOR, Interasia, Maersk, CMA CGM, Wan Hai, IndiGo Cargo). IndiGo Cargo stays marked "not verified on the page". Config: config/carriers.json.
4. **Carrier named differently on the two bills.** ANSWER: follow the BL number, check it on the carrier's website, and send the information back. Any disagreement between the documents is still reported in the same reply. (Built in Phase 10; until then the reply gives the link and the reference.)
5. **HSN reply gate.** ANSWER: send the reply even when the HSN does not match, saying plainly that it does not match; also check the HSN on the ICEGATE website (Phase 10). If the website lookup cannot run, the reply says so and does not present any other source as official.
6. **Air chargeable weight rounding.** ANSWER: do not round anything anywhere; calculate every number exactly. Applied to all use cases (see AGENT_WORKFLOW.md section 9).
7. **Business description.** ANSWER: there is no default place or detail. Everything comes from the documents sent in the email, and the sample documents are format references only, not fixed data.
8. **Reply sign-off.** ANSWER: yes, "Regards, AdvantaaLogix".

## B. Use case 2: document verification
9. Who decides how serious a finding is (blocking, important, minor)? Default: the agent applies the rules in docs/QUESTIONS_DOC_VERIFICATION.md; Madhu can change them in config.
10. When Madhu overrides a blocking finding, is her written reason enough, or must someone else also agree? Default: her reason is enough, recorded with name and time.
11. How does the agent know import from export: by who sent the documents (Mahender or Taher) or by the documents? Default: by the document set; if unclear, ask the sender.
12. The company's air-import checklist covers AIR IMPORT FOB with master and house bills (house bill freight collect; master bill freight prepaid; master shipper is the China agent; master consignee is the consolidator with a CAR number). Are there checklists for air EXW, sea FCL and sea LCL? Default: only AIR-IMPORT-FOB rules exist; other modes use the common checks only.
13. One sample file is an insurance certificate for an unrelated shipment (a chemicals company). Why was it included? Default: it is treated as an example of another insurance format, not part of any case.
14. For goods ordered earlier than the PO date or quoted in an earlier year, how serious is a date conflict? Default: minor.

## C. Use case 1: shipment cost
15. Does Sunitha's request include the customer's email address for the later release? Default: no; she supplies it in the approval reply or config CUSTOMER_RECIPIENT_RULE decides.
16. How long is a quotation valid when the email states no date? Default: no validity assumed; the report says "validity not stated".
17. A reference cost PDF will be supplied. It shows format only. No rate from it is ever reused.
18. Exchange rate: converted only if the source states one; otherwise totals stay per currency. Please confirm.

## D. Use case 3: sales
19. Reminder days and number of follow-ups. Default: 3, 7, 14 days (config).
20. Which keyword marks Won or Lost, and who may send it (Subhash, Sudheer, both)? Default: WON <opportunity code> / LOST <code> from either.

## E. Use case 4: customer email
21. Employees are the only senders. Do they forward customer emails to the agent? Default: yes; the original customer is read from the forwarded text.
22. Who is responsible for Billing and General Enquiry? Default: the person who forwarded, else Subhash.

## F. People and setup
23. Pronouns and email addresses of each person. Default: "they"; addresses added in config before live use.
24. Approvers during the first live test: the owner's single address stands in for all approvers (TEST_MODE_APPROVER_OVERRIDE). Confirm.
25. Python 3.12 and Tesseract (OCR) on the dev machine and server: can they be installed? Default: develop on the installed Python (3.13/3.14) while keeping 3.12 compatibility; without Tesseract, scans are reported as "could not be read, please send a clearer copy".
26. May Claude's image reading be used for scanned pages when OCR is not installed? Default: no.
27. Google Cloud project for the Gmail API: see docs/GMAIL_SETUP.md.

## F2. Decisions made while building the Gmail layer (please confirm)
28. **One reply per thread per 24 hours.** The agent never sends twice to the same person in the same thread within 24 hours, EXCEPT when that person wrote again in the thread after our last message (otherwise a corrected re-upload sent within a day could never be answered). Is this right?
29. **Who is "the sender".** The agent replies to the From address and ignores Reply-To (Reply-To is easy to fake). Please confirm.
30. **Approvers must also be allowed recipients.** Every message the agent sends to an employee (including approvers) is re-checked against ALLOWED_SENDERS. So each approver's address must be added to ALLOWED_SENDERS as well as to the approver settings.
31. **Unsupported attachments.** Only pdf, xlsx, xls, xlsm, csv, docx, jpg, jpeg, png, tif and tiff are kept (max 25 MB each). Anything else (for example .exe or .zip) is not saved and is reported. Please tell us if other types are needed.

## F3. Decisions made while building document reading and classification (please confirm)
32. **Unclear or mixed requests.** If the agent is not at least 70% sure what an email asks for, or sees a second request at 50% or more, it asks the sender which of four services they need (cost calculation, document verification, sales enquiry, customer service) and does nothing else. Are these thresholds right? (They are settings.)
33. **Scanned pages.** Pages that are photos or scans are read by OCR twice. Any number the two readings disagree on is treated as unverified, and the agent asks for a clearer copy rather than guessing. Clear scans work well; photographed tables are the weakest case.
34. **Claude reads scans?** Claude's own image reading is NOT used (it would send page images to the Anthropic API). Tell us if it may be switched on for pages OCR cannot read.
35. **Who is told about unreadable files.** For now the sender is told which file or page could not be read, inside the reply. Should Madhu also be told when the files are documents for verification? (decided with Phase 5)

## H. Questions after the answers of 2026-12-05: ANSWERED 2026-12-05
36. **Rounded figures printed on documents.** ANSWER: yes. Show all the numbers (the exact one and the one printed on the document), labelled "Usually normal - please confirm (the document rounds its figures)", never "Match".
37. **Approval by keyword.** ANSWER: no approve or reject mechanism at all. It is not built.
38. **Who gets the document verification report.** ANSWER: the person who sent the email. No copies are sent to anyone else.

## F4. Decisions made while building document verification (please confirm)
39. **Package sizes with no unit.** Waybills often print sizes like 64*38*32*13 with no unit. The agent calculates in centimetres, says so in the report, and treats a mismatch as a question (not an error) because the unit is not certain. When the unit is written, a mismatch is an error.
40. **Insurance cover.** The sum insured is compared with 110% of the invoice value (a setting). A difference of up to 1% is listed as a small correction, larger as an error.
41. **Quotation date on a purchase order** more than 365 days before the order date is listed as a small correction (a setting). Is a year the right limit?
42. **Importer tax numbers.** A house bill of lading must show the consignee's GSTIN and Importer Exporter Code; a house air waybill is not required to (this follows your Set B and Set C lists). Confirm.
43. **No clearance step.** The report goes to the sender only. A case becomes VERIFIED when no errors are found, otherwise it stays open until corrected documents are sent. Nobody "clears" it in the agent.
44. **Spelling.** Claude points out only clear misspellings of ordinary words and place names (it found "Telengana", "bottome", "Lightning", "valauation"). Names, codes and abbreviations are not checked. Tell us if this is too noisy.
45. **HSN.** For now only the code's format is checked (4 to 8 digits; a 10-digit code is reported). The description check and the ICEGATE lookup come with the website checks.
46. **Reading the same file twice.** Once a file has been read, its result is saved, so the same file always gives the same result. A new file is read again by Claude, and two reads of the same text can differ slightly.

## F5. Decisions made while building the cost calculation (please confirm)
47. **Rates come only from the thread.** The agent reads the email, its attachments and earlier messages in the same thread (up to 10). Quoted text inside a reply is ignored so our own earlier replies are never read as rates. A later message that changes a rate wins and the reply says so.
48. **Volumetric divisor.** If the email states no divisor, 6000 is used and the reply says so. Is 6000 right for all airlines?
49. **LCL minimum.** Weight or measure is the larger of CBM and tonnes, with a minimum of 1 unless the email states another. Confirm.
50. **EXW must have origin transport and origin clearance rated.** If either is missing the calculation is marked partial and the sender is asked. Confirm.
51. **Charges the email does not mention** (for example fuel or security surcharge) are listed as "Not quoted in your email" and never added or assumed. Destination charges are only listed this way when the email gives at least one destination charge.
52. **Insurance, duty and IGST** are calculated only when the email gives a rate and the value it applies to; otherwise they are shown as at actuals. Detention, demurrage and storage are always at actuals, outside the total. Confirm.
53. **Thousands commas.** "3,500" is read as 3500 when the currency is INR or the email writes decimals with a point; otherwise the sender is asked to write it without the comma.
54. **Different currencies** are never combined unless the email states the exchange rate for that shipment. Confirm.
55. **Second check.** Every calculation is recomputed by a separate method; if the two differ, nothing is sent and the sender is told a person must calculate it.

## F6. Decisions made while building the customer email service (please confirm)
56. **Who sends the reply to the customer.** The agent only gives the employee a suggested reply; the employee sends it. Confirm.
57. **Resolved and waiting statuses.** Because email text never acts as a command, a request stays OPEN until a later message in the same thread arrives (then IN_PROGRESS). How should an employee mark a request finished, or should the agent never track that? The "pending" list is not built for the same reason.
58. **Customers and bookings** are matched from existing records only; an unknown customer or booking is reported, never created. Where will booking records come from (nothing fills the booking table yet)?
59. **Payments and bank details.** An email asking to confirm a payment or change bank details gets no suggested reply and is marked for a person. If it is mixed with another request, the agent asks which service is needed (funds management is on hold).
60. **Responsibility.** Billing and General Enquiry are assigned to the employee who forwarded the email (answer to question 22 is still the default). Confirm.

## F7. Decisions made while building the sales enquiry service (please confirm)
61. **Required details** for a handover are: customer, contact email, origin, destination, goods, air or sea, quantity, ready date, Incoterm (config/sales_rules.json). Is this the right list?
62. **Prospects are added to the customer records** automatically (name and contact only). Confirm.
63. **No Won, Lost or "converted to booking" keywords.** The opportunity stays NEW and reminders run at the configured days (3, 7, 14) then stop. How should the team close an opportunity?
64. **Handover to the booking team.** The agent gives the employee a summary to forward; it never mails the booking team or the prospect. Confirm.
65. **Reminders** are now sent for partial cost calculations, open customer requests and open enquiries, to the employee who sent the email. Confirm the days (3, 7, 14).

## F8. Decisions made while building tracking and the ICEGATE HSN check (please confirm)
66. **Where they appear.** Carrier tracking and the HSN check are added to the document verification report (before the sign-off) when the documents contain a BL, booking, container or air waybill number, or goods lines. There is no keyword command to ask for them.
67. **Which carrier.** The carrier is taken from the carrier name written on the documents. If no carrier or more than one is named, no site is opened and the sender is asked. Is it right not to route an air waybill to IndiGo Cargo unless IndiGo is named?
68. **Carrier websites.** In our tests the Maersk, CMA CGM, Wan Hai and Interasia pages showed nothing to an automated browser (this is usually bot protection, which the agent never works around). Can the carriers give a tracking API or account, or should the report simply give the link?
69. **IndiGo Cargo** stays "Unable to verify" until someone confirms its tracking page works for an air waybill.
70. **Lines with no HSN or an invalid one** are reported as MISSING. A valid code is rated MATCH, PARTIAL or MISMATCH only from the live ICEGATE text. If ICEGATE cannot be read the line is NOT CONFIRMED (this label is ours, added to the four in the skill).
71. **Alternative codes** Claude suggests are shown as "for the broker to check, not official". Is that acceptable?

## F9. Decisions made while building orchestration (please confirm)
72. **Tracking by email.** An email that only asks where a shipment is (with the BL, booking, container or air waybill number) gets the tracking report straight back to the sender. Is that how the team wants to ask?
73. **Several requests in one email** (for example tracking plus a cost request) still go back to the sender asking which one to do first. Confirm.

## F10. Operations (please answer before going live)
74. **Alert address.** Who should be told when the agent keeps failing (it must also be an allowed sender)? Alerts go after 3 failed cycles in a row, at most once a day.
75. **Backups.** How often, and where should copies be kept off the server? We suggest daily, kept for 14 days.
76. **How long to keep emails and documents** saved by the agent (they contain customer data)? Nothing is deleted today.
77. **Where will the agent run** (a company computer, a server, a cloud service)? PostgreSQL is optional; SQLite is enough for one agent.

## G. On hold
Funds management (use case 5): all questions are on hold until released.

## Import clearance (CCR)
78. What does CCR stand for in your team? The agent does not expand it. Different tools give different meanings.
79. Is an invoice plus either a catalogue or a detailed technical write-up enough to be "ready", or do you always need all three?
80. Do you have your own standard list of required documents per product type? The agent currently answers from general knowledge and says so; your list would replace that.
81. You call CCR the "customs complainants report". An ICEGATE page found by the agent mentions "Compulsory Compliance Requirements". Is that the same thing, or a different one?
82. Which official websites may the agent quote? Currently: CBIC, ICEGATE, DGFT, BIS, MeitY, eGazette (config/official_sources.json).
