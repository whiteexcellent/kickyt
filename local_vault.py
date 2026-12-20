"""Per-user Windows DPAPI storage. Existing JSON remains readable for migration."""
import base64
import ctypes
import os
import tempfile
from pathlib import Path

_PREFIX = "dpapi:v1:"


class _Blob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(data, decrypt):
    # Never fall back to cleartext on Windows if DPAPI is unavailable.
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    api = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    api.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    api.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data)
    source, result = _Blob(len(data), ctypes.addressof(buf)), _Blob()
    try:
        if not api(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise OSError("Windows oturum koruması çalışmadı. Aynı kullanıcı hesabıyla yeniden giriş yapın.")
        return ctypes.string_at(result.data, result.length)
    finally:
        ctypes.memset(buf, 0, len(data))
        if result.data:
            ctypes.memset(result.data, 0, result.length)
            kernel.LocalFree(result.data)


def protect(value):
    if os.name != "nt" or value.startswith(_PREFIX):
        return value
    return _PREFIX + base64.b64encode(_dpapi(value.encode(), False)).decode("ascii")


def reveal(value):
    if not value.startswith(_PREFIX):
        return value
    if os.name != "nt":
        raise OSError("Bu oturum yalnızca kaydedildiği Windows kullanıcı hesabında açılabilir.")
    return _dpapi(base64.b64decode(value[len(_PREFIX):], validate=True), True).decode()


def replace(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            f.write(protect(value))
            f.flush()
            os.fsync(f.fileno())
            f.close()
            pending.replace(path)
        finally:
            f.close()
            pending.unlink(missing_ok=True)
