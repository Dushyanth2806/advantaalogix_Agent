"""Plain-English texts for the replies built in Phase 2 (see docs/AGENT_WORKFLOW.md, writing rules).

Verdict first, then what happened, then what to do. Sign "Regards, AdvantaaLogix". No emojis.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

SIGNATURE = "Regards,\nAdvantaaLogix"


def _date(value: Optional[dt.datetime]) -> str:
    return value.strftime("%d-%b-%Y") if value else "an earlier date"


def duplicate_text(original_date: Optional[dt.datetime], reference: str) -> str:
    return (
        f"This email was skipped as a duplicate.\n\n"
        f"I already processed this email on {_date(original_date)} (reference {reference}). "
        f"Nothing new was done. If this is a new request, change something such as the quantity "
        f"or add a note and send it again.\n\n{SIGNATURE}\n"
    )


def failure_text(reference: str, contact: str = "") -> str:
    who = f"contact {contact}" if contact else "contact the person who looks after this agent"
    return (
        f"Your request was not processed because something went wrong inside the agent.\n\n"
        f"Nothing was sent to anyone else. Reference {reference}. "
        f"You can send the email again, or {who}.\n\n{SIGNATURE}\n"
    )


def _join(reasons: list[str]) -> str:
    cleaned = [r.strip().rstrip(".") for r in reasons if r and r.strip()]
    return "; ".join(r[0].upper() + r[1:] for r in cleaned)


def case_conflict_text(case_refs: list[str]) -> str:
    return (
        "I could not tell which shipment these documents belong to, so I have not checked them.\n\n"
        f"The references on them point at more than one existing case ({', '.join(case_refs)}). Nothing was changed.\n"
        "Please reply and tell me which case they belong to, or send the documents of one shipment at a time.\n\n"
        f"Nothing was sent to anyone else.\n\n{SIGNATURE}\n"
    )


def no_attachments_text(skipped: list[tuple[str, str]] = ()) -> str:
    named = ""
    if skipped:
        named = ("These files were attached but could not be used:\n"
                 + "\n".join(f"- {name}: {why}" for name, why in skipped) + "\n\n")
    return (
        "I could not check anything because no document was attached.\n\n"
        f"{named}"
        "Please reply to this email with the documents attached (PDF, Excel, Word, CSV or an image).\n\n"
        f"Nothing was sent to anyone else.\n\n{SIGNATURE}\n"
    )


def _unreadable_block(unreadable: list[tuple[str, int, str]]) -> str:
    if not unreadable:
        return ""
    lines = "\n".join((f"- {name}, page {page}: {problem}" if page else f"- {name}: {problem}")
                      for name, page, problem in unreadable)
    return f"\nI also could not read some of the files. Please send a clearer or corrected copy:\n{lines}\n"


def found_block(found: list[str]) -> str:
    """What was recognised in the email and its attachments (all copied from the classification, guarded)."""
    if not found:
        return ""
    return "What I could see in your email:\n" + "\n".join(f"- {line}" for line in found) + "\n\n"


def _several_requests(reasons) -> str:
    """The routing reason for an email that asks for more than one thing, in the second person; '' if that is not why."""
    for r in reasons or ():
        if "more than one thing" in r:
            return r.replace("the email", "Your email", 1)[0].upper() + r.replace("the email", "Your email", 1)[1:]
    return ""


def _done(did_cost: bool) -> str:
    return "the document check, and the cost calculation at the end" if did_cost else "the document check"


def assumed_note(found: list[str], reasons=(), did_cost: bool = False) -> str:
    """Opening of a verification report that was started without a clear single request."""
    several = _several_requests(reasons)
    if not several:
        return ""            # owner 2026-12-08: no "you did not say what you needed" line; the documents are simply checked
    head = f"{several}. I have done {_done(did_cost)} in this one reply.\n\n"
    return (head + found_block(found)
            + "If you needed something else (" + ("tracking, a sales enquiry or a customer service summary" if several else
                                                 "a cost calculation, tracking, a sales enquiry or a customer service summary")
            + "), reply and tell me which one. Nothing was sent to anyone else.\n")


def assumed_note_short(reasons=(), did_cost: bool = False) -> str:
    several = _several_requests(reasons)
    if not several:
        return ""
    if several:
        return (f"{several}. I have done {_done(did_cost)} in this one reply. If you also need something else "
                f"(tracking, a sales enquiry or a customer service summary), reply and tell me which one.")
    return ("You did not say what you needed, so I assumed you want these documents checked. If you needed something "
            "else (a cost calculation, tracking, a sales enquiry or a customer service summary), reply and tell me which one.")


def clarification_text(reasons: list[str], unreadable: list[tuple[str, int, str]], found: list[str] = ()) -> str:
    what = _join(reasons) or "The request is not clear to me"
    return (
        "I could not tell what you need, so I have not started any work.\n\n"
        f"What I found: {what}.\n\n"
        f"{found_block(list(found))}"
        "Please reply to this email and tell me which one you need:\n"
        "1. Shipment cost calculation\n2. Document verification\n3. Sales enquiry\n"
        "4. Customer service request\n5. Shipment tracking (please include the BL, booking, container or air waybill number)\n"
        f"{_unreadable_block(unreadable)}\n"
        f"Nothing was sent to anyone else.\n\n{SIGNATURE}\n"
    )


def hold_text(reasons: list[str], unreadable: list[tuple[str, int, str]]) -> str:
    what = _join(reasons)
    return (
        "I have not done anything with this email.\n\n"
        f"{what}. A person will need to handle it for now.\n"
        f"{_unreadable_block(unreadable)}\n"
        f"Nothing was sent to anyone else.\n\n{SIGNATURE}\n"
    )
