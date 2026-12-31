"""Windows notification icon for the resident meter, without loading WinForms."""
from __future__ import annotations

import ctypes as ct
import os
import sys
from ctypes import wintypes as wt

from .resource_metrics import _function

TRAY_MESSAGE = 0x8000 + 49


class _Icon(ct.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('hWnd', wt.HWND), ('uID', wt.UINT), ('uFlags', wt.UINT),
                ('callback', wt.UINT), ('icon', wt.HICON), ('tip', wt.WCHAR * 128),
                ('state', wt.DWORD), ('mask', wt.DWORD), ('info', wt.WCHAR * 256), ('version', wt.UINT),
                ('title', wt.WCHAR * 64), ('infoFlags', wt.DWORD), ('guid', wt.DWORD * 4), ('balloon', wt.HICON)]


def brand_icon(user, size):
    """Only the executable itself or the bundled source icon. Caller owns the HICON."""
    path = sys.executable if getattr(sys, 'frozen', False) else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets', 'panxu.ico')
    extract = _function(user, 'PrivateExtractIconsW', wt.UINT, wt.LPCWSTR, ct.c_int, ct.c_int, ct.c_int,
                        ct.POINTER(wt.HICON), ct.POINTER(wt.UINT), wt.UINT, wt.UINT)
    icon = wt.HICON()
    return icon.value if extract(path, 0, size, size, ct.byref(icon), None, 1, 0) == 1 else None


class NativeTray:
    """One ID per hidden, top-level message owner. Explorer can restart independently."""
    def __init__(self, user, owner, demo, slot=1):
        self.notify = _function(ct.WinDLL('shell32'), 'Shell_NotifyIconW', wt.BOOL, wt.DWORD, ct.POINTER(_Icon))
        self.release = _function(user, 'DestroyIcon', wt.BOOL, wt.HICON)
        self.created = _function(user, 'RegisterWindowMessageW', wt.UINT, wt.LPCWSTR)('TaskbarCreated')
        self.item = _Icon(cbSize=ct.sizeof(_Icon), hWnd=owner, uID=slot, uFlags=0x87, callback=TRAY_MESSAGE,
                          icon=brand_icon(user, 32), version=4)
        self.name = '盘序（演练环境）' if demo else '盘序'
        self.item.tip = self.name + ' · 单击打开，右键设置或退出'
        self.brand = self.item.icon
        self.modern = False
        self.appearance = None

    def add(self):
        if not self.item.icon or not self.notify(0, ct.byref(self.item)):  # NIM_ADD
            raise OSError('Windows notification area unavailable')
        self.modern = bool(self.notify(4, ct.byref(self.item)))  # NIM_SETVERSION

    def describe(self, status, graphic=None):
        # Avoid an Explorer IPC call when neither the rounded value nor tip changed.
        limit = 124 - len(self.name)
        if len(status) > limit:
            status = status[:limit - 2].rsplit(' · ', 1)[0] + '…'
        tip = self.name + ' · ' + status
        if len(tip) <= 107:
            tip += '\n单击打开，右键设置或退出'
        previous = self.item.icon
        self.item.icon = graphic or self.brand
        if tip != self.item.tip or self.item.icon != previous:
            self.item.tip = tip
            try:
                if not self.notify(1, ct.byref(self.item)):
                    self.add()
            finally:
                if previous and previous != self.brand and previous != self.item.icon:
                    self.release(previous)

    def reading(self, prefs, data, tip, drawing):
        from .meter_styles import scene
        # Keep the HICON when only the more precise tooltip changed.
        appearance = prefs['palette'], scene(prefs, data)
        if appearance != self.appearance:
            graphic = drawing.number_icon(prefs, data)
            self.appearance = appearance if graphic else None
        else:
            graphic = self.item.icon
        self.describe(tip, graphic)

    def reset(self, status):
        self.appearance = None
        self.describe(status)

    def action(self, code):
        code &= 0xffff
        if code in ((0x400, 0x401) if self.modern else (0x202,)):  # NIN_SELECT, NIN_KEYSELECT
            return 'open'
        if code == (0x7b if self.modern else 0x205):  # WM_CONTEXTMENU
            return 'menu'
        return ''

    def close(self):
        if self.item.icon:
            self.notify(2, ct.byref(self.item))
            self.release(self.item.icon)
            if self.brand and self.brand != self.item.icon:
                self.release(self.brand)
            self.item.icon = None
