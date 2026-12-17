# EnquiryFlow

A local support inbox for small service teams. Built for the MautoAI internship assignment.

## The problem

A customer writes, “My fridge isn't cooling. How much will it cost, and can someone come tomorrow?”

The team needs to answer both questions, check earlier emails and reply on time. A generic booking reply can miss the price question or promise a visit before anyone checks the schedule.

EnquiryFlow turns each enquiry into a ticket and suggests a reply. In this example, it explains what affects the estimate, notes tomorrow as the preferred date and asks for the service area. **A person reviews the reply and decides whether to send it.**

## How it works

1. **Receive** a message through Gmail, import an email file or enter an enquiry manually.
2. **Review** the category, priority and response deadline. Open **Conversation** for earlier messages. The main view hides standard quoted Gmail replies.
3. **Edit** the suggested reply. Check **Services & FAQs** or correct a mistaken category. Corrections are saved for later review.
4. **Approve** the text. Copy it, export an unsent email or choose a Gmail action below.
5. **Follow up** with **Start work** and **Resolve**. Use **Record reply** if you replied outside the app. **Analytics** shows overdue tickets, response times and corrections.

Use **Business settings** to change services, FAQs, policies, signatures and deadlines. The included FixDesk business and demo enquiries are fictional.

![EnquiryFlow inbox with sample tickets](docs/dashboard.png)

## Architecture

```mermaid
flowchart LR
    A[Manual entry, email file, Gmail or IMAP] --> B[Python and FastAPI]
    B --> C[Duplicate check]
    C --> D[Local classifier and safety rules]
    D --> E[Draft using policies and conversation history]
    E --> F[Human review in the browser]
    F --> G[Copy or export]
    F --> H[Save Gmail draft or confirm send]
    B <--> I[(SQLite)]
```

The dashboard uses HTML, CSS and JavaScript. Python runs the classifier and serves the dashboard on your computer. SQLite stores tickets, settings and activity in `data/enquiries.db`. After installation, the local workflow works offline without an API key.

This is a single-user app. Keep it on your computer and keep customer data private. See [Architecture](ARCHITECTURE.md) for technical details and future extensions.

## Quick start

Install [Python 3.11 or 3.12](https://www.python.org/downloads/). On Windows, enable **Add Python to PATH** during installation. Extract the ZIP before starting. The first run needs internet access to install packages.

| System | Start EnquiryFlow |
|---|---|
| Windows | Open the extracted project folder and double-click `START_ENQUIRYFLOW.bat`. |
| macOS or Linux | Open a terminal in the project folder and run `bash start_enquiryflow.sh`. |

Keep the terminal open. If the browser doesn't open, visit [the dashboard](http://127.0.0.1:8000/). Press **Ctrl+C** in the server terminal to stop it.

**Try it without Gmail.** Click **Import email** and choose [repair_estimate.eml](examples/emails/repair_estimate.eml). Then import [repair_followup.eml](examples/emails/repair_followup.eml) and open **Conversation** to see both messages.

## Gmail setup

Use a mailbox you have permission to access. If you already have a Google **Desktop app** JSON file and the mailbox is a test user, skip to step 3.

### 1. Enable Gmail access

1. Open [Google Cloud Console](https://console.cloud.google.com/). Select a project or create one named EnquiryFlow. Keep the same project selected throughout setup.
2. Open the [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) and click **Enable**. If you see **Manage**, it's already enabled.
3. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview). Click **Get started** if prompted. Enter an app name, support email and contact email. For personal Gmail, choose **External** and finish creating the app.
4. Under **Audience**, keep the app in **Testing**. Under **Test users**, click **Add users**, enter the Gmail address you want to connect and click **Save**.
5. Open **Data Access → Add or remove scopes**. Select `gmail.readonly` to read messages and `gmail.compose` to create drafts and send replies. Click **Update**, then **Save**.

### 2. Download the Google JSON file

1. Open [Clients](https://console.cloud.google.com/auth/clients) and click **Create client**.
2. Set **Application type** to **Desktop app**. Name it EnquiryFlow Desktop and click **Create**.
3. In the confirmation window, click **Download JSON**. Save the file in your private Downloads folder, **outside the EnquiryFlow project**. Keep it private. Never paste its contents into chat or upload it to GitHub.

Google's [Gmail setup guide](https://developers.google.com/workspace/gmail/api/quickstart/python) and [consent guide](https://developers.google.com/workspace/guides/configure-oauth-consent) explain the Google Cloud screens.

### 3. Select the file in EnquiryFlow

1. On the computer running EnquiryFlow, open [the dashboard](http://127.0.0.1:8000/) and click **Gmail**.
2. Enter the same **Gmail address** you added under Test users.
3. Click **Choose JSON and save**. In the file window, open Downloads, select the Google JSON file and click **Open**. EnquiryFlow reads it locally. The browser never receives the file contents.
4. Click **Connect Gmail**. Choose the same account in Google's sign-in window. Check the project and requested permissions before granting access.
5. Return to EnquiryFlow. When you see **Connected**, click **Sync Gmail** to check the 10 most recent inbox messages. **Auto-sync every minute** runs while the tab is visible. Turn it back on after a reload.

### 4. Review and reply

Check the recipient, conversation and final wording on an approved Gmail ticket.

| Action | Result |
|---|---|
| **Confirm draft → Save draft** | Saves an unsent reply in Gmail Drafts. |
| **Send email → Send now** | Sends the previewed text. This can replace edits made to the draft in Gmail. |

Sync and approval never send email. A successful send moves the ticket to **In progress**. Resolve it when the work is complete.

EnquiryFlow saves access outside the project using Windows user encryption, macOS Keychain or Linux Secret Service. It restores access for the same computer user and database path and refreshes expired tokens when possible. **Gmail → Disconnect** removes saved tokens and keeps settings and imported tickets. To switch accounts, disconnect and choose **Change account or OAuth client**.

Existing installations can still use `ENQUIRY_GMAIL_USER` and `ENQUIRY_GMAIL_CLIENT`. A valid pair takes priority over the form. See the [optional settings](.env.example).

## Testing and limits

The offline classifier identified the main request in **57 of 64 fictional cases** and flagged all **40 of 40** cases marked for review. These results describe the sample set. Real customer emails can be harder to classify. Review every draft.

See the [evaluation report](app/knowledge/evaluation_report.json) and [submission guide](SUBMISSION.md) for tests, simulated Gmail checks and live verification limits.

## Troubleshooting

Run Windows commands in PowerShell from the extracted project folder.

| Problem | What to do |
|---|---|
| Port 8000 is in use or Windows shows error 10048 | Open [the dashboard](http://127.0.0.1:8000/). The launcher reuses a running EnquiryFlow server. If another program uses that port, run `.\.venv\Scripts\python.exe -m app.launch --port 8001` and open [port 8001](http://127.0.0.1:8001/). |
| Python is missing or opens the Microsoft Store | Run `python --version`. Install Python 3.11 or 3.12 with PATH enabled, reopen PowerShell and try again. |
| pip is missing or a package failed to install | Check your internet connection. Run the repair commands below, then start the launcher again. |
| Gmail setup form is hidden | If already configured, disconnect and use **Change account or OAuth client**. If the server manages Gmail, remove both Gmail environment variables and restart to use the form. |
| JSON rejected or picker missing | Select the original Desktop app JSON outside the project. Run on a local desktop with Python Tk installed. On Linux, unlock the system keyring. |
| Google denies access or sync stops | Check the project, Gmail API, test user and signed-in address. Reconnect Gmail if access expired, then sync again. |
| Unsure whether a reply was sent | Check Gmail **Sent** and **Drafts** before trying again. Avoid sending a duplicate. |

### Repair pip on Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m ensurepip --upgrade
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

On macOS or Linux, use `python3` to create the environment and `.venv/bin/python` for the remaining commands.
