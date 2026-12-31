"""Double-buffered Win32 drawing for the small, always-on-top meter. No WebView or image cache."""
from __future__ import annotations

import ctypes as ct
import math
from ctypes import wintypes as wt

from .resource_metrics import _function

HEIGHT = 56
FULL = 216
SMALL = 104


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

    def shape(self, hwnd, width, height):
        r = round(height * 0.58)
        region = self.rounded(0, 0, width + 1, height + 1, r, r)
        if region and not self.region(hwnd, region, True):
            self.free(region)  # Windows owns it on success

    def paint(self, hwnd, width, height, compact, data, demo):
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
            self._draw(buffer, width * 2, height * 2, compact, data or {}, demo)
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

    def _draw(self, dc, width, height, compact, data, demo):
        def scale(n):
            return round(n * height / HEIGHT)

        def stroke(color, thickness, points):
            pts = (wt.POINT * len(points))(*(wt.POINT(scale(x), scale(y)) for x, y in points))
            pen = self.pen(0, scale(thickness), rgb(color))
            previous = self.select(dc, pen)
            try:
                self.line(dc, pts, len(pts))
            finally:
                self.select(dc, previous)
                self.free(pen)

        def label(value, x, y, size, color, face, weight):
            font = self.font(-scale(size), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, face)
            previous = self.select(dc, font)
            try:
                box = wt.RECT(scale(x), scale(y), scale(x + 53), height)
                self.set_color(dc, rgb(color))
                self.text(dc, value, -1, ct.byref(box), 0x20 | 0x800)  # SINGLELINE | NOPREFIX
            finally:
                self.select(dc, previous)
                self.free(font)

        bg = self.brush(rgb('17253C'))
        try:
            self.fill(dc, ct.byref(wt.RECT(0, 0, width, height)), bg)
        finally:
            self.free(bg)
        self.set_bg(dc, 1)
        warn = data.get('level') in ('low', 'commit')
        accent = 'FFC277' if warn else '5FE0C5'

        def arc(amount, color):
            points = [(28 + 16 * math.sin(math.tau * t / 100), 28 - 16 * math.cos(math.tau * t / 100))
                      for t in range(round(amount) + 1)]
            if len(points) > 1:
                stroke(color, 3.5, points)

        arc(100, '394B68')
        arc(data.get('ram', 0), accent)
        stroke(accent, 1.7, [(20, 28), (24, 28), (27, 22), (30, 34), (33, 28), (36, 28)])
        items = [('ram', '演练' if demo else '内存', 54)]
        if not compact:
            items += [('cpu', 'CPU', 110), ('gpu', 'GPU', 166)]
            for x in (99, 155):
                stroke('35465E', 1, [(x, 15), (x, 41)])
        for key, title, x in items:
            label(title, x, 8, 12, 'B6C8E3', 'Microsoft YaHei UI', 500)
            v = data.get(key)
            label(f'{round(v)}%' if v is not None else '—', x - 1, 23, 17, accent if key == 'ram' else 'F5F9FF',
                  'Segoe UI', 600)
