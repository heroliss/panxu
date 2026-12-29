"""One-shot restart through the same installed PanXu.exe, always as the desktop user.

Only the running window can signal a pending switch, after WebView and jobs have stopped.
The new process cannot select a path and must recheck the matching signed receipt.
"""
from __future__ import annotations

import ctypes
import logging
import re
import secrets
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

from . import winapi
from .updater import UpdateError

_TICKET = re.compile(r'([0-9a-f]{32})\.([0-9a-f]{32})')
_NO_DESKTOP = '未能连接到普通用户桌面。请保留当前窗口，稍后重试，或手动下载新版'
log = logging.getLogger(__name__)


def _desktop_start(exe, args):
    """Ask the desktop Explorer's IShellDispatch2 to open our ordinary instance.

    pywebview already runs the CLR. Use its Automation support on the desktop
    window, not a new elevated Shell.Application instance, for ShellExecute.
    """
    import clr  # noqa: F401
    from System import Activator, Array, IntPtr, Object, Type
    from System.Reflection import BindingFlags
    from System.Runtime.InteropServices import Marshal

    def member(obj, name, *values):
        flags = BindingFlags.InvokeMethod | BindingFlags.GetProperty
        return obj.GetType().InvokeMember(name, flags, None, obj, Array[Object](values))

    ptr = ctypes.c_void_p
    ref = ctypes.byref

    def method(obj, slot, *types):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ptr))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ptr, *types)(table[slot])

    windows = member(Activator.CreateInstance(Type.GetTypeFromProgID('Shell.Application')), 'Windows')
    dispatch = ptr(Marshal.GetIDispatchForObject(windows).ToInt64())
    collection, desktop = ptr(), ptr()
    try:
        iid = winapi.GUID.from_string('85CB6900-4D95-11CF-960C-0080C7F4EE85')  # IShellWindows
        if method(dispatch, 0, ptr, ptr)(dispatch, ref(iid), ref(collection)) < 0 or not collection:
            raise OSError('IShellWindows unavailable')
        # IShellWindows::FindWindowSW(CSIDL_DESKTOP, SWC_DESKTOP, SWFO_NEEDDISPATCH).
        variant = ctypes.c_longlong * 3
        location, empty, hwnd = variant(3), variant(), ctypes.c_long()  # VT_I4, value 0
        find = method(collection, 15, ptr, ptr, ctypes.c_int, ptr, ctypes.c_int, ptr)
        if find(collection, ref(location), ref(empty), 8, ref(hwnd), 1, ref(desktop)) != 0 or not desktop:
            raise OSError('desktop unavailable')
        browser = Marshal.GetObjectForIUnknown(IntPtr(desktop.value))
        shell = member(member(browser, 'Document'), 'Application')
        member(shell, 'ShellExecute', str(exe), args, str(exe.parent), 'open', 1)
    finally:
        for obj in (desktop, collection, dispatch):
            if obj:
                method(obj, 2)(obj)


def _start(store, ticket):
    exe = Path(sys.executable)
    if (not getattr(sys, 'frozen', False) or not _TICKET.fullmatch(ticket)
            or exe != store.installation.root / 'PanXu.exe' or winapi.simulation() is not None):
        raise UpdateError(_NO_DESKTOP)
    args = ['--apply-update', ticket]
    if store.elevated():
        _desktop_start(exe, subprocess.list2cmdline(args))
    elif not winapi.shell_execute(str(exe), subprocess.list2cmdline(args)):
        raise UpdateError(_NO_DESKTOP)


class _Signal:
    """Session-local, one creator, wait-only handle across an integrity boundary."""
    def __init__(self, request, suffix, *, create):
        name = 'Local\\PanXu-Update-' + request + '-' + suffix
        api = self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        api.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        api.CreateEventW.restype = wintypes.HANDLE
        api.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        api.OpenEventW.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        api.SetEvent.argtypes = api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = (api.CreateEventW(None, True, False, name) if create
                       else api.OpenEventW(0x00100000, False, name))  # SYNCHRONIZE
        err = ctypes.get_last_error()
        if not self.handle or create and err == winapi.ERROR_ALREADY_EXISTS:
            self.close()
            raise ctypes.WinError(err)

    def send(self):
        if not self.api.SetEvent(self.handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def wait(self, ms):
        return self.api.WaitForSingleObject(self.handle, ms) == 0

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def offer(store, pending, *, start=_start, timeout=12):
    """Keep the old window until the ordinary process has acknowledged *this* receipt."""
    request = secrets.token_hex(16)
    go = None
    try:
        go = _Signal(request, 'go', create=True)
        start(store, request + '.' + pending.token)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                ack = _Signal(request, 'ready', create=False)
            except FileNotFoundError:
                time.sleep(.08)
                continue
            try:
                if ack.wait(1000):
                    return go
            finally:
                ack.close()
            break
    except Exception:
        log.warning('Desktop update handoff unavailable', exc_info=True)
    if go:
        go.close()
    raise UpdateError(_NO_DESKTOP)


def accept(store, ticket, *, timeout_ms=45000):
    """Do not wait on the application mutex until the old window releases us."""
    match = _TICKET.fullmatch(ticket)
    if not match or not store or store.elevated():
        return ''
    request, token = match.groups()
    go = ack = None
    try:
        go = _Signal(request, 'go', create=False)
        pending = store.read()
        if (not pending or pending.stage != 'ready' or pending.token != token
                or not pending.retained(store.current, store.clock())):
            return ''
        ack = _Signal(request, 'ready', create=True)
        ack.send()
        return token if go.wait(timeout_ms) else ''
    except (OSError, UpdateError):
        return ''
    finally:
        if ack:
            ack.close()
        if go:
            go.close()
