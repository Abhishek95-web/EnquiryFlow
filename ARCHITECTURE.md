# EnquiryFlow architecture

The dashboard uses same-origin FastAPI routes and plain browser JavaScript. One local process owns the OAuth session. SQLite remains the system of record. No worker, external model, network connection or mailbox is required for offline use after dependency installation.

## Current boundaries

| Module | Responsibility and contract | Coupling to watch |
|---|---|---|
| `app/main.py` | Validates API input, checks browser origin and coordinates intake, classification and operator actions. `/docs` exposes the request models. | Some workflow logic still lives in route handlers. The category union also appears in the classifier and UI. |
| `app/email_ingest.py` | Parses bounded MIME into sender, subject, text, identifiers and references. Builds outgoing MIME and reads IMAP. | Address validation and thread headers are specific to email. Other channels need independent identity rules. |
| `app/gmail.py` | Manages OAuth, Gmail reads and confirmed writes. Sync passes raw messages to the intake callback. | Depends directly on HTTP exceptions, the process session, SQLite transactions and Gmail-specific fields. It is not a general provider interface. |
| `app/classifier.py`, `local_model.py`, `policy.py` | Produce a typed decision from rules, learned features or a validated category and certainty response. | The external model uses one HTTP schema. Signal lists and review gates are application-controlled. |
| `app/responses.py`, `operations.py` | Assemble approved wording and contextual details, manage settings and deadlines, and calculate metrics. | Context, thread linking and analytics query SQLite directly. The rules assume a repair business. |
| `app/store.py` | Owns connection lifetimes, migration and most atomic state transitions. | WAL, row ordering and immediate transactions are SQLite-specific. The inbox and analytics read the whole dataset. |
| `app/static/` | Renders the same-origin API, handles confirmation and schedules optional sync. | The tab controls polling. Unsaved editor text lives only in browser memory and is restored only for a matching source draft and category. |

One settings snapshot now supplies the response, policy version and priority deadline for each classification transaction. This avoids a second settings query and the construction of a discarded single-intent draft. Ticket deadlines are calculated independently of draft generation, including during migration.

## Intake and history

Manual input uses a client request ID. Email files, IMAP and Gmail use the same MIME parser. The key hashes the normalized sender and Message-ID, with a subject and body fallback. A conflicting payload fails validation. An identical email imported earlier can gain a Gmail link without changing its source channel or original text. The database also enforces unique Gmail mailbox and message ID pairs.

Each incoming message has its own ticket. Within one sender address, shared Message-ID, In-Reply-To, References or mailbox-scoped Gmail thread IDs link messages. The thread_keys table supports out-of-order arrivals and merges groups transactionally. Subjects alone never join conversations. The detail view shows locally imported messages by intake time and any approved response text. It does not fetch full Sent history or verify sender identity. Older imports retain only headers the original app stored.

## Decisions and review

1. Persist the input before classification. Run protective rules, then the existing offline classifier or optional constrained model. A failed provider leaves a reviewable fallback.
2. The primary category drives routing. The offline composer in `app/responses.py` combines secondary intents, recognized details and approved language. The store saves these details, the response, policy version and deadline in one transaction. The attempt guard prevents stale completion.
3. The operator consults policy facts, FAQs and services. Templates are editable per category. Review rules and routing stay in the packaged policy. New versions leave existing drafts intact. An older version triggers a verification warning.
4. Corrections, approval and ticket changes check the current revision. Correction writes the feedback row, audit and replacement draft atomically. Each example points to the original enquiry. Before any supervised training, obtain authorization, remove personal data, adjudicate repeated labels and split evaluation data by conversation. The running classifier never trains on operator input automatically.

### Response boundaries

The classifier receives the subject and current body after common quoted sections are removed. A configured external classifier never receives the separately loaded conversation. The composer consults up to six earlier local records by intake order for the same conversation, sender, account and Gmail thread. It can carry forward appliance, fault, area and reference indicators. Earlier unanswered pricing and booking requests can be combined with the current question. A different appliance, prior response or safety concern limits this lookup. Relative dates and urgency come from the current message. Original text remains available to the operator.

Mixed requests, inherited details and customer urgency trigger review. Customer urgency raises normal priority to high. Hazard rules retain urgent priority. Built-in response clauses use the packaged policy. A customized category uses its configured reply text. Operators should keep policy facts and templates consistent. Unverified terms require manual review. An overlong combination leaves an empty editor for the operator instead of truncating a policy. Explicit intent correction resets inferred context and uses the operator-selected template.

## Two independent state machines

| Workflow | Transitions |
|---|---|
| Draft | Processing → ready or review → approved. Correction returns to review. Retry is limited to failed providers and stale jobs. |
| Ticket | Open → in progress or resolved. Gmail acceptance moves an open ticket to in progress. In progress → open or resolved. Resolved → open. |
| First reply | An operator can confirm one external reply on an unresolved approved ticket. A confirmed Gmail send also records first response time when Google accepts the message. Export and draft creation leave it empty. |

Response targets count elapsed minutes from local intake, including weekends. Classification and correction use the priority target current at that time. Reopening keeps the original deadline and any first response. Unresolved counts all open and in-progress tickets. Overdue counts unresolved tickets past the deadline without a confirmed reply. The dashboard recalculates from loaded records every 30 seconds. Refresh for changes from another tab. Analytics averages intake-to-confirmation time over recorded replies only, counts structured correction events since migration and groups tickets by current category.

## Gmail boundary

The Desktop OAuth flow uses a fixed Google authorization endpoint, loopback callback, one-time state, an HttpOnly SameSite cookie, PKCE S256 and ten-minute expiry. The server checks the Gmail profile against the configured test address. The launcher suppresses access logs to keep callback codes out of logs. Run a single worker with access logging disabled if launching Uvicorn directly.

The same-origin setup endpoint accepts an address and opens a native picker through `gmail_setup.py`. The selected path and client secret remain on the server. `gmail_storage.py` binds local credentials and token state to the database path. Windows uses current-user DPAPI and atomic replacement. macOS and Linux use explicitly selected native keyring backends. Environment credentials take precedence and their tokens use a separate key bound to the supplied client and account. Startup restores local state without a network call. Refresh runs under the session lock and preserves the refresh token if Google omits a replacement. Disconnect clears the current profile’s cached tokens, retaining setup and customer data.

The dashboard reads recent INBOX messages on demand, or every minute with opt-in polling while visible. It skips known Gmail IDs before downloading bodies. Inbox updates refresh the list and preserve the open editor. A failed batch may have committed some messages. Repeated sync deduplicates them.

The same-origin reply route checks revision, account, recipient, linked thread, Message-ID and explicit action. It stores reviewed text and reserves the operation in one SQLite transaction. Saving uses drafts.create. Sending uses [messages.send](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send) or [drafts.send](https://developers.google.com/workspace/gmail/api/guides/drafts) with the previewed MIME content if a draft already exists. Only Gmail acceptance records a response. This does not establish delivery to the recipient.

The app checks returned thread IDs when present, including the nested message in a [Gmail Draft](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts). A conflicting acknowledgement is treated as uncertain. The database reservation and Gmail call cannot commit atomically. A process crash after Google accepts a request can leave its local outcome unknown.

Inbound Gmail sync rejects inconsistent message and thread identifiers. It skips Sent, Draft, Trash and Spam labels, the connected sender address and replies carrying the application marker. A unique mailbox/message index and serialized intake handle overlapping polls. These checks cannot verify arbitrary sender aliases.

A committed pending marker prevents concurrent remote writes. Identical text after whitespace normalization is blocked across replied or reserved tickets for the same Gmail account, thread and recipient. A confirmed rejection allows a new manual request. A 401 clears the session. A transient token refresh failure stops the operation before submission. On single-worker restart, interrupted writes become unknown and remain blocked. Check Gmail Sent or Drafts manually. Record a verified reply with **Record reply**. If a send cannot be verified, leave the ticket for manual handling. No uncertain write is automatically replayed.

## Persistence and recovery

Startup adds missing columns and tables in place. Older tickets start open with deadlines inferred from original intake and priority. Previous approvals give no evidence of delivery. The original audit remains intact. Workspace events record settings versions and Gmail operations. Enquiry events record ticket and draft actions. Logs and SQLite records can contain personal information. Use a private OS account and protected disk. Back up the database with SQLite backup or stop the application before copying the database and any WAL files. Restore backups with the application stopped.

## Extension plan

Keep the current deployment for a single operator. Introduce each boundary when there is a second implementation or a measured operational need. The following work is proposed and is outside the submitted build.

### 1. Add one integration at a time

| Extension | First change | Acceptance check |
|---|---|---|
| Another email provider | Extract a mailbox adapter for listing, fetching and writing. Normalize provider account, external message ID, thread ID and cursor separately from RFC headers. Model draft support as a capability. | Import the same fixture twice, receive a follow-up and verify that the confirmed reply targets the correct provider account. |
| WhatsApp | Add a verified webhook endpoint with replay protection. Translate participant and conversation identifiers into a channel-neutral intake record. Keep the original provider timestamp. Enforce consent and messaging-window rules in the provider adapter. | Reject a forged webhook, deduplicate redelivery and prevent contact outside permitted conditions. Never synthesize an email address. |
| CRM | Start with a one-way ticket event feed. Store a stable mapping between workspace tickets and external cases. Write events in the ticket transaction and transmit them separately. | Replaying an event updates one case. A CRM outage must not block local review or roll back the ticket. |
| Another LLM | Extract the existing model call behind a classifier function returning the current validated category and certainty schema. Map timeouts and malformed responses to fallback. | Run the same disagreement, safety, privacy and outage tests against every adapter. Models get no delivery permissions. |
| Retrieval-augmented generation (RAG) | Introduce read-only retrieval over approved, versioned business documents only when curated templates become insufficient. Filter by workspace and effective date. Surface source passages during review. | Withhold unsupported facts on missing, conflicting or expired sources. Measure retrieval quality and factual support separately from routing accuracy. |

### 2. Move durable work off the request path when needed

**PostgreSQL.** First move SQL from the Gmail and context modules into explicit store operations. Replace SQLite row IDs with stable ordering keys. Use versioned migrations, unique constraints, revision comparisons and row-level locking. Backfill into a staging database and compare ticket counts, relationships, approvals and audit ordering. Test concurrent claims and rollback before switching writers.

**Background jobs.** Persist per-mailbox cursors, job IDs, attempt counts and expiring leases. Queue reads and classification first. Commit a cursor only after durable intake. Keep OAuth credentials in protected storage before adding workers. Never retry an ambiguous send automatically. The current startup recovery assumes exactly one process and must change before concurrent workers run.

### 3. Establish isolation before onboarding another organization

**Multi-tenant deployment.** Add authenticated operators, role checks and server-derived workspace identity. Scope every ticket, thread, deduplication key, mailbox, settings version, job, document and audit query to a workspace. Replace global OAuth state with protected per-account sessions. Add access logging without sensitive payloads, retention controls, backups and rate limits. Test cross-tenant reads, writes, search, exports, worker claims and retrieval with deliberately colliding IDs. Public deployment remains out of scope until these tests and an independent security review pass.
