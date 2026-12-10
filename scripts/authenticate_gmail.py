"""One-time local Gmail sign-in. See docs/GMAIL_SETUP.md.

Reads secrets/client_secret.json, opens a browser, writes secrets/token.json.
Put the contents of token.json into the server secret GMAIL_TOKEN_JSON. Never commit either file.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from advantaalogix_agent.gmail.client import SCOPES  # noqa: E402


def main() -> int:
    client = ROOT / "secrets" / "client_secret.json"
    if not client.exists():
        print(f"Missing {client}. Follow docs/GMAIL_SETUP.md steps 1-3 first.")
        return 1
    from google_auth_oauthlib.flow import InstalledAppFlow
    creds = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES).run_local_server(port=0)
    out = ROOT / "secrets" / "token.json"
    out.write_text(creds.to_json(), encoding="utf-8")
    print(f"Saved {out}. Copy its contents into GMAIL_TOKEN_JSON on the server. Do not commit it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
