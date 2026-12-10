# Project requirements

> Superseded in part by the owner decisions of 2026-12-05: see the log in CLAUDE.md and section 9 of AGENT_WORKFLOW.md (no approvals, replies to the sender, six carriers, no rounding, no default facts).

## Purpose
An email-only AI agent for AdvantaaLogix (container and air freight forwarding, import and export documentation). Employees email the agent mailbox with attachments. The agent replies in the same Gmail thread and notifies the responsible person by email. There is no other interface.

## Out of scope
WhatsApp, phone numbers, voice notes, web UI, dashboard, Outlook / Microsoft Graph, any public app.

## Users and roles
| Person | Role | Approver for |
|---|---|---|
| Subhash Sir, Sudheer Sir | Sales: bring customers and opportunities | Sales status (Won/Lost) |
| Rajeshwari Ma'am, Priya Ma'am | Booking team | Bookings |
| Sunitha Ma'am | Calculates and approves shipment costs and quotations | Quotations |
| Mahender Sir (import), Taher Sir (export) | Documents and customer support emails | none |
| Madhu Sir | Verifies documents, coordinates corrections, clearance | Document clearance |
| Hema Ma'am | Funds in and out | Finance records (on hold) |
| Syed Khaja Sir | Tally reconciliation | none (on hold) |
Pronouns are not stated: use "they". Email addresses are config values (ALLOWED_SENDERS, APPROVERS), never code.

## Channel
Gmail / Google Workspace. Mailbox address in config. Allowed senders: employees only, for now only the owner's test address. Everyone else is ignored and their content not stored. Sender must also pass SPF/DKIM/DMARC.
Email replaces every earlier "WhatsApp" idea: send to the agent = email with attachments; notifications, reminders and error reports = emails; questions ("pending", "show my open requests") = an email to the agent, answered by email. Voice notes are not supported.

## Use cases (build order 2, 1, 4, 3; 5 on hold)
1. **Shipment cost calculation.** Sunitha emails booking details and rates (body, attachments, earlier messages in the same thread). A deterministic engine totals charges. Flags missing, duplicate, unusual items. DRAFT quotation to Sunitha; customer release only after her keyword approval.
2. **Document verification.** Mahender/Taher email documents. Agent extracts, normalises, compares across documents and booking records, reports to Madhu, sends a correction checklist to the responsible employee, compares re-uploads, keeps version history. Madhu clears by keyword.
3. **Sales opportunity and booking handover.** Statuses New, Follow-up, Won, Lost, Converted to Booking.
4. **Customer email and service requests.** Classify, summarise, identify customer and booking, notify employee, suggested reply for approval, reminders, statuses Open / In Progress / Waiting for Customer / Resolved.
5. **Funds inflow/outflow** (Hema). ON HOLD by the owner (2026-12-04). Not designed until released.

## Non-negotiable principles
See CLAUDE.md rules 1-12. Summary: Claude drafts and extracts, Python decides and calculates; untrusted content; no fabrication; no silent correction; approvals recorded; allowlist everywhere; duplicates reported; strict identifiers; audit trail; honest test reporting.

## Generic, not fixed (owner decision 2026-12-04)
- Reference documents in tests/fixtures/documents/ are examples of formats. Real documents will vary. Checks work on fields extracted per document type, not on layouts or on values seen in the samples.
- No fixed rates, discounts, tax rates or exchange rates anywhere. Each shipment gets its prices from the sender's email, attachments and earlier messages in that thread. A charge that applies but has no rate is MISSING.
- Business rules that depend on shipment mode (for example air import FOB: house bill freight collect, master bill freight prepaid) are config-driven rule sets per mode, so new modes are added in config, not code.

## Configurable policies (flags, not code)
APPROVAL_REQUIRED per use case; AUTO_SEND vs DRAFT per scenario and recipient type; REMINDER_DAYS; APPROVAL_EXPIRY_HOURS; RATE_SOURCE (EMAIL only); ALLOWED_SENDERS; APPROVERS (role to address); TEST_MODE_APPROVER_OVERRIDE (maps all approver roles to the owner for the first live tests); CUSTOMER_RECIPIENT_RULE; DEFAULT_VOLUMETRIC_DIVISOR (6000, overridable by the document); AIR_ROUNDING_RULE (unknown by default).

## Acceptance
Each phase ends with tests run and shown. The agent never claims SENT without a Gmail message id. A reply that fails the readability check (docs/AGENT_WORKFLOW.md) fails the build.
