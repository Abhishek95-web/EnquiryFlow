"""Integration test with a real loopback HTTP server, not a live AI model."""
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from app.main import app
from examples.mock_provider import MockProvider

class QuietMock(MockProvider):
    def log_message(self,*args):
        pass

class AdapterIntegration(unittest.TestCase):
    def test_live_http_rate_limit_and_recovery(self):
        QuietMock.mode="rate-limit"
        server=ThreadingHTTPServer(("127.0.0.1",0),QuietMock)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        base=f"http://127.0.0.1:{server.server_port}"
        try:
            with tempfile.TemporaryDirectory() as work, patch.dict(os.environ,{
                "ENQUIRY_DB":work+"/integration.db","ENQUIRY_LLM_URL":base+"/v1/chat/completions","ENQUIRY_LLM_MODEL":"mock","ENQUIRY_LLM_KEY":"not-real"}):
                with TestClient(app) as client:
                    data={"request_id":"integration_001","customer":"Fictional Test","email":"test@example.test",
                          "subject":"Price estimate","message":"What is the repair cost?"}
                    result=client.post("/api/enquiries",json=data).json()
                    self.assertEqual((result["source"],result["status"]),("fallback","review"))
                    self.assertEqual(httpx.post(base+"/mode",json={"mode":"ok"},trust_env=False).status_code,200)
                    result=client.post(f"/api/enquiries/{result['id']}/retry").json()
                    self.assertEqual((result["source"],result["status"],result["attempts"]),("llm","ready",2))
                    self.assertIn("retry",[entry["event"] for entry in result["audit"]])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
