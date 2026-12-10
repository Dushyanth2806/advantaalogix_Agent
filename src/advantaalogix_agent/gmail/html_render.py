"""HTML version of a plain-text reply, so it reads neatly in every mail program, Outlook included (owner request
2026-12-08). The text version is always sent too and stays the source of truth. Every character of the reply is escaped;
only links are made clickable.

Outlook draws HTML with the Word engine, which ignores 'white-space: pre-wrap'. A reply that relied on it shows as one
long paragraph there. So the structure is written as real HTML: paragraphs with line breaks, true bullet and numbered
lists, bold headings, and coloured status words (text colour only, no coloured blocks). It uses only plain tags that
Outlook (desktop and web), Yahoo Mail, Gmail, Apple Mail and company Exchange servers all draw the same way."""
from __future__ import annotations

import html
import re

_LINK = re.compile(r"https?://[^\s<>\"']+")
_UNDERLINE = re.compile(r"^[-=]{3,}\s*$")
_MAJOR = re.compile(r"^[A-Z0-9][A-Z0-9 ()/,&'.:\-]{2,}$")          # an all-capitals line, such as ANSWER TO YOUR QUESTION
_SUB = re.compile(r"^[A-Z][^.\n]{2,70}:$")                          # a short line ending with a colon, such as "What needs fixing:"
_LETTERED = re.compile(r"^[A-D]\. [A-Z][A-Z ]+$")                   # "A. SHIPMENT INFORMATION"
_BULLET = re.compile(r"^(\s*)[-*•] (.*)$")
_NUMBERED = re.compile(r"^(\s*)(\d+)\. (.*)$")

BOLD_ON, BOLD_OFF = chr(0xE000), chr(0xE001)      # private-use marks around text that is bold in the HTML version; removed from the plain text


def strip_markers(text: str) -> str:
    """The plain-text version: the bold marks are simply removed."""
    return (text or "").replace(BOLD_ON, "").replace(BOLD_OFF, "")


FONT = "font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.45"   # no forced text colour: dark mode stays readable
MAJOR_STYLE = "margin:20px 0 6px 0;font-size:15px"
SUB_STYLE = "margin:14px 0 4px 0"
PARA_STYLE = "margin:0 0 8px 0"
LIST_STYLE = "margin:0 0 8px 22px;padding:0"
ITEM_STYLE = "margin:0 0 4px 0"

# status words get a text colour (never a background block)
_STATUS_COLOURS = {"PASS": "#1a7f37", "VERIFIED": "#1a7f37", "FAIL": "#c62828", "VERIFICATION FAILED": "#c62828",
                   "REVIEW REQUIRED": "#b26a00", "PENDING REVIEW": "#b26a00", "NOT APPLICABLE": "#666666"}
_STATUS = re.compile(r"(?<=Result: )(PASS|FAIL|REVIEW REQUIRED|NOT APPLICABLE)(?= - |$)"
                     r"|(?<=\[)(FAIL|REVIEW REQUIRED)(?=\])"
                     r"|(?<=result: )(VERIFIED|VERIFICATION FAILED|PENDING REVIEW)(?= - |$)"
                     r"|^(VERIFIED|VERIFICATION FAILED|PENDING REVIEW)(?= - )")


def _link(escaped: str) -> str:
    return _LINK.sub(lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>', escaped)


def _inline(text: str) -> str:
    """Escape, make links clickable, colour the status words and keep leading indentation visible."""
    lead = len(text) - len(text.lstrip(" "))
    body = html.escape(text.lstrip(" ")).replace(BOLD_ON, "<b>").replace(BOLD_OFF, "</b>")
    body = _STATUS.sub(lambda m: f'<b style="color:{_STATUS_COLOURS[m.group(0)]}">{m.group(0)}</b>', body)
    return "&nbsp;" * lead + _link(body)


def _kind(line: str, next_line: str | None) -> str:
    s = line.strip()
    if not s:
        return "blank"
    if _UNDERLINE.match(s):
        return "rule"
    if line.startswith(" "):
        return "text"                                        # an indented line belongs to what is above it
    if next_line is not None and _UNDERLINE.match(next_line.strip()):
        return "major"
    if _LETTERED.match(s):
        return "major"
    head = re.sub(r"\s*\([^)]*\)", "", s).strip()                     # 'WHAT ELSE WAS VERIFIED (these checks passed)'
    letters = [c for c in head if c.isalpha()]
    if len(letters) >= 3 and _MAJOR.match(head) and head == head.upper() and not s.endswith("."):
        return "major"
    if _SUB.match(s) and not s.startswith(("-", "*")) and not s[0].isdigit():
        return "sub"
    return "text"


def text_to_html(text: str) -> str:
    lines = (text or "").replace("\r\n", "\n").split("\n")
    out = ['<!DOCTYPE html><html lang="en"><head><meta http-equiv="Content-Type" content="text/html; charset=utf-8">'
           f'<meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="{FONT}">']
    para: list[str] = []
    items: list[list[str]] = []          # the current list: one entry per item, each a list of its lines
    list_kind = ""
    first_number = 1

    def close_para() -> None:
        if para:
            out.append(f'<p style="{PARA_STYLE}">' + "<br>".join(_inline(p) for p in para) + "</p>")
            para.clear()

    def close_list() -> None:
        nonlocal list_kind, first_number
        if items:
            tag = "ol" if list_kind == "ol" else "ul"
            start = f' start="{first_number}"' if tag == "ol" and first_number != 1 else ""
            body = "".join(f'<li style="{ITEM_STYLE}">' + "<br>".join(_inline(x) for x in it) + "</li>" for it in items)
            out.append(f'<{tag}{start} style="{LIST_STYLE}">{body}</{tag}>')
            items.clear()
        list_kind = ""

    for i, line in enumerate(lines):
        kind = _kind(line, lines[i + 1] if i + 1 < len(lines) else None)
        if kind == "rule":
            continue
        if kind == "blank":
            close_para()
            close_list()
            continue
        if kind in ("major", "sub"):
            close_para()
            close_list()
            style = MAJOR_STYLE if kind == "major" else SUB_STYLE
            out.append(f'<p style="{style}"><b>{html.escape(line.strip())}</b></p>')
            continue
        bullet, number = _BULLET.match(line), _NUMBERED.match(line)
        if bullet and not line.startswith("  "):                 # a top-level bullet
            close_para()
            if list_kind != "ul":
                close_list()
                list_kind = "ul"
            items.append([bullet.group(2)])
            continue
        if number and not number.group(1):
            close_para()
            if list_kind != "ol":
                close_list()
                list_kind = "ol"
                first_number = int(number.group(2))
            items.append([number.group(3)])
            continue
        if items and line.startswith(" "):                       # a continuation or a nested line belongs to the item
            items[-1].append(line)
            continue
        close_list()
        para.append(line)
    close_para()
    close_list()
    out.append("</body></html>")
    return "".join(out)
