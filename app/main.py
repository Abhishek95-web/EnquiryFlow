from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
import json
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from . import store, email_ingest, gmail, operations as ops, responses
from .classifier import classify, model_enabled
from .policy import KNOWLEDGE, POLICIES

ROOT = Path(__file__).parent

@asynccontextmanager
async def lifespan(app):
    store.init()
    await run_in_threadpool(gmail.restore)
    yield

app = FastAPI(title="EnquiryFlow", version="2.0.0", lifespan=lifespan)
app.include_router(gmail.router)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

@app.middleware("http")
async def local_security(request:Request,call_next):
    # Local-only single-user app; reject ordinary cross-origin browser writes.
    if request.method in {"POST","PUT","PATCH","DELETE"}:
        origin=request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
            return JSONResponse({"detail":"Cross-origin writes are not allowed."},status_code=403)
    response=await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"]="no-store"
    if request.url.path=="/":
        response.headers["Content-Security-Policy"]="default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Category = Literal["booking","pricing","status","cancellation","billing","complaint","safety","other"]

class Enquiry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]
    customer: ShortText
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254, pattern=email_ingest.EMAIL_PATTERN)]
    subject: ShortText
    message: LongText

class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: LongText
    revision: int = Field(ge=0)

class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Category
    reason: Annotated[str, StringConstraints(strip_whitespace=True,min_length=3,max_length=300)]
    revision: int = Field(ge=0)

class Sync(BaseModel):
    model_config=ConfigDict(extra="forbid")
    limit: int=Field(default=10,ge=1,le=20)

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "static" / "index.html")

@app.get("/api/health")
def health():
    return {"ok": True, "mode": "llm" if model_enabled() else "local",
            "imap_configured":email_ingest.imap_enabled(),"policy_version":get_settings()["version"]}

@app.get("/api/policies")
def get_policies():
    cfg = get_settings()
    return {**cfg,"scope":KNOWLEDGE["scope"],
            "categories":{k:dict(cfg["categories"][k],id=p.id,label=p.label,queue=p.queue,priority=p.priority)
                          for k,p in POLICIES.items()}}

@app.get("/api/settings")
def get_settings():
    with store.connect() as c:
        return ops.settings(c)

@app.put("/api/settings")
def save_settings(body:ops.Settings):
    with store.connect() as c:
        try:
            return ops.save(c,body,store.now())
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc

@app.get("/api/analytics")
def analytics():
    with store.connect() as c:
        return ops.analytics(c,store.now())

class Revision(ops.StrictModel):
    revision: int = Field(ge=0)

class Ticket(Revision):
    action: Literal["open","in_progress","resolved","responded"]

@app.post("/api/enquiries/{eid}/ticket")
def ticket(eid:str,body:Ticket):
    try:
        store.ticket(eid,body.action,body.revision)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    return get_or_404(eid)

@app.post("/api/gmail/sync")
def sync_gmail(body:Sync):
    try:
        return gmail.sync(body.limit,ingest_email)
    except HTTPException as exc:
        gmail.log("gmail_sync","Stopped with HTTP "+str(exc.status_code))
        raise

@app.post("/api/enquiries/{eid}/gmail-draft")
def gmail_draft(eid:str,body:Revision):
    return gmail.draft(eid,body.revision)


class GmailReply(Approval):
    recipient: str
    account: str
    confirmation: Literal["save_draft","send_now"]


@app.post("/api/enquiries/{eid}/gmail-reply")
def gmail_reply(eid:str,body:GmailReply,request:Request):
    if request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403,"Confirm this reply from the local dashboard.")
    return gmail.reply(eid,body.revision,body)

@app.get("/api/evaluation")
def evaluation():
    path=ROOT/"knowledge"/"evaluation_report.json"
    if not path.exists():
        raise HTTPException(404,"Evaluation report has not been generated.")
    return json.loads(path.read_text(encoding="utf-8"))

@app.get("/api/enquiries")
def enquiries():
    return store.list_all()

def get_or_404(eid):
    record = store.fetch(eid)
    if not record:
        raise HTTPException(404, "Enquiry not found.")
    return record

@app.get("/api/enquiries/{eid}")
def get_enquiry(eid: str):
    return get_or_404(eid)

def process_record(eid, data, attempt):
    # Provider failures are handled by the classifier. An interrupted process
    # leaves the persisted job available for stale-job recovery.
    start=perf_counter()
    decision=classify(data["subject"] + "\n" + responses.newest(data["message"]))
    store.complete(eid, decision, attempt, (perf_counter()-start)*1000)
    return get_or_404(eid)

def ingest(data):
    try:
        eid, created = store.create(data)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return (process_record(eid, data, 1) if created else get_or_404(eid)),created

@app.post("/api/enquiries", status_code=201)
def create(body: Enquiry):
    record,_=ingest(body.model_dump())
    return record

def ingest_email(raw,channel,**metadata):
    try:
        data=email_ingest.parse_email(raw,channel,mailbox=metadata.get("gmail_account"))
        validated=Enquiry.model_validate({k:data[k] for k in Enquiry.model_fields}).model_dump()
        validated.update(channel=data["channel"],message_id=data["message_id"],refs=data["refs"],**metadata)
    except email_ingest.OutgoingReply:
        raise
    except (email_ingest.EmailImportError,ValidationError) as exc:
        raise HTTPException(422,"Email could not be imported: "+ (str(exc) if isinstance(exc,email_ingest.EmailImportError) else "unsupported or invalid fields.")) from exc
    return ingest(validated)

@app.post("/api/email/import")
async def import_email(request:Request):
    # Raw .eml upload is bounded before parsing; no multipart dependency.
    if request.headers.get("content-type","").split(";")[0].strip().lower() not in {"message/rfc822","application/octet-stream"}:
        raise HTTPException(415,"Upload a raw .eml file as message/rfc822 or application/octet-stream.")
    raw=bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw)>email_ingest.MAX_BYTES:
            raise HTTPException(413,"Maximum email size is 1 MiB.")
    record,created=await run_in_threadpool(ingest_email,bytes(raw),"email_file")
    return {"created":created,"record":record}

@app.post("/api/email/sync")
def sync_email(body:Sync):
    if not email_ingest.imap_enabled():
        raise HTTPException(409,"IMAP is not configured. Import a .eml file instead.")
    try:
        batch=email_ingest.fetch_mailbox(body.limit)
    except email_ingest.EmailImportError as exc:
        raise HTTPException(502,str(exc)) from exc
    imported=duplicates=rejected=0
    latest=None
    for raw in batch.messages:
        try:
            record,created=ingest_email(raw,"imap")
            if created:
                imported+=1;latest=record["id"]
            else: duplicates+=1
        except HTTPException as exc:
            if exc.status_code not in {409,422}: raise
            rejected+=1
    return {"scanned":batch.scanned,"imported":imported,"duplicates":duplicates,
            "rejected":rejected,"skipped":batch.skipped,"latest_id":latest}

@app.post("/api/enquiries/{eid}/retry")
def retry(eid: str):
    record = get_or_404(eid)
    try:
        attempt = store.retry(eid)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if attempt is None:
        raise HTTPException(404, "Enquiry not found.")
    return process_record(eid, record, attempt)

@app.post("/api/enquiries/{eid}/correct")
def correct(eid: str,body:Correction):
    try:
        result=store.correct(eid,body.category,body.reason,body.revision)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    if result is None: raise HTTPException(404,"Enquiry not found.")
    return get_or_404(eid)

@app.post("/api/enquiries/{eid}/approve")
def approve(eid: str, body: Approval):
    try:
        result = store.approve(eid, body.draft, body.revision)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if result is None:
        raise HTTPException(404, "Enquiry not found.")
    return get_or_404(eid)

@app.get("/api/enquiries/{eid}/reply.eml")
def export_reply(eid:str):
    record=get_or_404(eid)
    try:
        content=email_ingest.make_unsent_reply(record)
    except email_ingest.EmailImportError as exc:
        raise HTTPException(409,str(exc)) from exc
    return Response(content,media_type="message/rfc822",
                    headers={"Content-Disposition":f'attachment; filename="reply-{record["id"][:8]}.eml"',"Cache-Control":"no-store"})
