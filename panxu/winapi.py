"""Thin ctypes wrappers over the Win32 APIs PanXu needs.

Every function degrades to a harmless fallback on non-Windows platforms so
that the platform-independent logic can be unit tested on Linux. Nothing
here decides *what* to delete; callers validate paths before calling in.
"""
from __future__ import annotations

import ctypes
from contextlib import contextmanager
import os
import shutil
import subprocess
import sys
import time
import uuid

IS_WINDOWS = sys.platform == 'win32'

# The simulation (演练环境, see sandbox.py) replaces the few calls that touch
# real system state: shell folders, the Recycle Bin, disk usage, elevation.
_sim = None


def set_simulation(sim) -> None:
    global _sim
    _sim = sim


def simulation():
    return _sim

# File attribute bits (also present in os.stat_result.st_file_attributes).
FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_SPARSE_FILE = 0x200
FILE_ATTRIBUTE_COMPRESSED = 0x800
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
# A file with any of these bits may be a cloud placeholder: reading its
# content would trigger a download, and it may occupy no local space.
CLOUD_ATTRIBUTES = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

CREATE_NO_WINDOW = 0x08000000

if IS_WINDOWS:
    from ctypes import wintypes

    _shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                       wintypes.DWORD]
    _kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    _version = ctypes.WinDLL('version', use_last_error=True)
    _ole32 = ctypes.WinDLL('ole32', use_last_error=True)
    _user32 = ctypes.WinDLL('user32', use_last_error=True)

    # The DLL caches its ctypes argtypes. Reuse the *same class object* on every call,
    # including calls made concurrently or after an earlier query returned no holders.
    class _RmUniqueProcess(ctypes.Structure):
        _fields_ = [('dwProcessId', wintypes.DWORD), ('ProcessStartTime', wintypes.FILETIME)]

    class _RmProcessInfo(ctypes.Structure):
        _fields_ = [('Process', _RmUniqueProcess), ('strAppName', wintypes.WCHAR * 256),
                    ('strServiceShortName', wintypes.WCHAR * 64), ('ApplicationType', ctypes.c_int),
                    ('AppStatus', wintypes.ULONG), ('TSSessionId', wintypes.DWORD), ('bRestartable', wintypes.BOOL)]

    class SHFILEOPSTRUCTW(ctypes.Structure):
        # pshpack1 applies on 32-bit Windows only; x64 uses natural alignment.
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
        _fields_ = [
            ('hwnd', wintypes.HWND),
            ('wFunc', wintypes.UINT),
            ('pFrom', wintypes.LPCWSTR),
            ('pTo', wintypes.LPCWSTR),
            ('fFlags', ctypes.c_ushort),
            ('fAnyOperationsAborted', wintypes.BOOL),
            ('hNameMappings', ctypes.c_void_p),
            ('lpszProgressTitle', wintypes.LPCWSTR),
        ]

    class SHQUERYRBINFO(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
        _fields_ = [('cbSize', wintypes.DWORD), ('i64Size', ctypes.c_int64), ('i64NumItems', ctypes.c_int64)]

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

    class GUID(ctypes.Structure):
        _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD), ('Data3', wintypes.WORD),
                    ('Data4', ctypes.c_ubyte * 8)]

        @classmethod
        def from_string(cls, text):
            raw = uuid.UUID(text).bytes_le
            return cls.from_buffer_copy(raw)

    _shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
    _shell32.SHFileOperationW.restype = ctypes.c_int
    _shell32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SHQUERYRBINFO)]
    _shell32.SHQueryRecycleBinW.restype = ctypes.c_long
    _shell32.SHEmptyRecycleBinW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.DWORD]
    _shell32.SHEmptyRecycleBinW.restype = ctypes.c_long
    _shell32.IsUserAnAdmin.argtypes = []
    _shell32.IsUserAnAdmin.restype = wintypes.BOOL
    _shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.LPCWSTR, ctypes.c_int]
    _shell32.ShellExecuteW.restype = ctypes.c_void_p
    _shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                              ctypes.POINTER(ctypes.c_wchar_p)]
    _shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    _ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    _ole32.CoTaskMemFree.restype = None
    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None
    _ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(GUID),
                                       ctypes.POINTER(ctypes.c_void_p)]
    _ole32.CoCreateInstance.restype = ctypes.c_long
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                                ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                                ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
    _kernel32.GetVolumeInformationW.restype = wintypes.BOOL
    _kernel32.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    _kernel32.GetVolumePathNameW.restype = wintypes.BOOL
    _kernel32.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    _kernel32.GetVolumeNameForVolumeMountPointW.restype = wintypes.BOOL
    _kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetDriveTypeW.restype = wintypes.UINT
    _kernel32.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetCompressedFileSizeW.restype = wintypes.DWORD
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
                                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR),
                                            ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p,
                                            wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    _version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    _version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    _version.GetFileVersionInfoW.restype = wintypes.BOOL
    _version.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                        ctypes.POINTER(wintypes.UINT)]
    _version.VerQueryValueW.restype = wintypes.BOOL
    _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowW.restype = wintypes.HWND
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    _user32.MessageBoxW.restype = ctypes.c_int

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMMKDIR = 0x0200
FOF_NOERRORUI = 0x0400
FOF_WANTNUKEWARNING = 0x4000
SHERB_NOCONFIRMATION = 0x1
SHERB_NOPROGRESSUI = 0x2
SHERB_NOSOUND = 0x4
ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5
DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_REMOTE, DRIVE_CDROM, DRIVE_RAMDISK = 2, 3, 4, 5, 6

KNOWN_FOLDERS = {
    'desktop': '{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}',
    'documents': '{FDD39AD0-238F-46AF-ADB4-6C85480369C7}',
    'downloads': '{374DE290-123F-4565-9164-39C4925E467B}',
    'pictures': '{33E28130-4E1E-4676-835A-98395C3BC3BB}',
    'videos': '{18989B1D-99B5-455B-841C-AB7C74E4DDFC}',
    'music': '{4BD8D571-6D19-48D3-BE97-422220080E43}',
}
_KNOWN_FALLBACK = {'desktop': 'Desktop', 'documents': 'Documents', 'downloads': 'Downloads',
                   'pictures': 'Pictures', 'videos': 'Videos', 'music': 'Music'}


def file_revision(handle, st):
    """Additional change stamp for an already open file. No path or extra filesystem access."""
    if not st.st_ino or not st.st_dev:
        return None
    if not IS_WINDOWS:
        return st.st_ctime_ns or None
    import msvcrt
    # FILE_BASIC_INFO = four LARGE_INTEGER timestamps, attributes and padding.
    # st_ctime on Windows is creation, not the NT change time. Never key on mtime alone.
    info = (ctypes.c_int64 * 5)()
    if _kernel32.GetFileInformationByHandleEx(msvcrt.get_osfhandle(handle.fileno()), 0, ctypes.byref(info),
                                              ctypes.sizeof(info)):
        return int(info[3]) if info[3] > 0 else None
    return None


def co_initialize():
    """Initialise COM for the calling thread (needed by some shell APIs)."""
    if IS_WINDOWS:
        _ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED; S_FALSE if already done


def is_admin() -> bool:
    if _sim is not None:
        return _sim.is_admin()
    if not IS_WINDOWS:
        return hasattr(os, 'geteuid') and os.geteuid() == 0
    try:
        return bool(_shell32.IsUserAnAdmin())
    except OSError:
        return False


def relaunch_as_admin(executable: str, params: str, cwd: str | None = None) -> bool:
    """Ask UAC to start a new elevated instance. Returns False if refused."""
    if not IS_WINDOWS:
        return False
    rc = _shell32.ShellExecuteW(None, 'runas', executable, params, cwd, 1)
    return (rc or 0) > 32


def recycle_paths(paths: list[str], hwnd=None) -> tuple[int, bool]:
    """Move absolute paths to the Recycle Bin in one shell operation.

    FOF_WANTNUKEWARNING makes Windows ask before permanently deleting an item
    that cannot be recycled (too large for the bin, or a drive without one),
    so nothing silently bypasses the Recycle Bin.
    Returns (shell result code, aborted flag). Callers check which paths
    still exist to determine per-item success.
    """
    if not paths:
        return 0, False
    if _sim is not None:
        return _sim.recycle_paths(paths)
    if not IS_WINDOWS:
        raise OSError('Recycle Bin is only available on Windows')
    co_initialize()
    norm_paths = [os.path.abspath(p) for p in paths]
    buffer = '\0'.join(norm_paths) + '\0\0'
    op = SHFILEOPSTRUCTW()
    op.hwnd = hwnd
    op.wFunc = FO_DELETE
    op.pFrom = buffer
    op.pTo = None
    # not FOF_SILENT: a large folder takes minutes, and Windows' own progress window (with its 取消) shows how far
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR | FOF_WANTNUKEWARNING
    rc = _shell32.SHFileOperationW(ctypes.byref(op))
    return rc, bool(op.fAnyOperationsAborted)


def _dollar_i_original(path: str, since: float | None = None) -> str | None:
    row = _recycle_record(path, since)
    return row[0] if row else None


def _recycle_record(path: str, since: float | None = None, until: float | None = None):
    """The original path in a Recycle Bin $I record: an 8-byte version, size, deletion time, then the path
    (version 2, Windows 10+: a 4-byte length in characters first; version 1: 260 characters)."""
    try:
        with open(path, 'rb') as fh:
            data = fh.read(4096)
            if len(data) < 24:
                return None
            # Deletion time is a UTC FILETIME. File mtime alone can include a
            # previous deletion of a different file with the same path.
            deleted = (int.from_bytes(data[16:24], 'little') - 116444736000000000) / 10_000_000
            if since is not None and deleted < since - .005:
                return None
            if until is not None and deleted > until:
                return None
            ver = int.from_bytes(data[0:8], 'little')
            if ver == 2:
                if len(data) < 28:
                    return None
                n = int.from_bytes(data[24:28], 'little')
                if n <= 0 or n > 32768:
                    return None
                need = 28 + 2 * n
                if need > len(data):
                    data += fh.read(need - len(data))
                raw = data[28:need]
            elif ver == 1:
                raw = data[24:24 + 520]
            else:
                return None
    except OSError:
        return None
    if len(raw) != (2 * n if ver == 2 else 520):
        return None
    try:
        text = raw.decode('utf-16-le').split('\0', 1)[0]
    except UnicodeDecodeError:
        return None
    return (text, deleted) if text else None


def volume_root(path: str) -> str:
    """Volume mount point for ``path`` (honours folder-mounted NTFS volumes on Windows)."""
    full = os.path.abspath(path)
    if _sim is None and IS_WINDOWS:
        buf = ctypes.create_unicode_buffer(261)
        if _kernel32.GetVolumePathNameW(full, buf, 261) and buf.value:
            return buf.value
    return os.path.splitdrive(full)[0] + os.sep


def _recycle_owner() -> str | None:
    """Use the current user's bin even if an elevated process could see other accounts."""
    if not IS_WINDOWS or _sim is not None:
        return None
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    query = adv.GetTokenInformation
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    query.restype = wintypes.BOOL
    # GetCurrentProcessToken() is a pseudo-handle. TOKEN_USER starts with a SID pointer.
    token, token_user = wintypes.HANDLE(-4), 1
    length = wintypes.DWORD()
    query(token, token_user, None, 0, ctypes.byref(length))
    if not ctypes.sizeof(ctypes.c_void_p) <= length.value <= 65536:
        return None
    buf = ctypes.create_string_buffer(length.value)
    if not query(token, token_user, buf, len(buf), ctypes.byref(length)):
        return None
    convert = adv.ConvertSidToStringSidW
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    convert.restype = wintypes.BOOL
    result = wintypes.LPWSTR()
    if not convert(ctypes.c_void_p.from_buffer(buf), ctypes.byref(result)):
        return None
    try:
        return result.value
    finally:
        _kernel32.LocalFree(ctypes.cast(result, ctypes.c_void_p))


def recycled_since(root: str, since: float) -> set[str] | None:
    """Positive receipts only. Missing metadata can mean a delayed or unreadable record."""
    if _sim is not None:
        return _sim.recycled_since(since)
    if not IS_WINDOWS:
        return None
    try:
        return {original for original, _ in _bin_records(root, since)}
    except OSError:
        return None


def _bin_records(root, since, until=None, *, deadline=None, max_entries=30000):
    """Current SID only. Inspect $I metadata and $R attributes, never the contents."""
    owner = _recycle_owner()
    if not owner or not owner.startswith('S-1-') or any(c not in 'S-0123456789' for c in owner):
        raise PermissionError('无法确定回收站所属账户')
    base = os.path.join(root, '$Recycle.Bin')
    account = os.path.join(base, owner)
    unsafe = CLOUD_ATTRIBUTES | FILE_ATTRIBUTE_REPARSE_POINT
    for folder in (base, account):
        attrs = os.lstat(folder).st_file_attributes
        if not attrs & FILE_ATTRIBUTE_DIRECTORY or attrs & unsafe:
            raise PermissionError('无法安全读取回收站')
    with os.scandir(account) as it:
        for index, entry in enumerate(it):
            if deadline is not None and (index >= max_entries or time.monotonic() >= deadline):
                raise TimeoutError('回收站内容较多，已停止本次核对')
            if not entry.name.upper().startswith('$I'):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
                if st.st_file_attributes & (unsafe | FILE_ATTRIBUTE_DIRECTORY):
                    continue
                if st.st_mtime < since - 2 or (until is not None and st.st_mtime > until + 2):
                    continue
                record = _recycle_record(entry.path, since, until)
                if record:
                    # A stale $I can temporarily outlive a restore or an empty operation.
                    payload = os.lstat(os.path.join(account, '$R' + entry.name[2:]))
                    if not payload.st_file_attributes & unsafe:
                        yield record
            except OSError:
                continue


def recovery_records(root: str, since: float, until: float, deadline: float):
    """Only inspect the root of a local fixed volume, never an original/deleted path."""
    if (_sim is not None or not IS_WINDOWS or len(root) != 3 or not root[0].isascii()
            or not root[0].isalpha() or root[1:] != ':\\' or drive_type(root) != DRIVE_FIXED or not volume_id(root)):
        raise OSError('只能核对本机固定磁盘')
    for original, deleted in _bin_records(root, since, until, deadline=deadline):
        yield original, deleted, None


def recycle_bin_info(root: str | None = None) -> tuple[int, int] | None:
    """(estimated bytes, item count) or None if the query failed. Unknown is not empty."""
    if _sim is not None:
        return _sim.recycle_bin_info(root)
    if not IS_WINDOWS:
        return None
    co_initialize()
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
    hr = _shell32.SHQueryRecycleBinW(root, ctypes.byref(info))
    if hr != 0 or info.i64Size < 0 or info.i64NumItems < 0:
        return None
    return int(info.i64Size), int(info.i64NumItems)


def empty_recycle_bin(root: str | None = None) -> bool:
    if _sim is not None:
        return _sim.empty_recycle_bin(root)
    if not IS_WINDOWS:
        return False
    co_initialize()
    hr = _shell32.SHEmptyRecycleBinW(None, root, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
    # E_UNEXPECTED / S_FALSE is returned when the bin is already empty.
    return hr in (0, 1, ctypes.c_long(0x8000FFFF).value)


def known_folder(name: str) -> str:
    """Resolve a user shell folder, honouring redirection (OneDrive, D:\\...)."""
    if _sim is not None:
        return _sim.known_folder(name)
    from . import paths
    if paths.is_foreign_user():
        base = paths.environment().get('USERPROFILE') or os.path.expanduser('~')
        return os.path.join(base, _KNOWN_FALLBACK[name])
    home = os.path.expanduser('~')
    fallback = os.path.join(home, _KNOWN_FALLBACK[name])
    if not IS_WINDOWS:
        return fallback
    guid = GUID.from_string(KNOWN_FOLDERS[name])
    out = ctypes.c_wchar_p()
    hr = _shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
    try:
        if hr == 0 and out.value:
            return out.value
    finally:
        if out:
            _ole32.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))
    return fallback


def protect_secret(data: bytes) -> tuple[bytes, str]:
    """Encrypt for the current Windows user with DPAPI. Returns (blob, scheme)."""
    if not IS_WINDOWS:
        return data, 'plain'
    buf = ctypes.create_string_buffer(data, max(1, len(data)))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not _crypt32.CryptProtectData(ctypes.byref(blob_in), 'PanXu', None, None, None, 0x1, ctypes.byref(blob_out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData), 'dpapi'
    finally:
        _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def unprotect_secret(blob: bytes, scheme: str) -> bytes:
    if scheme == 'plain':
        return blob
    if scheme != 'dpapi' or not IS_WINDOWS:
        raise ValueError('无法在此系统上解密已保存的密钥')
    buf = ctypes.create_string_buffer(blob, max(1, len(blob)))
    blob_in = DATA_BLOB(len(blob), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not _crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def file_version_info(path: str) -> dict:
    """CompanyName / FileDescription / ProductName from an executable, if any."""
    if _sim is not None:
        return _sim.file_version_info(path)
    if not IS_WINDOWS or not path:
        return {}
    try:
        handle = wintypes.DWORD(0)
        size = _version.GetFileVersionInfoSizeW(path, ctypes.byref(handle))
        if not size:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not _version.GetFileVersionInfoW(path, 0, size, buf):
            return {}
        ptr, length = ctypes.c_void_p(), wintypes.UINT(0)
        codepages = []
        if _version.VerQueryValueW(buf, '\\VarFileInfo\\Translation', ctypes.byref(ptr), ctypes.byref(length)) and length.value >= 4:
            words = ctypes.cast(ptr, ctypes.POINTER(wintypes.WORD))
            for i in range(0, length.value // 4):
                codepages.append('%04x%04x' % (words[i * 2], words[i * 2 + 1]))
        codepages += ['040904b0', '080404b0', '040904e4']
        result = {}
        for field in ('CompanyName', 'FileDescription', 'ProductName'):
            for cp in codepages:
                ptr, length = ctypes.c_void_p(), wintypes.UINT(0)
                if _version.VerQueryValueW(buf, f'\\StringFileInfo\\{cp}\\{field}', ctypes.byref(ptr), ctypes.byref(length)) and length.value:
                    value = ctypes.wstring_at(ptr, length.value).rstrip('\0').strip()
                    if value:
                        result[field] = value
                        break
        return result
    except (OSError, ValueError):
        return {}


def disk_usage(root: str):
    """shutil.disk_usage, or the simulated drive's figures."""
    if _sim is not None:
        return _sim.disk_usage(root)
    return shutil.disk_usage(root)


def volume_id(root: str) -> str | None:
    """Transient identity for two local free-space readings. Never persist the GUID."""
    if _sim is not None:
        return next((drive for drive in _sim.drive_roots if os.path.normcase(drive) == os.path.normcase(root)), None)
    if IS_WINDOWS:
        name = ctypes.create_unicode_buffer(64)
        if _kernel32.GetVolumeNameForVolumeMountPointW(root, name, len(name)):
            return name.value.casefold()
    return None


def volume_label(root: str) -> str:
    if not IS_WINDOWS:
        return ''
    name = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    if _kernel32.GetVolumeInformationW(root, name, 261, None, None, None, fs, 261):
        return name.value
    return ''


def drive_type(root: str) -> int:
    if not IS_WINDOWS:
        return DRIVE_FIXED
    return int(_kernel32.GetDriveTypeW(root))


class SingleInstance:
    """Named mutex guarding against two windows scanning/deleting at once."""

    def __init__(self, name: str = 'Local\\PanXu-SingleInstance'):
        self.name = name
        self.handle = None

    def acquire(self) -> bool:
        if not IS_WINDOWS:
            return True
        handle = _kernel32.CreateMutexW(None, False, self.name)
        err = ctypes.get_last_error()
        if not handle:
            return err != ERROR_ACCESS_DENIED  # access denied: owned by another (elevated) instance
        if err == ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(handle)
            return False
        self.handle = handle
        return True

    def release(self):
        if IS_WINDOWS and self.handle:
            _kernel32.CloseHandle(self.handle)
            self.handle = None


_restart_manager = None


def can_open_exclusive(path: str) -> bool | None:
    """Can we briefly open this existing local file without sharing?

    No contents are read. Metadata-only access would miss open WebView files.
    This is an advisory check, not a lock across a subsequent operation.
    """
    if _sim is not None:
        return not _sim.programs_using([path])
    if not IS_WINDOWS:
        return True
    # FILE_READ_DATA, no sharing, OPEN_EXISTING, OPEN_REPARSE_POINT | OPEN_NO_RECALL
    handle = _kernel32.CreateFileW(path, 1, 0, None, 3, 0x00300000, None)
    if handle == ctypes.c_void_p(-1).value:
        return False if ctypes.get_last_error() in (32, 33) else None
    _kernel32.CloseHandle(handle)
    return True


def programs_using(files: list[str]) -> list[str] | None:
    """Names of the programs that have any of these files open right now (Windows' Restart Manager, the
    service installers use to ask 「which programs must close?」), or None when that cannot be told.

    It sees every open handle, not only locks: a cache file a program opened while allowing others to delete
    it (Chromium does) can be moved away by Windows, yet the program is still using it. Read-only: the
    session is only asked for its list and ended; nothing is shut down or restarted."""
    if not files:
        return []
    if _sim is not None:
        return _sim.programs_using(files)
    if not IS_WINDOWS:
        return None
    global _restart_manager
    try:
        if _restart_manager is None:
            rm = ctypes.WinDLL('rstrtmgr', use_last_error=True)
            rm.RmStartSession.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.LPWSTR]
            rm.RmStartSession.restype = wintypes.DWORD
            rm.RmRegisterResources.argtypes = [wintypes.DWORD, wintypes.UINT, ctypes.POINTER(wintypes.LPCWSTR),
                                               wintypes.UINT, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p]
            rm.RmRegisterResources.restype = wintypes.DWORD
            rm.RmGetList.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT),
                                     ctypes.POINTER(_RmProcessInfo), ctypes.POINTER(wintypes.DWORD)]
            rm.RmGetList.restype = wintypes.DWORD
            rm.RmEndSession.argtypes = [wintypes.DWORD]
            rm.RmEndSession.restype = wintypes.DWORD
            _restart_manager = rm
        rm = _restart_manager
        session = wintypes.DWORD()
        key = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return None
    except (OSError, AttributeError):
        return None
    try:
        norm_files = [os.path.abspath(f) for f in files]
        array = (wintypes.LPCWSTR * len(norm_files))(*norm_files)
        if rm.RmRegisterResources(session, len(norm_files), array, 0, None, 0, None):
            return None
        needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
        rc = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
        if rc == 0:
            return []
        infos = None
        for _ in range(4):
            if rc != 234:  # ERROR_MORE_DATA
                return None
            alloc = max(1, needed.value)
            infos = (_RmProcessInfo * alloc)()
            count = wintypes.UINT(alloc)
            rc = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons))
            if rc == 0:
                break
        else:
            return None
        mine = os.getpid()
        names = []
        for info in infos[:count.value]:
            name = info.strAppName.strip() or f'进程 {info.Process.dwProcessId}'
            if info.Process.dwProcessId != mine and name not in names:
                names.append(name)
        return names
    finally:
        rm.RmEndSession(session)


def find_window(title: str):
    if not IS_WINDOWS:
        return None
    return _user32.FindWindowW(None, title) or None


def focus_window(title: str) -> bool:
    if not IS_WINDOWS:
        return False
    hwnd = _user32.FindWindowW(None, title)
    if not hwnd:
        return False
    _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if _user32.SetForegroundWindow(hwnd):
        return True
    # Windows can decline a foreground switch even though SW_RESTORE worked.
    # Don't leave a second “already running” dialog over a restored session.
    if _user32.IsWindowVisible(hwnd):
        flash_window((title,))
        return True
    return False


def flash_window(titles: tuple[str, ...]) -> bool:
    """Flash the taskbar button of our window until it comes to the front (FLASHW_TRAY | FLASHW_TIMERNOFG):
    the usual Windows way to say "done" without stealing focus."""
    if not IS_WINDOWS:
        return False
    from ctypes import wintypes

    class FLASHWINFO(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.UINT), ('hwnd', wintypes.HWND), ('dwFlags', wintypes.DWORD),
                    ('uCount', wintypes.UINT), ('dwTimeout', wintypes.DWORD)]

    for title in titles:
        hwnd = find_window(title)
        if hwnd:
            info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x2 | 0xC, 0, 0)
            _user32.FlashWindowEx(ctypes.byref(info))
            return True
    return False


def ask_yes_no(text: str, title: str, owner=None) -> bool:
    """A Windows question box (是 / 否, warning icon); No is the default button. Off Windows: yes."""
    if not IS_WINDOWS:
        return True
    MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2, IDYES = 0x4, 0x30, 0x100, 6
    return _user32.MessageBoxW(owner, text, title, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) == IDYES


def message_box(text: str, title: str) -> None:
    if IS_WINDOWS:
        _user32.MessageBoxW(None, text, title, 0x40)
    else:
        print(f'{title}: {text}', file=sys.stderr)


def run_hidden(args: list[str], timeout: float | None = None, **kwargs) -> subprocess.CompletedProcess:
    """Run a console tool without flashing a window. Args is a list (no shell)."""
    flags = CREATE_NO_WINDOW if IS_WINDOWS else 0
    return subprocess.run(args, capture_output=True, timeout=timeout, creationflags=flags, **kwargs)


def popen_hidden(args: list[str], **kwargs) -> subprocess.Popen:
    flags = CREATE_NO_WINDOW if IS_WINDOWS else 0
    return subprocess.Popen(args, creationflags=flags, **kwargs)


def decode_console(data: bytes) -> str:
    """Decode output from Windows console tools (often OEM code page, e.g. GBK)."""
    if not data:
        return ''
    for enc in ('utf-8', 'oem', 'mbcs', 'gbk'):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode('utf-8', 'replace')


def reveal_in_explorer(path: str) -> None:
    if not IS_WINDOWS:
        return
    full = os.path.abspath(path)
    if os.path.isdir(full):
        os.startfile(full)  # noqa: S606 - path comes from our own scan results
        return
    try:
        co_initialize()
        _shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
        _shell32.ILCreateFromPathW.restype = ctypes.c_void_p
        _shell32.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD]
        _shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
        _shell32.ILFree.argtypes = [ctypes.c_void_p]
        _shell32.ILFree.restype = None
        pidl = _shell32.ILCreateFromPathW(full)
        if pidl:
            try:
                if _shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0) == 0:
                    return
            finally:
                _shell32.ILFree(pidl)
    except (OSError, AttributeError):
        pass
    subprocess.Popen(['explorer', '/select,' + full])


def open_uri(uri: str) -> None:
    if IS_WINDOWS:
        os.startfile(uri)


def create_shortcut(lnk_path: str, target: str, working_dir: str = '', arguments: str = '',
                    icon: str = '', description: str = '') -> None:
    """Publish a fresh shortcut. Never load an existing .lnk or reuse its arguments."""
    from . import fsops
    import tempfile
    lnk_path = os.path.abspath(lnk_path)
    folder = os.path.dirname(lnk_path)
    if not lnk_path.casefold().endswith('.lnk') or lnk_path.startswith('\\\\'):
        raise OSError('请选择本机的快捷方式位置')
    if _sim is not None:
        from . import paths
        if not paths.is_within(lnk_path, _sim.root):
            raise PermissionError('演练环境只能创建演练目录内的快捷方式')
    ancestor = folder
    while not os.path.lexists(ancestor):
        parent = os.path.dirname(ancestor)
        if parent == ancestor:
            raise OSError('找不到快捷方式位置')
        ancestor = parent
    if fsops.has_reparse_ancestor(ancestor) or not os.path.isdir(ancestor):
        raise OSError('目录包含链接或不可用，请在文件资源管理器中自行创建快捷方式')
    os.makedirs(folder, exist_ok=True)
    if fsops.has_reparse_ancestor(folder):
        raise OSError('快捷方式位置已变化')
    if os.path.lexists(lnk_path):
        raise FileExistsError(lnk_path)
    if _sim is not None:
        _sim.create_shortcut(lnk_path, target, working_dir, arguments, icon, description)
        return
    if not IS_WINDOWS:
        with open(lnk_path, 'x', encoding='utf-8') as fh:
            fh.write(f'{target}\n')
        return
    # WScript.Shell loads (and overwrites) a shortcut when the name is taken.
    # Windows rename fails if another file won the race for the final name.
    stage = tempfile.mkdtemp(prefix='.panxu-link-', dir=folder)
    fresh = os.path.join(stage, 'PanXu.lnk')
    try:
        _write_shortcut(fresh, target, working_dir, arguments, icon, description)
        if fsops.has_reparse_ancestor(fresh) or os.lstat(fresh).st_nlink != 1:
            raise OSError('无法核对新建的快捷方式')
        os.rename(fresh, lnk_path)
    finally:
        if not fsops.has_reparse_ancestor(stage):
            if os.path.lexists(fresh):
                fsops.remove_file(fresh, fsops.DeleteStats())
            fsops.remove_dir(stage)


def _write_shortcut(lnk_path, target, working_dir, arguments, icon, description):
    script = (
        '$ErrorActionPreference = "Stop";'
        '$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PX_LNK);'
        '$s.TargetPath = $env:PX_TARGET;'
        'if ($env:PX_WORKDIR) { $s.WorkingDirectory = $env:PX_WORKDIR };'
        'if ($env:PX_ARGS) { $s.Arguments = $env:PX_ARGS };'
        'if ($env:PX_ICON) { $s.IconLocation = $env:PX_ICON };'
        'if ($env:PX_DESC) { $s.Description = $env:PX_DESC };'
        '$s.Save()'
    )
    env = {**os.environ, 'PX_LNK': os.path.abspath(lnk_path), 'PX_TARGET': os.path.abspath(target),
           'PX_WORKDIR': working_dir, 'PX_ARGS': arguments, 'PX_ICON': icon, 'PX_DESC': description}
    try:
        proc = run_hidden(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], timeout=15, env=env)
    except subprocess.TimeoutExpired:
        raise OSError('Windows 创建快捷方式超时，原文件已保留') from None
    if proc.returncode != 0 or not os.path.isfile(lnk_path):
        msg = decode_console(proc.stderr or proc.stdout).strip().splitlines()
        raise OSError(msg[-1] if msg else '无法创建快捷方式')


def open_file(path: str) -> None:
    """Open a document with its default program, like a double-click in Explorer."""
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 - callers refuse programs and scripts first


def unrestricted_network() -> bool:
    """Only transfer large packages automatically on a connection Windows marks unrestricted."""
    if _sim is not None:
        return _sim.unrestricted_network()
    if not IS_WINDOWS:
        return False
    hr = _ole32.CoInitializeEx(None, 0)
    if hr < 0 and hr != -2147417850:  # RPC_E_CHANGED_MODE means this thread already has a different apartment.
        return False
    try:
        clsid = GUID.from_string('DCB00C01-570F-4A9B-8D69-199FDBA5723B')
        iid = GUID.from_string('DCB00008-570F-4A9B-8D69-199FDBA5723B')
        manager = ctypes.c_void_p()
        if _ole32.CoCreateInstance(clsid, None, 23, iid, ctypes.byref(manager)) < 0 or not manager:
            return False
        vtable = ctypes.cast(manager, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
        try:
            # INetworkCostManager::GetCost with a null destination asks about the default connection.
            get_cost = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                                           ctypes.c_void_p)(vtable[3])
            cost = wintypes.DWORD()
            return get_cost(manager, ctypes.byref(cost), None) >= 0 and cost.value == 1
        finally:
            release(manager)
    except OSError:
        return False
    finally:
        if hr >= 0:
            _ole32.CoUninitialize()


@contextmanager
def hold_update(path: str):
    """Keep the installer read-only and in place through verification and ShellExecute."""
    if not IS_WINDOWS or _sim is not None:
        raise OSError('Only available for real Windows packages')
    # GENERIC_READ / FILE_SHARE_READ, OPEN_EXISTING, no following or recalling a link.
    handle = _kernel32.CreateFileW(path, 0x80000000, 1, None, 3, 0x00300000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        _kernel32.CloseHandle(handle)


def shell_execute(executable: str, params: str = '', verb: str = 'open') -> bool:
    """Start a program the way Explorer does (lets it ask for elevation itself)."""
    if not IS_WINDOWS:
        return False
    rc = _shell32.ShellExecuteW(None, verb, executable, params or None, None, 1)
    return (rc or 0) > 32


def set_file_times(path: str, created: float | None = None, modified: float | None = None,
                   accessed: float | None = None) -> bool:
    """Set timestamps including the creation time (Windows only; used to build the simulation)."""
    if modified is not None or accessed is not None:
        st = os.stat(path)
        os.utime(path, (accessed if accessed is not None else st.st_atime,
                        modified if modified is not None else st.st_mtime))
    if not IS_WINDOWS or created is None:
        return True
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    k32.SetFileTime.restype = wintypes.BOOL
    handle = k32.CreateFileW(path, 0x100, 0x7, None, 3, 0x02000000, None)  # FILE_WRITE_ATTRIBUTES, BACKUP_SEMANTICS
    if handle in (None, ctypes.c_void_p(-1).value):
        return False
    try:
        ft = ctypes.c_ulonglong(int((created + 11644473600) * 10_000_000))
        return bool(k32.SetFileTime(handle, ctypes.byref(ft), None, None))
    finally:
        k32.CloseHandle(handle)


def file_allocation_size(path: str) -> int | None:
    """Disk bytes for a sparse/compressed file, or None if unavailable.

    Metadata only: this does not read file contents. Callers must first reject
    links and cloud placeholders, because GetCompressedFileSizeW follows links.
    https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-getcompressedfilesizew
    """
    if _sim is not None:
        return _sim.file_allocation_size(path)
    if not IS_WINDOWS:
        return None
    high = wintypes.DWORD(0)
    ctypes.set_last_error(0)  # 0xffffffff can also be a successful low DWORD
    low = _kernel32.GetCompressedFileSizeW(path, ctypes.byref(high))
    if low == 0xffffffff and ctypes.get_last_error():
        return None
    return (high.value << 32) | low


def make_sparse(fileobj) -> bool:
    """Mark an open file as sparse so a large simulated file uses no disk space (NTFS)."""
    if not IS_WINDOWS:
        return True  # Linux/macOS file systems create holes by themselves
    try:
        import msvcrt
        handle = msvcrt.get_osfhandle(fileobj.fileno())
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.DeviceIoControl.restype = wintypes.BOOL
        returned = wintypes.DWORD(0)
        return bool(k32.DeviceIoControl(handle, 0x000900C4, None, 0, None, 0, ctypes.byref(returned), None))
    except (OSError, ValueError):
        return False
