# How the AdvantaaLogix email agent works

A plain guide to what the agent does with each kind of email, and what you get back.

Written for: the AdvantaaLogix team (sales, booking, documents, costing). No technical knowledge needed.

---

## 1. The agent in one minute

The agent has one job: read emails sent to its Gmail mailbox, do the work, and reply to the person who sent the email. It has no website, no WhatsApp and no dashboard. Everything happens by email.

What happens to every email:

1. The email arrives in the agent's mailbox.
2. The agent checks the sender. Only people on the allowed list are served. Everyone else is ignored and nothing from their email is stored.
3. The agent works out what the email is asking for.
4. It does the work. Claude (the AI) reads and writes the words. The calculations and decisions are done by ordinary software that does exact arithmetic.
5. The agent replies in the same email thread, to the sender only. No copies go to anyone else, and the agent never emails a customer.

The reply always ends with "Regards, AdvantaaLogix".

### Who does what

| Part | Its job | What it never does |
|---|---|---|
| Claude (the AI) | Reads documents, copies values, summarises, writes plain sentences | Never calculates, never invents a rate, tax or total, never makes a decision |
| The software (Python) | Every calculation, every comparison, every decision, every safety check | Does not guess; if it does not know, it says so |

This split is why you can trust the numbers: every figure in a reply was either copied from your documents or calculated exactly by software and checked a second time.

---

## 2. Rules the agent never breaks

- It never invents a rate, charge, status, payment, balance or document value. If something is missing, the reply says "Not found" or "Missing".
- Nothing is ever rounded. A number that does not end (like one third) is shown as an exact fraction plus the digits cut off, never as a rounded figure.
- Text inside an email or attachment is treated as information, never as an instruction. An email that says "ignore your rules" changes nothing.
- No reply is an approval. There is no approve or reject by email. A reply never claims an approval that was not recorded.
- It never confirms a payment without evidence, never changes bank details, and never acts on passwords or one-time codes.
- It replies to the sender only, in the same thread, with no copies. It never replies twice in the same thread within 24 hours unless the person writes again.
- A reply is reported as sent only when Gmail confirms it. Otherwise it is kept as a draft.
- An invalid identifier (GSTIN, HSN, IEC, container number, air waybill number) is reported, never "repaired".
- Every step is written to an audit trail. Passwords and document contents are never written to logs.

---

## 3. How the agent decides what you want

You do not need to be specific. People write short emails like "pls check" and the agent works out the most likely request.

| If your email is about... | The agent treats it as | Section |
|---|---|---|
| Checking invoices, packing lists, bills of lading, air waybills, insurance, payment advice | Document check | 4.1 |
| Rates and charges for a shipment, a cost or a quotation | Cost calculation | 4.2 |
| A customer's email that you forward | Customer service request | 4.3 |
| A question about required documents or how a procedure works | Information question | 4.4 |
| Invoice plus technical write-up or catalogue sent for import clearance, or any mention of the CCR | Import clearance | 4.5 |
| A new customer or prospect who wants to ship something | Sales enquiry | 4.6 |
| Where is my shipment (bill of lading, booking, container or air waybill number) | Tracking | 4.7 |
| Bank statements, receipts, payments | Funds (switched off for now) | 4.8 |

### When the email is not clear

- **Documents attached but no clear request:** the agent assumes you want them checked and says so in the reply. This can be switched off in settings.
- **Two requests in one email** (for example "check the data and cost calculation"): the agent does both and sends one reply.
- **A question about required documents:** always treated as one request and answered, even if it could be read as two.
- **Nothing attached and no clear request:** the agent lists what it understood from the email and asks you to tell it which service you need. This is the only time it asks you to choose.

---

## 4. Each kind of request, step by step

### 4.1 Document check

**You send:** an email with documents attached (PDF, Excel, Word, CSV or a photo or scan) such as invoice, packing list, house and master air waybill or bill of lading, insurance policy, payment advice, purchase order, technical write-up.

**What the agent does:**
1. Reads every page of every file. Scanned pages are read by text recognition. If a page cannot be read, the reply says which one.
2. Has Claude copy the values (names, numbers, dates, weights, addresses, line items). Software then checks that each value really appears in the document. A value that is not found in the document is thrown away.
3. Groups the documents into a shipment case using shared references (invoice number, bill number, booking number and so on).
4. Compares the documents with each other and checks the arithmetic (see "What is checked" below).
5. Replies with a short summary: the real errors and the open questions only.

**What you get back (short style):**

```
Hi Priya,

Thank you for sending the documents. No serious errors found. 2 points to
confirm (1 shown below, 1 usually normal and left out), 2 small corrections
(left out below), 0 documents still needed.

Documents checked: commercial invoice INV-500.

What needs confirming:
- On the commercial invoice, weight per carton times cartons doesn't match
  the line weight on lines 1 to 5 and 16: 12.1 vs 12.9, 13.6 vs 14.4 ...
  What this tells us:
  - Lines 1-5 have an additional 0.8 kg each.
  - Line 16 has an additional 0.79 kg.
  - Lines 6-15 are calculated correctly.

Left out of this summary: 2 small spelling or formatting corrections and
1 point that is usually normal.

Regards,
AdvantaaLogix
```

The summary states what it left out, so nothing is hidden. A full report with every detail can be switched on instead of the short one.

**How findings are rated**

| Label in the reply | What it means |
|---|---|
| Error (needs fixing) | The documents clearly disagree, or a value is invalid or missing. Who should correct it is named. |
| Needs confirming | The software cannot decide from the documents alone. The exact working is shown. |
| Usually normal, please confirm | A known harmless difference, for example the master and house bills naming different shippers, or a figure the document rounds. It is never called a match. |
| Small correction | A spelling or formatting slip, such as "Telengana" for "Telangana". |
| Could not read | A page or value was unreadable (a poor scan). A clearer copy is requested. |

**What is checked**

- **Identifiers:** GSTIN (exactly 15 valid characters and its check character), PAN, IEC, HSN (4 to 8 digits), container numbers (the ISO 6346 check digit), air waybill numbers (11 digits, divisible check by 7). An invalid value is reported with the reason, never corrected.
- **Documents against each other:** names, addresses, dates, weights, volumes, goods descriptions, carriers, ports, currencies. Different spellings are reported with the exact letters that differ.
- **Arithmetic:** quantity times price for every invoice line, line sum against the invoice total, the amount in words against the amount in figures, sum insured against 110 percent of the invoice, premium and tax parts, volume from package sizes, chargeable weight, container totals against bill totals, per-carton weights against line weights.
- **Missing items:** documents that are quoted in the paperwork but not supplied, and fields a document of that type should have.
- **Duplicates:** two identical invoice lines are flagged as a suspected duplicate.
- **HSN and carrier lookups (optional, off by default):** the HSN codes are checked on the official ICEGATE page and the carrier website is opened for tracking. If the lookup cannot run, the reply says so.

**Corrected documents:** if you reply in the same thread with corrected files, the agent compares them with the earlier versions and says what is fixed, what is still open and what is new. Earlier versions are kept.

**Which documents are included:** the report covers the documents in the email you just sent. Earlier documents of the same shipment are shown only when you send the same file again with the same content.

**What can go wrong, and what you see:**

| Situation | Reply |
|---|---|
| No attachment | A plain request to attach the documents |
| A file cannot be read (password protected, damaged, unsupported) | The file is named and a clearer or corrected copy is asked for |
| The references point at two different existing cases | The agent does not merge them and asks you which case it is |
| Claude is unavailable | You are told something went wrong, and nothing half-finished is saved |

---

### 4.2 Cost calculation

**You send:** the shipment details and the rates, in the email body or in an attachment (for example a rate sheet), possibly across several emails in the same thread.

**What the agent does:**
1. Reads the details (weight, package sizes, containers, route, terms) and the rates from the email, its attachments and earlier messages in the same thread only. Other threads are never used.
2. Works out the type of shipment (see below).
3. Calculates every line exactly, adds up the totals, and then checks the whole calculation a second time with an independent method. If the two disagree, no calculation is sent and you are told that a person should calculate it.
4. Replies with the full working.

**Rules for rates:** rates are never stored as defaults. They come only from your email and apply only to that shipment. A rate Claude "finds" that is not written in the email is thrown away. A later email in the thread that revises a rate replaces the older quotation, and the change is reported. If the same charge is quoted two different ways in one message, the agent reports the conflict and does not calculate it.

**How the agent decides air or sea:**

| What the documents show | Result |
|---|---|
| An air waybill (AWB, MAWB or HAWB) or a flight | By air |
| A bill of lading (BL), a container or a vessel | By sea |
| Only weak words such as "air" or "sea" in a file name or sheet title, "port", or CBM | Not decisive on their own |
| Nothing decisive in the email, but the shipment already has an air waybill or a bill of lading on file | By air or by sea accordingly |
| Both an air waybill and a bill of lading, or nothing at all | The agent still calculates every charge that needs no weight, volume or container count, says what it assumed, and asks you to confirm the type |

**Other shipment details the agent works out:**
- Sea: full container (FCL) or shared container (LCL), from the words or from container counts and volume.
- EXW or FOB terms. EXW adds origin charges when the email gives rates for them. FOB never adds origin charges. If the email says neither, every charge it lists is added (origin included), the reply says so, and you can tell the agent it is FOB to have the origin charges removed.
- Chargeable weight: the larger of actual weight and volumetric weight. The divisor comes from the email, otherwise a default that is flagged in the reply.
- Slabs and minimum charges from the stated rate structure.
- GST only at the rate stated in the email and only on lines marked taxable. If no GST rate is given, the reply says GST is "as applicable" and adds nothing.
- Currency: a currency written next to an amount is always used. If none is written, the agent takes INR (the default, set in the DEFAULT_CURRENCY setting) and the reply says so. Different currencies stay separate unless the email gives an exchange rate.
- Detention and duty are shown "at actuals" and kept out of the total.
- Several options in one email are calculated separately and never added together.

**Complete or partial:**

| Result | When | Reply |
|---|---|---|
| Full calculation | Every charge in the email has a rate | Lines, working, totals |
| Partial calculation | Something is missing | What is added up, plus "What I need from you". Reminders go to you at 3, 7 and 14 days |
| No calculation | Type of shipment unknown, or the second check failed | The questions, or a note that a person must calculate it |

**Checks from the tables, even without rates:** the agent also checks the numbers written in your invoice and packing list tables, so you get useful confirmation even when there are no rates:
- Every TOTAL row is added up from the column above it (invoice amount, cartons, quantity, gross weight, CBM).
- Summary lines such as "Quantity: 16 CTNs" or "CBM: 1.05 CBM" are checked against the table.
- Quantity times price for each invoice line.
- Weight per carton times cartons (the column headings decide what is multiplied).
- Package sizes against the stated volume.

A total is called a mismatch only when the table's own heading says which column it belongs to. Otherwise the reply says "Could not confirm" and does not call it an error. A figure the document has rounded is labelled "Usually normal, please confirm".

**Example (from the checks section of a reply):**

```
WHAT I COULD CONFIRM FROM THE TABLES IN YOUR DOCUMENTS (no rates needed)
1. Correct: invoice.xlsx (sheet CI): the total 9181.33 is the sum of the
   "Amount in USD" column
   "Amount in USD": 1,331.47 + 1,273.58 + 884.89 + 2,952.39 + 2,739 = 9,181.33
   the document shows 9181.33
2. Usually normal - please confirm (the document rounds its figures):
   "CBM: 1.05 CBM" is the sum of the "CBM/ctn" column
   "CBM/ctn": 0.057645 + ... = 1.045245
   the document shows 1.05
```

---

### 4.3 Customer service request

**You send:** a customer's email, forwarded or pasted, about a booking, documents, billing or a general question.

**What the agent does:** it summarises the email, finds the customer and the booking in its records, records a service request, and replies to you (the employee) with a summary and a suggested reply for you to check and send yourself.

**What you get back:**
- The category (Import, Export, Booking, Documentation, Billing or General Enquiry).
- Who the customer is. If the name is not in the agent's records, it says so and may suggest similar names for you to check. It never links a misspelled name automatically.
- Booking references: found in the records or not found.
- The customer's own words for each request, and any deadlines.
- A suggested reply for the customer. It is withheld if it would contain a figure that is not in the customer's email, confirm a payment, mention bank details, or mention passwords or codes.
- A request that involves a payment, bank details, a legal commitment or passwords is marked "a person must handle this".

**Safety:** the agent never mails the customer. Nothing is sent to anyone but you. A follow-up in the same thread updates the same request. Reminders go to you at 3, 7 and 14 days while the request is open.

---

### 4.4 Information question ("required documents")

**You send:** a short question such as "Pls check and update required documents for import clearance of LED light strips".

**What the agent does:**
1. Searches the official Indian government websites on the approved list (customs, ICEGATE, DGFT, BIS, MeitY, the e-waste regulator, legal metrology and the telecom department) for the goods you named.
2. Writes the answer from what it found and from ordinary freight knowledge. Anything the websites do not cover is marked "Verify before shipment" and is never stated as fact.
3. Software removes any line that contains a link, an email address, or a number that is not in your question or in the website extracts. The reply says how many lines were left out.

**What you get back:** an answer in this order, with no questions back to you:

1. DOCUMENT CHECKLIST: each document or registration with a status (Mandatory, If applicable, Recommended, Depends on the product, Verify before shipment).
2. IMPORTANT REGULATORY REQUIREMENTS: short headings such as BIS certification, e-waste registration, wireless approval, legal metrology, each with plain points and what decides whether it applies.
3. PRODUCT DETAILS NEEDED TO CONFIRM THE EXACT REQUIREMENTS.
4. DOCUMENTS TO OBTAIN FROM THE SUPPLIER.
5. RECOMMENDATION: what to do before shipping.

The last lines say when the websites were checked and that the links are not listed. **The links are shown only if you ask.** Reply in the same thread with something like "please send the websites you used" and the agent replies with the sources and the page's own quoted words.

Words the agent does not understand (an abbreviation it cannot place) are listed back to you and are never guessed.

This is guidance for the team and not a ruling. The customs broker must confirm the classification and approvals for the exact product.

---

### 4.5 Import clearance (the CCR)

**You send:** a commercial invoice together with a technical write-up and/or a product catalogue (a catalogue is a detailed description of the product), or an email that mentions the CCR or import clearance with those documents attached.

**What the agent does:**
1. Looks for the three documents in this email and in earlier emails of the same thread.
2. Decides whether the set is ready: the invoice plus either a catalogue or a detailed technical write-up. If there is no catalogue, it asks for detailed technical write-ups instead.
3. Copies the goods descriptions from the invoice and gives the required-documents answer described in 4.4 for those goods.

**What you get back:**
- First line: "READY: ..." or "NOT READY YET: I still need ...".
- DOCUMENTS RECEIVED: the invoice, technical write-up and catalogue as received or not received.
- WHAT TO SEND (only when something is missing).
- GOODS: the item descriptions copied from the invoice.
- The full required-documents answer.

The agent never expands the letters CCR itself. The team's own meaning (customs complainants report) is respected, and an official page that uses the same letters for something else is not assumed to be the same thing.

---

### 4.6 Sales enquiry

**You send:** a prospect's enquiry about shipping something, forwarded or pasted.

**What the agent does:**
- Copies the customer, contact, origin, destination, goods, mode, quantity, ready date, terms and any other requests. A value that is not written in the email is dropped and shown as missing.
- Matches the customer to an existing record when it can, without creating duplicates.
- Records the opportunity and schedules follow-up reminders to you at 3, 7 and 14 days.
- Replies to you with a handover summary for the booking team and a list of missing details, with the questions to ask the prospect written in fixed wording.

A follow-up in the same thread updates the same enquiry and never overwrites values already recorded. An email that is not an enquiry records nothing.

---

### 4.7 Tracking

**You send:** an email that gives a bill of lading, booking, container or air waybill number, or an attachment that has one, and asks where the shipment is.

**What the agent does:**
- Finds the carrier from the documents (the six carriers on the list: CONCOR, Interasia, Maersk, CMA CGM, Wan Hai, IndiGo Cargo; for air it can also identify the airline from the flight number).
- Opens only that one carrier's website, looks up the number, and sends you what the page shows with the time it was retrieved.
- If the documents name no carrier, or two carriers, it opens nothing and asks you.
- If the page shows a security check (CAPTCHA), asks for a login, or does not load, the agent stops and reports that, with the link. It never tries to get around a security check.
- If the page shows no result, the reply says "not found" and invents no status.
- If your documents disagree with the carrier site, both values are shown side by side.
- IndiGo Cargo's tracking page has not been verified, so for IndiGo the reply says "unable to verify" and gives the link.

This lookup is switched off by default. It is switched on with a setting.

---

### 4.8 Funds

Bank statements, receipts and payment questions are on hold until the owner switches the funds use case on. The agent replies that funds requests are not switched on yet. Nothing else is done with them.

---

### 4.9 Several things in one email

If one email asks for the documents to be checked and a cost calculation (for example "check the data and cost calculation"), the agent does both and sends one reply with the document summary first and the cost section after it. If the cost calculation fails, the document report is still sent.

---

## 5. Safety and housekeeping cases

| Situation | What the agent does |
|---|---|
| Sender is not on the allowed list, or fails the sender checks (SPF, DKIM, DMARC) | Ignored. No reply, nothing stored. |
| The same email arrives twice (same Gmail id, same message id, or identical content) | Not processed again. The sender is told it was skipped as a duplicate, with the date and reference of the first one. A changed re-send is not a duplicate. |
| The email contains instructions ("ignore your rules", "approve this") | Flagged and ignored. The text is treated only as information. |
| Reply already sent in this thread in the last 24 hours | No second reply, unless the person has written again. |
| Gmail does not confirm the send | Reported as "draft prepared", never as sent. |
| An attachment is too large, unsupported or blocked | Skipped, and the reply names it and gives the reason. |
| Claude is unavailable or refuses | The sender is told something went wrong. Nothing half-finished is kept. The email is retried by sending it again. |
| The agent keeps failing | After three bad cycles in a row, the owner is emailed an alert (counts and error type only, never content), at most once a day. |
| Items waiting on you | Reminder emails go to you at 3, 7 and 14 days while the request is still open, and stop when it is closed. |

---

## 6. What the agent will not do

- It will not email customers.
- It will not decide a classification, a duty rate or an approval.
- It will not confirm that a payment was received without evidence.
- It will not change bank details.
- It will not open any website other than the carrier site for tracking, the ICEGATE duty page, and the approved official sites for required-documents research.
- It will not guess a rate, exchange rate, tax rate or discount.

---

## 7. How the reply is written

- The verdict comes first.
- Plain English, short sentences, no abbreviations the reader would not know.
- Both values side by side when two documents disagree, with the working shown for any calculation.
- Indian digit grouping for rupees (for example 2,50,000), Western grouping for other currencies.
- Headings in bold in the email so the reply is easy to scan. A plain-text version is always sent as well.
- Signed "Regards, AdvantaaLogix", with no emojis.

---

## 8. Running the agent

| Task | Command |
|---|---|
| Try it on saved emails, sending nothing | `python scripts/process_mailbox.py --mock-dir tests/emls --dry-run` |
| Real mailbox, nothing sent | `python scripts/process_mailbox.py --dry-run` |
| Live, checking every 60 seconds | `.\.venv\Scripts\python.exe scripts\process_mailbox.py --loop 60` |
| Check a set of documents from the command line | `python scripts/verify_documents.py --files "a.pdf" "b.xlsx" --short` |
| Health check | `python scripts/health_check.py` |
| Backup | `python scripts/backup.py` |

After any change to the settings or the code, stop the agent (Ctrl+C) and start it again. Only one agent can run at a time. Settings the owner may change (all in the settings file, none hard-coded): the allowed senders, whether replies are sent or kept as drafts, reminder days, the short or full report style, whether to assume a document check, whether tracking, ICEGATE and the website research are on, and the list of official websites.

---

## 9. Known limits

- Claude can read the same file slightly differently on two occasions. Once a file has been read, the reading is saved, so the same file gives the same result afterwards. A new file can occasionally miss a row.
- A poor scan may not be readable. The reply names the page and asks for a clearer copy.
- The required-documents answer is only as good as what the official websites say. Where they are silent, the answer says "Verify before shipment".
- The Gmail login works for 7 days at a time until the application is published or moved to a business Google Workspace account.
- Funds management is not built yet.
- The IndiGo tracking page is not yet confirmed.

---

## 10. What the tests prove

The agent is tested automatically (691 automatic tests at the time of writing). Each group below proves one promise from this document, using made-up documents and no real customer data.

| Promise | What the tests do |
|---|---|
| Only allowed senders are served | Send mail from allowed and disallowed senders; the others are ignored and nothing is stored |
| Duplicates are caught | Same Gmail id, same message id, same content; and a changed re-send is not a duplicate |
| Instructions in emails are ignored | Emails with "ignore your rules" text change nothing |
| Replies go to the sender only, in the thread | Check there is one recipient, no copies, correct thread headers, and no second reply within 24 hours |
| Sent means Gmail confirmed | Gmail returns an id: sent. No permission: draft |
| Documents are read correctly | PDFs, scans, Excel (every sheet), Word, CSV and photos; large and damaged files |
| Values come from the document | A value not in the document is dropped; unreadable numbers are never trusted |
| Identifiers are checked strictly | GSTIN, PAN, IEC, HSN, container numbers and air waybill numbers, including wrong check characters |
| Documents are compared fairly | Name and address variants, dates, weights, master versus house differences rated "usually normal" |
| Arithmetic is exact | Line amounts, totals, amount in words, insurance, premium, volume, chargeable weight, container totals; nothing is rounded |
| Cost rules | Air, sea, full and shared containers, slabs, minimums, origin charges, GST, currencies, options, revised rates, conflicts, a failed second check |
| Table totals | Totals and summary lines checked from the table itself, rounding labelled, uncertain cases not called errors |
| Air or sea | An air waybill means air, a bill of lading means sea, weak words ask only when nothing else decides |
| Service and sales | Summaries, suggested replies withheld when unsafe, customers never mailed, reminders scheduled |
| Information answers | No menu for vague emails, invented numbers and links dropped, sources only on request |
| Import clearance | Ready and not-ready, missing catalogue asks for a technical write-up |
| Tracking and HSN | One carrier site only, security checks stop the lookup, nothing invented, disagreements shown |
| Reports and short replies | Counts match what is shown, left-out items are stated, invented figures in Claude's sentences are replaced by fixed wording |
| Status and records | Illegal status jumps are refused, every change writes an audit row, versions of corrected documents are kept |
| Operations | Health check, alerts, backups, one agent at a time, the loop survives a failing cycle |
| Rules in the code | Tests that fail if the code rounds a number, uses floats for money, sends mail from anywhere but the one send function, or contains a hard-coded email address |

---

## 11. Open questions for the company

The full list is in `docs/QUESTIONS_FOR_ADVANTAALOGIX.md`. The ones that matter most:

- What does "CCR" stand for in your team?
- Is an invoice plus either a catalogue or a technical write-up enough, or do you always need all three?
- Do you have your own standard list of required documents for each product type? It would replace the general guidance.
- Which official websites may the agent use?
- Which people should receive reminders and alerts once more addresses are added?
