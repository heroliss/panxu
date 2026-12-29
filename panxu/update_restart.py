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
_NO_DESKTOP = '暂时无法通过 Windows 资源管理器启动更新。请稍后重试，或选择手动下载。'
_NO_START = 'Windows 未能启动更新进程。请检查系统提示，再重试或手动下载。'
_NO_ACK = '更新进程未及时确认。请先查看 Windows 提示，再重试或手动下载。'
_DESKTOP_DELAYS = (.15, .35, .75)
# S_OK without dispatch, S_FALSE, E_PENDING, RPC_E_CALL_REJECTED and RPC_E_SERVERCALL_RETRYLATER.
_TRANSIENT_LOOKUP = {0, 1, 0x8000000A, 0x80010001, 0x8001010A}
log = logging.getLogger(__name__)


class _DesktopUnavailable(OSError):
    def __init__(self, code):
        self.code = code & 0xffffffff
        super().__init__(f'FindWindowSW 0x{self.code:08X}')


def _member(obj, name, *values):
    from System import Array, Object
    from System.Reflection import BindingFlags

    flags = BindingFlags.InvokeMethod | BindingFlags.GetProperty
    return obj.GetType().InvokeMember(name, flags, None, obj, Array[Object](values))


def _desktop_application():
    """Look up the desktop Explorer's dispatch object. Do not start anything here."""
    import clr  # noqa: F401
    from System import Activator, IntPtr, Type
    from System.Runtime.InteropServices import Marshal

    ptr = ctypes.c_void_p
    ref = ctypes.byref

    def method(obj, slot, *types):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ptr))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ptr, *types)(table[slot])

    windows = _member(Activator.CreateInstance(Type.GetTypeFromProgID('Shell.Application')), 'Windows')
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
        code = find(collection, ref(location), ref(empty), 8, ref(hwnd), 1, ref(desktop))
        if code != 0 or not desktop:
            raise _DesktopUnavailable(code)
        browser = Marshal.GetObjectForIUnknown(IntPtr(desktop.value))
        return _member(_member(browser, 'Document'), 'Application')
    finally:
        for obj in (desktop, collection, dispatch):
            if obj:
                method(obj, 2)(obj)


def _desktop_start(exe, args):
    # A cold Explorer lookup can return S_FALSE once before the desktop is registered.
    # Reacquire all COM references. Never repeat ShellExecute, even if the reply is lost.
    for attempt, delay in enumerate((0, *_DESKTOP_DELAYS)):
        if delay:
            time.sleep(delay)
        try:
            shell = _desktop_application()
            break
        except _DesktopUnavailable as exc:
            if exc.code not in _TRANSIENT_LOOKUP or attempt == len(_DESKTOP_DELAYS):
                raise
            log.info('Explorer not ready (0x%08X), retrying desktop lookup', exc.code)
    _member(shell, 'ShellExecute', str(exe), args, str(exe.parent), 'open', 1)


def _start(store, ticket):
    exe = Path(sys.executable)
    if (not getattr(sys, 'frozen', False) or not _TICKET.fullmatch(ticket)
            or exe != store.installation.root / 'PanXu.exe' or winapi.simulation() is not None):
        raise UpdateError(_NO_START)
    args = ['--apply-update', ticket]
    if store.elevated():
        _desktop_start(exe, subprocess.list2cmdline(args))
    elif not winapi.shell_execute(str(exe), subprocess.list2cmdline(args)):
        raise UpdateError(_NO_START)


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
    message = _NO_START
    try:
        go = _Signal(request, 'go', create=True)
        start(store, request + '.' + pending.token)
        message = _NO_ACK
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                ack = _Signal(request, 'ready', create=False)
            except FileNotFoundError:
                time.sleep(.08)
                continue
            try:
                if ack.wait(1000):
                    log.info('Ordinary update process acknowledged the prepared package')
                    return go
            finally:
                ack.close()
            break
        log.warning('Update process did not acknowledge the prepared package')
    except _DesktopUnavailable as exc:
        log.warning('Explorer desktop lookup failed (0x%08X)', exc.code)
        message = _NO_DESKTOP
    except Exception as exc:
        # No arguments, file paths or one-time tickets in diagnostic logs.
        log.warning('Update handoff failed (%s)', type(exc).__name__)
    if go:
        go.close()
    raise UpdateError(message)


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
