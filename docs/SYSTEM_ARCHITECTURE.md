# System architecture

One Python process on a server, polling Gmail every 60 seconds. SQLite now, PostgreSQL-ready (SQLAlchemy). Secrets are environment variables. One writable data volume.

## Layout (same as the DriveTech quotation agent)
```
CLAUDE.md  README.md  requirements.txt (pinned)  Dockerfile  .dockerignore  .env.example  .gitignore
docs/
src/advantaalogix_agent/
  agents/     only code that calls Claude: classification, extraction, drafting text
  core/       settings (pydantic, one env map), logger (no secrets/content), security (prompt-injection checks),
              prompts (versioned), anthropic client, exceptions
  gmail/      client, monitor, email parser, attachment handler, mime builder, mock gateway, THE send function
  documents/  PDF / Excel / Word / image readers (OCR), report and PDF writers
  models/     SQLAlchemy models, enums, status machine: transition()
  schemas/    pydantic schemas validating everything Claude returns
  services/   deterministic Python: calculations, comparison engines, rules, approvals, workflow, scheduler
scripts/      authenticate_gmail, process_mailbox (--loop N --dry-run --mock-dir), review/approve tools, importers, inspect_database
tests/        pytest, mocked Gmail, mocked Anthropic, sample .eml, golden cases, fixtures/documents (git-ignored)
config/  assets/  data/ (git-ignored)  secrets/ (git-ignored)
```

## Division of labour
| Claude (agents/) | Python (services/, models/, gmail/) |
|---|---|
| Classify intent and document type | Allowlist, SPF/DKIM/DMARC, duplicates |
| Extract fields with source snippet and page | Hallucination guard (value must appear in source text) |
| Summarise threads, draft wording | Normalisation, validation, comparison, arithmetic |
| | Status changes, approvals, sending, audit, scheduling |
Claude output is never used unless it passes its pydantic schema.

## Single points of control
- **Settings:** core/settings.py reads one environment map. No other module reads os.environ.
- **Status:** models/status.py transition(obj, new_status, actor, reason) validates against the allowed-transition table and writes an audit row. Direct assignment to a status column is forbidden (tested by a grep test).
- **Sending:** gmail/sender.py send_reply() re-checks recipient allowlist (and the customer recipient rule for approved quotations), enforces one recipient, no CC/BCC, 24-hour per-thread limit, then calls Gmail. SENT only with a returned message id; otherwise DRAFT PREPARED.
- **Audit:** services/audit.py writes processing_log rows. Nothing else does.

## Gateways
GmailGateway (real, OAuth2 gmail.modify) and MockGateway (reads .eml from --mock-dir, records outgoing mail in memory or a folder). --dry-run wraps either gateway so nothing is sent; replies are printed.

## Document pipeline
Reader returns pages: [(document, page, text, source)]. PDF: text layer first (pdfplumber; PyMuPDF optional because Windows policy may block it; pypdf fallback), duplicate-line removal for PDFs with repeated hidden text, OCR fallback for scans (Tesseract if installed, otherwise a flagged "needs vision/clearer copy" result; Claude vision as an owner-approved fallback only). Excel/CSV: all sheets. Word: paragraphs and tables. Images: OCR. Every piece of text keeps document name and page.

## Verification engine (use case 2), generic
1. Detect document type (Claude, validated against a fixed type list).
2. Extract per type with a pydantic schema; every value stores document, page, field, verbatim snippet, confidence; guard drops values not present literally in the source.
3. Normalise (names, dates as written with ambiguity flag, Decimal amounts/weights with unit and currency, GSTIN, IEC, HSN, ISO 6346, AWB mod 7).
4. Compare field groups across every relevant document pair using rule sets from config (by shipment mode and document pair). Ratings: MATCH, MISMATCH, UNABLE_TO_DETERMINE, USUALLY_NORMAL_PLEASE_CONFIRM, MISSING, DUPLICATE_SUSPECTED.
5. Arithmetic engine with shown working. 6. Sequence checks. 7. Report text built from structured findings by a template, not free Claude text. Claude may only polish wording in non-numeric sentences; numbers and quotes come from data.

## Cost engine (use case 1)
Inputs from the email only. Modes AIR-EXW, AIR-FOB, SEA-FCL-EXW, SEA-FCL-FOB, SEA-LCL-EXW, SEA-LCL-FOB. Decimal engine: chargeable quantity, line totals with minimums, per-currency subtotals, conversion only with an exchange rate present in the source, GST only at the given rate on the given lines, independent verification pass, flags. Nothing is stored as a default rate.

## Scheduler (same loop)
Due reminders, expiry of unanswered approval requests, retry of safe steps, alerts. Errors never crash the loop: log, mark FAILED with reason, tell the responsible person, continue.

## Deployment
Docker, non-root user, 60-second loop, one data volume, GMAIL_TOKEN_JSON as server secret, health check file touched each cycle.
