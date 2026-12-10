# Gmail setup (one time)

The agent mailbox is a config value (`AGENT_MAILBOX`). Today it is a Gmail account; after the Google Workspace migration it may become a company address. Only the config changes.

## 1. Google Cloud project
1. Go to console.cloud.google.com and create a project (for example "advantaalogix-agent").
2. APIs & Services, Library: enable the **Gmail API**.

## 2. OAuth consent screen
Not a public app. Choose:
- **Internal** if the mailbox is on a Google Workspace domain (only users of your domain can sign in; no verification needed).
- **External** while the mailbox is a plain Gmail account. Then set publishing status to **In production**. If you leave it in "Testing", the sign-in token expires after 7 days and the agent stops.

Fields you must fill: app name, user support email, developer contact email.
Fields you can leave empty: app logo, app home page, privacy policy link, terms of service link, authorised domains, scopes shown for review beyond the one below. (A privacy-policy link and verification are only needed for a public app. For an unverified external app in production the sign-in screen shows a "Google hasn't verified this app" warning: choose Advanced and continue; this is expected for a private tool.)

Scope to add: `https://www.googleapis.com/auth/gmail.modify` (read, label, send; no delete of the whole mailbox).

## 3. Credentials
APIs & Services, Credentials, Create credentials, **OAuth client ID**, application type **Desktop app**. Download the JSON and save it as `secrets/client_secret.json` (git-ignored, never committed).

## 4. Sign in once locally
Run `python scripts/authenticate_gmail.py`. A browser opens; sign in as the agent mailbox and allow access. The script writes `secrets/token.json`.

## 5. Give the token to the server
Put the contents of `secrets/token.json` into the server environment variable `GMAIL_TOKEN_JSON` (secret). Do not copy the file into the image. Also set `ANTHROPIC_API_KEY`, `AGENT_MAILBOX`, `ALLOWED_SENDERS`.

## 6. First tests
1. `python scripts/process_mailbox.py --mock-dir tests/emls --dry-run`
2. `python scripts/process_mailbox.py --dry-run` against the real mailbox (nothing is sent).
3. Live: `ALLOWED_SENDERS` contains only the owner's address.

## Notes
- If the refresh token is revoked or the password changes, repeat step 4 and update the secret.
- Moving to a company mailbox: repeat steps 3-5 for the new account and change `AGENT_MAILBOX`.
