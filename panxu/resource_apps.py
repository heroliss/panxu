"""Visible desktop applications. Never read process contents, arguments or window titles.

Working-set reduction cannot close anything. Separate, user-confirmed window actions
are bound to one previously inspected main window and one verified process instance.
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
    msmpeng.exe msiexec.exe setup.exe uninstall.exe unins000.exe install.exe
    taskhost.exe svchost.exe winlogon.exe wininit.exe lsass.exe dwm.exe csrss.exe
    services.exe fontdrvhost.exe rundll32.exe mmc.exe regedit.exe systemsettings.exe
    logonui.exe lockapp.exe screenclippinghost.exe searchapp.exe
    securityhealthhost.exe sechealthui.exe senseir.exe mssense.exe msmpengcp.exe
    autoruns.exe procexp.exe procexp64.exe procmon.exe procmon64.exe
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
            or any(word in image.casefold() for word in ('antivirus', 'defender', 'security', 'antimalware',
                    'endpoint protection', '安全中心', '杀毒', '安全卫士', 'internet security', 'firewall',
                    'huorong', 'kaspersky', 'avast', 'bitdefender', 'eset\\', '360safe', '360tray', '360sd',
                    'safedog', 'qqpcmgr', 'malwarebytes', 'sophos', 'symantec', 'norton', 'mcafee',
                    'crowdstrike', 'sentinelone', 'trend micro', 'windowsapps\\microsoft.windows.'))):
        return 'system'
    return ''


class _Counters(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('faults', wt.DWORD)] + [
        (n, ct.c_size_t) for n in ('peak', 'working', 'max_paged', 'paged', 'max_nonpaged',
                                  'nonpaged', 'pagefile', 'max_pagefile', 'private')]


class _Io(ct.Structure):
    _fields_ = [(n, ct.c_uint64) for n in ('reads', 'writes', 'other_ops', 'read', 'write', 'other')]


class _ProcessEntry(ct.Structure):  # PROCESSENTRY32W
    _fields_ = [('size', wt.DWORD), ('usage', wt.DWORD), ('process', wt.DWORD), ('heap', ct.c_size_t),
                ('module', wt.DWORD), ('threads', wt.DWORD), ('parent', wt.DWORD), ('priority', wt.LONG),
                ('flags', wt.DWORD), ('name', wt.WCHAR * 260)]


class _ExitWatch:
    """One wait-only handle, so a delayed shutdown cannot be confused with a reused PID."""
    def __init__(self, api, handle):
        self.api = api
        self.handle = wt.HANDLE()
        if not api.duplicate(wt.HANDLE(-1), handle, wt.HANDLE(-1), ct.byref(self.handle), 0x100000, False, 0):
            self.handle = wt.HANDLE()

    def poll(self):
        if self.handle:
            return {0: True, 258: False}.get(self.api.wait(self.handle, 0))

    def close(self):
        if self.handle:
            self.api.close(self.handle)
            self.handle = wt.HANDLE()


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
        self.duplicate = _function(kernel, 'DuplicateHandle', flag, handle, handle, handle, ptr, uint, flag, uint)
        self.times = _function(kernel, 'GetProcessTimes', flag, handle, ptr, ptr, ptr, ptr)
        self.io = _function(kernel, 'GetProcessIoCounters', flag, handle, ptr)
        self.image = _function(kernel, 'QueryFullProcessImageNameW', flag, handle, uint, wt.LPWSTR, ptr)
        self.critical = _function(kernel, 'IsProcessCritical', flag, handle, ptr)
        self.information = _function(kernel, 'GetProcessInformation', flag, handle, ct.c_int, ptr, uint)
        self.handles = _function(kernel, 'GetProcessHandleCount', flag, handle, ptr)
        self.snapshot = _function(kernel, 'CreateToolhelp32Snapshot', handle, uint, uint)
        self.first = _function(kernel, 'Process32FirstW', flag, handle, ptr)
        self.next = _function(kernel, 'Process32NextW', flag, handle, ptr)
        self.drive_type = _function(kernel, 'GetDriveTypeW', uint, wt.LPCWSTR)
        self.wait = _function(kernel, 'WaitForSingleObject', uint, handle, uint)
        self.end_one = _function(kernel, 'TerminateProcess', flag, handle, uint)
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
        self.enabled = _function(user, 'IsWindowEnabled', flag, wt.HWND)
        self.popup = _function(user, 'GetLastActivePopup', wt.HWND, wt.HWND)
        self.parent = _function(user, 'GetWindow', wt.HWND, wt.HWND, uint)
        self.send_close = _function(user, 'PostMessageW', flag, wt.HWND, uint, wt.WPARAM, wt.LPARAM)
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
        return self._related(self.host)[0]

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
        # ProcessProtectionLevelInfo, PROTECTION_LEVEL_NONE. Fail closed on unavailable information.
        level = wt.DWORD()
        if not reason and (not self.information(handle, 7, ct.byref(level), ct.sizeof(level))
                           or level.value != 0xfffffffe):
            reason = 'system'
        if not reason and (paths.is_foreign_user() or elevated or critical.value or not foreground):
            reason = 'identity' if not foreground or paths.is_foreign_user() else 'system'
        created, exited, kernel, user = (ct.c_uint64() for _ in range(4))
        if not self.times(handle, ct.byref(created), ct.byref(exited), ct.byref(kernel), ct.byref(user)) or exited.value:
            raise OSError('Missing process times')
        io = _Io()
        if not self.io(handle, ct.byref(io)):
            reason = reason or 'identity'
        memory = self._memory(handle)
        gpu = self.metrics.by_pid.get(pid, 0.0) if self.metrics.gpu_at and time.monotonic() - self.metrics.gpu_at < 8 else None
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

    def _main_window(self, pid):
        """One top-level, enabled, closable window. Never dismiss dialogs on the user's behalf."""
        found = []

        @self.visit
        def visit(hwnd, _):
            if self.visible(hwnd) and self._pid(hwnd) == pid:
                found.append(hwnd)
            return True

        if not self.enum(visit, 0):
            return None, None, 'Windows 未能核对窗口'
        roots = [w for w in found if not self.style(w, -20) & 0x80]  # exclude tool windows
        n = len(roots)
        if any(not self.enabled(w) or self.parent(w, 4) for w in roots):  # GW_OWNER
            return None, n, '可能有保存提示或对话框，请切回应用处理。'
        if n != 1:
            return None, n, '有多个窗口，请在应用中逐个处理。' if n else '原窗口已离开桌面，可能仍在后台。'
        hwnd = roots[0]
        popup = self.popup(hwnd)
        if (not popup or popup != hwnd and self.visible(popup)
                or any(self.parent(other, 4) == hwnd for other in found if other != hwnd)):
            return None, n, '可能有保存提示或对话框，请切回应用处理。'
        thread = self.pid(hwnd, None)
        if not thread or not self.style(hwnd, -16) & 0x80000 or self.style(hwnd, -20) & 0x08000000:
            return None, n, '无法确定这是可关闭的主窗口，请在应用内操作。'
        return (hwnd, thread), n, ''

    def _related(self, pid):
        """One process-table copy per expanded detail, independent of the number of children."""
        cutoff = time.time_ns() // 100 + 116444736000000000  # Windows FILETIME
        table = self.snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if not table or table == wt.HANDLE(-1).value:
            raise OSError('Process table unavailable')
        try:
            entry = _ProcessEntry(size=ct.sizeof(_ProcessEntry))
            threads, by_parent = None, {}
            ok = self.first(table, ct.byref(entry))
            while ok:
                if entry.process == pid:
                    threads = entry.threads
                if entry.process > 4:
                    by_parent.setdefault(entry.parent, []).append(entry.process)
                ok = self.next(table, ct.byref(entry))
            if threads is None or ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise OSError('Incomplete process table')
            # Use the same table to protect all descendants of the PanXu host.
            # A recycled parent PID may over-protect, but can never grant access.
            family, pending = set(), [self.host]
            while pending:
                for child in by_parent.get(pending.pop(), ()):
                    if child not in family and child != self.host:
                        family.add(child)
                        pending.append(child)
            return family, threads, by_parent.get(pid, []), cutoff
        finally:
            self.close(table)

    def _details(self, handle, app, threads, children, cutoff):
        # The process object is held throughout. Child rows are read-only, not action targets.
        count = wt.DWORD()
        result = dict(handles=count.value if self.handles(handle, ct.byref(count)) else None,
                      started=max(0, app.born // 10_000_000 - 11644473600), children=[], omitted=0,
                      threads=threads, company='', description_file='', product='')
        if app.protected != 'identity' and self.drive_type(app.image[:3]) == 3:  # DRIVE_FIXED
            info = winapi.file_version_info(app.image)
            for key, field in [('company', 'CompanyName'), ('description_file', 'FileDescription'), ('product', 'ProductName')]:
                value = info.get(field, '')
                result[key] = ''.join(c for c in value[:120] if c.isprintable()).strip()
        # Bound the one-off work even for browsers with hundreds of subprocesses.
        seen = []
        for child in children[:64]:
            other = self.open(0x1000, False, child)
            if not other:
                continue
            try:
                owner, session, _ = self._owner(other)
                if session != self.session or not self.equal(ct.c_void_p.from_buffer(owner), ct.c_void_p.from_buffer(self.owner)):
                    continue
                # A former parent or a recycled child PID must not contribute a row.
                born, exited, kernel, user = (ct.c_uint64() for _ in range(4))
                if (not self.times(other, ct.byref(born), ct.byref(exited), ct.byref(kernel), ct.byref(user))
                        or exited.value or not app.born <= born.value <= cutoff):
                    continue
                path = ct.create_unicode_buffer(4096)
                if not self.image(other, 0, path, ct.byref(wt.DWORD(len(path)))):
                    continue
                name = ntpath.basename(path.value)
                if name and name.isprintable():
                    seen.append(dict(name=name[:128], pid=child, working=self._memory(other).working))
            except OSError:
                pass
            finally:
                self.close(other)
        seen.sort(key=lambda item: -item['working'])
        result.update(children=seen[:8], omitted=len(children) - min(8, len(seen)))
        return result

    def inspect_desktop(self, app, operation='', expected=None):
        """For actions, only the caller with the validated single-use ticket reaches this method."""
        if winapi.simulation() is not None or paths.is_foreign_user() or operation not in ('', 'close', 'force'):
            raise OSError('Invalid desktop request')
        if operation and (app.protected or not expected or
                          protected_image(app.pid, app.image, self.host, (), self.windows)):
            raise OSError('Protected process')
        # PROCESS_QUERY_LIMITED_INFORMATION, SYNCHRONIZE for exit checks. Terminate access
        # is exclusive to the independently confirmed second step, never a detail or a trim.
        rights = 0x1000 | (0x100000 if operation else 0) | (1 if operation == 'force' else 0)
        handle = self.open(rights, False, app.pid)
        if not handle:
            raise OSError('Unavailable instance')
        try:
            family, threads, children, cutoff = self._related(app.pid)
            current = self._inspect(handle, app.pid, app.minimized, family, self._pid(self.foreground()))
            if app.identity != current.identity:
                raise OSError('Changed instance')
            if not operation:
                details = self._details(handle, current, threads, children, cutoff)
                window, count, reason = self._main_window(app.pid)
                if current.protected:
                    reason = '当前权限或保护状态不允许操作。'
                return dict(details, window=window, windows=count, block=reason)
            if current.protected or current.foreground or app.pid == self.host or app.pid in family:
                raise OSError('Process protected')
            window, _, block = self._main_window(app.pid)
            if not window or window != expected or block or not window[1]:
                raise OSError('Changed window')
            if (self._pid(self.foreground()) != self.host or self.wait(handle, 0) != 258
                    or self._pid(window[0]) != app.pid or self.pid(window[0], None) != window[1]
                    or not self.visible(window[0]) or not self.enabled(window[0])):
                raise OSError('Changed focus or instance')
            if operation == 'close':
                accepted = self.send_close(window[0], 0x0010, 0, 0)  # WM_CLOSE, nonblocking
            else:
                accepted = self.end_one(handle, 1)
            if not accepted:
                raise OSError('Operation not accepted')
            exited = self.wait(handle, 250) == 0
            return dict(exited=exited, watch=None if exited else _ExitWatch(self, handle))
        finally:
            self.close(handle)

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
