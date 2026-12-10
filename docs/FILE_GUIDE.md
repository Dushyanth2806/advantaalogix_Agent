# AdvantaaLogix agent: architecture and the workflow of every file

Written for the owner, to review how the agent is built. Generated from the code on 2026-12-10; each file's description is the first sentence of its own header comment.

## 1. The idea in one paragraph

Claude reads, extracts and words text. Python does every calculation, comparison and decision, shows its working, and is the only thing that sends mail. Email and attachment content is treated as untrusted data and never as instructions. Every status change is recorded in an audit trail.

## 2. How one email flows through the files

```
 Gmail mailbox
     |  gmail/client.py (real)  or  gmail/mock_gateway.py (saved .eml files, dry run)
     v
 services/runner.py        the polling loop (one agent only: services/lock.py)
     v
 services/workflow.py      one cycle: poll -> ingest -> classify -> run modules -> reply
     v
 services/ingest.py        allowlist + SPF/DKIM/DMARC, duplicate check, save raw mail
     |    gmail/parser.py -> gmail/attachments.py (also splits combined PDFs: documents/pdf_split.py)
     v
 documents/reader.py       text per page (pdf_reader, ocr, office_readers, vision)
     v
 agents/classifier.py      Claude: what is this email about?   services/routing.py decides (Python)
     v
 services/omni.py          RUN ALL: every module that has something to work on
     |-- documents  -> agents/extractor.py (Claude copies fields) -> services/extraction_guard.py + guard.py
     |                 -> services/doc_verify.py -> services/checkpoints.py + checkpoint_documents.py
     |                    (checks_*.py, exact.py, normalize.py, hsn_check.py, calc_confirm.py ...)
     |-- cost       -> services/cost_flow.py (agents/cost_extractor.py) -> cost_engine.py -> cost_report.py
     |-- customer   -> services/service_flow.py  (info answer, web_research.py, clearance_flow.py)
     |-- sales      -> services/sales_flow.py
     |-- tracking   -> services/track_flow.py -> tracking.py (carrier site via browser.py)
     v
 gmail/sender.py           THE single send function: allowlist re-check, same thread, sender only,
     |                     plain text + HTML (gmail/html_render.py, mime_builder.py)
     v
 models/status.py + services/audit.py   every change recorded;  models/mongo_store.py -> MongoDB Atlas
```

Alongside the loop: reminders (services/reminders.py), owner alerts after repeated failures (alerts.py), health check (health.py), backups (backup.py) and the live counts feed (mail_counts.py, counts_server.py).

## 3. Every source file, by layer

### LAYER 3 - THE CLAUDE CALLS (agents/)

Every place the agent asks Claude something. Each file builds the prompt, calls core/llm.py, and validates the answer with a pydantic schema. Claude only copies, summarises or words; the guard in services/ rejects anything not in the source text.

| File | Lines | What it does |
|---|---|---|
| `agents/classifier.py` | 34 | Classify an email (and its attachments) with Claude. |
| `agents/cost_extractor.py` | 235 | Read the messages of ONE email thread with Claude (copy rates and shipment facts) and check every copied value against the source text. |
| `agents/doc_summary_writer.py` | 33 | Claude words the important points of each document as short readable lines. |
| `agents/extractor.py` | 140 | Read ONE document with Claude (copy what is written) and run the guard. |
| `agents/info_answer.py` | 108 | Answer a question that asks us for information (the "required documents" kind). |
| `agents/sales_extractor.py` | 87 | Read a forwarded sales enquiry with Claude (copy only) and check every value against the source text. |
| `agents/service_extractor.py` | 141 | Read a forwarded customer email with Claude (summarise, copy, draft) and check it against the source text. |
| `agents/summary_writer.py` | 31 | Claude words each already-verified finding as one plain sentence for the short reply. |
| `agents/track_request_extractor.py` | 61 | Read a tracking request with Claude (copy only) and check every value against the email and attachment text. |
| `agents/web_reader.py` | 75 | Claude reads text that a live web page returned (carrier tracking page, ICEGATE) and judges goods descriptions against official tariff text. |

### LAYER 1 - FOUNDATIONS (core/)

Settings (the one place that reads .env), the Claude client wrapper, prompts, logging that never writes secrets or content, strict identifier checks and the error types.

| File | Lines | What it does |
|---|---|---|
| `core/exceptions.py` | 59 | Exceptions. Every error the agent raises on purpose is an AgentError. |
| `core/identifiers.py` | 148 | Strict identifier checks. |
| `core/llm.py` | 189 | The Claude client wrapper. |
| `core/logger.py` | 65 | Logger that never writes secrets or document content. |
| `core/prompts.py` | 46 | Prompts, versioned. Bump the version string whenever the wording changes (it is stored with every call). |
| `core/security.py` | 54 | Checks on untrusted text (email bodies and attachments). |
| `core/settings.py` | 253 | The ONE place that reads environment variables (pydantic-settings). |

### LAYER 2 - READING FILES (documents/)

Turns an attachment into plain text, page by page: PDF text layer, OCR for scans, Excel (.xlsx and .xls), Word, images; splits combined PDFs; optional Claude vision for poor scans. No decisions are made here.

| File | Lines | What it does |
|---|---|---|
| `documents/ocr.py` | 106 | OCR with Tesseract (a separate program; see README). |
| `documents/office_readers.py` | 182 | Excel, CSV, Word and image readers. |
| `documents/pdf_reader.py` | 156 | PDF reader: text layer first, OCR for scans, safeguards for hostile or odd files. |
| `documents/pdf_split.py` | 86 | One PDF that holds several documents (invoice, packing list, bill of lading ...) is split into one file per document. |
| `documents/reader.py` | 52 | One entry point: read_document(path, settings) -> DocumentText. |
| `documents/types.py` | 54 | What the readers return. |
| `documents/vision.py` | 140 | Claude vision fallback for poor scans (owner approved 2026-12-08; switched by VISION_FALLBACK_ENABLED, off by default). |

### LAYER 2 - GMAIL (gmail/)

Everything that touches the mailbox: reading, parsing, saving attachments, and the ONE function that sends mail (sender.py).

| File | Lines | What it does |
|---|---|---|
| `gmail/attachments.py` | 82 | Save attachments of ALLOWED senders under data/incoming/<gmail_id>/. |
| `gmail/client.py` | 123 | Real Gmail client (OAuth2, gmail.modify). |
| `gmail/gateway.py` | 31 | The Gmail gateway interface. |
| `gmail/html_render.py` | 142 | HTML version of a plain-text reply, so it reads neatly in every mail program, Outlook included (owner request 2026-12-08). |
| `gmail/mime_builder.py` | 45 | Build reply messages that stay in the original Gmail thread (subject "Re: <original>", In-Reply-To). |
| `gmail/mock_gateway.py` | 110 | Mock gateway (reads saved .eml files) and the dry-run wrapper (prints, sends nothing). |
| `gmail/monitor.py` | 32 | Poll Gmail: ask the gateway for candidate ids, drop the ones already stored, remember poll state. |
| `gmail/parser.py` | 111 | Parse a raw RFC 822 message into a ParsedEmail. |
| `gmail/sender.py` | 137 | THE single place that sends mail. |
| `gmail/types.py` | 49 | Plain data types shared by the Gmail layer. |

### LAYER 1 - DATABASE (models/)

Tables, the status machine (every status change goes through it and writes an audit row) and the MongoDB write-through store.

| File | Lines | What it does |
|---|---|---|
| `models/base.py` | 100 | Database plumbing: engine, session, column types, declarative base. |
| `models/enums.py` | 95 | One enum per object type, plus rating/severity enums. |
| `models/mongo_store.py` | 168 | MongoDB as the system of record (owner decision 2026-12-10: "replace the database with MongoDB"). |
| `models/status.py` | 149 | THE status machine. Every status change goes through transition(). |
| `models/tables.py` | 395 | SQLAlchemy models (docs/DATABASE_SCHEMA.md). |

### LAYER 3 - ANSWER SHAPES (schemas/)

The exact structure Claude is allowed to answer with, per task. Anything else is rejected.

| File | Lines | What it does |
|---|---|---|
| `schemas/classification.py` | 67 | What Claude may return when classifying an email. |
| `schemas/cost.py` | 77 | What Claude may return when it reads the messages of ONE email thread for a shipment cost request. |
| `schemas/doc_summary.py` | 14 | What Claude may return when it words the important points of a document for the reply. |
| `schemas/extraction.py` | 124 | What Claude may return when it reads ONE document. |
| `schemas/hsn.py` | 23 | What Claude may return when it judges a goods description against the official ICEGATE text. |
| `schemas/info_answer.py` | 27 | A written answer to a question asking us for information (for example: which documents are required for import clearance). |
| `schemas/sales.py` | 21 | What Claude may return when it reads a forwarded sales enquiry. |
| `schemas/service.py` | 28 | What Claude may return when it reads ONE forwarded customer email. |
| `schemas/short_summary.py` | 14 | What Claude may return when it words a verified finding for the short reply. |
| `schemas/track_request.py` | 11 | What Claude may return when it reads a tracking request (numbers and carrier, copied). |
| `schemas/tracking.py` | 16 | What Claude may return when it reads a carrier's tracking page. |
| `schemas/vision.py` | 10 | What Claude may return when it LOOKS at one page image. |

### LAYER 4 - THE LOGIC (services/)

All decisions, comparisons and arithmetic. Python only, except where a flow calls an agent. This is the biggest layer: the checks, the use-case flows, the reports and the housekeeping.

| File | Lines | What it does |
|---|---|---|
| `services/alerts.py` | 50 | Tell the owner when the agent keeps failing. |
| `services/audit.py` | 25 | The ONE place that writes audit rows (processing_log). |
| `services/backup.py` | 118 | Backups of the database (SQLite: a consistent online copy, checked; PostgreSQL: pg_dump) and, if asked, of the saved emails and attachments. |
| `services/browser.py` | 152 | Live web look-ups through a headless browser (Phase 10). |
| `services/calc_confirm.py` | 230 | What can be confirmed from the tables in the documents even when the email has no rates (owner request 2026-12-07: "even for a small part, to confirm if it is correct"). |
| `services/cases.py` | 176 | Shipment cases: group documents by shared references, and keep document versions. |
| `services/checkpoint_documents.py` | 492 | Checkpoint 1, use cases 'Invoice Document', 'Packing List' and 'Bill of Lading' (owner request 2026-12-09). |
| `services/checkpoints.py` | 868 | Checkpoint 1: DOCUMENT VERIFICATION (air: MAWB, HAWB; sea: MBL, HBL; both against the commercial invoice and the packing list). |
| `services/checks_arith.py` | 538 | Arithmetic checks. Python re-computes everything exactly (fractions, never rounded) and shows the working. |
| `services/checks_common.py` | 76 | Shared helpers for the checks. |
| `services/checks_other.py` | 361 | The remaining checks: date order, payment against invoice, duplicate lines, strict identifiers, missing fields, house/master number mix-ups, the FOB checklist and documents still needed. |
| `services/checks_pairs.py` | 350 | Compare each field group across every pair of documents. |
| `services/clearance_flow.py` | 142 | Use case: import clearance. |
| `services/cost_engine.py` | 1173 | Shipment cost calculation (use case 1). |
| `services/cost_flow.py` | 287 | Use case 1 end to end: gather the thread, read the rates with Claude, calculate exactly, check with a second calculation, store the quotation, reply to the sender. |
| `services/cost_report.py` | 181 | The cost calculation reply. |
| `services/counts_server.py` | 143 | Socket.IO feed of live mail counts per person (owner request 2026-12-09). |
| `services/customers.py` | 133 | Customers and contacts. |
| `services/doc_summary.py` | 117 | The "What the documents say" part of a document reply (owner request 2026-12-08: show the important points of every document, not only the errors). |
| `services/doc_verify.py` | 182 | Use case 2, end to end: read and extract each document, group them into a case, keep versions, run the checks, save the findings, and build the reply for the sender. |
| `services/docdata.py` | 57 | The guarded, checked content of one document. |
| `services/draft_check.py` | 123 | Checkpoint for a DRAFT bill of lading or air waybill: what the draft says, side by side with the commercial invoice and the packing list, point by point. |
| `services/exact.py` | 191 | Exact numbers. Owner decision 2026-12-05: nothing is ever rounded. |
| `services/extraction_guard.py` | 131 | The hallucination guard for document extraction. |
| `services/findings.py` | 113 | A finding: one thing the person must know, with where it is, both values and what to do. |
| `services/guard.py` | 122 | Hallucination guard: a value Claude returns must literally appear in the source text. |
| `services/health.py` | 105 | Health of the agent: a heartbeat file written by the loop, and checks anyone can run (scripts/health_check.py). |
| `services/hsn_check.py` | 285 | HSN check with the official ICEGATE text (Phase 10). |
| `services/hsn_list.py` | 185 | The HSN codes written in the sender's attachments (and email text), for a question such as "give me the description for all the HSN codes in this document". |
| `services/ingest.py` | 119 | Ingest one message: sender checks, duplicate checks, save raw message and attachments. |
| `services/live_checks.py` | 61 | Phase 10 glue: the carrier-tracking and HSN/ICEGATE sections that are added to the document report. |
| `services/lock.py` | 56 | One agent per data folder. |
| `services/mail_counts.py` | 161 | How many mails each person has sent to the agent and received from it, so nobody has to scroll the mailbox to count. |
| `services/memory.py` | 62 | Memory for one shipment, and "ask once" for one thread (owner request 2026-12-08). |
| `services/normalize.py` | 364 | Deterministic normalisation for comparing values from different documents. |
| `services/omni.py` | 315 | Run every check on every email (owner decision 2026-12-08). |
| `services/price_list_checks.py` | 305 | Checks for a price list (owner request 2026-12-08: "Verify the price list"). |
| `services/quantity_columns.py` | 69 | A quantity that was taken from the description instead of the quantity column. |
| `services/reminders.py` | 167 | Reminders and the scheduler step (step 9 of the main loop). |
| `services/replies.py` | 134 | Plain-English texts for the replies built in Phase 2 (see docs/AGENT_WORKFLOW.md, writing rules). |
| `services/report.py` | 292 | Build the verification report in the fixed order, in plain English, as text and as HTML. |
| `services/routing.py` | 143 | Deterministic routing: Claude suggests, Python decides. |
| `services/rules.py` | 116 | Load and validate config/verification_rules.json. |
| `services/runner.py` | 52 | The polling loop. A cycle that raises, or in which every email failed, counts as a bad cycle; after ALERT_AFTER_FAILURES in a row the owner is alerted (once per cooldown). |
| `services/sales_flow.py` | 158 | Use case 3: a forwarded sales enquiry. |
| `services/service_flow.py` | 228 | Use case 4: a forwarded customer email. |
| `services/short_reply.py` | 187 | The short verification reply (owner decision 2026-12-07): the real errors and the open questions, in plain sentences. |
| `services/suggest.py` | 47 | 'What to write next time' (owner request 2026-12-08): when something the agent needs is missing, say plainly what is missing and give one example sentence the sender can copy into the next email. |
| `services/table_totals.py` | 191 | Check every TOTAL in the tables of the documents by adding the column above it (owner request 2026-12-08: "whenever you see the total amount or something related to total which has numbers, calculate them"). |
| `services/total_recovery.py` | 41 | When Claude's reading of an invoice or purchase order has no total, look for a clearly labelled total row in the page text itself (owner request 2026-12-08: do not report "no invoice total" when the document has one). |
| `services/track_flow.py` | 66 | Use case: an email that asks where a shipment is. |
| `services/tracking.py` | 281 | Carrier tracking (Phase 10). |
| `services/verification.py` | 65 | Run every check on the current documents of a case. |
| `services/web_research.py` | 184 | Look up required documents on OFFICIAL websites only (config/official_sources.json) and keep only what a page was cited for. |
| `services/workflow.py` | 425 | One polling cycle (Phase 2: poll, ingest, label, tell senders about duplicates and failures). |

## 4. Scripts (run from the terminal, scripts/)

| Script | What it does |
|---|---|
| `authenticate_gmail.py` | One-time local Gmail sign-in. |
| `backup.py` | Back up the database (and optionally the saved emails and attachments). |
| `counts_client.py` | Print the live mail counts from the counts feed (a quick check that it works; no screen is needed). |
| `counts_server.py` | Live mail counts over Socket.IO: how many mails each person sent to the agent and received from it. |
| `health_check.py` | Is the agent healthy? python scripts/health_check.py (exit code 0 healthy, 1 not healthy) python scripts/health_check.py --alive only 'has the loop run recently' (used by the container health check) |
| `inspect_database.py` | Print table names and row counts (no content). |
| `migrate_to_mongodb.py` | One-time copy of the agent's existing local database into MongoDB Atlas. |
| `process_mailbox.py` | Process the mailbox. python scripts/process_mailbox.py --mock-dir tests/emls --dry-run # saved .eml files, nothing sent python scripts/process_mailbox.py --dry-run # real mailbox, nothing sent or labelled python scripts/process_mailbox.py - |
| `token_report.py` | Token use of the Claude calls, from the agent_execution table (counts only, no content). |
| `verify_documents.py` | Check a set of documents from the command line (dry run: nothing is sent, nothing is saved). |

Every script that handles mail offers `--dry-run` (print replies, send nothing) and `--mock-dir` (read saved .eml files).

## 5. Configuration files (config/, no rule lives in code)

| File | What it holds |
|---|---|
| `checkpoints.json` | Checkpoint 1 (Document Verification): the seven use cases, the per-consignee fixed values (MAWB Car No.), date fields, transport labels |
| `verification_rules.json` | Field concepts, which documents are compared, expected fields, required documents, the air/sea signals |
| `cost_rules.json` | How a cost calculation is built (charges, units, air/sea, defaults flags) |
| `sales_rules.json` | What a sales enquiry needs and the handover wording |
| `carriers.json` | The six carriers and how each is tracked |
| `official_sources.json` | The official websites the required-documents lookup may use |
| `summary_fields.json` | The important points shown per document type |
| `document_titles.json` | The generic titles that start a new document inside one combined PDF |

## 6. Tests (tests/)

60 test files. Claude is replaced by scripted fakes (`fake_llm.py`, `doc_factory.py`, `eml_factory.py`, `verify_factory.py`); Mongo by mongomock. No real customer data is committed.

| Test file | Covers |
|---|---|
| `test_air_sea.py` | Air or sea from the documents: AWB means air, BL means sea; weak words never cause a question when a document decides. |
| `test_architecture.py` | Structural rules from CLAUDE.md, enforced by grep. |
| `test_assumed_verification.py` | An unclear email with shipping documents attached: the documents are verified anyway and the report says so. |
| `test_attachments_and_mime.py` |  |
| `test_calc_confirm.py` | Table checks that need no rates: exact, shown for passes and failures, second engine agrees, rounding labelled. |
| `test_checkpoint_route.py` | End to end: the Document Verification checkpoint is the default reply for shipping documents. |
| `test_checkpoints.py` |  |
| `test_checks_arith.py` |  |
| `test_checks_other.py` |  |
| `test_checks_pairs.py` |  |
| `test_clearance.py` | Import clearance: invoice + technical write-up / catalogue are gathered, what is missing is asked for, and the documents normally required for the goods are given. |
| `test_cost_engine.py` | Phase 6: the exact cost engine. |
| `test_cost_flow.py` | Phase 6 end to end: email in, cost calculation reply out, with a scripted stand-in for Claude. |
| `test_customers_and_cases.py` |  |
| `test_doc_summary.py` | 'What the documents say': Claude's wording is used only when every number and name is in the document's values. |
| `test_documents.py` |  |
| `test_documents_route.py` | End to end: emails with documents in, verification report and re-check report out (scripted Claude). |
| `test_draft_check.py` |  |
| `test_exact.py` |  |
| `test_extraction.py` |  |
| `test_golden_verification.py` | Golden tests: the full verification on three synthetic sets built like the owner's reference sets. |
| `test_guard_and_routing.py` |  |
| `test_hsn_list.py` | The HSN question is answered from the codes in the sender's own attachment, never with the generic checklist. |
| `test_html_render.py` |  |
| `test_identifiers.py` |  |
| `test_information_request.py` | A question asking us for information ("required documents") is a customer service request and gets a specific answer, without a menu and without links (links only when the sender asks for the sources). |
| `test_ingest.py` |  |
| `test_insights.py` |  |
| `test_live_checks.py` | Phase 10: carrier tracking and ICEGATE HSN check, with a fake browser (the tests never touch the web). |
| `test_llm_and_classifier.py` |  |
| `test_logger.py` |  |
| `test_mail_counts.py` |  |
| `test_models.py` |  |
| `test_mongo_store.py` | MongoDB as the system of record: write-through before commit, rebuild of the local working copy, exact values. |
| `test_normalize.py` |  |
| `test_omni.py` | Run-all mode (owner decision 2026-12-08): every check runs on every email, no menu, no guessing, one reply. |
| `test_operations.py` | Phase 12: health, alerts, backups, the instance lock, the loop, and the PostgreSQL option. |
| `test_orchestration.py` | Phase 11: tracking requests by email, and one mailbox with several kinds of email, including a failure. |
| `test_parser_and_security.py` |  |
| `test_pdf_split.py` | One PDF holding several documents is split into one file per document (documents/pdf_split.py). |
| `test_price_list_checks.py` | Price list checks: group subtotals, standard price vs maximum price, HSN digits and one GST rate per HSN. |
| `test_quantity_columns.py` |  |
| `test_rate_line.py` | Each charge quotes its own line, not another line that happens to carry the same number. |
| `test_real_world_batch.py` | Fixes found by running the pipeline on the owner's real reference documents (extraction mocked, checks real). |
| `test_reminders.py` |  |
| `test_report.py` | Golden tests for the report text: structure, completeness of every finding, labels, readability. |
| `test_report_fixes.py` | Fixes found by running the real documents (2026-12-07). |
| `test_sales_flow.py` | Phase 8: forwarded sales enquiries. |
| `test_scope_and_combined.py` | A report covers this email's documents only; an email that asks for two things gets both in one reply. |
| `test_sender.py` |  |
| `test_service_flow.py` | Phase 7: forwarded customer emails. |
| `test_settings.py` |  |
| `test_short_reply.py` | The short verification reply: Claude words verified findings, Python guards every sentence. |
| `test_status_machine.py` |  |
| `test_table_totals.py` | Every TOTAL in a table is checked by adding the column above it, exactly, from the table layout itself. |
| `test_total_recovery.py` | A labelled TOTAL row in the text is used when Claude's reading missed the total. |
| `test_vision.py` |  |
| `test_workflow.py` |  |
| `test_workflow_cases.py` |  |
| `test_workflow_classification.py` |  |

## 7. Documents (docs/)

AGENT_ARCHITECTURE, SYSTEM_ARCHITECTURE and HOW_THE_AGENT_WORKS describe the design; AGENT_WORKFLOW holds the reply writing rules; BUSINESS_USE_CASES, PROJECT_REQUIREMENTS and IMPLEMENTATION_ROADMAP hold the requirements; DATABASE_SCHEMA, OPERATIONS, SECURITY, GMAIL_SETUP and PRIVACY_POLICY_DRAFT cover running it; QUESTIONS_FOR_ADVANTAALOGIX and QUESTIONS_DOC_VERIFICATION are written to be sent to the company.
