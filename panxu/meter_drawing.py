"""Double-buffered Win32 drawing for the small, always-on-top meter. No WebView or image cache."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt

from .meter_styles import PALETTES, dimensions, scene
from .native_tray import brand_icon
from .resource_metrics import _function


def rgb(value):
    return int.from_bytes(bytes.fromhex(value), 'little')


class _Paint(ct.Structure):
    _fields_ = [('dc', wt.HDC), ('erase', wt.BOOL), ('rect', wt.RECT), ('restore', wt.BOOL),
                ('update', wt.BOOL), ('reserved', wt.BYTE * 32)]


class MeterDrawing:
    def __init__(self, user):
        g = ct.WinDLL('gdi32')
        h, i, u, p = wt.HANDLE, ct.c_int, wt.DWORD, ct.c_void_p
        self.begin = _function(user, 'BeginPaint', h, h, p)
        self.end = _function(user, 'EndPaint', i, h, p)
        self.buffer = _function(g, 'CreateCompatibleDC', h, h)
        self.bitmap = _function(g, 'CreateCompatibleBitmap', h, h, i, i)
        self.free = _function(g, 'DeleteObject', i, h)
        self.end_buffer = _function(g, 'DeleteDC', i, h)
        self.select = _function(g, 'SelectObject', h, h, h)
        self.fill = _function(user, 'FillRect', i, h, p, h)
        self.fill_region = _function(g, 'FillRgn', i, h, h, h)
        self.brush = _function(g, 'CreateSolidBrush', h, u)
        self.pen = _function(g, 'CreatePen', h, i, i, u)
        self.line = _function(g, 'Polyline', i, h, p, i)
        self.set_bg = _function(g, 'SetBkMode', i, h, i)
        self.set_color = _function(g, 'SetTextColor', u, h, u)
        self.text = _function(user, 'DrawTextW', i, h, wt.LPCWSTR, i, p, u)
        self.font = _function(g, 'CreateFontW', h, i, i, i, i, i, u, u, u, u, u, u, u, u, wt.LPCWSTR)
        self.mode = _function(g, 'SetStretchBltMode', i, h, i)
        self.origin = _function(g, 'SetBrushOrgEx', i, h, i, i, p)
        self.blit = _function(g, 'StretchBlt', i, h, i, i, i, i, h, i, i, i, i, u)
        self.rounded = _function(g, 'CreateRoundRectRgn', h, i, i, i, i, i, i)
        self.region = _function(user, 'SetWindowRgn', i, h, h, i)

        self.draw_icon = _function(user, 'DrawIconEx', i, h, i, i, h, i, i, u, h, u)
        self.release = _function(user, 'DestroyIcon', i, h)
        self.brand = brand_icon(user, 64)
        self.screen = _function(user, 'GetDC', h, h)
        self.release_screen = _function(user, 'ReleaseDC', i, h, h)
        self.create_mask = _function(g, 'CreateBitmap', h, i, i, u, u, p)
        self.create_icon = _function(user, 'CreateIconIndirect', h, p)

    def close(self):
        if self.brand:
            self.release(self.brand)
            self.brand = None

    def number_icon(self, prefs, data):
        """A real HICON for the notification area. The caller owns the returned handle."""
        class Info(ct.Structure):
            _fields_ = [('icon', wt.BOOL), ('x', wt.DWORD), ('y', wt.DWORD),
                        ('mask', wt.HBITMAP), ('color', wt.HBITMAP)]
        screen = self.screen(None)
        if not screen:
            return None
        dc = mask = color = old = None
        try:
            dc = self.buffer(screen)
            mask = self.create_mask(32, 32, 1, 1, ct.create_string_buffer(128))
            color = self.bitmap(screen, 32, 32)
            if not dc or not mask or not color:
                return None
            old = self.select(dc, color)
            self._draw(dc, 32, 32, prefs, data or {}, False)
            self.select(dc, old)
            old = None
            return self.create_icon(ct.byref(Info(True, 0, 0, mask, color)))
        finally:
            if old:
                self.select(dc, old)
            if color:
                self.free(color)
            if mask:
                self.free(mask)
            if dc:
                self.end_buffer(dc)
            self.release_screen(None, screen)

    def shape(self, hwnd, width, height, prefs):
        _, base, radius = dimensions(prefs)
        r = round(2 * radius * height / base)
        region = self.rounded(0, 0, width + 1, height + 1, r, r)
        if region and not self.region(hwnd, region, True):
            self.free(region)  # Windows owns it on success

    def paint(self, hwnd, width, height, prefs, data, demo):
        paint = _Paint()
        dc = self.begin(hwnd, ct.byref(paint))
        if not dc:
            return
        buffer, bitmap, previous = None, None, None
        try:
            buffer = self.buffer(dc)
            bitmap = self.bitmap(dc, width * 2, height * 2)
            if not buffer or not bitmap:
                return
            previous = self.select(buffer, bitmap)
            self._draw(buffer, width * 2, height * 2, prefs, data or {}, demo)
            self.mode(dc, 4)  # HALFTONE
            self.origin(dc, 0, 0, None)
            self.blit(dc, 0, 0, width, height, buffer, 0, 0, width * 2, height * 2, 0x00CC0020)
        finally:
            if previous:
                self.select(buffer, previous)
            if bitmap:
                self.free(bitmap)
            if buffer:
                self.end_buffer(buffer)
            self.end(hwnd, ct.byref(paint))

    def _draw(self, dc, width, height, prefs, data, demo):
        w, h, radius = dimensions(prefs)
        colors = dict(zip(('bg', 'edge', 'ink', 'sub', 'track', 'accent', 'other', 'watch', 'danger'),
                          PALETTES[prefs['palette']][1:]))
        def scale(n):
            return round(n * height / h)

        def stroke(color, thickness, points):
            pts = (wt.POINT * len(points))(*(wt.POINT(scale(x), scale(y)) for x, y in points))
            pen = self.pen(0, max(1, scale(thickness)), rgb(colors[color]))
            previous = self.select(dc, pen)
            try:
                self.line(dc, pts, len(pts))
            finally:
                self.select(dc, previous)
                self.free(pen)

        def label(value, x, y, size, color, bold, align):
            face = 'Segoe UI' if value.isascii() else 'Microsoft YaHei UI'
            font = self.font(-scale(size), 0, 0, 0, 600 if bold else 400, 0, 0, 0, 1, 0, 0, 4, 0, face)
            previous = self.select(dc, font)
            try:
                left = 0 if align == 'right' else x - w if align == 'middle' else x
                right = w if align == 'left' else x + w if align == 'middle' else x
                box = wt.RECT(scale(left), scale(y - size), scale(right), scale(y + size))
                self.set_color(dc, rgb(colors[color]))
                flags = 0x824 | {'middle': 1, 'right': 2, 'left': 0}[align]  # SINGLELINE, VCENTER, NOPREFIX
                self.text(dc, value, -1, ct.byref(box), flags)
            finally:
                self.select(dc, previous)
                self.free(font)

        for color, inset in [('edge', 0), ('bg', max(2, scale(1)))]:
            brush = self.brush(rgb(colors[color]))
            try:
                if inset:
                    r = max(2, 2 * (scale(radius) - inset))
                    region = self.rounded(inset, inset, width - inset + 1, height - inset + 1, r, r)
                    if region:
                        self.fill_region(dc, region, brush)
                        self.free(region)
                else:
                    self.fill(dc, ct.byref(wt.RECT(0, 0, width, height)), brush)
            finally:
                self.free(brush)
        self.set_bg(dc, 1)
        for kind, *args in scene(prefs, data, demo):
            if kind == 'text':
                label(*args)
            elif kind == 'line':
                stroke(*args)
            elif kind == 'brand':
                x, y, n = args
                if not self.brand or not self.draw_icon(dc, scale(x), scale(y), self.brand, scale(n), scale(n), 0, None, 3):
                    label('P', x + n / 2, y + n / 2, n * .82, 'accent', True, 'middle')
