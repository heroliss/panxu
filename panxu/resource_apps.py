"""Windows desktop applications. Read counters only, never process contents or window titles.

No arbitrary PID endpoint. A working-set request is made against the *same handle* used
for the last identity, ownership, window and activity checks. Never terminate or suspend.
"""
from __future__ import annotations

import ctypes as ct
import ntpath
import os
import time
from ctypes import wintypes as wt

from . import paths, winapi
from .resource_metrics import _function
from .resource_policy import App, activity, instantaneous

_WINDOWED_SYSTEM = frozenset('''
    explorer.exe shellexperiencehost.exe searchhost.exe taskmgr.exe taskhostw.exe
    textinputhost.exe applicationframehost.exe startmenuexperiencehost.exe
    runtimebroker.exe widgets.exe dllhost.exe sihost.exe audiodg.exe
    cmd.exe conhost.exe powershell.exe pwsh.exe windowsterminal.exe
    credentialuibroker.exe consent.exe securityhealthsystray.exe smartscreen.exe
    msmpeng.exe msiexec.exe setup.exe uninstall.exe
    vmware-vmx.exe vmwp.exe vmmem.exe vmmemwsl.exe vmcompute.exe
'''.split())


def protected_image(pid, image, host, family, windows):
    name = ntpath.basename(image).casefold()
    if pid == host or pid in family or name in ('panxu.exe', 'msedgewebview2.exe'):
        return 'panxu'
    if (not windows or len(image) < 4 or image[1:3] != ':\\' or not name.endswith('.exe')
            or any(ord(c) < 32 or '\u202a' <= c <= '\u202e' or '\u2066' <= c <= '\u2069' for c in name)):
        return 'identity'
    if (pid <= 4 or paths.is_within(image, windows) or name in _WINDOWED_SYSTEM
            or any(word in name for word in ('antivirus', 'defender', 'security', 'antimalware'))):
        return 'system'
    return ''


class _Counters(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('faults', wt.DWORD)] + [
        (n, ct.c_size_t) for n in ('peak', 'working', 'max_paged', 'paged', 'max_nonpaged',
                                  'nonpaged', 'pagefile', 'max_pagefile', 'private')]


class _Io(ct.Structure):
    _fields_ = [(n, ct.c_uint64) for n in ('reads', 'writes', 'other_ops', 'read', 'write', 'other')]


class DesktopApps:
    def __init__(self, metrics, windows):
        if not winapi.IS_WINDOWS or winapi.simulation() is not None:
            raise OSError('Desktop apps unavailable')
        self.metrics = metrics
        self.windows = windows
        self.host = os.getpid()
        self.seen_windows = set()
        self.own_windows = set()
        kernel, user, adv = (ct.WinDLL(lib, use_last_error=True) for lib in ('kernel32', 'user32', 'advapi32'))
        uint, ptr, handle, flag = wt.DWORD, ct.c_void_p, wt.HANDLE, wt.BOOL
        self.open = _function(kernel, 'OpenProcess', handle, uint, flag, uint)
        self.close = _function(kernel, 'CloseHandle', flag, handle)
        self.times = _function(kernel, 'GetProcessTimes', flag, handle, ptr, ptr, ptr, ptr)
        self.io = _function(kernel, 'GetProcessIoCounters', flag, handle, ptr)
        self.image = _function(kernel, 'QueryFullProcessImageNameW', flag, handle, uint, wt.LPWSTR, ptr)
        self.critical = _function(kernel, 'IsProcessCritical', flag, handle, ptr)
        self.memory = _function(kernel, 'K32GetProcessMemoryInfo', flag, handle, ptr, uint)
        self._trim = _function(kernel, 'K32EmptyWorkingSet', flag, handle)
        self.open_token = _function(adv, 'OpenProcessToken', flag, handle, uint, ptr)
        self.token_info = _function(adv, 'GetTokenInformation', flag, handle, uint, ptr, uint, ptr)
        self.equal = _function(adv, 'EqualSid', flag, ptr, ptr)
        self.visit = ct.WINFUNCTYPE(flag, wt.HWND, wt.LPARAM)
        self.enum = _function(user, 'EnumWindows', flag, self.visit, wt.LPARAM)
        self.visible = _function(user, 'IsWindowVisible', flag, wt.HWND)
        self.iconic = _function(user, 'IsIconic', flag, wt.HWND)
        self.style = _function(user, 'GetWindowLongPtrW', ct.c_ssize_t, wt.HWND, ct.c_int)
        self.pid = _function(user, 'GetWindowThreadProcessId', uint, wt.HWND, ptr)
        self.foreground = _function(user, 'GetForegroundWindow', wt.HWND)
        self.owner, self.session, _ = self._owner(handle(-1))

    def _owner(self, handle):
        token, length = wt.HANDLE(), wt.DWORD()
        if not self.open_token(handle, 8, ct.byref(token)):  # TOKEN_QUERY
            raise OSError('Cannot check owner')
        try:
            owner = ct.create_string_buffer(1024)
            session, elevated = wt.DWORD(), wt.DWORD()
            for kind, data in ((1, owner), (12, session), (20, elevated)):
                if not self.token_info(token, kind, ct.byref(data), ct.sizeof(data), ct.byref(length)):
                    raise OSError('Missing token information')
            if not session.value or not ct.c_void_p.from_buffer(owner).value:
                raise OSError('Missing interactive session')
            return owner, session.value, bool(elevated.value)
        finally:
            self.close(token)

    def _pid(self, window):
        pid = wt.DWORD()
        if window:
            self.pid(window, ct.byref(pid))
        return pid.value

    def _windows(self):
        # A tool or secondary window can prevent trimming, but cannot make an
        # otherwise invisible service eligible. Do not ask for window captions.
        minimized, apps = {}, set()

        @self.visit
        def visit(hwnd, _):
            if self.visible(hwnd):
                pid = self._pid(hwnd)
                if pid > 4:
                    minimized[pid] = minimized.get(pid, True) and bool(self.iconic(hwnd))
                    if not self.style(hwnd, -20) & 0x80:  # WS_EX_TOOLWINDOW
                        apps.add(pid)
            return True

        if not self.enum(visit, 0):
            raise OSError('Cannot determine desktop windows')
        return {pid: minimized[pid] for pid in apps}

    def _family(self):
        ps = self.metrics.ps
        try:
            return {p.pid for p in ps.Process(self.host).children(recursive=True)}
        except ps.Error:
            raise OSError('Cannot identify app processes') from None

    def _memory(self, handle):
        result = _Counters()
        result.size = ct.sizeof(result)
        if not self.memory(handle, ct.byref(result), result.size):
            raise OSError('Missing process counters')
        return result

    def _inspect(self, handle, pid, minimized, family, foreground):
        owner, session, elevated = self._owner(handle)
        if self.session != session or not self.equal(ct.c_void_p.from_buffer(owner), ct.c_void_p.from_buffer(self.owner)):
            raise OSError('Inactive session')
        name = ct.create_unicode_buffer(4096)
        size, critical = wt.DWORD(len(name)), wt.BOOL()
        if not self.image(handle, 0, name, ct.byref(size)) or not self.critical(handle, ct.byref(critical)):
            raise OSError('Cannot verify application')
        image = name.value
        reason = protected_image(pid, image, self.host, family, self.windows)
        if not reason and (paths.is_foreign_user() or elevated or critical.value or not foreground):
            reason = 'identity' if not foreground or paths.is_foreign_user() else 'system'
        created, exited, kernel, user = (ct.c_uint64() for _ in range(4))
        if not self.times(handle, ct.byref(created), ct.byref(exited), ct.byref(kernel), ct.byref(user)) or exited.value:
            raise OSError('Missing process times')
        io = _Io()
        if not self.io(handle, ct.byref(io)):
            reason = reason or 'identity'
        memory = self._memory(handle)
        gpu = self.metrics.by_pid.get(pid, 0.0) if time.monotonic() - self.metrics.gpu_at < 8 else None
        return App(pid, created.value, image, memory.working, memory.private, (kernel.value + user.value) / 1e7,
                   io.read + io.write, minimized, foreground == pid, reason, gpu)

    def read(self, restrict=None):
        if winapi.simulation() is not None or paths.is_foreign_user():
            return []
        visible = self._windows()
        foreground = self._pid(self.foreground())
        # The parent map is expensive on large machines. Cache it for presentation
        # only. The actual operation always rebuilds it against the open handle.
        if not self.seen_windows.issuperset(visible):
            self.own_windows = self._family()
        self.seen_windows = set(visible)
        family = self.own_windows
        result = []
        for pid, minimized in visible.items():
            if (restrict is not None and pid not in restrict) or pid in family:
                continue
            handle = self.open(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                continue
            try:
                result.append(self._inspect(handle, pid, minimized, family, foreground))
            except OSError:
                continue
            finally:
                self.close(handle)
        return result

    def trim(self, app, sampled):
        """Use a verified instance only. Return actual counter readings, never a freed-bytes claim."""
        if (winapi.simulation() is not None or paths.is_foreign_user() or instantaneous(app)
                or protected_image(app.pid, app.image, self.host, (), self.windows)):
            return 'identity', None, None
        # No terminate, VM_READ, VM_WRITE or suspend rights. Never elevate for this.
        handle = self.open(0x1000 | 0x0100, False, app.pid)
        if not handle:
            return 'denied', None, None
        try:
            windows = self._windows()
            if app.pid not in windows:
                return 'changed', None, None
            current = self._inspect(handle, app.pid, windows[app.pid], self._family(), self._pid(self.foreground()))
            if reason := activity(app, current, time.monotonic() - sampled):
                return reason, None, None
            if not self._windows().get(app.pid) or self._pid(self.foreground()) in (0, app.pid):
                return 'visible', None, None
            if not self._trim(handle):
                return 'denied', None, None
            try:
                after = self._memory(handle).working
            except OSError:
                after = None
            return 'ok', current.working, after
        finally:
            self.close(handle)
