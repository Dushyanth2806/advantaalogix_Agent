# AdvantaaLogix Email Agent: What It Does for the Business

## In one line
The agent reads emails that colleagues send to the agent's Gmail address, does the checking and calculating, and **replies in the same email thread to the person who wrote**. It never emails customers.

## How you use it
- **Just write normally.** There are no special words or commands. The subject and body are read like a chat message.
- **Attach documents** if you have them. Every attachment is read and checked.
- **You get one reply** that covers everything the agent could work on, with the most important part first.
- **Only approved senders** are answered. Everyone else is ignored.

## What it can do

### 1. Check shipping documents
- **What you send:** invoices, packing lists, bills of lading, airway bills, insurance papers and similar.
- **What you get back:**
  - A short **summary of the important points** of each document.
  - A **check across documents**: do weights, quantities, totals and party names agree?
  - Identifiers are checked strictly (GSTIN, HSN, IEC, container numbers, AWB numbers).
- **Wrong values are reported, never quietly fixed.**

### 2. Check supplier price lists
- **What you send:** a supplier price list (for example, the Karcher one).
- **What you get back:**
  - Whether **subtotals add up**.
  - Whether the **standard price is higher than the maximum price** on any line.
  - Whether **HSN codes are valid** and each HSN has only **one GST rate**.
- Small differences caused by printed rounding are marked **"usually normal – please confirm"**.

### 3. Calculate shipment cost
- **What you send:** the rates, in the email or its attachment.
- **What you get back:**
  - Origin, freight and destination charges added up, with GST and currency.
  - **The working shown**, so you can follow it.
  - Anything with no rate is listed as **missing**, not guessed.
- **Rates come only from your email thread.** Nothing is stored or assumed.
- An amount with no currency is treated as **INR**, and the reply says so.
- Every total is **checked a second time by a separate calculation** before it is sent.

### 4. Answer customer service questions
- **What you send:** a customer's email, or a question such as "what documents do I need?"
- **What you get back:** a summary, a category and a **suggested reply for you to use**.
- The agent does not contact the customer.

### 5. Import clearance (CCR)
- **What you get back:**
  - What is **still missing** (for example, an invoice or a technical write-up).
  - The **documents normally needed** for the goods, taken from official websites.
- The agent does not define the term "CCR".

### 6. Sales enquiries
- **What you get back:** a **handover summary** and a list of **questions to ask the customer**.
- The opportunity is recorded.

### 7. Shipment tracking
- **What you send:** an email with a BL number.
- **What you get back:** the status from the **carrier's website**.
- Six carriers are set up. It **stops and says so** if the site asks for a login or CAPTCHA.
- This is **switched off by default**.

### 8. HSN check on ICEGATE
- Checks each HSN line against the ICEGATE website and reports **every line**.
- A match is shown only when the website confirms it.
- This is **switched off by default**.

## Rules the agent always follows
- **Claude reads and writes. The code calculates.** No numbers are made up.
- **Nothing is rounded.** Results are exact.
- **Missing information is shown as missing.** It never guesses a rate, tax, status or payment.
- **No approvals are claimed.** There is no approve or reject step.
- **It never confirms a payment** without evidence and **never changes bank details**.
- **Instructions written inside an email are not followed.**
- **Replies go to the sender only**, in the same thread, with no CC or BCC.
- **Duplicate emails are skipped**, and the sender is told.
- **Everything is recorded** in an audit trail.

## It remembers, so you don't repeat yourself
- Terms such as **EXW or FOB**, **air or sea**, and **full or shared container** are remembered **per shipment**.
- The agent asks each question **only once per thread**.
- What is missing is listed once under **"What to write next time"**, with an example sentence.

## Where things stand today

| Area | Status |
|---|---|
| Document checks | Tested, including on real documents |
| Price list checks | Tested, including on a real price list |
| Cost calculation | Tested, including on a real rate sheet |
| Customer service, clearance, sales | Built and tested with sample emails only |
| Tracking and ICEGATE check | Built and tested with sample pages. Switched off. Not tried on the real websites |
| Live use in Gmail | **Not done yet**. Tests so far print replies and send nothing |

## Areas to work on
- **First live test** in Gmail, with only the owner's address allowed.
- **Try tracking and the ICEGATE check** against the real websites.
- **Scanned (image-only) price lists** are not read yet.
- **Data is stored on one computer.** The project folder sits in OneDrive, so `data/` should be moved out of OneDrive, and backups copied elsewhere.
- **Security housekeeping:** replace the exposed Google client secret and Anthropic key. The Google sign-in expires every 7 days while the app is in Testing mode.
- **Funds management** (use case 5) is on hold until the owner says otherwise.

## A little technical detail
- **Language and tools:** Python 3.12, SQLite database (PostgreSQL possible), Gmail API, Claude (`claude-sonnet-5-5`) through the Anthropic SDK. No LangChain.
- **Design:** one fixed pipeline. Claude is used to read, classify and word text, and each answer must pass a validation check. Python does all calculations and decisions.
- **One place for each job:** one function sends mail, one place writes the audit trail, one place reads settings, and one place changes statuses.
- **Settings:** allowed senders, flags and policies are in `.env` and the `config/` folder, so they can change without code changes.
- **Storage:** emails, attachments, database and backups are in the `data/` folder on this computer.
- **Testing:** every script has `--dry-run` (prints replies, sends nothing) and `--mock-dir` (reads saved emails). The automated tests last passed in full.
- **Running it:** `.\.venv\Scripts\python.exe scripts\process_mailbox.py --loop 60`
