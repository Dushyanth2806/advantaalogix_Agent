# Agent workflow

> Owner decisions of 2026-12-05 (section 9 at the end) supersede any earlier text here about approvals, who receives replies, the HSN reply gate and rounding.

## 1. Main loop (every 60 seconds)
1. POLL Gmail (history API, full-resync fallback).
2. INGEST each message: allowlist check, then SPF/DKIM/DMARC from Authentication-Results. Not allowed or failing: mark IGNORED, store no content, send no reply. Duplicate check (Gmail id, Message-ID, content fingerprint): mark DUPLICATE and tell the sender (text below). Save the raw message under data/incoming/.
3. PARSE email and every attachment (page and document name kept). Untrusted text is never executed as an instruction.
4. CLASSIFY (Claude, schema-validated): use case, shipment/booking reference, document types. Low confidence or several intents: route to a person with a note, never guess.
5. ROUTE to the module. Modules are deterministic Python that call Claude only to extract or draft.
6. BUILD output (report, draft quotation, summary, correction email).
7. REPLY in the same thread to the sender; notify others by a separate email. Single send function re-checks recipients. SENT only with a Gmail message id.
8. AUDIT every step and status change.
9. SCHEDULER: reminders, expiries, retries.
10. Errors never crash the loop.

## 2. Status machine (one enum per object, all via transition())
- EmailRecord: RECEIVED -> PARSED -> CLASSIFIED -> PROCESSED | FAILED | IGNORED | DUPLICATE
- DocumentCase: OPEN -> VERIFICATION_RUNNING -> DISCREPANCIES_FOUND -> CORRECTION_REQUESTED -> RESUBMITTED -> VERIFIED -> CLEARED | REJECTED
- Quotation: DRAFT -> AWAITING_INTERNAL_APPROVAL -> APPROVED -> SENT_TO_CUSTOMER | REJECTED; also AWAITING_MISSING_INFO, AWAITING_UPDATED_RATES
- Opportunity: NEW -> FOLLOW_UP -> WON -> CONVERTED_TO_BOOKING | LOST
- ServiceRequest: OPEN -> IN_PROGRESS -> WAITING_FOR_CUSTOMER -> RESOLVED
- Transaction / BankStatement: on hold with use case 5.
Transition tables live in models/status.py. Illegal jumps raise IllegalTransition.

## 3. Approvals by email only
- Each approval gets a code (AL-APR-000123) printed in the email to the approver.
- Approver replies in that thread with APPROVE or REJECT (REJECT needs a reason). Nothing else counts.
- Accepted only if: sender is the named approver for that kind (Sunitha quotations, Madhu clearance, Hema finance, booking team bookings); SPF/DKIM/DMARC pass; code matches an open approval; not expired.
- Stored with who, when, code. Other text in the reply is ignored.
- CLI fallback: scripts/approve.py. Flag APPROVAL_REQUIRED per use case.
- TEST_MODE_APPROVER_OVERRIDE lets the owner act as every approver during the first live tests; the audit row says "override".

## 4. Use case 2 mechanics (document verification)
Case grouping by shared references (HAWB, MAWB, BL, booking, PO, invoice, container). Type detection, extraction, normalisation, comparison, arithmetic, sequence checks, report, correction request, re-upload diff, clearance, HSN gate. All generic and field-based; the document formats seen so far are examples, not fixed layouts.
- Fuzzy names report the exact differing characters.
- Known legitimate differences (master vs house consignee/shipper, prepaid vs collect between master and house, container type naming) are rated USUALLY_NORMAL_PLEASE_CONFIRM and never shown as errors without that label. The list of such patterns is config.
- Mode rule sets (config): for example AIR-IMPORT-FOB: master bill freight prepaid, house bill freight collect, master shipper is the origin agent, master consignee is the consolidator with CAR number; house bill shipper/consignee/cargo/weight/packages checked against invoice and packing list. These come from the owner's own checklist; other modes are added when the owner supplies them.
- Arithmetic: invoice lines, totals, amount in words, insurance sum insured vs 110% of invoice, premium components, chargeable weight (divisor from document or default 6000; rounding rule from the carrier, unknown by default: result is UNABLE_TO_DETERMINE with working shown), freight, container totals vs bill totals, volume from dimensions.
- CLEARED needs zero open blocking findings, or a recorded override with name and reason.
- HSN and tariff: HSN check rules from the skill. Only a confirmed MATCH may leave without a person. ICEGATE lookup is Phase 10.

## 5. Use case 1 mechanics (cost calculation)
Rates only from the email, its attachments and earlier messages in the same thread. Latest revision in the thread wins and is mentioned. Missing rate for a charge that clearly applies: MISSING, status AWAITING_MISSING_INFO. EXW requires origin transportation and origin clearance. FOB has no origin lines. Detention, demurrage, storage: at actuals, outside the total. Duty and IGST: only if rates and assessable value are given. There is no draft for Sunitha and no approval (owner decision 2026-12-05): the calculation goes straight back to the sender. Built as services/cost_engine.py (exact arithmetic and a second, independent check), agents/cost_extractor.py (Claude copies, Python guards), services/cost_report.py (fixed wording) and services/cost_flow.py (thread, storage, reply). See section 10.

## 6. Use cases 3 and 4
Sales: extract customer, contacts, origin, destination, goods, needs, source snippet; list missing fields; opportunity record; reminders (config days); Won keyword; handover summary to booking team; their keyword makes CONVERTED_TO_BOOKING (no keywords are built: see section 12).
Customer email: classify (Import, Export, Booking, Documentation, Billing, General Enquiry), summarise with source kept, match customer/booking, notify employee with suggested reply, reminders, "pending" email returns the employee's open requests. The agent never mails a customer (owner decision 2026-12-05); the suggested reply goes to the employee, who sends it. See section 11.

## 7. Writing rules for every automatic email
- Plain English, short sentences, jargon explained in one line.
- One-line verdict first, then what is wrong, then what to do. Reader knows in 10 seconds if action is needed.
- Always say WHO acts, WHAT to do, WHERE (document, page, field).
- Show both values side by side with the exact quoted text. Never "mismatch" without both values.
- One line on why it matters. Separate real errors from "Usually normal - please confirm" items with that exact label.
- Never blame the sender. Never invent a cause: "cause not known".
- Show working for every calculation, Indian digit grouping (2,50,000) with currency.
- Fixed section order. Tables only for side-by-side values.
- End with: what is still needed, what happens next, case reference. Sign "Regards, AdvantaaLogix". No marketing, no emojis.

### Verification report order (to the sender; Madhu and the responsible employee are named in it)
1 VERDICT. 2 WHAT I CHECKED (documents, type, date, version). 3 ERRORS THAT MUST BE FIXED (blocking, most serious first: what is wrong, where, two values with quotes, why it matters, what to do and who). 4 POINTS TO CONFIRM. 5 SMALL CORRECTIONS. 6 DOCUMENTS STILL NEEDED. 7 WHAT HAPPENS NEXT (reply with corrected files; Madhu clears with APPROVE AL-APR-xxxxxx). 8 CASE REFERENCE and version.

### Correction request (to Mahender or Taher)
Numbered checklist: document - page - field - current text - what it should say - who corrects (us, supplier, shipping line, bank). Says if the fix is a re-issue, a carrier amendment, or an internal explanation. Asks to reply in the same thread with the corrected files and names the expected files. Never asks for what is already in the thread or database.

### Re-check report after re-upload
VERDICT first ("3 of 4 errors fixed, 1 still open, 1 new problem found"), then FIXED (old to new value), STILL OPEN, NEW, then the same what-to-do lines and clearance instruction.

### Situation texts
- Missing information: short checklist of exactly what is missing, "reply to this email with these items". Never ask for known items.
- Duplicate: "I already processed this email on <date> (reference <ref>). Nothing new was done. If this is a new request, change something such as the quantity or add a note and send it again."
- Not allowed sender or failed checks: no reply.
- Unreadable document: say which page and what could not be read, ask for a clearer copy.
- Approval request: what is approved, the amount or verdict, the code, the exact keyword, and "no other text in the reply will be acted on".
- Internal failure: one plain line: the request was not processed, nothing was sent to anyone else, resend or contact the named person.
- Quotation draft: summary line (mode, route, total), table, chargeable weight working, missing/unverified items, rate source and validity, approval instruction.
- Reminder: what is pending, since when, who it waits for, the one action needed.

### Readability check (tested)
Maximum sentence length, banned unexplained abbreviations list (config), verdict first, case reference last, every finding has document, page, field, both values, reason, action; "usually normal" items carry the label.

## 8. Dry run and mock
`scripts/process_mailbox.py --dry-run` prints replies and sends nothing. `--mock-dir` reads saved .eml files. Order: mocks, real mailbox dry run, live with only the owner's address allowed.

## 9. Owner decisions of 2026-12-05 (these win over anything above)
- **Replies:** no approval step and no approve/reject mechanism. Every reply goes straight back to the sender, in the same thread. The agent never mails customers.
- **Document verification:** Claude (the API key) reads the documents and extracts the values; Python compares, calculates and rates; the report goes back to the sender. There is no clearance keyword: Madhu is named in the report and decides outside the agent. The report goes to the sender only, with no copies.
- **HSN:** the reply is always sent, including for MISMATCH, PARTIAL and MISSING, and says so plainly. The HSN is also checked on the ICEGATE website (Phase 10); if that lookup cannot run the reply says so.
- **Carriers and tracking:** six carriers (config/carriers.json). Follow the BL number, check it on that carrier's website, send the information back (Phase 10). Document disagreements are still reported.
- **No defaults:** no default location, port, currency or other fact. Everything comes from the documents in the email. Samples are references for format only.
- **Exact arithmetic, no rounding anywhere:**
  - All calculations use exact fractions built from the Decimal values read from the documents. Nothing is rounded, quantised or truncated before or after a calculation (a test searches the code for round, quantize and ROUND_).
  - A result that ends is shown in full (110% of EUR 20,154.40 is EUR 22,169.84; 18% of 1,240.68 is 223.3224).
  - A result that does not end is shown as the exact fraction plus cut digits, marked with "..." (1,203,520 / 6000 is 200.58666... kg, exactly 15,044 / 75). Digits are cut, never rounded.
  - Air chargeable weight is the larger of gross and volumetric weight, exactly. The cost skill's "round up to 0.5 kg" is not applied. If a document or the sender states a rounding rule it is reported, not applied.
  - A figure printed on a document is compared with our exact value. If the document's figure is just our exact value shown with fewer decimals, the finding shows all the numbers (the document's and the exact one) and is labelled "Usually normal - please confirm (the document rounds its figures)", never "Match" (question 36, confirmed).
- **Sign-off:** "Regards, AdvantaaLogix".

## 10. Cost calculation (Phase 6)
- **Reading.** One Claude call reads the whole thread (this email, its attachments, and up to COST_THREAD_MAX_MESSAGES earlier stored messages of the same thread, quoted text removed) and copies shipment facts, rate lines, package sizes, containers and any exchange rate. Every copied rate, currency, basis, minimum and slab must be literally written in the message it names (guard); anything else is listed as "not used" and never calculated.
- **Mode.** Python finds air or sea, FCL or LCL, EXW or FOB from the words and facts. Unknown or conflicting parts are asked; an Incoterm other than EXW or FOB is asked. Alternatives the email labels (for example Option A, Option B) are calculated separately and never added together.
- **Quantities (exact).** Air: chargeable = larger of gross weight and volumetric (L x W x H cm x pieces / divisor; divisor from the email, else DEFAULT_VOLUMETRIC_DIVISOR and said so). Weight slabs and minimums apply when the email gives them. FCL: number of containers (size-matched when the rate says per 20 or per 40). LCL: W/M = larger of CBM and tonnes, with a minimum of 1 (or the email's own minimum, said so).
- **Totals.** Line = quantity x rate, or the minimum if higher. Each currency totalled alone; combined only with an exchange rate written in the email, with the rate shown. GST only at the stated rate and only on lines the email marks taxable. Duty, IGST and insurance only with a stated value base, otherwise at actuals. Detention, demurrage and storage are at actuals and outside the total.
- **Missing.** A charge with no rate, a missing weight, volume, container count, unit or currency, an EXW shipment without origin transport or origin clearance: listed under "What I need from you"; the quotation becomes AWAITING_MISSING_INFO. Typical charges the email does not mention are listed under "Not quoted in your email" and never added.
- **Revisions and conflicts.** A later message that changes a rate or fact wins and the change is reported. Two different values in the same message are a conflict: not calculated, asked. Identical repeats are counted once and reported.
- **Check.** verify() recomputes every line, sum and GST with integer cross-multiplication and checks no line is counted twice, FOB has no origin lines, and every line has a source. If it disagrees, no calculation is sent; the sender is told a person must calculate it.
- **Commas.** "3,500" is read as 3500 only when the currency is INR or the email writes decimals with a point; otherwise the sender is asked.
- **Statuses.** A full calculation: quotation CALCULATED. A partial one or a question: AWAITING_MISSING_INFO. An older open quotation of the same thread becomes SUPERSEDED.

## 11. Customer email (Phase 7)
- **Input.** An employee forwards or pastes a customer email. Claude reads the text and attachments once and returns the category (Import, Export, Booking, Documentation, Billing, General Enquiry), a short summary, the original customer's name and email address, references, each ask with the customer's exact words, deadlines, and a suggested reply.
- **Checks in Python.** Customer name, address, references, deadlines and every quoted ask must be written in the email, or they are dropped and the employee is told. A summary or suggested reply that contains a figure not in the email is dropped. A suggested reply that confirms a payment, mentions bank details or passwords is never shown. If Claude flags payment, bank details, legal commitments or credentials, no reply is drafted and a person is named as responsible.
- **Records.** The customer and booking are matched only against existing records (nothing is created from a customer email). A ServiceRequest is recorded (OPEN, assigned to the sender). A later message in the same thread updates the same request instead of creating another; a request WAITING_FOR_CUSTOMER becomes IN_PROGRESS.
- **Reply.** To the sender only: summary, customer and booking match, the customer's own words, deadlines, the suggested reply marked "not sent", and a statement that no shipment status, tracking or payment was checked. Nothing is sent to the customer or anyone else.
- **Not built (no keyword commands, rule 3):** marking a request resolved or waiting by email, and the "pending" list. Statuses beyond OPEN are changed only by a later message in the same thread.

## 12. Sales enquiry (Phase 8) and reminders
- **Input.** An employee forwards a prospect's email. Claude copies customer, contact, origin, destination, goods, mode, quantity, ready date, Incoterm, other requests and the enquiry sentence. Every value must be written in the email or it is dropped and reported.
- **Required details** are listed in config/sales_rules.json (the employee can change them). Anything absent is shown as "Not found", listed as missing, and turned into a fixed-wording question the employee can ask the prospect (never sent by the agent).
- **Records.** The customer is matched to an existing one or added as a prospect, with the contact. An Opportunity (OP-nnnnnn, NEW, owner = the sender) is recorded. A later message in the same thread updates the same opportunity: it fills gaps and never replaces a recorded value; reminders are not scheduled twice.
- **Reply.** To the sender only: a handover summary for the booking team (the employee forwards it; the agent sends nothing to the booking team), the missing details, and the questions to ask. No price is quoted.
- **Not built:** WON, LOST and booking-conversion keywords (no email text acts as a command), so an opportunity stays NEW. Reminders stop when the status changes, and nothing changes it yet.
- **Reminders (all use cases).** After each calculation that is partial (MISSING_INFO), each service request (SERVICE_PENDING) and each opportunity (FOLLOW_UP), one reminder per day in REMINDER_DAYS is scheduled to the sender. A reminder is skipped if the item is no longer pending (for example a superseded quotation).

## 13. Carrier tracking and the ICEGATE HSN check (Phase 10)
Both are sections of the document verification report, added before the sign-off. Claude reads page text and copies it; Python guards every value against the page text, compares and decides.
- Tracking: carrier from the carrier name on the documents; one site only; no carrier or several carriers means the sender is asked; documents that disagree on the BL, booking, container or air waybill number are reported, not chosen. CAPTCHA, login, security block or a blank page stops the look-up (never bypassed); a failed load is retried once. A status is shown only from the live page with its retrieval time. IndiGo Cargo is "Unable to verify" with the link until config/carriers.json says verified_on_page.
- HSN: every goods line is reported. Invalid or missing code: MISSING. Valid code: ICEGATE (https://www.icegate.gov.in/Webappl/Trade-Guide-on-Imports) is read live; Claude rates the description MATCH, PARTIAL or MISMATCH against the official wording; a reason that contains a figure not in the description or official text is withheld and a MATCH becomes PARTIAL. If ICEGATE cannot be read the line is NOT CONFIRMED and the reply says why. Duty figures are shown only as copied from ICEGATE.
- Switches: TRACKING_ENABLED, ICEGATE_ENABLED (both off by default), BROWSER_HEADLESS, BROWSER_TIMEOUT_SECONDS, ICEGATE_MAX_CODES.

## 14. Orchestration (Phase 11)
- One cycle (scripts/process_mailbox.py, --loop N for a loop): collect new Gmail ids; for each, ingest, classify, route to one module (documents, cost, sales, service, tracking) or ask the sender for clarification; send the reply; then run reminders. One failing email is marked FAILED, the sender is told, and the cycle goes on. A failing cycle in --loop mode is logged and the loop continues. A second run never reprocesses or re-sends.
- Tracking request: an email whose only request is "where is this shipment" (with a BL, booking, container or air waybill number in the text or an attachment) is routed to services/track_flow.py. Numbers and carrier are copied by Claude and guarded against the email text. The same one-site tracking check as in section 13 runs, and the report goes to the sender only. There is no keyword command.

## 15. Unclear requests (owner decision 2026-12-07)
When the email does not say what is needed, the agent no longer just shows a menu.
- If at least one attachment is confidently recognised as a shipping document (not unknown, bank statement, rate quotation or booking record) and `ASSUME_DOCUMENT_VERIFICATION` is on (default), the documents are verified. The report opens by saying the request was assumed, lists what was recognised, and invites the sender to reply if something else was meant. One reply only.
- Otherwise the reply says "What I could see in your email" (each attachment with its recognised type, the numbers found in the source, and what the email seems to say), then offers the menu of use cases.
- Cost, sales, service and tracking are NOT started by assumption: they need rates, a customer email or a carrier that the sender has not given. The reply tells the sender what each needs.
