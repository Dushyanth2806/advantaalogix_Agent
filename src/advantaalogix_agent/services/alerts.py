"""Tell the owner when the agent keeps failing. One alert per cooldown, through the single send function (so the
recipient must be on the allowlist). The alert holds counts and an error class name only: no email content."""
from __future__ import annotations

import datetime as dt
from typing import Optional

from sqlalchemy import select

from ..core.logger import get_logger
from ..core.settings import Settings
from ..gmail.sender import send_reply
from ..models.base import utc_now
from ..models.tables import OutgoingMessage
from .replies import SIGNATURE

log = get_logger("advantaalogix.alerts")
KIND = "operational_alert"


def maybe_alert(session_factory, gateway, settings: Settings, consecutive_failures: int, last_error: str) -> Optional[str]:
    """Returns the send outcome when an alert was attempted, else None."""
    to = settings.alert_address.strip().lower()
    if not to or consecutive_failures < settings.alert_after_failures:
        return None
    session = session_factory()
    try:
        since = utc_now() - dt.timedelta(hours=settings.alert_cooldown_hours)
        recent = session.scalars(select(OutgoingMessage).where(
            OutgoingMessage.kind == KIND, OutgoingMessage.to_address == to,
            OutgoingMessage.created_at >= since)).first()
        if recent is not None:
            return None
        body = (f"The AdvantaaLogix agent has failed {consecutive_failures} times in a row.\n\n"
                f"Last error type: {last_error or 'not recorded'}.\n\n"
                "Nothing was lost: unprocessed emails stay in the mailbox and are tried again on the next cycle. "
                "Please check the agent (python scripts/health_check.py) and its logs.\n\n"
                f"This message is sent at most once every {settings.alert_cooldown_hours} hours.\n\n{SIGNATURE}\n")
        sent = send_reply(session, gateway, settings, to_address=to, original_subject="AdvantaaLogix agent needs attention",
                          body_text=body, thread_id=None, kind=KIND, as_reply=False)
        session.commit()
        log.warning("alert attempted: %s", sent.outcome)
        return sent.outcome
    except Exception as exc:                          # an alert must never crash the loop
        session.rollback()
        log.error("alert failed: %s", type(exc).__name__)
        return None
    finally:
        session.close()


TOKEN_KIND = "token_budget_alert"


def maybe_token_alert(session_factory, gateway, settings: Settings) -> Optional[str]:
    """Tell the alert address, at most once a day, when the Claude calls of today (UTC) used more tokens than DAILY_TOKEN_BUDGET.
    The message holds numbers and call purposes only: no email content, no addresses of senders."""
    to = settings.alert_address.strip().lower()
    if not to or not settings.daily_token_budget:
        return None
    from sqlalchemy import func
    from ..models.tables import AgentExecution
    session = session_factory()
    try:
        start = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
        used = func.coalesce(AgentExecution.input_tokens, 0) + func.coalesce(AgentExecution.output_tokens, 0)
        total = session.scalar(select(func.coalesce(func.sum(used), 0)).where(AgentExecution.ts >= start)) or 0
        if total <= settings.daily_token_budget:
            return None
        if session.scalars(select(OutgoingMessage).where(OutgoingMessage.kind == TOKEN_KIND, OutgoingMessage.to_address == to,
                                                         OutgoingMessage.created_at >= start)).first() is not None:
            return None                                  # already told today
        top = session.execute(select(AgentExecution.purpose, func.count(), func.sum(used)).where(AgentExecution.ts >= start)
                              .group_by(AgentExecution.purpose).order_by(func.sum(used).desc()).limit(3)).all()
        lines = [f"- {p}: {c} call(s), {int(t or 0):,} tokens" for p, c, t in top]
        body = (f"The Claude calls of today (UTC) have used {int(total):,} tokens, above the daily budget of "
                f"{settings.daily_token_budget:,}.\n\nWhere they went:\n" + "\n".join(lines) + "\n\n"
                "Nothing is stopped: the agent keeps working. If this is expected, raise DAILY_TOKEN_BUDGET in the settings. "
                "scripts/token_report.py shows the full breakdown.\n\nThis message is sent at most once a day.\n\n" + SIGNATURE + "\n")
        sent = send_reply(session, gateway, settings, to_address=to, original_subject="AdvantaaLogix agent token budget passed",
                          body_text=body, thread_id=None, kind=TOKEN_KIND, as_reply=False)
        session.commit()
        log.warning("token budget alert attempted: %s", sent.outcome)
        return sent.outcome
    except Exception as exc:                              # an alert must never crash the loop
        session.rollback()
        log.error("token alert failed: %s", type(exc).__name__)
        return None
    finally:
        session.close()
