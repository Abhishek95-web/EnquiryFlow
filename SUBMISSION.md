# EnquiryFlow · MautoAI submission guide

**Build scope** — single-operator customer support application with offline classification and optional Gmail integration. The source package includes fictional examples, an [actual dashboard screenshot](docs/dashboard.png) and a [reproducible evaluation](app/knowledge/evaluation_report.json).

## Prepare the demo

Follow [Quick start](README.md#quick-start) to install dependencies. Run from a clean extraction with a fresh local database. For a repeatable offline recording, activate the virtual environment and run the following in PowerShell.

```powershell
$env:ENQUIRY_DB = "data/demo-$([guid]::NewGuid()).db"
$env:ENQUIRY_LLM_URL = ""
$env:ENQUIRY_GMAIL_CLIENT = ""
$env:ENQUIRY_IMAP_HOST = ""
python -m app.launch --port 8020
```

Open [the demo inbox](http://127.0.0.1:8020). Stop it with Ctrl+C. The demo database is separate from the local operator workspace.

## One recording, 2–3 minutes

Use the final application. Show the actual running interface, not static screenshots. Do not expose API keys, production customer data, mailbox passwords or private inboxes.

| Time | Demonstrate | Talking points |
|---|---|---|
| 0:00–0:20 | Inbox and problem | Small service businesses manually triage requests. EnquiryFlow turns incoming email into a structured route and grounded draft. |
| 0:20–0:50 | Import `examples/emails/repair_estimate.eml`; show the policy reference | Actual email parsing, persistent record, classification and approved policy; no invented prices. Re-import and show duplicate prevention. |
| 0:50–1:10 | Click New enquiry and select Pricing. Add “Can I book a visit tomorrow?” to the message. | Show pricing and booking together. The reply acknowledges tomorrow, explains how the estimate works and asks for the missing service area. |
| 1:10–1:30 | Import `urgent_safety.eml` or `billing_refund.eml` | Escalation and priority routing. Show activity. Correct an intent if appropriate; the audit captures the reason and regenerates a policy-based draft. |
| 1:30–1:55 | Import `offline_model.eml`, open Evaluation | Offline trainable model needs no key. Synthetic benchmark: 57/64 correct intents, all 40 review-required cases flagged, 8/8 urgent safety; seven incorrect intents stayed in human review. Not a production guarantee. |
| 1:55–2:15 | Import `repair_followup.eml`, expand Conversation, start work | Show how the two messages connect. Point out the response deadline and separate ticket status. |
| 2:15–2:35 | Open Business settings and Analytics | Show editable policies, priority deadlines, correction counts and unresolved work. Record reply requires a real external reply. |
| 2:35–2:55 | Gmail controls, test output and [architecture](ARCHITECTURE.md) | Explain approval, the separate Save draft and Send now confirmations, duplicate prevention and simulated Google tests. Distinguish the live dashboard from the synthetic benchmark. |

The offline walkthrough requires no mailbox access. For a separately authorized Gmail demo, follow [Gmail setup](README.md#gmail-setup) in a fresh shell. Use only fictional test messages. Complete Google consent off camera. Demonstrate duplicate detection and cancel the send preview. Hide addresses and identifiers. Label simulations explicitly.

For the failure section, one command proves the HTTP mock rate-limit/recovery path without staging a live provider:
```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_live_adapter.py" -v
```

## Verification record

Run these commands from the extracted project with Python 3.11 or 3.12, the dependencies in `requirements.txt`, Playwright and a Chromium-compatible browser. See [README](README.md) for setup.

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe tests/http_smoke.py
.venv\Scripts\python.exe tests/browser_smoke.py
.venv\Scripts\python.exe -m evaluation.run
node --check app/static/app.js
node --check app/static/operations.js
```

The development run passed 62 tests, the HTTP and browser checks, both JavaScript syntax checks and all five targeted response fixtures. The migration test uses a copy and skips in a clean checkout without an existing database. The [synthetic evaluation report](app/knowledge/evaluation_report.json) includes each reply and its checks. The classification benchmark and reply fixtures are developer-authored.

Playwright checked 320, 390, 768, 1024 and 1440 pixel layouts, including settings and analytics. Browser tests also covered filtering, preservation of unsaved reply edits, ticket changes, approval, history, correction, simulated auto-sync failure and the separate draft and send confirmations. Mobile checks use browser emulation.

Google consent and inbox access succeeded in an earlier session. The sampled email was rejected by validation. Automated tests simulated picker selection, OAuth consent and refresh, concurrent sync, outbound filtering, Gmail drafts, sends and uncertain outcomes. Windows encrypted storage and restart recovery were tested with synthetic credentials. No real test email was sent. Do not claim independent live delivery verification. Restart after upgrading and complete initial consent off camera. A saved connection can be restored on subsequent launches.

## Final checklist

- [ ] Launch with START_ENQUIRYFLOW.bat and verify the full workflow.
- [ ] Run automated tests and the packaged browser smoke test locally before recording.
- [ ] Understand the model, policy architecture, state transitions, benchmark limitations and failure paths. Be ready to explain trade-offs.
- [ ] Obtain approval before publishing. Review the source-only archive and staged file list. Keep credentials, local databases, real email, logs and environments out of the repository.
- [ ] Record and upload the one 2–3 minute demonstration. Confirm reviewer access.
- [ ] Reply to the original MautoAI email before the deadline. Code is not yet published by this package.

## GitHub setup

Only after publication approval, from the extracted `enquiryflow` directory:

```bash
git init
git add app docs examples evaluation tests README.md ARCHITECTURE.md SUBMISSION.md requirements.txt Dockerfile .dockerignore .gitignore .env.example START_ENQUIRYFLOW.bat start_enquiryflow.sh
git diff --cached --stat
# Inspect the staged files for credentials and private data before committing.
git commit -m "Build EnquiryFlow customer enquiry automation"
git branch -M main
git remote add origin <YOUR_GITHUB_REPOSITORY_URL>
git push -u origin main
```

## Email reply draft (replace the placeholders; send yourself)

**Subject:** Re: AI Engineering Internship | Immediate Availability

Hi Team MautoAI,

Thank you for the opportunity. For Round 1, I built **EnquiryFlow**, an intelligent customer enquiry automation system for small service businesses. It ingests email requests, classifies intent, routes sensitive or urgent enquiries, and prepares policy-grounded response drafts for human approval.

GitHub: [Repository URL]  
Demo: [2–3 minute video URL]

I used Python, FastAPI, SQLite, an offline Naive Bayes classifier and an optional structured LLM integration. Operators can configure reply policies, track response deadlines, review conversation history and correct classifications. Gmail supports optional periodic sync, saving drafts and explicitly confirmed sending. I tested Gmail writes using simulated responses. The project includes automated tests and a reproducible 64-case synthetic evaluation.

With more time, I would add operator authentication, durable asynchronous processing and independent evaluation on anonymized customer enquiries.

I would be happy to walk through the design choices and implementation.

Regards,  
Abhishek Nilkanth
