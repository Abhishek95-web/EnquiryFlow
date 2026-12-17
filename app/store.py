"""SQLite persistence, idempotency, atomic state changes and audit trail."""
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import asdict
from .classifier import Decision
from .policy import POLICIES
from . import operations as ops, responses

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def db_path() -> str:
    return os.getenv("ENQUIRY_DB", "data/enquiries.db")

@contextmanager
def connect():
    path = db_path()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def init():
    with connect() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS operations(at TEXT,event TEXT,detail TEXT);
        CREATE TABLE IF NOT EXISTS feedback(
            enquiry_id TEXT REFERENCES enquiries(id),at TEXT,revision INTEGER,
            previous TEXT, corrected TEXT, reason TEXT, source TEXT, policy_version TEXT,
            PRIMARY KEY(enquiry_id, revision));
        CREATE TABLE IF NOT EXISTS thread_keys(sender TEXT,key TEXT,conversation TEXT,PRIMARY KEY(sender,key));
        CREATE TABLE IF NOT EXISTS enquiries (
            id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            customer TEXT NOT NULL, email TEXT NOT NULL, subject TEXT NOT NULL,
            message TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'processing',
            category TEXT, certainty TEXT, explanation TEXT, priority TEXT, queue TEXT,
            source TEXT, draft TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 1,
            revision INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            enquiry_id TEXT NOT NULL REFERENCES enquiries(id),
            at TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
        );
        """)
        # Backwards-compatible, serialized migration from the initial prototype.
        c.execute("BEGIN IMMEDIATE")
        present={r["name"] for r in c.execute("PRAGMA table_info(enquiries)")}
        additions={
            "context":"TEXT",
            "ticket":"TEXT NOT NULL DEFAULT 'open'", "due_at":"TEXT", "responded_at":"TEXT",
            "conversation":"TEXT","gmail_account":"TEXT","gmail_id":"TEXT","gmail_thread":"TEXT",
            "gmail_draft":"TEXT", "gmail_send":"TEXT",
            "channel":"TEXT NOT NULL DEFAULT 'manual'",
            "message_id":"TEXT NOT NULL DEFAULT ''",
            "policy_ref":"TEXT",
            "policy_version":"TEXT",
            "processing_ms":"REAL"
        }
        for name, definition in additions.items():
            if name not in present:
                c.execute(f"ALTER TABLE enquiries ADD COLUMN {name} {definition}")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS gmail_identity ON enquiries(gmail_account,gmail_id)")
        c.execute("CREATE INDEX IF NOT EXISTS conversations ON enquiries(conversation)")
        # Single-worker startup. A lost acknowledgement must never trigger another write.
        for field in ("gmail_send","gmail_draft"):
            for r in c.execute(f"SELECT id FROM enquiries WHERE {field}='pending'").fetchall():
                c.execute(f"UPDATE enquiries SET {field}='unknown',revision=revision+1 WHERE id=?",(r["id"],))
                audit(c,r["id"],field,"Interrupted request. Verify the outcome in Gmail manually.")
        cfg = ops.settings(c)
        for row in c.execute("SELECT * FROM enquiries WHERE conversation IS NULL").fetchall():
            ops.link(c, row["id"], dict(row, gmail_account=None))
            due = ops.deadline(cfg,row["created_at"],row["priority"] or "normal")
            c.execute("UPDATE enquiries SET due_at=? WHERE id=?", (due,row["id"]))

def audit(c, eid, event, detail):
    c.execute("INSERT INTO audit(enquiry_id,at,event,detail) VALUES(?,?,?,?)", (eid, now(), event, detail))

def fetch(eid):
    with connect() as c:
        r = c.execute("SELECT * FROM enquiries WHERE id=?", (eid,)).fetchone()
        if r is None:
            return None
        out = ops.decorate(r,now())
        out["history"] = [dict(a) for a in c.execute("""SELECT id,subject,message,created_at,status,draft,responded_at
            FROM enquiries WHERE conversation=? ORDER BY created_at,rowid""", (r["conversation"],))]
        out["audit"] = [dict(a) for a in c.execute("SELECT at,event,detail FROM audit WHERE enquiry_id=? ORDER BY id", (eid,))]
        return out

def list_all():
    with connect() as c:
        at = now()
        return [ops.decorate(r,at) for r in c.execute("SELECT * FROM enquiries ORDER BY created_at DESC, rowid DESC")]

def create(data: dict):
    """Return (enquiry_id, created). Conflicting reuse of a key raises ValueError."""
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute("SELECT * FROM enquiries WHERE request_id=?", (data["request_id"],)).fetchone()
        if existing:
            if any(existing[k] != data[k] for k in ("customer", "email", "subject", "message")):
                raise ValueError("Request ID is already associated with different enquiry data.")
            if data.get("gmail_account") and not existing["gmail_account"]:
                ops.link(c, existing["id"], data)
                audit(c,existing["id"],"gmail_link","Linked matching inbox message.")
            return existing["id"], False
        eid = uuid.uuid4().hex
        c.execute("""INSERT INTO enquiries(id,request_id,customer,email,subject,message,created_at,updated_at,channel,message_id)
                     VALUES(?,?,?,?,?,?,?,?,?,?)""",
                  (eid, data["request_id"], data["customer"], data["email"], data["subject"], data["message"], now(), now(), data.get("channel","manual"),data.get("message_id","")))
        audit(c, eid, "received", f"Enquiry stored via {data.get('channel','manual')}; classification started.")
        ops.link(c, eid, data)
        return eid, True

def complete(eid: str, decision: Decision, attempt: int, processing_ms:float|None=None):
    values = asdict(decision)
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM enquiries WHERE id=?", (eid,)).fetchone()
        cfg = ops.settings(c)
        responses.prepare(c,row,values,cfg)
        values.update(due_at=ops.deadline(cfg,row["created_at"],values["priority"]),policy_version=cfg["version"])
        cursor = c.execute("""UPDATE enquiries SET context=:context,status=:status,category=:category,certainty=:certainty,
            explanation=:explanation,priority=:priority,queue=:queue,source=:source,draft=:draft,
            policy_ref=:policy_ref,policy_version=:policy_version,processing_ms=:processing_ms,due_at=:due_at,
            updated_at=:updated_at,revision=revision+1
            WHERE id=:id AND status='processing' AND attempts=:attempt""",
            {**values, "id": eid, "updated_at": now(), "attempt": attempt, "processing_ms":processing_ms})
        if cursor.rowcount:
            audit(c, eid, "classified", f"{decision.category} · {decision.source} · {values['status']}")
            if decision.source == "fallback":
                audit(c, eid, "fallback", "Provider failure handled with local policy; human review required.")
            if values["status"] == "review":
                audit(c, eid, "escalated", f"Routed to {decision.queue} for human review.")

def retry(eid):
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT * FROM enquiries WHERE id=?", (eid,)).fetchone()
        if r is None:
            return None
        # Permit interrupted jobs to recover without allowing concurrent classifiers.
        stale = r["status"] == "processing" and (datetime.now(timezone.utc) - datetime.fromisoformat(r["updated_at"])).total_seconds() > 60
        if not stale and not (r["status"] == "review" and r["source"] == "fallback"):
            raise ValueError("Retry is only available for degraded or interrupted processing.")
        attempt = r["attempts"] + 1
        c.execute("UPDATE enquiries SET status='processing',attempts=?,updated_at=?,revision=revision+1 WHERE id=?", (attempt, now(), eid))
        audit(c, eid, "retry", f"Classification restarted (attempt {attempt}).")
        return attempt

def approve(eid, draft, revision):
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT * FROM enquiries WHERE id=?", (eid,)).fetchone()
        if r is None:
            return None
        if r["revision"] != revision:
            raise ValueError("This enquiry changed. Refresh before approving.")
        if r["status"] not in {"review", "ready"}:
            raise ValueError("Only ready or review enquiries can be approved.")
        save_approval(c,r,draft)
        return True


def save_approval(c, row, draft):
    eid = row["id"]
    if row["draft"] != draft:
        audit(c, eid, "edited", "Operator edited the draft before approval.")
    c.execute("UPDATE enquiries SET draft=?,status='approved',revision=revision+1,updated_at=? WHERE id=?", (draft, now(), eid))
    audit(c, eid, "approved", "Operator approved draft; no message sent at approval.")


def correct(eid, category, reason, revision):
    """Allow a human to correct intent before approval. Regenerate from policy."""
    policy=POLICIES[category]
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        r=c.execute("SELECT * FROM enquiries WHERE id=?",(eid,)).fetchone()
        if r is None: return None
        if r["revision"]!=revision:
            raise ValueError("This enquiry changed. Refresh before correcting.")
        if r["status"] not in {"review","ready"}:
            raise ValueError("Only unapproved classified enquiries can be corrected.")
        if category == r["category"]:
            raise ValueError("Choose a different intent to record a correction.")
        cfg = ops.apply_policy(c,category,r["created_at"],policy.priority)
        c.execute("INSERT INTO feedback VALUES(?,?,?,?,?,?,?,?)",
                  (eid,now(),revision,r["category"],category,reason,r["source"],r["policy_version"]))
        c.execute("""UPDATE enquiries SET context=NULL,category=?,priority=?,queue=?,certainty='human',
                  explanation=?,status='review',source='operator',draft=?,policy_ref=?,policy_version=?,
                  revision=revision+1,updated_at=?,due_at=? WHERE id=?""",
                  (category,policy.priority,policy.queue,reason,cfg["draft"],policy.id,cfg["policy_version"],now(),cfg["due_at"],eid))
        audit(c,eid,"corrected",f"Operator changed intent from {r['category']} to {category}: {reason}")
        return True


def ticket(eid, action, revision):
    transitions = {"open":{"in_progress","resolved"}, "in_progress":{"open","resolved"},
                   "resolved":{"open"}}
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM enquiries WHERE id=?", (eid,)).fetchone()
        if not row:
            return None
        if row["revision"] != revision or row["status"] == "processing" or row["gmail_send"]=="pending":
            raise ValueError("Refresh and wait for classification before changing the ticket.")
        at = now()
        state, responded = row["ticket"], row["responded_at"]
        if action == "responded" and not responded and row["status"] == "approved" and state != "resolved":
            responded = at
        elif action in transitions[state]:
            state = action
        else:
            raise ValueError("This ticket action is unavailable.")
        c.execute("""UPDATE enquiries SET ticket=?, responded_at=?, updated_at=?, revision=revision+1
                     WHERE id=?""", (state,responded,at,eid))
        audit(c,eid,"ticket", "Operator confirmed external reply." if action=="responded" else action)
        return True
