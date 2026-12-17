"""Per-workspace Gmail secrets. No plaintext files or fallback keyring plugins."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from . import store


class StorageError(Exception):
    pass


def workspace():
    path = os.path.normcase(str(Path(store.db_path()).resolve()))
    return hashlib.sha256(path.encode()).hexdigest()


def _protect(raw, *, decrypt=False):
    """Windows current-user DPAPI, with prompting disabled."""
    import ctypes as ct
    from ctypes import wintypes as wt

    class Blob(ct.Structure):
        _fields_ = [("size", wt.DWORD), ("data", ct.c_void_p)]

    buf = ct.create_string_buffer(raw)
    src, dst = Blob(len(raw),ct.addressof(buf)), Blob()
    crypt = ct.windll.crypt32
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ct.POINTER(Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p,
                          ct.c_void_p, wt.DWORD, ct.POINTER(Blob)]
    if not operation(ct.byref(src),None,None,None,None,1,ct.byref(dst)):
        raise StorageError()
    try:
        return ct.string_at(dst.data,dst.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(dst.data))


def _filename(key):
    folder = (Path(os.environ["LOCALAPPDATA"])/"EnquiryFlow"/"Gmail").resolve()
    if folder.is_relative_to(Path(__file__).resolve().parents[1]):
        raise StorageError()
    return folder/(key+".bin")


def _keyring():
    if sys.platform=="darwin":
        from keyring.backends.macOS import Keyring
    else:
        from keyring.backends.SecretService import Keyring
    return Keyring()


def load(key):
    try:
        if sys.platform=="win32":
            path = _filename(key)
            if not path.exists():
                return {}
            data = _protect(path.read_bytes(),decrypt=True)
        else:
            data = _keyring().get_password("EnquiryFlow.Gmail",key)
        value = json.loads(data) if data else {}
        if not isinstance(value,dict) or (value and value.get("scope")!=key):
            raise StorageError()
        return value
    except Exception:
        raise StorageError() from None


def save(key,value):
    try:
        data = json.dumps({**value,"scope":key},separators=(",",":"))
        if sys.platform!="win32":
            _keyring().set_password("EnquiryFlow.Gmail",key,data)
            return
        path = _filename(key)
        encrypted = _protect(data.encode())
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=path.parent,delete=False)
        temp = Path(tmp.name)
        try:
            with tmp:
                tmp.write(encrypted)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(temp,path)
        finally:
            temp.unlink(missing_ok=True)
    except Exception:
        raise StorageError() from None
