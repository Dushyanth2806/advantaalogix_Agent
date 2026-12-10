"""Exceptions. Every error the agent raises on purpose is an AgentError."""


class AgentError(Exception):
    """Base class."""


class ConfigError(AgentError):
    """Invalid or missing configuration."""


class IllegalTransition(AgentError):
    """A status change that the status machine does not allow."""


class DirectStatusWriteError(AgentError):
    """A status was assigned directly instead of through transition()."""


class SenderNotAllowed(AgentError):
    """Sender is not on the allowlist or failed SPF/DKIM/DMARC."""


class RecipientNotAllowed(AgentError):
    """Outgoing recipient failed the allowlist re-check at the send function."""


class SendBlocked(AgentError):
    """Sending refused (per-thread 24-hour limit, more than one recipient, dry run...)."""


class DuplicateEmail(AgentError):
    """Email already processed (Gmail id, Message-ID or fingerprint)."""


class ValidationRejected(AgentError):
    """An identifier or value is invalid. Reported to the user, never repaired."""


class TransientError(AgentError):
    """Temporary failure; the only kind of error that may be retried."""


class ClaudeOutputInvalid(AgentError):
    """Claude returned output that failed schema validation."""


class ClaudeRefused(AgentError):
    """Claude declined the request (stop_reason 'refusal')."""


class LLMError(AgentError):
    """A non-retryable error from the Claude API."""


class ClaudeAuthError(LLMError):
    """The Anthropic API key was rejected (HTTP 401 or 403): missing, revoked, mistyped or without access.
    Nothing can be processed until a valid key is put in ANTHROPIC_API_KEY."""
