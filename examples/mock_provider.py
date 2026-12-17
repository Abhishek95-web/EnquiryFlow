"""Development-only, explicitly simulated OpenAI-compatible provider.

Never deploy this as a live AI service. Use it to demonstrate failure/recovery
without spending API credits or depending on internet connectivity.
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

class MockProvider(BaseHTTPRequestHandler):
    mode = "ok"
    lock = Lock()

    def reply(self, status, data):
        payload=json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        try:
            length=int(self.headers.get("Content-Length","0"))
            if length < 0 or length > 20000:
                return self.reply(413,{"error":"Request too large"})
            data=json.loads(self.rfile.read(length) or b"{}")
        except (ValueError,TypeError):
            return self.reply(400,{"error":"Invalid JSON"})
        if self.path=="/mode":
            mode=data.get("mode")
            if mode not in {"ok","rate-limit","malformed"}:
                return self.reply(400,{"error":"Choose ok, rate-limit or malformed"})
            with self.lock:
                type(self).mode=mode
            return self.reply(200,{"mock":True,"mode":mode})
        if self.path!="/v1/chat/completions":
            return self.reply(404,{"error":"Not found"})
        with self.lock:
            mode=type(self).mode
        if mode=="rate-limit":
            return self.reply(429,{"error":"Simulated provider rate limit"})
        content="not valid JSON" if mode=="malformed" else json.dumps({"category":"pricing","certainty":"strong"})
        self.reply(200,{"choices":[{"message":{"content":content}}]})

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--mode",choices=["ok","rate-limit","malformed"],default="ok")
    args=parser.parse_args()
    MockProvider.mode=args.mode
    server=ThreadingHTTPServer(("127.0.0.1",args.port),MockProvider)
    print(f"SIMULATED provider listening on 127.0.0.1:{args.port}; mode={args.mode}",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=="__main__":main()
