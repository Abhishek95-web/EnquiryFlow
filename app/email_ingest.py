"""RFC 5322 email import, bounded read-only IMAP, and unsent draft export."""
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from hashlib import sha256
from html.parser import HTMLParser
import imaplib
import os
import re
import ssl

MAX_BYTES=1_048_576
MESSAGE_ID=re.compile(r"^<[^<>\s@]+@[^<>\s@]+>$")
EMAIL_PATTERN=r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"

class EmailImportError(ValueError): pass

class OutgoingReply(EmailImportError): pass

class TextExtractor(HTMLParser):
    """Only textual content; never executes HTML or fetches remote assets."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
        self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in {"script","style","head"}: self.hidden+=1
        elif tag in {"br","p","div","li","tr","section","h1","h2","h3"} and not self.hidden:
            self.parts.append("\n")
    def handle_endtag(self,tag):
        if tag in {"script","style","head"} and self.hidden: self.hidden-=1
        elif tag in {"p","div","li","tr","section"} and not self.hidden: self.parts.append("\n")
    def handle_data(self,data):
        if not self.hidden: self.parts.append(data)
    def text(self):
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())

def valid_message_id(value):
    return value if value and len(value)<=250 and MESSAGE_ID.fullmatch(value) else ""

def parse_email(raw: bytes, channel="email_file", *, mailbox=None) -> dict:
    if not raw or len(raw)>MAX_BYTES:
        raise EmailImportError("Email must be between 1 byte and 1 MiB.")
    try:
        msg=BytesParser(policy=policy.default).parsebytes(raw)
        from_headers=msg.get_all("From", [])
        if len(from_headers)!=1 or len(from_headers[0].addresses)!=1:
            raise EmailImportError("Email must contain exactly one sender.")
        sender=from_headers[0].addresses[0]
        address=sender.addr_spec
        if channel=="gmail" and (address.lower()==(mailbox or os.getenv("ENQUIRY_GMAIL_USER","")).strip().lower()
                                or msg.get("X-EnquiryFlow-Reply")):
            raise OutgoingReply("Outgoing reply excluded.")
        if not re.fullmatch(EMAIL_PATTERN,address) or len(address)>254:
            raise EmailImportError("Sender address is invalid or unsupported.")
        name=(sender.display_name or address.split("@")[0]).strip()
        subject=str(msg["Subject"] or "(No subject)").strip()
        part=msg.get_body(preferencelist=("plain","html"))
        if part is None:
            raise EmailImportError("Email has no readable text body; attachments are not processed.")
        body=part.get_content()
        if not isinstance(body,str):
            raise EmailImportError("Email has no readable text body.")
        if part.get_content_type()=="text/html":
            parser=TextExtractor()
            parser.feed(body); parser.close()
            body=parser.text()
        body=body.replace("\r\n","\n").replace("\r","\n").strip()
        if not body:
            raise EmailImportError("Email has no readable text body.")
        if len(name)>120 or len(subject)>120 or len(body)>4000:
            raise EmailImportError("Message exceeds the supported text limits (name 120, subject 120, body 4000). No truncation performed.")
        # Keep thread info only if it is a single well-formed identifier.
        ids=msg.get_all("Message-ID",[])
        mid=valid_message_id(str(ids[0]).strip()) if len(ids)==1 else ""
        # Sender+Message-ID dedupes the same mail across IMAP and .eml. Without
        # Message-ID, hash the parsed fields, not MIME transport metadata.
        identity=address.lower()+"\0"+(mid or subject+"\0"+body)
        request_id="mail_"+sha256(identity.encode("utf-8")).hexdigest()
        return dict(request_id=request_id,customer=name,email=address,subject=subject,message=body,
                    channel=channel,message_id=mid,
                    refs=[s for h in ("References","In-Reply-To") for s in
                          str(msg.get(h,"")).split()[-30:] if valid_message_id(s)])
    except EmailImportError:
        raise
    except (ValueError,TypeError,AttributeError,IndexError,LookupError,UnicodeError,RecursionError) as exc:
        raise EmailImportError("Email could not be decoded.") from exc

def imap_enabled():
    return all(os.getenv(key) for key in ("ENQUIRY_IMAP_HOST","ENQUIRY_IMAP_USER","ENQUIRY_IMAP_PASSWORD"))

@dataclass(frozen=True)
class MailBatch:
    messages: list[bytes]
    skipped: int
    scanned: int

def fetch_mailbox(limit:int=10)->MailBatch:
    """Fetch recent messages without setting Seen or deleting anything."""
    if not imap_enabled():
        raise EmailImportError("IMAP is not configured. Import a .eml file instead.")
    if not 1<=limit<=20:
        raise EmailImportError("IMAP limit must be 1–20.")
    host=os.environ["ENQUIRY_IMAP_HOST"]
    folder=os.getenv("ENQUIRY_IMAP_FOLDER","INBOX")
    if any(c in folder for c in ('\r','\n','"','\\')):
        raise EmailImportError("Invalid configured mailbox folder.")
    messages=[]; skipped=0
    client=None
    try:
        port=int(os.getenv("ENQUIRY_IMAP_PORT","993"))
        client=imaplib.IMAP4_SSL(host,port,ssl_context=ssl.create_default_context(),timeout=8)
        client.login(os.environ["ENQUIRY_IMAP_USER"],os.environ["ENQUIRY_IMAP_PASSWORD"])
        typ,_=client.select(f'"{folder}"',readonly=True)
        if typ!="OK": raise EmailImportError("Mailbox could not be opened read-only.")
        typ,result=client.uid("SEARCH",None,"ALL")
        if typ!="OK" or not result or not isinstance(result[0],bytes):
            raise EmailImportError("Mailbox search failed.")
        uids=[uid for uid in result[0].split() if uid.isdigit()][-limit:]
        for uid in uids:
            typ,meta=client.uid("FETCH",uid,"(RFC822.SIZE)")
            text=b" ".join(x for x in (meta or []) if isinstance(x,bytes))
            size_match=re.search(rb"RFC822\.SIZE\s+(\d+)",text,re.I)
            if typ!="OK" or not size_match or not 0<int(size_match[1])<=MAX_BYTES:
                skipped+=1;continue
            size=int(size_match[1])
            typ,parts=client.uid("FETCH",uid,f"(BODY.PEEK[]<0.{size}>)")
            raw=next((p[1] for p in (parts or []) if isinstance(p,tuple) and isinstance(p[1],bytes)),None)
            if typ!="OK" or raw is None or len(raw)!=size:
                skipped+=1;continue
            messages.append(raw)
        return MailBatch(messages,skipped,len(uids))
    except EmailImportError:
        raise
    except (OSError,imaplib.IMAP4.error,ValueError) as exc:
        # Do not expose mailbox credentials/internal error details.
        raise EmailImportError("IMAP connection or authentication failed. Check configuration.") from exc
    finally:
        if client is not None:
            try: client.logout()
            except (OSError,imaplib.IMAP4.error): pass

def make_unsent_reply(record:dict)->bytes:
    return make_reply(record)

def make_reply(record:dict, *, sender=None)->bytes:
    if record["status"]!="approved":
        raise EmailImportError("Approve the draft before exporting a reply.")
    if not re.fullmatch(EMAIL_PATTERN,record["email"]):
        raise EmailImportError("Recipient address is invalid.")
    mail=EmailMessage(policy=policy.SMTP)
    mail["To"]=record["email"]
    original=record["subject"].replace("\r"," ").replace("\n"," ")
    mail["Subject"]=original if original.lower().startswith("re:") else "Re: "+original
    if sender:
        mail["From"]=sender
        mail["X-EnquiryFlow-Reply"]="1"
    else:
        mail["X-Unsent"]="1"
    mid=valid_message_id(record.get("message_id",""))
    if mid:
        mail["In-Reply-To"]=mid
        mail["References"]=mid
    mail.set_content(record["draft"])
    return mail.as_bytes()
