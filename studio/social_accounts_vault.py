"""Per-Windows-user protected publishing secrets, outside Studio workspaces."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from project_core import WorkspaceError


class DataBlob(ctypes.Structure):
    _fields_=[("cbData",wintypes.DWORD),("pbData",ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data):
    memory=ctypes.create_string_buffer(data,max(1,len(data)))
    return memory,DataBlob(len(data),ctypes.cast(memory,ctypes.POINTER(ctypes.c_ubyte)))


def _crypt(value,purpose,decrypt):
    if os.name!="nt":
        raise WorkspaceError("Publishing credentials require the Windows user vault.","social_vault",503)
    if type(value) is not bytes or len(value)>2*1024**2 or not isinstance(purpose,str) or not 1<=len(purpose)<=512:
        raise WorkspaceError("The protected publishing record is invalid.","social_vault",422)
    crypt=ctypes.WinDLL("crypt32",use_last_error=True)
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    operation=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    ptr=ctypes.POINTER(DataBlob)
    operation.argtypes=[ptr,ctypes.c_void_p,ptr,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ptr]
    operation.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p]
    kernel.LocalFree.restype=ctypes.c_void_p
    secret,source=_blob(value)
    entropy_data,entropy=_blob(hashlib.sha256(("Simplibator:publishing:v1\0"+purpose).encode("utf8")).digest())
    result=DataBlob()
    try:
        if not operation(ctypes.byref(source),None,ctypes.byref(entropy),None,None,1,ctypes.byref(result)):
            raise WorkspaceError("Windows could not open or save this publishing record for the current user and project.","social_vault",409)
        return ctypes.string_at(result.pbData,result.cbData)
    finally:
        if result.pbData:
            ctypes.memset(result.pbData,0,result.cbData)
            kernel.LocalFree(result.pbData)
        ctypes.memset(secret,0,len(secret))
        ctypes.memset(entropy_data,0,len(entropy_data))


def protect_bytes(data,purpose):
    return _crypt(data,purpose,False)


def unprotect_bytes(ciphertext,purpose):
    return _crypt(ciphertext,purpose,True)


def default_root():
    local=os.environ.get("LOCALAPPDATA")
    if not local or not Path(local).is_absolute():
        raise WorkspaceError("Windows Local App Data is unavailable for this user.","social_vault",503)
    base = Path(local) / "Simplibator"
    if os.environ.get("STUDIO_PORTABLE") == "1":
        base /= "PortableStudio"
    return base / "Publishing" / "Accounts-v1"


class AccountVault:
    def __init__(self,scope,root=None):
        if not isinstance(scope,str) or not re.fullmatch(r"(?:[a-f0-9]{32}|legacy)",scope):
            raise WorkspaceError("Choose a Studio project for these publishing accounts.","social_scope",400)
        self.scope=scope
        self.root=Path(root).absolute() if root is not None else default_root()
        self.path=self.root/(scope+".dpapi")
        self.purpose="project-accounts:"+scope

    @staticmethod
    def empty():
        return {"schema":1,"apps":{},"accounts":{}}

    def _check(self):
        if self.root.resolve()!=self.root or self.root.is_symlink() or self.path.is_symlink() or self.path.resolve()!=self.path:
            raise WorkspaceError("The publishing vault must use its local per-user directory.","social_vault",409)
        if self.path.exists() and (not self.path.is_file() or self.path.stat().st_nlink!=1 or self.path.stat().st_size>2*1024**2):
            raise WorkspaceError("The protected publishing record is invalid.","social_vault",409)

    def _read(self):
        self._check()
        if not self.path.exists():
            return self.empty()
        try:
            raw=json.loads(unprotect_bytes(self.path.read_bytes(),self.purpose))
            if raw["schema"]!=1 or not isinstance(raw["apps"],dict) or not isinstance(raw["accounts"],dict):
                raise ValueError()
            return raw
        except (ValueError,UnicodeError,KeyError,TypeError) as exc:
            if isinstance(exc,WorkspaceError):
                raise
            raise WorkspaceError("The protected publishing record could not be read.","social_vault",409) from None

    def _save(self,raw):
        encoded=json.dumps(raw,ensure_ascii=False,separators=(",",":")).encode("utf8")
        protected=protect_bytes(encoded,self.purpose)
        with NamedTemporaryFile(dir=self.root,prefix=".writing-",suffix=".dpapi",delete=False) as stage:
            name=Path(stage.name)
            try:
                stage.write(protected)
                stage.flush()
                os.fsync(stage.fileno())
            except Exception:
                stage.close()
                name.unlink(missing_ok=True)
                raise
        try:
            self._check()
            os.replace(name,self.path)
        finally:
            name.unlink(missing_ok=True)

    def read(self):
        return self._read()

    @contextmanager
    def edit(self):
        from filelock import FileLock,Timeout
        self.root.mkdir(parents=True,exist_ok=True)
        self._check()
        try:
            with FileLock(self.path.with_suffix(".lock"),timeout=15):
                value=self._read()
                yield value
                self._save(value)
        except Timeout:
            raise WorkspaceError("Another Studio window is updating these publishing accounts. Try again.","social_busy",409) from None
