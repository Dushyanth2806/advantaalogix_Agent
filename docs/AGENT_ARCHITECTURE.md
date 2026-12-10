# AdvantaaLogix Email Agent: Structure and Architecture

*Describes the agent as built on 2026-12-08. It replaces the early design sketch in SYSTEM_ARCHITECTURE.md where the two differ.*

## 1. In one paragraph
A single Python program that runs in a loop (every 15 seconds). Each time round it asks Gmail for new mail, decides whether the sender is allowed, reads the email and every attachment, runs every check that has something to work on, writes **one reply**, and sends it back **to the sender only**, in the same thread. **Claude reads and words. Python calculates, compares and decides.** Everything is recorded in a database.

## 2. The big picture

```
                          GMAIL (agent mailbox)
                               |   ^
                 new mail      |   |  reply (same thread, sender only)
                               v   |
  +--------------------------------------------------------------------+
  |  POLLING LOOP  (services/runner.py)  heartbeat, alerts, one-agent lock |
  +--------------------------------------------------------------------+
                               |
                               v
  1. INGEST (services/ingest.py)
       allowlist + SPF/DKIM/DMARC  -> not allowed: IGNORED, content not stored
       duplicate check (Gmail id, Message-ID, content fingerprint) -> DUPLICATE, sender told
       save raw email + attachments, create EmailRecord
                               |
                               v
  2. READ  (documents/)   PDF text, Excel/CSV, Word, images (OCR)
                               |
                               v
  3. CLASSIFY (agents/classifier.py, Claude)
       email subject + body + attachments -> scores per intent, document types, references
       Python validates the answer and drops anything not found in the source text
                               |
                               v
  4. RUN ALL (services/omni.py)  every module that has something to work on:
       +-----------+ +------+ +---------+ +-----------+ +-------+ +----------+
       | DOCUMENTS | | COST | | SERVICE | | CLEARANCE | | SALES | | TRACKING |
       +-----------+ +------+ +---------+ +-----------+ +-------+ +----------+
       one failing module never loses the others
                               |
                               v
  5. ONE COMBINED REPLY, main topic first, "What to write next time" at the end
                               |
                               v
  6. SEND (gmail/sender.py)  the single send function; re-checks every rule
                               |
                               v
  7. RECORD  status change + audit row + message record
```

## 3. Who does what

| Claude (agents/) | Python (services/, models/, gmail/, core/) |
|---|---|
| Classify the email and each document | Allowlist, SPF/DKIM/DMARC, duplicates |
| Extract fields with the exact snippet they came from | Check the value really appears in the source (guard) |
| Word summaries, suggested replies, answers | Every calculation, comparison and decision, exact, never rounded |
| Read a web page for tracking or ICEGATE | Validate identifiers, check every figure, run a second independent calculation |
| | Status changes, sending, audit, reminders |

Claude's output is used only if it passes a pydantic schema. Text Claude writes is rejected if it contains a number, link or name that is not in the source.

## 4. The modules (what each one does)

| Module | Code | What it does |
|---|---|---|
| Document check | `services/doc_verify.py`, `checks_*.py`, `verification.py` | Summary of each document, checks across documents (weights, quantities, totals, parties), identifier checks |
| Price list check | `services/price_list_checks.py` | Subtotals, standard vs maximum price, HSN validity and one GST rate per HSN |
| Table checks | `services/calc_confirm.py`, `table_totals.py` | Quantity x price, column totals, weights, volumes, with no rate needed |
| Cost calculation | `services/cost_flow.py`, `cost_engine.py`, `exact.py` | Origin, freight and destination charges, GST, currency; rates only from the thread; second check |
| Customer service | `services/service_flow.py` | Summary, category, record matching, suggested reply, required documents, HSN list question |
| Import clearance | `services/clearance_flow.py` | What is missing, documents normally required (official sites only) |
| Sales enquiry | `services/sales_flow.py` | Opportunity record, handover summary, questions to ask |
| Tracking | `services/track_flow.py`, `tracking.py`, `browser.py` | Carrier website look-up by BL number (switched off by default) |
| HSN check and descriptions | `services/hsn_check.py`, `hsn_list.py` | Live ICEGATE look-up; the copied text must be on the page and on the same line as the code |
| Memory | `services/memory.py` | EXW/FOB, air/sea, FCL/LCL kept per shipment reference; each question asked once per thread |

## 5. Folder structure

```
src/advantaalogix_agent/
  agents/      only code that calls Claude (classifier, extractors, summary and answer writers)
  core/        settings (one place), logger (no secrets or content), security checks,
               versioned prompts, Claude client, identifier rules
  gmail/       client, monitor, parser, attachments, MIME builder, mock gateway, THE send function, HTML version
  documents/   readers for PDF, Office files, images and OCR
  models/      database tables, status values, transition() (the status machine)
  schemas/     pydantic schemas that validate everything Claude returns
  services/    the deterministic work: workflow, orchestration, checks, calculations, flows, reminders, health
scripts/       process_mailbox, verify_documents, authenticate_gmail, health_check, backup, inspect_database
config/        carriers, cost rules, official sources, sales rules, summary fields, verification rules
docs/          this document and the others
tests/         automated tests (mock Gmail, mock Claude, sample emails)
data/          database, raw emails, attachments, backups (not in version control)
secrets/       Google credentials (not in version control)
```

## 6. Rules built into the structure

| Rule | Where it is enforced |
|---|---|
| One place reads settings | `core/settings.py` (every flag, allowed senders, intervals) |
| One place sends mail | `gmail/sender.py`: recipient re-checked against the allowlist, one recipient, no CC/BCC, once per thread per 24 hours. SENT only when Gmail returns a message id, otherwise DRAFT PREPARED |
| One status machine | `models/status.py` `transition()`: illegal jumps raise, every change writes an audit row |
| One place writes the audit trail | `services/audit.py` |
| Untrusted email text | `core/security.py`; no email text approves or commands anything |
| Every Claude call | Structured output, validated, retried only on transient errors, recorded in `agent_execution` (model, prompt version, tokens) |
| Nothing hard-coded that the owner may change | Flags in `.env`, rules in `config/` |

## 7. Data stored (database tables)

| Group | Tables |
|---|---|
| Mail | EmailRecord, Attachment, OutgoingMessage, AppState |
| Shipments and documents | ShipmentCase, CaseReference, Document, ExtractedField, ComparisonResult, CorrectionRequest |
| Customers and sales | Customer, Contact, Booking, Opportunity, Followup |
| Cost | Quotation, QuotationLine, RateSource |
| Service | ServiceRequest, ResearchNote |
| Memory | ShipmentMemory, AskedQuestion, ExtractionCache |
| Control | ProcessingLog (audit), AgentExecution (Claude calls), ReminderJob, Approval (unused, no approval step) |

Database: SQLite by default; PostgreSQL is supported by setting `DATABASE_URL` (not yet tried on a live server).

## 8. Life of one email (status flow)

```
RECEIVED -> PARSED -> CLASSIFIED -> PROCESSED
                 \-> IGNORED   (sender not allowed or failed authentication)
                 \-> DUPLICATE (same email seen before; sender told)
                 \-> FAILED    (error; sender told, loop continues)
```

Every arrow goes through `transition()` and leaves an audit row.

## 9. Safety checks before a reply leaves

1. The sender was on the allowlist and passed SPF/DKIM/DMARC.
2. Every figure was calculated by Python and checked a second time by a separate method.
3. Any number, link or name in Claude's wording that is not in the source is removed.
4. The recipient is the original sender, in the original thread, with no CC or BCC.
5. No second reply in the same thread within 24 hours.
6. The reply is signed "Regards, AdvantaaLogix" and never claims an approval that was not recorded.

## 10. Running and operating
- **Loop:** `scripts/process_mailbox.py --loop 15`. Options: `--dry-run` (print replies, send nothing), `--mock-dir` (read saved `.eml` files).
- **Resilience:** one bad cycle does not stop the loop; after repeated failures the owner is alerted; a heartbeat file is written every cycle; a lock stops two agents running at once.
- **Backups:** `scripts/backup.py`. **Health check:** `scripts/health_check.py` (also used by the container health check).
- **Deployment:** Dockerfile (non-root user, one data volume). Details and the hosting notes are in `docs/OPERATIONS.md`.

## 11. External services it talks to

| Service | Used for |
|---|---|
| Gmail API | Read new mail, send replies, labels |
| Anthropic API (Claude) | Classify, extract, word text, web look-up |
| ICEGATE and carrier websites (browser) | HSN descriptions and tracking; switched on or off by flags |
| Official government sites (listed in `config/official_sources.json`) | Required-documents look-up |

## 12. Known limits
- Scanned (image-only) price lists are not read yet.
- Tracking and ICEGATE were tested against sample pages and a few live pages, not at volume.
- A full live Gmail run of the run-all flow has not been done.
- PostgreSQL has not been tried on a live server.
- Funds management (use case 5) is on hold.
