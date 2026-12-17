"""Business configuration and operations on the existing SQLite transaction."""
import json
import uuid
from datetime import datetime, timedelta
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from .policy import KNOWLEDGE, POLICIES, POLICY_VERSION

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Minutes = Annotated[int, Field(strict=True, ge=1, le=43200)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Template(StrictModel):
    facts: Text
    draft: Text


class Settings(StrictModel):
    business: Annotated[Text, Field(max_length=100)]
    services: Text
    faqs: Text
    normal: Minutes
    high: Minutes
    urgent: Minutes
    categories: dict[str, Template]
    version: Text

    @model_validator(mode="after")
    def check_categories(self):
        if self.categories.keys() != POLICIES.keys():
            raise ValueError("Provide one policy for each supported category.")
        return self


def settings(c):
    row = c.execute("SELECT value FROM settings WHERE id=1").fetchone()
    if row:
        return json.loads(row[0])
    return dict(business=KNOWLEDGE["business"], version=POLICY_VERSION,
                services="Appliance repair, service visits and estimates",
                faqs="How do I check progress? Provide your job reference for staff verification.",
                normal=1440, high=240, urgent=30,
                categories={k: dict(facts=p.facts, draft=p.draft) for k,p in POLICIES.items()})


def log(c, at, event, detail):
    c.execute("INSERT INTO operations(at,event,detail) VALUES(?,?,?)", (at,event,detail))


def save(c, body, at):
    c.execute("BEGIN IMMEDIATE")
    old = settings(c)
    if old["version"] != body.version:
        raise ValueError("Settings changed. Reopen settings before saving.")
    value = body.model_dump()
    changed = [k for k in value if old[k] != value[k]]
    value["version"] = uuid.uuid4().hex[:12]
    c.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (json.dumps(value),))
    log(c, at, "settings", value["version"] + " " + ", ".join(changed))
    return value


def deadline(cfg, created, priority):
    return (datetime.fromisoformat(created) + timedelta(minutes=cfg[priority])).isoformat()


def apply_policy(c, category, created, priority):
    cfg = settings(c)
    draft = "Hello,\n\n{}\n\nRegards,\n{} Support".format(cfg["categories"][category]["draft"], cfg["business"])
    return dict(draft=draft, policy_version=cfg["version"], due_at=deadline(cfg,created,priority))


def decorate(row, at):
    r = dict(row)
    r.update(json.loads(r.pop("context") or "{}"))
    r.setdefault("secondary",[])
    r.setdefault("details",{})
    r.setdefault("history_used",False)
    r["overdue"] = bool(r["ticket"] != "resolved" and not r["responded_at"]
                        and r["due_at"] and r["due_at"] <= at)
    return r


def analytics(c, at):
    rows = [decorate(r, at) for r in c.execute("SELECT * FROM enquiries")]
    times = [(datetime.fromisoformat(r["responded_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds()
             for r in rows if r["responded_at"]]
    categories = dict.fromkeys(POLICIES, 0)
    for r in rows:
        k = r["category"] or "pending"
        categories[k] = categories.get(k, 0) + 1
    return dict(unresolved=sum(r["ticket"] != "resolved" for r in rows),
                overdue=sum(r["overdue"] for r in rows), responses=len(times),
                mean_response_minutes=round(sum(times)/len(times)/60, 2) if times else None,
                corrections=c.execute("SELECT count(*) FROM feedback").fetchone()[0],
                categories=categories,
                events=[dict(r) for r in c.execute("SELECT * FROM operations ORDER BY rowid DESC LIMIT 10")])


def link(c, eid, data):
    """Join shared RFC references even when the parent arrives later."""
    row = c.execute("SELECT * FROM enquiries WHERE id=?", (eid,)).fetchone()
    group = row["conversation"] or eid
    keys = {"mid:"+mid for mid in [data.get("message_id"), *data.get("refs", [])] if mid}
    account = data.get("gmail_account")
    if account:
        if row["gmail_account"] and (row["gmail_account"], row["gmail_id"]) != (account, data["gmail_id"]):
            raise ValueError("Conflicting Gmail identity.")
        keys.add("gmail:"+account+":"+data["gmail_thread"])
        c.execute("UPDATE enquiries SET gmail_account=?,gmail_id=?,gmail_thread=? WHERE id=?",
                  (account, data["gmail_id"], data["gmail_thread"], eid))
    c.execute("UPDATE enquiries SET conversation=? WHERE id=?", (group, eid))
    for key in keys:
        existing = c.execute("SELECT conversation FROM thread_keys WHERE sender=? AND key=?",
                             (row["email"].lower(),key)).fetchone()
        if existing and existing[0] != group:
            for table in ("enquiries","thread_keys"):
                c.execute(f"UPDATE {table} SET conversation=? WHERE conversation=?", (group,existing[0]))
        elif not existing:
            c.execute("INSERT INTO thread_keys VALUES(?,?,?)", (row["email"].lower(),key,group))
