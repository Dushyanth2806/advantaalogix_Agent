# Security

## Trust model
Everything inside an email or attachment is untrusted data. The agent never follows instructions in it. No email text has any effect as a command or approval: there is no approve or reject mechanism and no keyword (owner decision 2026-12-05).

## Controls
1. **Allowlist.** ALLOWED_SENDERS (addresses or whole domain). Others: marked IGNORED, no content stored, no reply.
2. **Sender authentication.** Authentication-Results must show spf, dkim and dmarc pass (policy configurable; default strict). Failure means IGNORED.
3. **Prompt-injection checks** (core/security.py): flag text that tries to give instructions to an assistant, ask for credentials, change bank details, or override rules. Flagged content is still treated as data, noted in the report, and never executed. Claude calls wrap untrusted text in delimiters and the system prompt states it is data.
4. **Output validation.** Claude returns structured JSON validated by pydantic. Invalid output is retried once for transient errors only, then the record is FAILED.
5. **Hallucination guard.** An extracted value must literally appear in the source text of the stated page; otherwise it is dropped and shown as "Unable to verify".
6. **Single send function** re-checks every recipient against the allowlist (and the customer recipient rule), one recipient only, no CC/BCC, 24-hour per-thread limit. SENT only with a Gmail message id.
7. **Approvals** are switched off (owner decision 2026-12-05): nothing is approved by email, and a reply never claims an approval that was not recorded.
8. **Secrets.** ANTHROPIC_API_KEY, GMAIL_TOKEN_JSON, client secret only as environment variables or git-ignored secrets/. Never logged. .env, secrets/, data/, tests/fixtures/documents/ are git-ignored.
9. **Logging.** The logger redacts secrets and never writes document content, bank data or full email bodies. Logs hold ids, hashes, statuses and short reasons.
10. **No financial or credential actions.** The agent never changes bank details, never confirms a payment without evidence, never acts on passwords or OTPs.
11. **Data handling.** Confidential customer documents are not committed or used in public tests. Committed tests use synthetic data. The real reference PDFs stay local.
12. **Container.** Non-root user, one writable volume, no inbound ports.
13. **Headless browser (Phase 10).** Allowlisted sites only; stop on CAPTCHA or login; never bypass.

## Threats considered
Spoofed employee address (SPF/DKIM/DMARC), instruction-bearing PDFs (data only), a second agent reading the same mailbox (instance lock), duplicate send loops (24-hour thread limit, duplicate guard), leaked data in logs (redaction, no content).

## Operations (Phase 12)
14. **One agent per data folder** (agent.lock, refreshed every cycle, taken over only when stale).
15. **Alerts** carry counts and an error class name only, go through the single send function (the alert address must be allowlisted), and are limited to one per cooldown.
16. **Backups** hold customer data: they stay in data/backups (git-ignored); keep copies as private as the database.
17. **Health output** never prints keys or tokens; it says only whether they are set.
