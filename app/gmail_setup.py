"""Local desktop onboarding. The browser never handles credential files."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

from fastapi import HTTPException
from . import email_ingest, gmail_storage

picker_lock = threading.Lock()


def address(value):
    account = value.strip().lower()
    if len(account)>254 or not re.fullmatch(email_ingest.EMAIL_PATTERN,account):
        raise HTTPException(422,"Enter the full email address of the Google account.")
    return account


def read_client(filename, *, selected=False):
    try:
        path = Path(filename).resolve(strict=True)
        if path.is_relative_to(Path(__file__).resolve().parents[1]):
            raise HTTPException(422,"Keep the Desktop OAuth file outside the EnquiryFlow folder.")
        if not path.is_file() or path.stat().st_size>65536 or (selected and path.suffix.lower()!=".json"):
            raise ValueError
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))["installed"]
        if not all(isinstance(cfg.get(k),str) and 0<len(cfg[k])<=512 and cfg[k].isascii()
                   and cfg[k].isprintable() and not any(c.isspace() for c in cfg[k])
                   for k in ("client_id","client_secret")):
            raise ValueError
        if selected and not re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com",cfg["client_id"]):
            raise ValueError
        return {"client_id":cfg["client_id"],"client_secret":cfg["client_secret"]}
    except (KeyError,TypeError,ValueError,OSError,AttributeError,RecursionError,RuntimeError):
        raise HTTPException(422,"Choose the original Google Desktop app OAuth JSON (up to 64 KB).") from None


def choose_client():
    # Run Tk on its own main thread, outside the ASGI worker. No paths in argv or logs.
    if not picker_lock.acquire(blocking=False):
        raise HTTPException(409,"A file picker is already open. Finish that selection first.")
    try:
        result = subprocess.run(
            [sys.executable,"-I","-c",_PICKER],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            timeout=180,check=True)
        filename = result.stdout.decode("utf-8")
        if not filename:
            raise HTTPException(409,"Selection cancelled. Your saved setup has not changed.")
        return read_client(filename,selected=True)
    except (OSError,subprocess.SubprocessError,UnicodeError):
        raise HTTPException(503,"The desktop picker could not open or timed out. Check Python Tk support or use the environment setup.") from None
    finally:
        picker_lock.release()


_PICKER = """
import sys
import tkinter as tk
from tkinter import filedialog
root=tk.Tk()
root.withdraw()
root.attributes('-topmost',True)
name=filedialog.askopenfilename(parent=root,title='EnquiryFlow - Choose Google Desktop OAuth JSON',
                                filetypes=[('Google Desktop OAuth JSON','*.json')])
root.destroy()
sys.stdout.buffer.write(name.encode('utf-8'))
"""


def profile():
    """Use independent vault records for environment clients and in-app configuration."""
    key = gmail_storage.workspace()
    filename = os.getenv("ENQUIRY_GMAIL_CLIENT","").strip()
    if not filename:
        return key, {}
    try:
        account = address(os.getenv("ENQUIRY_GMAIL_USER",""))
        client = read_client(filename)
    except HTTPException:
        # Partial settings and stale file paths must not lock out desktop onboarding.
        return key, {}
    binding = json.dumps([key,account,client],sort_keys=True).encode()
    return hashlib.sha256(binding).hexdigest(),{"account":account,"client":client}
