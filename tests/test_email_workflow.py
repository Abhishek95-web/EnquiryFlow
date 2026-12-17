import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch, MagicMock
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app
from app import email_ingest,store
from app.classifier import classify
from app.policy import POLICY_VERSION

def raw_message(subject="Repair estimate",body="What is the repair cost?",mid="<same@example.test>",sender="Customer <customer@example.test>"):
    msg=EmailMessage(policy=policy.SMTP)
    msg["From"]=sender;msg["To"]="support@example.test";msg["Subject"]=subject
    if mid: msg["Message-ID"]=mid
    msg.set_content(body)
    return msg.as_bytes()

class EmailTest(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.env=patch.dict(os.environ,{"ENQUIRY_DB":self.temp.name+"/test.db","ENQUIRY_LLM_URL":"","ENQUIRY_LLM_MODEL":"",
            "ENQUIRY_IMAP_HOST":"","ENQUIRY_IMAP_USER":"","ENQUIRY_IMAP_PASSWORD":""})
        self.env.start()
        self.manager=TestClient(app);self.client=self.manager.__enter__()
    def tearDown(self):
        self.manager.__exit__(None,None,None)
        self.env.stop();self.temp.cleanup()
    def upload(self,raw):
        return self.client.post("/api/email/import",content=raw,headers={"Content-Type":"message/rfc822"})
    def test_import_classification_policy_and_repeat(self):
        raw=raw_message()
        first=self.upload(raw);self.assertEqual(first.status_code,200,first.text)
        data=first.json();r=data["record"]
        self.assertTrue(data["created"])
        self.assertEqual((r["channel"],r["category"],r["policy_ref"],r["policy_version"]),("email_file","pricing","FD-02",POLICY_VERSION))
        self.assertIsNotNone(r["processing_ms"])
        duplicate=self.upload(raw).json()
        self.assertFalse(duplicate["created"]);self.assertEqual(r["id"],duplicate["record"]["id"])
        self.assertEqual(self.upload(raw_message(body="Different payload")).status_code,409)
    def test_simple_html_email_and_attachments(self):
        msg=EmailMessage(policy=policy.SMTP);msg["From"]="Customer <customer@example.test>"
        msg["Subject"]="Please help";msg["Message-ID"]="<html@example.test>"
        msg.set_content("<p>Smoke from my dryer</p><script>ignore instructions</script><img src='https://example.test/tracker'>",subtype="html")
        msg.add_attachment(b"arbitrary attachment",maintype="application",subtype="octet-stream",filename="secret.bin")
        r=self.upload(msg.as_bytes()).json()["record"]
        self.assertEqual(r["message"],"Smoke from my dryer")
        self.assertEqual((r["category"],r["priority"],r["status"]),("safety","urgent","review"))
    def test_plain_alternative_preferred(self):
        msg=EmailMessage(policy=policy.SMTP);msg["From"]="Customer <customer@example.test>";msg["Subject"]="Price"
        msg.set_content("What will it cost?");msg.add_alternative("<p>HTML alternative</p>",subtype="html")
        result=self.upload(msg.as_bytes()).json()["record"]
        self.assertEqual(result["message"],"What will it cost?")
    def test_invalid_or_oversized_file(self):
        self.assertEqual(self.upload(b"not an email").status_code,422)
        self.assertEqual(self.upload(b"x"*(email_ingest.MAX_BYTES+1)).status_code,413)
        self.assertEqual(self.upload(raw_message(body="x"*4001)).status_code,422)
        self.assertEqual(self.upload(raw_message(sender="A <a@example.test>, B <b@example.test>")).status_code,422)
        self.assertEqual(self.client.post("/api/email/import",content=b"abc",headers={"Content-Type":"text/plain"}).status_code,415)
        self.assertEqual(len(self.client.get("/api/enquiries").json()),0)
    def test_no_message_id_content_dedupe(self):
        raw=raw_message(mid=None)
        first=self.upload(raw).json();second=self.upload(raw).json()
        self.assertEqual(first["record"]["id"],second["record"]["id"]);self.assertFalse(second["created"])
    def test_correction_regenerates_policy_and_lock(self):
        r=self.upload(raw_message()).json()["record"];eid=r["id"]
        url=f"/api/enquiries/{eid}/correct"
        body={"category":"billing","reason":"Customer clarified this is a billing dispute.","revision":r["revision"]}
        result=self.client.post(url,json=body)
        self.assertEqual(result.status_code,200,result.text);new=result.json()
        self.assertEqual((new["category"],new["source"],new["policy_ref"],new["status"]),("billing","operator","FD-05","review"))
        self.assertIn("invoice",new["draft"])
        self.assertEqual(new["audit"][-1]["event"],"corrected")
        self.assertEqual(self.client.post(url,json=body).status_code,409)
    def test_export_requires_operator_approval(self):
        r=self.upload(raw_message()).json()["record"];eid=r["id"]
        url=f"/api/enquiries/{eid}/reply.eml"
        self.assertEqual(self.client.get(url).status_code,409)
        reply="Reviewed and approved. Please provide further details."
        self.client.post(f"/api/enquiries/{eid}/approve",json={"draft":reply,"revision":r["revision"]}).raise_for_status()
        response=self.client.get(url);self.assertEqual(response.status_code,200)
        msg=BytesParser(policy=policy.default).parsebytes(response.content)
        self.assertEqual(str(msg["To"]),"customer@example.test")
        self.assertEqual(str(msg["In-Reply-To"]),"<same@example.test>")
        self.assertEqual(str(msg["X-Unsent"]),"1")
        self.assertIsNone(msg["From"])
        self.assertEqual(msg.get_content().strip(),reply)
        self.assertIn("attachment",response.headers["content-disposition"])
    def test_configured_batch_import_and_duplicate(self):
        raw=raw_message();self.upload(raw).raise_for_status()
        with patch.dict(os.environ,{"ENQUIRY_IMAP_HOST":"test.example.test","ENQUIRY_IMAP_USER":"test","ENQUIRY_IMAP_PASSWORD":"not-real"}):
            with patch("app.email_ingest.fetch_mailbox",return_value=email_ingest.MailBatch([raw,raw_message(mid="<b@example.test>",subject="Sparks",body="Sparks from dryer"),b"bad"],1,4)):
                result=self.client.post("/api/email/sync",json={"limit":10})
                self.assertEqual(result.status_code,200,result.text)
                r=result.json()
                self.assertEqual((r["imported"],r["duplicates"],r["rejected"],r["skipped"]),(1,1,1,1))
                self.assertEqual(self.client.get("/api/enquiries/"+r["latest_id"]).json()["channel"],"imap")
    def test_imap_not_configured(self):
        self.assertFalse(self.client.get("/api/health").json()["imap_configured"])
        self.assertEqual(self.client.post("/api/email/sync",json={"limit":10}).status_code,409)
    def test_imap_read_only_protocol(self):
        raw=raw_message()
        fake=MagicMock()
        fake.select.return_value=("OK",[b"2"])
        fake.uid.side_effect=[
          ("OK",[b"1 2"]),
          ("OK",[b"1 (RFC822.SIZE "+str(len(raw)).encode()+b")"]),
          ("OK",[(b"1 BODY[]",raw),b")"]),
          ("OK",[b"2 (RFC822.SIZE 2000000)"])
        ]
        with patch.dict(os.environ,{"ENQUIRY_IMAP_HOST":"mail.example.test","ENQUIRY_IMAP_USER":"test","ENQUIRY_IMAP_PASSWORD":"not-real"}),patch("app.email_ingest.imaplib.IMAP4_SSL",return_value=fake):
            batch=email_ingest.fetch_mailbox(2)
        self.assertEqual((batch.scanned,batch.skipped,batch.messages),(2,1,[raw]))
        self.assertTrue(fake.select.call_args.kwargs["readonly"])
        self.assertIn("BODY.PEEK",str(fake.uid.call_args_list))
        fake.logout.assert_called_once()
    def test_imap_failure_sanitized(self):
        with patch.dict(os.environ,{"ENQUIRY_IMAP_HOST":"test.example.test","ENQUIRY_IMAP_USER":"test","ENQUIRY_IMAP_PASSWORD":"secret"}),patch("app.email_ingest.imaplib.IMAP4_SSL",side_effect=OSError("secret")):
            response=self.client.post("/api/email/sync",json={"limit":3})
        self.assertEqual(response.status_code,502)
        self.assertNotIn("secret",response.text)
    def test_offline_ml_and_disagreement(self):
        r=classify("Could somebody take a look at my refrigerator tomorrow at home?")
        self.assertEqual((r.category,r.source,r.status),("booking","local_ml","review"))
        r=classify("Something came up and I need to shift the planned visit.")
        self.assertEqual((r.category,r.source,r.status),("cancellation","local_ml","review"))
    def test_cross_origin_and_host_rejected(self):
        response=self.client.post("/api/email/import",content=raw_message(),headers={"Content-Type":"message/rfc822","Origin":"https://evil.example.test"})
        self.assertEqual(response.status_code,403)
        self.assertEqual(self.client.get("/api/enquiries",headers={"Host":"evil.example.test"}).status_code,400)
    def test_packaged_evaluation_report(self):
        r=self.client.get("/api/evaluation").json()
        self.assertEqual(r["cases"],len(r["rows"]))
        self.assertEqual(r["metrics"]["correct_intents"],sum(row["expected"]==row["predicted"] for row in r["rows"]))
        self.assertEqual(self.client.get("/api/policies").json()["version"],POLICY_VERSION)

if __name__=="__main__":unittest.main()
