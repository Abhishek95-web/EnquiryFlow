"""Launch the local application and open a browser after the server is ready."""
import argparse
import errno
import socket
import threading
import time
import webbrowser
import httpx
import uvicorn
from .seed import main as seed

def already_running(url, port):
    # Windows can time out even when connecting to an unused loopback port.
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return False
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    try:
        with httpx.stream("GET", url, timeout=2, trust_env=False) as response:
            if response.status_code == 200:
                for chunk in response.iter_bytes(chunk_size=1024):
                    if b"<title>EnquiryFlow " in chunk and b"Support operations</title>" in chunk:
                        return True
                    break
    except httpx.HTTPError:
        pass
    raise SystemExit(f"Cannot verify EnquiryFlow at {url}. The port is busy or unresponsive. "
                     "Check the running application or use --port with another port.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--empty",action="store_true",help="Do not load fictional examples.")
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--port",type=int,default=8000)
    args=parser.parse_args()
    url=f"http://127.0.0.1:{args.port}"
    if already_running(url, args.port):
        print(f"EnquiryFlow is already running at {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return
    if not args.empty: seed()
    server=uvicorn.Server(uvicorn.Config("app.main:app",host="127.0.0.1",port=args.port,access_log=False))
    print(f"EnquiryFlow: {url} (Ctrl+C to stop)",flush=True)
    if not args.no_browser:
        def open_when_ready():
            for _ in range(200):
                if server.started:
                    webbrowser.open(url);return
                if server.should_exit:return
                time.sleep(.1)
        threading.Thread(target=open_when_ready,daemon=True).start()
    server.run()

if __name__=="__main__":main()
