"""Real Gmail client (OAuth2, gmail.modify). NOT YET TESTED AGAINST A LIVE MAILBOX: the owner's Gmail
setup is pending (docs/GMAIL_SETUP.md). It is exercised only after mocks and a real-mailbox dry run.

Google libraries are imported lazily so the rest of the agent and its tests do not need them.
"""
from __future__ import annotations

import base64
import json
from typing import Optional

from ..core.exceptions import ConfigError, TransientError
from ..core.settings import Settings
from .types import RawMessage

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
FULL_RESYNC_QUERY = "in:inbox newer_than:2d"


class GmailClient:
    def __init__(self, settings: Settings, service=None) -> None:
        self.settings = settings
        self._service = service
        self._label_ids: dict[str, str] = {}

    # ---- connection ----
    @property
    def service(self):
        if self._service is None:
            token = self.settings.gmail_token_json.get_secret_value()
            if not token:
                raise ConfigError("GMAIL_TOKEN_JSON is empty; run scripts/authenticate_gmail.py first")
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
            creds = Credentials.from_authorized_user_info(json.loads(token), SCOPES)
            if not creds.valid:
                creds.refresh(Request())
            self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    def _execute(self, request):
        from googleapiclient.errors import HttpError
        try:
            return request.execute(num_retries=3)
        except HttpError as exc:
            if getattr(exc.resp, "status", 0) in (429, 500, 502, 503, 504):
                raise TransientError(f"Gmail temporary error {exc.resp.status}") from exc
            raise

    # ---- polling: history API with full-resync fallback ----
    def list_new_message_ids(self, state: dict[str, str]) -> tuple[list[str], dict[str, str]]:
        users = self.service.users()
        profile = self._execute(users.getProfile(userId="me"))
        new_state = {"history_id": str(profile["historyId"])}
        start = state.get("history_id")
        if start:
            try:
                ids: list[str] = []
                page = None
                while True:
                    resp = self._execute(users.history().list(
                        userId="me", startHistoryId=start, historyTypes=["messageAdded"],
                        labelId="INBOX", pageToken=page))
                    for h in resp.get("history", []):
                        ids += [m["message"]["id"] for m in h.get("messagesAdded", [])]
                    page = resp.get("nextPageToken")
                    if not page:
                        return list(dict.fromkeys(ids)), new_state
            except Exception as exc:  # expired history id (404) -> full resync
                if getattr(getattr(exc, "resp", None), "status", None) != 404:
                    raise
        return self._full_resync(), new_state

    def _full_resync(self) -> list[str]:
        users = self.service.users()
        ids: list[str] = []
        page = None
        while True:
            resp = self._execute(users.messages().list(
                userId="me", q=FULL_RESYNC_QUERY, pageToken=page))
            ids += [m["id"] for m in resp.get("messages", [])]
            page = resp.get("nextPageToken")
            if not page:
                return ids

    def fetch_raw(self, gmail_id: str) -> RawMessage:
        resp = self._execute(self.service.users().messages().get(userId="me", id=gmail_id, format="raw"))
        return RawMessage(gmail_id=gmail_id, thread_id=resp["threadId"],
                          raw=base64.urlsafe_b64decode(resp["raw"] + "=" * (-len(resp["raw"]) % 4)),
                          label_ids=tuple(resp.get("labelIds", [])))

    # ---- labels ----
    def _label_id(self, name: str) -> str:
        if not self._label_ids:
            labels = self._execute(self.service.users().labels().list(userId="me")).get("labels", [])
            self._label_ids = {lab["name"]: lab["id"] for lab in labels}
        if name not in self._label_ids:
            created = self._execute(self.service.users().labels().create(
                userId="me", body={"name": name, "labelListVisibility": "labelShow",
                                   "messageListVisibility": "show"}))
            self._label_ids[name] = created["id"]
        return self._label_ids[name]

    def apply_label(self, gmail_id: str, label_name: str) -> None:
        self._execute(self.service.users().messages().modify(
            userId="me", id=gmail_id, body={"addLabelIds": [self._label_id(label_name)]}))

    # ---- sending (called only from gmail/sender.py) ----
    def send(self, mime_bytes: bytes, thread_id: Optional[str]) -> Optional[str]:
        body = {"raw": base64.urlsafe_b64encode(mime_bytes).decode()}
        if thread_id:
            body["threadId"] = thread_id
        resp = self._execute(self.service.users().messages().send(userId="me", body=body))
        return resp.get("id")

    def create_draft(self, mime_bytes: bytes, thread_id: Optional[str]) -> Optional[str]:
        message = {"raw": base64.urlsafe_b64encode(mime_bytes).decode()}
        if thread_id:
            message["threadId"] = thread_id
        resp = self._execute(self.service.users().drafts().create(userId="me", body={"message": message}))
        return resp.get("id")
