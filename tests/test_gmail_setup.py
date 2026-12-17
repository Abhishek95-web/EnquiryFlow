"""Only synthetic client files, mailbox addresses and OAuth grants are used."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from app import gmail, gmail_setup, gmail_storage
from app.main import app

ORIGIN = "http://127.0.0.1:8000"
ACCOUNT = "operator@example.test"
CLIENT = {"client_id":"sample.apps.googleusercontent.com","client_secret":"fictional"}
GRANT = {"access_token":"temporary-unit-value","refresh_token":"refresh-unit-value","expires_in":3600}


class GmailSetup(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file=self.root/"client.json"
        self.file.write_text(json.dumps({"installed":CLIENT}))
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.root),ENQUIRY_DB=str(self.root/"test.db"),
                                     ENQUIRY_GMAIL_USER="",ENQUIRY_GMAIL_CLIENT="",ENQUIRY_LLM_URL=""))
        if os.name!="nt":
            vault=self.enterContext(patch.object(gmail_storage,"_keyring")).return_value
            data={}
            vault.get_password.side_effect=lambda _,key:data.get(key)
            vault.set_password.side_effect=lambda _,key,value:data.update({key:value})
        self.addCleanup(gmail.session.clear)
        self.addCleanup(gmail.profile.clear)
        self.addCleanup(gmail.pending.clear)
        self.api=self.enterContext(TestClient(app,base_url=ORIGIN,headers={"Origin":ORIGIN}))

    def setup_client(self):
        with patch.object(gmail_setup.subprocess,"run") as picker:
            picker.return_value.stdout=str(self.file).encode()
            return self.api.post("/api/gmail/setup",json={"account":ACCOUNT})

    def consent(self):
        start=self.api.post("/api/gmail/connect")
        self.assertNotIn(CLIENT["client_secret"],start.text)
        state=parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
        with patch.object(gmail,"google",side_effect=[GRANT,{"emailAddress":ACCOUNT}]):
            result=self.api.get("/api/gmail/callback",params={"state":state,"code":"sample"},follow_redirects=False)
        self.assertEqual(result.headers["location"],"/?gmail=connected")

    def test_setup_restore_rotation_and_disconnect(self):
        self.assertFalse(self.api.get("/api/gmail/status").json()["configured"])
        result=self.setup_client()
        self.assertEqual(result.status_code,200)
        self.assertFalse(result.json()["connected"])
        self.assertEqual(result.json()["account"],ACCOUNT)
        self.assertNotIn(str(self.root),result.text)
        self.file.unlink()
        gmail.restore()
        self.consent()
        with TestClient(app,base_url=ORIGIN) as restarted:
            status=restarted.get("/api/gmail/status")
            self.assertTrue(status.json()["connected"])
            for secret in [*CLIENT.values(),GRANT["access_token"],GRANT["refresh_token"]]:
                self.assertNotIn(secret,status.text)
                self.assertNotIn(secret,restarted.get("/api/analytics").text)
                for f in self.root.rglob("*"):
                    if f.is_file():
                        self.assertNotIn(secret.encode(),f.read_bytes())
            with patch.object(gmail,"google") as remote:
                self.assertEqual(gmail.access(),GRANT["access_token"])
                remote.assert_not_called()
            self.assertEqual(self.setup_client().status_code,409)
            with patch("app.gmail.time.time",return_value=time.time()+3800),patch.object(
                    gmail,"google",return_value={"access_token":"rotated","expires_in":3600}) as remote:
                self.assertEqual(gmail.access(),"rotated")
                self.assertEqual(remote.call_args.kwargs["data"]["refresh_token"],GRANT["refresh_token"])
            gmail.restore()
            self.assertEqual(gmail.session["token"],"rotated")
            self.assertEqual(gmail.session["refresh"],GRANT["refresh_token"])
            self.assertFalse(restarted.post("/api/gmail/disconnect").json()["connected"])
        gmail.restore()
        self.assertFalse(gmail.session)
        self.assertEqual(gmail.mailbox(),ACCOUNT)
        self.assertNotIn("auth",gmail_storage.load(gmail_storage.workspace()))

    def test_environment_priority_and_workspace_isolation(self):
        self.setup_client()
        self.consent()
        with patch.dict(os.environ,ENQUIRY_GMAIL_CLIENT=str(self.file),ENQUIRY_GMAIL_USER="other@example.test"):
            gmail.restore()
            self.assertFalse(gmail.status()["connected"])
            self.assertTrue(gmail.status()["environment"])
            self.assertEqual(self.setup_client().status_code,409)
            self.assertEqual(gmail.mailbox(),"other@example.test")
        with patch.dict(os.environ,ENQUIRY_DB=str(self.root/"alternate.db")):
            gmail.restore()
            self.assertFalse(gmail.status()["configured"])
        gmail.restore()
        self.assertTrue(gmail.status()["connected"])

    def test_unusable_environment_keeps_desktop_setup_available(self):
        for user,filename in [(ACCOUNT,""),("",str(self.file)),("invalid",str(self.file)),
                              (ACCOUNT,str(self.root/"missing.json"))]:
            with self.subTest(user=user,filename=filename),patch.dict(
                    os.environ,ENQUIRY_GMAIL_USER=user,ENQUIRY_GMAIL_CLIENT=filename):
                gmail.restore()
                status=self.api.get("/api/gmail/status").json()
                self.assertFalse(status["environment"])
                self.assertFalse(status["configured"])
                self.assertIsNone(status["error"])
        with patch.dict(os.environ,ENQUIRY_GMAIL_USER=ACCOUNT,ENQUIRY_GMAIL_CLIENT=str(self.root/"missing.json")):
            gmail.restore()
            self.assertEqual(self.setup_client().status_code,200)
            self.consent()
            gmail.restore()
            self.assertTrue(gmail.status()["connected"])
            self.assertFalse(gmail.status()["environment"])

    def test_invalid_input_and_cancellation_do_not_replace_saved_config(self):
        self.assertEqual(self.setup_client().status_code,200)
        for data in ["{",json.dumps({"web":CLIENT}),json.dumps({"installed":{"client_secret":"fictional"}}),"x"*65537]:
            self.file.write_text(data)
            response=self.setup_client()
            self.assertEqual(response.status_code,422)
            self.assertNotIn("fictional",response.text)
            self.assertNotIn(str(self.root),response.text)
        with patch.object(gmail_setup.subprocess,"run") as picker:
            picker.return_value.stdout=b""
            self.assertEqual(self.api.post("/api/gmail/setup",json={"account":"bad"}).status_code,422)
            self.assertEqual(self.api.post("/api/gmail/setup",json={"account":ACCOUNT},headers={"Origin":"https://example.test"}).status_code,403)
            picker.assert_not_called()
            self.assertEqual(self.api.post("/api/gmail/setup",json={"account":ACCOUNT}).status_code,409)
        gmail.restore()
        self.assertEqual(gmail.client(),CLIENT)

    def test_refresh_rejection_removes_saved_tokens(self):
        self.setup_client()
        self.consent()
        gmail.session["expires"]=0
        with patch.object(gmail,"google",side_effect=gmail.Rejected(502,"expired")):
            self.assertEqual(self.api.post("/api/gmail/sync",json={}).status_code,502)
        gmail.restore()
        self.assertFalse(gmail.status()["connected"])

    def test_storage_failure_is_sanitized_and_offline_still_works(self):
        with patch.object(gmail_storage,"save",side_effect=gmail_storage.StorageError("private")):
            response=self.setup_client()
        self.assertEqual(response.status_code,503)
        self.assertNotIn("private",response.text)
        self.assertFalse(gmail.status()["configured"])
        self.assertEqual(self.api.get("/api/enquiries").status_code,200)

    def test_setup_rejects_accidental_secret_upload_without_echo(self):
        result=self.api.post("/api/gmail/setup",json={"account":ACCOUNT,**CLIENT})
        self.assertEqual(result.status_code,422)
        self.assertNotIn(CLIENT["client_secret"],result.text)
        self.assertNotIn(CLIENT["client_id"],result.text)
        self.assertEqual(self.api.post("/api/gmail/setup",content=b"x"*1025).status_code,413)

    def test_own_address_filtered_without_environment(self):
        self.setup_client()
        self.consent()
        raw=f"From: {ACCOUNT}\r\nSubject: Test\r\n\r\nAn outgoing reply".encode()
        with patch.object(gmail,"google",side_effect=[{"messages":[{"id":"m1"}]},
                                                     {"threadId":"t1","raw":gmail.encode(raw)}]):
            self.assertEqual(self.api.post("/api/gmail/sync",json={}).json()["skipped"],1)
        self.assertEqual(self.api.get("/api/enquiries").json(),[])
