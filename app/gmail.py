"""Single-user desktop OAuth with protected local storage and one-time consent state."""
import base64
import hashlib
import json
import re
import secrets
import threading
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool

from . import email_ingest, store, operations, gmail_setup, gmail_storage

router = APIRouter(prefix="/api/gmail")
SCOPES = " ".join("https://www.googleapis.com/auth/gmail."+s for s in ("readonly","compose"))
BASE = "https://gmail.googleapis.com/gmail/v1/users/me/"
lock = threading.RLock()
pending = {}
session = {}
profile = {}
storage_message = "Secure storage is unavailable. Check your OS account or unlock its keyring and restart."


class Rejected(HTTPException):
    """Google confirmed the operation was refused before any write."""


def log(event, detail):
    with store.connect() as c:
        operations.log(c, store.now(), event, detail)


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def mailbox():
    return profile.get("account","")


def client():
    if not profile.get("client"):
        raise HTTPException(409,profile.get("error","Set up your Gmail account first."))
    return profile["client"]


def restore():
    with lock:
        session.clear()
        pending.clear()
        profile.clear()
        try:
            key, supplied = gmail_setup.profile()
            profile.update(supplied,key=key,environment=bool(supplied))
            saved = gmail_storage.load(key)
            if not supplied and saved:
                account = gmail_setup.address(saved["account"])
                cfg = saved["client"]
                if not all(isinstance(cfg[k],str) and cfg[k] for k in ("client_id","client_secret")):
                    raise ValueError
                profile.update(account=account,client=cfg)
            auth = saved.get("auth")
            if auth and mailbox() and auth["account"]==mailbox():
                if not isinstance(auth["token"],str) or not isinstance(auth["expires"],(float,int)):
                    raise ValueError
                if auth["expires"]>time.time() or auth.get("refresh"):
                    session.update(auth)
        except HTTPException as exc:
            profile["error"] = exc.detail
        except (gmail_storage.StorageError,KeyError,ValueError,TypeError,AttributeError):
            profile["error"] = storage_message


def persist(auth=None):
    # Environment credentials stay at their supplied path. Only their bound session is cached.
    if profile.get("error") and profile.get("environment"):
        return
    data = {} if profile["environment"] else {"account":mailbox(),"client":client()}
    if auth:
        data["auth"] = auth
    try:
        gmail_storage.save(profile["key"],data)
    except gmail_storage.StorageError:
        raise HTTPException(503,storage_message) from None


def clear_auth():
    session.clear()
    pending.clear()
    if profile.get("client"):
        persist()


class Setup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str


@router.post("/setup")
async def setup(request:Request):
    if (request.url.hostname!="127.0.0.1" or request.headers.get("origin")!=str(request.base_url).rstrip("/")):
        raise HTTPException(403,"Use the local dashboard at 127.0.0.1 to select credentials.")
    # Never reflect a pasted client secret through a validation error.
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>1024:
            raise HTTPException(413,"Submit only the mailbox address.")
        raw.extend(chunk)
    try:
        body=Setup.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(422,"Submit only the mailbox address.") from None
    return await run_in_threadpool(configure,gmail_setup.address(body.account))


def configure(account):
    def check_setup():
        if profile.get("environment"):
            raise HTTPException(409,"The environment controls this mailbox. Unset both Gmail variables and restart to change it here.")
        if session and (session.get("refresh") or session.get("expires",0)>time.time()):
            raise HTTPException(409,"Disconnect the active mailbox before changing accounts.")
        if profile.get("error"):
            raise HTTPException(503,storage_message)
    with lock:
        check_setup()
    cfg = gmail_setup.choose_client()
    with lock:
        check_setup()
        try:
            gmail_storage.save(profile["key"],{"account":account,"client":cfg})
        except gmail_storage.StorageError:
            raise HTTPException(503,storage_message) from None
        pending.clear()
        session.clear()
        profile.update(account=account,client=cfg)
        log("gmail_setup","Desktop OAuth configuration saved.")
        return status()


def google(method, path, token=None, **kwargs):
    url = BASE+path if token else "https://oauth2.googleapis.com/token"
    headers = {"Authorization":"Bearer "+token} if token else {}
    try:
        with httpx.stream(method,url,headers=headers,timeout=10,trust_env=False,
                          follow_redirects=False,**kwargs) as response:
            response.raise_for_status()
            raw = bytearray()
            for chunk in response.iter_bytes(65536):
                raw.extend(chunk)
                if len(raw)>2_000_000:
                    raise HTTPException(413,"Gmail message exceeds import limits.")
            result = json.loads(raw)
            if not isinstance(result,dict):
                raise ValueError
            return result
    except httpx.HTTPStatusError as exc:
        if token and exc.response.status_code==401:
            with lock:
                if session.get("token")==token:
                    clear_auth()
            raise Rejected(502,"Google authorization expired. Reconnect Gmail.") from None
        if exc.response.status_code in (400,401,403):
            raise Rejected(502,"Google rejected the request. Check permissions and reconnect.") from None
    except (httpx.HTTPError, ValueError, RecursionError):
        pass
    raise HTTPException(502,"Gmail unavailable or returned an invalid response.")


def exchange(**grant):
    result = google("POST","",data={**client(),**grant})
    token = result.get("access_token")
    if not isinstance(token,str) or not token or not isinstance(result.get("expires_in"),int):
        raise HTTPException(502,"Invalid Google authorization. Reconnect Gmail.")
    if not set(SCOPES.split()).issubset(str(result.get("scope",SCOPES)).split()):
        raise HTTPException(403,"Both Gmail permissions are required.")
    return dict(token=token, expires=time.time()+result["expires_in"]-60,
                refresh=result.get("refresh_token") or grant.get("refresh_token"))


@router.get("/status")
def status():
    with lock:
        connected = bool(mailbox() and session.get("account")==mailbox() and
                         (session.get("refresh") or session.get("expires",0)>time.time()))
        return dict(configured=bool(profile.get("client")),connected=connected,account=mailbox(),
                    environment=profile.get("environment",False),error=profile.get("error"))


@router.post("/connect")
def connect(request: Request, response: Response):
    if request.url.hostname != "127.0.0.1":
        raise HTTPException(409,"Open the dashboard at 127.0.0.1 for Google consent.")
    state, verifier, cookie = (secrets.token_urlsafe(48) for _ in range(3))
    redirect = str(request.base_url)+"api/gmail/callback"
    with lock:
        cfg = client()
        account = mailbox()
        pending.clear()
        pending.update(state=state, verifier=verifier, cookie=cookie, redirect=redirect,
                       expires=time.monotonic()+600)
    response.set_cookie("gmail_flow",cookie,httponly=True,samesite="lax",max_age=600,path="/api/gmail")
    return {"url":"https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(dict(
        client_id=cfg["client_id"],redirect_uri=redirect,response_type="code",scope=SCOPES,
        state=state,access_type="offline",prompt="consent",login_hint=account,
        code_challenge_method="S256",code_challenge=encode(hashlib.sha256(verifier.encode()).digest())))}


@router.get("/callback",include_in_schema=False)
def callback(request: Request, state: str="", code: str=""):
    # Uvicorn formats its access line from this scope after the handler returns.
    request.scope["query_string"]=b""
    with lock:
        if (not pending or time.monotonic()>pending["expires"] or
                not secrets.compare_digest(state.encode(),pending["state"].encode()) or
                request.cookies.get("gmail_flow") != pending["cookie"]):
            raise HTTPException(403,"Invalid or expired consent. Return to the dashboard and reconnect.")
        flow = pending.copy()
        pending.clear()
        try:
            if not code:
                raise HTTPException(403,"Consent cancelled.")
            auth = exchange(code=code,code_verifier=flow["verifier"],redirect_uri=flow["redirect"],
                            grant_type="authorization_code")
            account = google("GET","profile",auth["token"]).get("emailAddress")
            if not isinstance(account,str) or account.lower()!=mailbox():
                raise HTTPException(403,"Choose the configured test mailbox.")
            auth.update(account=mailbox())
            persist(auth)
            session.update(auth)
            result = "connected"
        except HTTPException as exc:
            result = "storage" if exc.status_code==503 else "failed"
        log("gmail_consent",result)
    response = RedirectResponse("/?gmail="+result,303,headers={"Referrer-Policy":"no-referrer"})
    response.delete_cookie("gmail_flow",path="/api/gmail")
    return response


@router.post("/disconnect")
def disconnect():
    with lock:
        try:
            clear_auth()
        except HTTPException:
            raise HTTPException(503,"Disconnected in memory only. Unlock secure storage and disconnect again, or revoke access in Google.") from None
    log("gmail","Disconnected locally")
    return {"connected":False}


def access():
    with lock:
        if session.get("account")!=mailbox():
            raise HTTPException(409,"Connect the authorized test mailbox first.")
        if time.time()>=session["expires"]:
            if not session["refresh"]:
                clear_auth()
                raise HTTPException(409,"Session expired. Reconnect Gmail.")
            try:
                refreshed=exchange(refresh_token=session["refresh"],grant_type="refresh_token")
                refreshed["account"]=mailbox()
                persist(refreshed)
                session.update(refreshed)
            except Rejected:
                clear_auth()
                raise
        return session["token"]


def sync(limit, ingest):
    with lock:
        token,account = access(),mailbox()
    entries = google("GET","messages",token,params={"labelIds":"INBOX","maxResults":limit}).get("messages",[])
    if not isinstance(entries,list):
        raise HTTPException(502,"Malformed Gmail inbox.")
    stats = dict(imported=0,duplicates=0,rejected=0,skipped=0,scanned=len(entries),latest_id=None)
    for entry in reversed(entries[:limit]):
        if session.get("account")!=account:
            raise HTTPException(409,"The mailbox changed. Start sync again.")
        try:
            mid = entry["id"]
            if not isinstance(mid,str) or not re.fullmatch("[a-zA-Z0-9_-]+",mid):
                raise ValueError
            with store.connect() as c:
                if c.execute("SELECT 1 FROM enquiries WHERE gmail_account=? AND gmail_id=?",
                             (account,mid)).fetchone():
                    stats["duplicates"] += 1
                    continue
            msg = google("GET","messages/"+mid,token,params={"format":"raw"})
            thread = msg["threadId"]
            if (not isinstance(thread,str) or not re.fullmatch("[a-zA-Z0-9_-]+",thread)
                    or msg.get("id",mid)!=mid or entry.get("threadId",thread)!=thread):
                raise ValueError
            if {"SENT","DRAFT","TRASH","SPAM"}.intersection(msg.get("labelIds",[])):
                stats["skipped"]+=1
                continue
            encoded = msg["raw"].rstrip("=")
            raw = base64.b64decode(encoded+"="*(-len(encoded)%4),altchars=b"-_",validate=True)
            record, created = ingest(raw,"gmail",gmail_account=account,gmail_id=mid,gmail_thread=thread)
            stats["imported" if created else "duplicates"] += 1
            if created:
                stats["latest_id"] = record["id"]
        except HTTPException as exc:
            if exc.status_code not in {409,413,422}:
                raise
            stats["skipped" if exc.status_code==413 else "rejected"] += 1
        except email_ingest.OutgoingReply:
            stats["skipped"]+=1
        except (KeyError,TypeError,ValueError,AttributeError):
            stats["rejected"] += 1
    if stats["imported"] or stats["rejected"] or stats["skipped"]:
        log("gmail_sync",", ".join(f"{k} {v}" for k,v in stats.items() if k!="latest_id"))
    return stats


def draft(eid, revision):
    return reply(eid, revision, None)


def reply(eid, revision, confirmation):
    sending = confirmation is not None and confirmation.confirmation == "send_now"
    with lock:
        token,account = access(),mailbox()
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM enquiries WHERE id=?",(eid,)).fetchone()
        if not row:
            raise HTTPException(404,"Enquiry not found.")
        if (row["gmail_account"]!=account or not row["gmail_thread"] or not row["gmail_id"]
                or not email_ingest.valid_message_id(row["message_id"]) or row["email"].lower()==account):
            raise HTTPException(409,"Requires a synced Gmail message with valid reply headers.")
        existing = row["gmail_draft"]
        if (row["revision"]!=revision or row["gmail_send"] or row["responded_at"]
                or existing in ("pending","unknown") or (existing and not sending)
                or (sending and row["ticket"]=="resolved")):
            raise HTTPException(409,"Refresh and check this ticket and Gmail before proceeding.")
        data = dict(row)
        if confirmation:
            if confirmation.account!=account or confirmation.recipient!=row["email"]:
                raise HTTPException(409,"Sender or recipient changed. Refresh before confirming.")
            if row["status"] in {"ready","review"}:
                store.save_approval(c,row,confirmation.draft)
                data.update(status="approved",draft=confirmation.draft)
            elif row["draft"]!=confirmation.draft:
                raise HTTPException(409,"Approved text changed. Refresh before confirming.")
        if data["status"]!="approved":
            raise HTTPException(409,"Approve the reply first.")
        if sending:
            previous=c.execute("""SELECT draft FROM enquiries WHERE gmail_account=? AND gmail_thread=?
                                 AND lower(email)=lower(?) AND id<>?
                                 AND (gmail_send IS NOT NULL OR responded_at IS NOT NULL)""",
                               (account,row["gmail_thread"],row["email"],eid))
            if any(" ".join(p["draft"].split())==" ".join(data["draft"].split()) for p in previous):
                raise HTTPException(409,"This reply was already sent or reserved in this conversation. Check Gmail Sent.")
        raw = email_ingest.make_reply(data,sender=account if sending else None)
        # Commit before the remote write. Never replay an uncertain result.
        field = "gmail_send" if sending else "gmail_draft"
        c.execute(f"UPDATE enquiries SET {field}='pending' WHERE id=?",(eid,))
        store.audit(c,eid,"gmail_requested","Operator confirmed sending." if sending else "Operator confirmed saving a draft.")
    message = {"threadId":row["gmail_thread"],"raw":encode(raw)}
    path, payload = "drafts", {"message":message}
    if sending:
        if existing:
            path, payload = "drafts/send", {"id":existing,"message":message}
        else:
            path, payload = "messages/send", message
    try:
        if session.get("account")!=account:
            raise Rejected(409,"Mailbox disconnected. Reconnect before continuing.")
        result = google("POST",path,token,json=payload)
        outcome = result.get("id")
        # drafts.create returns a Draft containing a Message. Send returns a Message.
        confirmed_message = result if sending else result.get("message",{})
        if (not isinstance(outcome,str) or not outcome or outcome in {"pending","unknown"}
                or not isinstance(confirmed_message,dict)
                or confirmed_message.get("threadId",row["gmail_thread"])!=row["gmail_thread"]
                or result.get("threadId",row["gmail_thread"])!=row["gmail_thread"]):
            raise HTTPException(502,"Invalid Gmail confirmation.")
    except Rejected:
        with store.connect() as c:
            c.execute(f"UPDATE enquiries SET {field}=NULL,updated_at=? WHERE id=?",(store.now(),eid))
            store.audit(c,eid,"gmail_rejected","Google refused the request. Verify access before retrying.")
        raise
    except HTTPException:
        outcome = "unknown"
    with store.connect() as c:
        at = store.now()
        c.execute(f"UPDATE enquiries SET {field}=?,updated_at=?,revision=revision+1 WHERE id=?",(outcome,at,eid))
        if sending and outcome!="unknown":
            c.execute("UPDATE enquiries SET responded_at=?,gmail_draft=NULL,ticket='in_progress' WHERE id=?",(at,eid))
        detail = "Gmail accepted the reply." if sending else "Unsent draft created."
        store.audit(c,eid,field,"Check Gmail manually." if outcome=="unknown" else detail)
    if outcome=="unknown":
        folder = "Sent" if sending else "Drafts"
        raise HTTPException(502,f"Outcome uncertain. Check Gmail {folder} manually before proceeding.")
    return {"sent":True} if sending else {"created":True}
