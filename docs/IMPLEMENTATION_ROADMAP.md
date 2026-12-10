# Implementation roadmap

After each phase: explain what was built, list files, run tests and show results, list unresolved issues, say which credentials or answers are needed, then WAIT for approval.

| Phase | Content | Size |
|---|---|---|
| 0 | CLAUDE.md and docs only (this step) | S |
| 1 (DONE) | Foundation: settings, logger, exceptions, models, enums, status machine with audit, pytest setup, Dockerfile, requirements | M |
| 2 (DONE, mocks only) | Gmail ingestion: client, mock gateway, parser, attachments, allowlist, SPF/DKIM/DMARC, duplicates, labels, mime builder, single send function, dry run | L |
| 3 (DONE) | Document reading (PDF text + dedupe, OCR, Excel, Word, images) and classification (Claude, mocked) | L |
| 4 (DONE) | Shared core: strict identifier checks, customers, shipment cases and references, document versions, reminders and scheduler (no approval mechanism: owner decision) | L |
| 5 (DONE; HSN description check moves to Phase 10 with ICEGATE) | Use case 2 document verification: Claude reads and copies, Python guards, compares, calculates exactly and writes the report; golden tests on synthetic sets; real-document runs | XL |
| 6 (DONE) | Use case 1 cost calculation: Claude copies rates and facts from the thread, Python guards, detects the mode, calculates exactly, checks with a second calculation, replies to the sender | L |
| 7 (DONE) | Use case 4 customer email: summary, category, customer and booking match, service request record, suggested reply to the sender only | M |
| 8 (DONE) | Use case 3 sales enquiry: details copied and guarded, opportunity record, missing-details list, handover summary to the sender, follow-up reminders (also now scheduled for cost and service) | M |
| 9 | Use case 5 funds (ON HOLD) | L |
| 10 (DONE; tracking and ICEGATE built and tested with a fake browser; real carrier pages need work, see report) | Carrier tracking and ICEGATE lookup (headless browser, last) | M |
| 11 (DONE) | Orchestration, reference and error-case tests | M |
| 12 (DONE) | Production hardening: health checks, alerts, backups, PostgreSQL option | M |

Order of use cases: 2, 1, 4, 3, then 5 when released.

## Testing order
Mocked Gmail and mocked Anthropic first. Then real mailbox in --dry-run. Then live, with only the owner's address allowed.

## Environment notes (2026-12-04)
Dev machine: Python 3.13/3.14 present (target 3.12, keep compatible); no Tesseract; pdfplumber/PyMuPDF not installed; pdftotext available locally but not relied on. Reference PDFs: two are scans (no text layer), one HAWB has a huge duplicated hidden text layer.
