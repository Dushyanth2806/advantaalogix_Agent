# Database schema (SQLAlchemy; SQLite now, PostgreSQL-ready)

Rules: no raw status assignment (use transition()); money and weights stored as Numeric/Decimal strings, never float; timestamps UTC; no document content in logs; file contents live under data/, rows hold paths and SHA-256 hashes.

| Table | Key columns |
|---|---|
| email_record | id, gmail_id (unique), message_id (unique), thread_id, sender, subject, received_at, status, auth_result (spf/dkim/dmarc), fingerprint, raw_path, use_case, case_id, failure_reason, duplicate_of_id, created_at |
| attachment | id, email_id, filename, mime, sha256, path, page_count |
| document | id, case_id, attachment_id, doc_type, doc_key (the document's own number, normalised), sha256, version_no, supersedes_id, received_at |
| case_reference | id, case_id, kind, value, value_norm (unique per case); every identifier seen for a case, used to group documents |
| extracted_field | id, document_id, page, field_name, value, snippet (verbatim), confidence, guard_passed |
| shipment_case | id, reference_code, mode, hawb, mawb, bl, booking, po, invoice_no, customer_id, status, responsible_user |
| comparison_result | id, case_id, version_no (the round), field_group, field_name, doc_a, doc_b, value_a, value_b, rating, severity, reason, working, finding_key (stable across rounds), title, payload (the whole finding as JSON) |
| extraction_cache | id, sha256, prompt_version, payload (guarded extraction of one file, so Claude reads each file once), created_at |
| correction_request | id, case_id, version_no, item_no, document, page, field, current_text, required_text, owner (us/supplier/carrier/bank), status, email_id |
| approval | id, code (AL-APR-nnnnnn), kind, ref_type, ref_id, approver_role, approver_address, decision, decided_at, decided_by, expires_at, status, override_flag |
| quotation | id, reference_code, case_id, mode, status (DRAFT, AWAITING_MISSING_INFO, AWAITING_UPDATED_RATES, CALCULATED, SUPERSEDED; the approval statuses stay but are unused), currency_totals (json, exact: a decimal or numerator/denominator), grand_total_note, rate_validity, thread_id, source_email_id |
| quotation_line | id, quotation_id, section, description, basis, qty, unit_rate, currency, minimum, line_total, source_email_id, source_location, flag |
| rate_source | id, quotation_id, email_id, location, validity_text (rates are per-shipment; no reusable rate table) |
| customer | id, name, gstin, iec, pan, aliases |
| contact | id, customer_id, name, email |
| booking | id, reference, customer_id, container_spec, transport_details, status |
| opportunity (thread_id added in Phase 8) | id, customer_id, status, origin, destination, goods, needs, source_snippet, owner_user |
| followup | id, opportunity_id, due_at, done_at |
| service_request | id, category, status, customer_id, booking_id, summary, thread_id, assigned_to |
| reminder_job | id, kind, ref_type, ref_id, due_at, sent_at, to_address, created_at, attempts, outcome (SENT / NOT_NEEDED / GAVE_UP), last_error |
| processing_log | id, ts, actor, object_type, object_id, action, from_status, to_status, detail (no content) |
| agent_execution | id, ts, purpose, model, prompt_version, input_tokens, output_tokens, status, error |
| outgoing_message | id, created_at, thread_id, to_address, subject, kind, outcome (SENT / DRAFT_PREPARED / BLOCKED / DRY_RUN), gmail_message_id, reason, email_id, approval_id |
| app_state | key, value (gmail history id, last poll, health) |
| (on hold) bank_statement, transaction, match | defined when use case 5 is released |

Indexes: email_record(gmail_id), (message_id), (fingerprint); document(case_id, doc_type, version_no); approval(code); processing_log(object_type, object_id).
Duplicate protection: unique constraints on gmail_id and message_id; fingerprint = SHA-256 of normalised sender + subject + body + attachment hashes.
