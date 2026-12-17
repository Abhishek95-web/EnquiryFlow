"""Real local HTTP smoke test against the packaged launcher and a fresh database."""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from email import policy
from email.parser import BytesParser
import httpx

ROOT=Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory() as tmp:
        env={**os.environ,"ENQUIRY_DB":str(Path(tmp)/"smoke.db"),
             "ENQUIRY_LLM_URL":"","ENQUIRY_LLM_MODEL":"","ENQUIRY_GMAIL_CLIENT":"","ENQUIRY_GMAIL_USER":"",
             "ENQUIRY_IMAP_HOST":"","ENQUIRY_IMAP_USER":"","ENQUIRY_IMAP_PASSWORD":""}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        with open(os.devnull,"w",encoding="utf-8") as log:
            process=subprocess.Popen([sys.executable,"-m","app.launch","--no-browser","--port",str(port)],cwd=ROOT,env=env,stdout=log,stderr=log)
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{port}",trust_env=False,timeout=2) as client:
                    for _ in range(100):
                        try:
                            if client.get("/api/health").status_code==200: break
                        except httpx.HTTPError: time.sleep(.1)
                    else: raise RuntimeError("Launcher failed to start")
                    assert "Enquiry inbox" in client.get("/").text
                    duplicate_db=Path(tmp)/"duplicate.db"
                    duplicate=subprocess.run(process.args,cwd=ROOT,timeout=15,capture_output=True,
                                             env={**env,"ENQUIRY_DB":str(duplicate_db)},check=True)
                    assert b"already running" in duplicate.stdout and not duplicate_db.exists()
                    status=client.get("/api/gmail/status").json()
                    assert not status["configured"] and not status["connected"]
                    assert len(client.get("/api/enquiries").json())==6
                    assert client.get("/static/app.js").status_code==200
                    raw=(ROOT/"examples/emails/repair_estimate.eml").read_bytes()
                    response=client.post("/api/email/import",content=raw,headers={"Content-Type":"message/rfc822"})
                    response.raise_for_status()
                    result=response.json();assert result["created"]
                    row=result["record"]
                    assert row["category"]=="pricing" and row["policy_ref"]=="FD-02"
                    second=client.post("/api/email/import",content=raw,headers={"Content-Type":"message/rfc822"}).json()
                    assert not second["created"] and second["record"]["id"]==row["id"]
                    uri=f"/api/enquiries/{row['id']}"
                    data=client.post(uri+"/approve",json={"draft":row["draft"],"revision":row["revision"]})
                    data.raise_for_status();assert data.json()["status"]=="approved"
                    reply=client.get(uri+"/reply.eml");reply.raise_for_status()
                    msg=BytesParser(policy=policy.default).parsebytes(reply.content)
                    assert str(msg["To"])=="maya@example.test" and str(msg["X-Unsent"])=="1"
                    assert client.get("/api/evaluation").json()["cases"]==64
                    assert len(client.get("/api/enquiries").json())==7
                    print("Real HTTP smoke passed: launcher, dashboard/static assets, seeded DB, email import and deduplication, human approval, RFC 5322 export, evaluation.")
            finally:
                process.terminate()
                process.wait(timeout=10)

if __name__=="__main__":main()
