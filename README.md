# AdvantaaLogix email agent

Backend-only AI agent for AdvantaaLogix. It works only through Gmail: no UI, no WhatsApp. Read [CLAUDE.md](CLAUDE.md) for the rules and [docs/](docs/) for the design.

## Status
Phases 1-5 are built (4 = identifier checks, customers, shipment cases, document versions, reminders; 5 = document verification): foundation; Gmail ingestion (allowlist, SPF/DKIM/DMARC, duplicates, labels, single send function, mock gateway, dry run); document reading (PDF, scans with OCR, Excel, CSV, Word, images); and email classification with Claude. The use cases arrive in later phases (see [docs/IMPLEMENTATION_ROADMAP.md](docs/IMPLEMENTATION_ROADMAP.md)).

## Setup (Windows)
```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # then edit; never commit .env
.venv\Scripts\python -m pytest
.venv\Scripts\python scripts\inspect_database.py
```

## OCR (scanned pages)
Tesseract is a separate program (not a pip package): `winget install UB-Mannheim.TesseractOCR`. Language data for English and Chinese goes in `assets/tessdata/` (git-ignored). Set `TESSERACT_CMD` and `TESSDATA_DIR` in `.env`. The Docker image installs it for you.

## Layout
`src/advantaalogix_agent/` holds agents, core, gmail, documents, models, schemas, services. `scripts/` holds command-line tools. `tests/` holds pytest. `data/` and `secrets/` are git-ignored. `tests/fixtures/documents/` holds confidential sample documents and is git-ignored.

## Key rules in one line each
Claude reads and drafts; Python calculates and decides. Every status change goes through `transition()`. Every policy is a setting. Rates come only from the sender's email. Nothing is sent to a non-allowlisted address.

## Try it (no Gmail needed)
```
set ALLOWED_SENDERS=owner@example.com
.venv\Scripts\python scripts\process_mailbox.py --mock-dir tests\emls --dry-run
```

## Check documents from the command line (dry run: nothing is sent or saved)
```
.venv\Scripts\python scripts\verify_documents.py --files "invoice.pdf" "hawb.pdf" --show-extraction
```
