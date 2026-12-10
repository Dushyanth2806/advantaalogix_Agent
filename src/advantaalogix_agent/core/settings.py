"""The ONE place that reads environment variables (pydantic-settings).

Every policy the owner may change later is a field here, never hard-coded elsewhere.
No other module may read os.environ (tests/test_architecture.py enforces it).
"""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class CustomerRecipientRule(str, Enum):
    """Who an approved quotation may be sent to (outside the employee allowlist)."""

    APPROVER_SUPPLIED = "approver_supplied"  # customer address given in the approver's request
    REQUEST_EMAIL = "request_email"          # customer address found in the request email
    DISABLED = "disabled"                    # never send to customers


class ApprovalKind(str, Enum):
    QUOTATION = "QUOTATION"
    DOCUMENT_CLEARANCE = "DOCUMENT_CLEARANCE"
    FINANCE = "FINANCE"
    BOOKING = "BOOKING"
    SALES = "SALES"
    SERVICE_REPLY = "SERVICE_REPLY"


def _split(value: object) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).split(",") if p.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- mailbox and senders (config, never code) ---
    agent_mailbox: str = "aiautomation.advantalogix@gmail.com"
    allowed_senders: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- approvers: address list per approval kind ---
    approver_quotation: Annotated[list[str], NoDecode] = Field(default_factory=list)
    approver_document_clearance: Annotated[list[str], NoDecode] = Field(default_factory=list)
    approver_finance: Annotated[list[str], NoDecode] = Field(default_factory=list)
    approver_booking: Annotated[list[str], NoDecode] = Field(default_factory=list)
    test_mode_approver_override: bool = False

    # --- policies (flags) ---
    # Owner decision 2026-12-05: no approval step; every reply goes straight back to the sender.
    # The agent never mails customers (employees forward). All of this stays switchable.
    approval_required_cost: bool = False
    approval_required_documents: bool = False
    approval_required_sales: bool = False
    approval_required_service: bool = False
    auto_send_routine_replies: bool = True
    customer_recipient_rule: CustomerRecipientRule = CustomerRecipientRule.DISABLED
    rate_source: Literal["EMAIL"] = "EMAIL"  # only EMAIL is implemented
    reminder_days: Annotated[list[int], NoDecode] = Field(default_factory=lambda: [3, 7, 14])
    approval_expiry_hours: int = Field(default=72, gt=0)
    reminder_max_attempts: int = Field(default=3, gt=0)
    thread_reply_limit_hours: int = Field(default=24, ge=0)
    default_volumetric_divisor: Decimal = Decimal("6000")
    cost_thread_max_messages: int = Field(default=10, gt=0)   # most recent messages of a thread read for rates
    # Owner decision 2026-12-07: when the request is unclear but shipping documents are attached, verify them anyway
    # (the report says it was assumed). Turn off to always ask instead.
    assume_document_verification: bool = True
    # Owner decision 2026-12-07: the document report email is a short summary (real errors and open questions);
    # "full" sends the complete report with working and the tick-off list.
    # Owner decision 2026-12-07: a report covers the documents of THIS email. Earlier documents of the same shipment are
    # shown only when this email carries the same file with the same content. "case" re-checks the whole shipment.
    verification_scope: str = Field(default="email", pattern="^(email|case)$")
    checkpoint_show_details: bool = False   # also show shipment information, what the documents say and the use-case results (off: only what is wrong or missing)
    checkpoint_show_mandatory_results: bool = False   # show the Mandatory Verification Rules results in the email (off: hidden; dates, HSN and what needs attention always show)
    split_combined_pdfs: bool = True              # one PDF holding several documents (invoice, packing list, bill ...) is checked as separate documents
    checkpoints_enabled: bool = True              # the Document Verification checkpoint report (services/checkpoints.py)
    llm_memo_enabled: bool = True                  # the same ICEGATE text + description is judged once, then remembered (exact same input only)
    max_document_reads_per_email: int = Field(default=8, ge=0)   # Claude reads at most this many documents of one email (0 = no limit); the rest are reported as not read
    daily_token_budget: int = Field(default=0, ge=0)             # tokens (input + output) per day above which the alert address is told once a day (0 = off)
    skip_extraction_types: str = "TECHNICAL_WRITEUP,CATALOGUE"     # types with nothing to verify are not sent to Claude for field extraction (empty = read everything)
    document_summary_enabled: bool = True          # show what each document says (not only the errors)
    document_summary_wording: bool = True          # let Claude word it (Python checks every line)
    verification_reply_style: str = Field(default="short", pattern="^(short|full)$")
    # Phase 10: live look-ups with a headless browser. Off until the owner switches them on.
    tracking_enabled: bool = False
    icegate_enabled: bool = False
    # Owner rule 2026-12-08: when no currency is written next to an amount, this currency is used and the reply says so.
    # An empty value switches the default off (the amount is then not calculated).
    default_currency: str = Field(default="INR", pattern="^([A-Za-z]{3})?$")
    web_research_enabled: bool = False      # look up required documents on the official sites (config/official_sources.json)
    web_research_max_searches: int = Field(default=4, gt=0)       # each search pulls whole pages into the call: 8 searches were about 77,000 tokens
    web_research_reuse_hours: int = Field(default=24, ge=0)        # the same goods asked again within this time reuse the lookup (its date is kept); 0 = always look up
    browser_headless: bool = False          # the sites above showed nothing to a headless browser
    browser_channel: str = "chrome"         # the installed Chrome; empty means the bundled Chromium
    icegate_max_codes: int = Field(default=10, gt=0)   # different HSN codes looked up on ICEGATE per email
    browser_timeout_seconds: int = Field(default=30, gt=0)
    insurance_cover_percent: Decimal = Decimal("110")   # sum insured expected as this percent of the invoice value
    require_spf: bool = True
    require_dkim: bool = True
    require_dmarc: bool = True
    # Only Authentication-Results added by this receiving server are trusted (a sender can fake others)
    trusted_auth_server: str = "mx.google.com"
    max_attachment_mb: int = Field(default=25, gt=0)
    allowed_attachment_extensions: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["pdf", "xlsx", "xls", "xlsm", "csv", "docx",
                                 "jpg", "jpeg", "png", "tif", "tiff"])

    # --- runtime ---
    # OCR (Tesseract is a separate program; see docs/GMAIL_SETUP.md note and README)
    tesseract_cmd: str = ""            # full path to tesseract.exe; empty = look on PATH
    tessdata_dir: Path = Path("assets/tessdata")
    ocr_languages: str = "eng+chi_sim"
    ocr_dpi: int = Field(default=600, ge=100, le=600)
    ocr_min_confidence: int = Field(default=50, ge=0, le=100)   # below this a scanned page is "unreadable"
    # Claude vision fallback for poor scans (owner approved building it 2026-12-08). OFF until the owner switches it on:
    # it sends the page IMAGE to Anthropic, only for pages the scan reader is unsure about.
    vision_fallback_enabled: bool = False
    vision_min_confidence: int = Field(default=85, ge=0, le=100)   # a scanned page below this is read again from its image
    vision_max_pages: int = Field(default=6, ge=1, le=50)          # most pages sent as images for ONE email
    vision_max_edge_px: int = Field(default=1600, ge=600, le=3000)  # the page image is shrunk so its longest side is this
    # Document reading limits (protect the loop from huge or hostile files)
    pdf_max_pages: int = Field(default=300, gt=0)
    pdf_abnormal_page_chars: int = Field(default=20000, gt=0)   # pages above this get repeated lines removed
    doc_max_chars: int = Field(default=400000, gt=0)
    sheet_max_rows: int = Field(default=5000, gt=0)
    # Classification
    # Owner rule 2026-12-07: people write vaguely. A customer-service or clearance request only gets an answer for the
    # sender (nothing is acted on), so it needs less certainty than a cost or document request.
    classification_info_min_confidence: float = Field(default=0.3, ge=0, le=1)
    classification_min_confidence: float = Field(default=0.7, ge=0, le=1)
    classification_second_intent_confidence: float = Field(default=0.5, ge=0, le=1)
    run_all_modules: bool = True                    # owner 2026-12-08: every check runs on every email; no menu, no guessing
    omni_min_confidence: float = Field(default=0.3, ge=0, le=1)   # a request the email only slightly hints at still gets its section
    classification_excerpt_chars: int = Field(default=1000, gt=0)      # per attachment; the type of an email is clear from the start of each file
    classification_body_chars: int = Field(default=4000, gt=0)
    extraction_max_chars: int = Field(default=60000, gt=0)   # text of one document sent to Claude
    poll_interval_seconds: int = Field(default=60, gt=0)
    database_url: str = "sqlite:///data/agent.db"
    data_dir: Path = Path("data")
    log_level: str = "INFO"
    # Phase 12: operations
    alert_address: str = ""                                   # who is told when the agent keeps failing (must be allowlisted)
    alert_after_failures: int = Field(default=3, gt=0)        # bad cycles in a row before an alert is sent
    alert_cooldown_hours: int = Field(default=24, ge=0)       # at most one alert per this many hours
    health_max_age_seconds: int = Field(default=300, gt=0)    # the loop must have run within this time
    # Live mail counts over Socket.IO (scripts/counts_server.py). A data feed for a client of the owner's choice, no screen.
    counts_socket_token: SecretStr = SecretStr("")             # clients must send this; empty = the server refuses to start
    counts_socket_host: str = "127.0.0.1"                      # this computer only; change deliberately to share on a network
    counts_socket_port: int = Field(default=8765, ge=1, le=65535)
    counts_socket_poll_seconds: int = Field(default=2, ge=1, le=300)
    counts_socket_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)   # browser origins allowed to connect
    backup_keep: int = Field(default=14, gt=0)                # newest backups kept
    min_free_disk_mb: int = Field(default=200, ge=0)

    # --- secrets (never logged, never in repr) ---
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = ""
    anthropic_effort: Literal["low", "medium", "high"] = "medium"
    # Token saving (owner request 2026-12-10): the small, simple jobs run on a cheaper model; reading the documents never does.
    anthropic_model_small: str = ""                    # e.g. claude-haiku-5-5; empty = every job uses ANTHROPIC_MODEL
    small_model_purposes: str = "classify_email,judge_hsn_line,read_icegate_page,document_summary"    # comma-separated call purposes
    anthropic_effort_small: Literal["", "low", "medium", "high"] = ""     # empty = the effort setting is not sent to the small model
    # Prompt caching (owner request 2026-12-10): the long instruction text that every document read, classification, web lookup
    # and HSN judgement repeats is cached on Anthropic's side (read at a fraction of the price while it is reused within minutes).
    anthropic_max_output_tokens: int = Field(default=16000, ge=1024, le=20000)   # a packing list with many lines needs a long answer; unused room costs nothing
    prompt_caching_enabled: bool = True
    prompt_cache_min_chars: int = Field(default=1500, ge=0)      # shorter instruction text is not worth marking
    gmail_token_json: SecretStr = SecretStr("")
    # MongoDB Atlas as the system of record (owner decision 2026-12-10). Empty = the local database (DATABASE_URL) as before.
    mongodb_uri: SecretStr = SecretStr("")             # mongodb+srv://user:password@cluster.../ : set in .env only, never in chat or code
    mongodb_database: str = "advantaalogix_agent"

    @field_validator(
        "allowed_senders",
        "approver_quotation",
        "approver_document_clearance",
        "approver_finance",
        "approver_booking",
        mode="before",
    )
    @classmethod
    def _addresses(cls, v: object) -> list[str]:
        return [a.lower() for a in _split(v)]

    @field_validator("counts_socket_origins", mode="before")
    @classmethod
    def _origins(cls, v: object) -> list[str]:
        return _split(v)

    @field_validator("allowed_attachment_extensions", mode="before")
    @classmethod
    def _extensions(cls, v: object) -> list[str]:
        return [e.lower().lstrip(".") for e in _split(v)]

    @field_validator("reminder_days", mode="before")
    @classmethod
    def _days(cls, v: object) -> list[int]:
        days = [int(x) for x in _split(v)]
        if any(d <= 0 for d in days):
            raise ValueError("REMINDER_DAYS must be positive whole numbers")
        return sorted(set(days))

    @field_validator("default_volumetric_divisor")
    @classmethod
    def _divisor(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("DEFAULT_VOLUMETRIC_DIVISOR must be positive")
        return v

    # ---- helpers (pure; no policy is hard-coded here) ----
    def is_sender_allowed(self, address: str) -> bool:
        """True if address is listed, or its domain is listed as '@domain'."""
        addr = address.strip().lower()
        if not addr or "@" not in addr:
            return False
        domain = "@" + addr.rsplit("@", 1)[1]
        return any(entry == addr or (entry.startswith("@") and entry == domain)
                   for entry in self.allowed_senders)

    def approvers_for(self, kind: ApprovalKind) -> list[str]:
        mapping = {
            ApprovalKind.QUOTATION: self.approver_quotation,
            ApprovalKind.DOCUMENT_CLEARANCE: self.approver_document_clearance,
            ApprovalKind.FINANCE: self.approver_finance,
            ApprovalKind.BOOKING: self.approver_booking,
        }
        return list(mapping.get(kind, []))

    def is_approver(self, kind: ApprovalKind, address: str) -> tuple[bool, bool]:
        """Return (allowed, via_test_override). Override only lets an ALLOWED sender act."""
        addr = address.strip().lower()
        if addr and addr in self.approvers_for(kind):
            return True, False
        if self.test_mode_approver_override and self.is_sender_allowed(addr):
            return True, True
        return False, False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
