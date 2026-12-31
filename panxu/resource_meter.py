"""A single native, non-activating meter. Also runs alone without .NET or WebView2."""
from __future__ import annotations

import ctypes as ct
import logging
import sys
import threading
from ctypes import wintypes as wt

from .meter_drawing import FULL, HEIGHT, SMALL, MeterDrawing
from .resource_metrics import _function

log = logging.getLogger(__name__)
OPEN = 0x8000 + 47
CLASS = 'PanXu.ResourceMeter'
TITLES = ('盘序 · 性能悬浮窗', '盘序 · 性能悬浮窗（演练）')


def layout(area, dpi, prefs):
    """Position is stored relative to available space, never over a taskbar or off-screen."""
    left, top, right, bottom = area
    ratio = max(0.75, min(5, dpi / 96))
    width, height = round((SMALL if prefs['compact'] else FULL) * ratio), round(HEIGHT * ratio)
    pad = round(14 * ratio)
    width, height = min(width, right - left), min(height, bottom - top)
    px, py = min(pad, (right - left - width) // 2), min(pad, (bottom - top - height) // 2)
    x = left + px + round((right - left - width - 2 * px) * prefs['x'] / 1000)
    y = top + py + round((bottom - top - height - 2 * py) * prefs['y'] / 1000)
    return x, y, width, height


def position(area, dpi, prefs, x, y):
    first = layout(area, dpi, {**prefs, 'x': 0, 'y': 0})
    last = layout(area, dpi, {**prefs, 'x': 1000, 'y': 1000})
    def clamp(value, low, high):
        return max(0, min(1000, round(1000 * (value - low) / max(1, high - low))))
    return {'x': clamp(x, first[0], last[0]), 'y': clamp(y, first[1], last[1])}


def activate_light(demo):
    """Ask a resident meter to show details. This message cannot initiate an action on a process."""
    if not hasattr(ct, 'WinDLL'):
        return False
    u = ct.WinDLL('user32')
    find = _function(u, 'FindWindowW', wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
    hwnd = find(CLASS + '.Light', TITLES[int(bool(demo))])
    if not hwnd:
        return False
    post = _function(u, 'PostMessageW', wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    return bool(post(hwnd, OPEN, 0, 0))


class _WindowClass(ct.Structure):
    _fields_ = [('style', wt.UINT), ('proc', ct.c_void_p), ('class_extra', ct.c_int), ('window_extra', ct.c_int),
                ('instance', wt.HINSTANCE), ('icon', wt.HICON), ('cursor', wt.HANDLE), ('brush', wt.HBRUSH),
                ('menu', wt.LPCWSTR), ('name', wt.LPCWSTR)]


class _Display(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('bounds', wt.RECT), ('work', wt.RECT), ('flags', wt.DWORD)]


def _rect(rect):
    return rect.left, rect.top, rect.right, rect.bottom


class NativeMeter:
    def __init__(self, monitor, *, demo, on_open=None):
        self.monitor, self.demo, self.on_open = monitor, demo, on_open
        self.light = on_open is None
        self._name = CLASS + ('.Light' if self.light else '')
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = self.hwnd = None
        self.error = self.open_detail = self.showing = False
        self.trend = []
        self.drag = self.last_layout = self.last_seq = None
        self.dragged = False
        self.displays = []

    def start(self):
        if not self._thread:
            self._thread = threading.Thread(target=self.run, name='PanXu-Meter', daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self.hwnd:
            self.post(self.hwnd, 0x10, 0, 0)

    def join(self):
        self.stop()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def _bind(self):
        u = self.u = ct.WinDLL('user32', use_last_error=True)
        h, i, p, s, b = wt.HANDLE, ct.c_int, ct.c_void_p, wt.LPCWSTR, wt.BOOL
        v, w, l = wt.UINT, wt.WPARAM, wt.LPARAM
        self.instance = _function(ct.WinDLL('kernel32'), 'GetModuleHandleW', h, s)(None)
        self.context = _function(u, 'SetThreadDpiAwarenessContext', h, h) if hasattr(u, 'SetThreadDpiAwarenessContext') else None
        self.cursor = _function(u, 'LoadCursorW', h, h, p)
        self.register = _function(u, 'RegisterClassW', wt.ATOM, p)
        self.unregister = _function(u, 'UnregisterClassW', b, s, h)
        self.create = _function(u, 'CreateWindowExW', h, v, s, s, v, i, i, i, i, h, h, h, p)
        self.destroy = _function(u, 'DestroyWindow', b, h)
        self.default = _function(u, 'DefWindowProcW', ct.c_ssize_t, h, v, w, l)
        self.get = _function(u, 'GetMessageW', i, p, h, v, v)
        self.dispatch = _function(u, 'DispatchMessageW', ct.c_ssize_t, p)
        self.post = _function(u, 'PostMessageW', b, h, v, w, l)
        self.set_timer = _function(u, 'SetTimer', ct.c_size_t, h, ct.c_size_t, v, p)
        self.move = _function(u, 'SetWindowPos', b, h, h, i, i, i, i, v)
        self.show = _function(u, 'ShowWindow', b, h, i)
        self.invalidate = _function(u, 'InvalidateRect', b, h, p, b)
        self.rect = _function(u, 'GetWindowRect', b, h, p)
        self.mouse = _function(u, 'GetCursorPos', b, p)
        self.capture = _function(u, 'SetCapture', h, h)
        self.release = _function(u, 'ReleaseCapture', b)
        self.enum = _function(u, 'EnumDisplayMonitors', b, h, p, p, l)
        self.display = _function(u, 'GetMonitorInfoW', b, h, p)
        self.dpi = _function(ct.WinDLL('shcore'), 'GetDpiForMonitor', ct.c_long, h, i, p, p)
        self.active = _function(u, 'GetForegroundWindow', h)
        self.focus = _function(u, 'SetForegroundWindow', b, h)
        self.klass = _function(u, 'GetClassNameW', i, h, wt.LPWSTR, i)
        self.mkmenu = _function(u, 'CreatePopupMenu', h)
        self.addmenu = _function(u, 'AppendMenuW', b, h, v, ct.c_size_t, s)
        self.track = _function(u, 'TrackPopupMenu', v, h, v, i, i, i, h, p)
        self.rmmenu = _function(u, 'DestroyMenu', b, h)
        self.drawing = MeterDrawing(u)
        self.proc = ct.WINFUNCTYPE(ct.c_ssize_t, h, v, w, l)(self._event)

    def _screens(self):
        result = []
        @ct.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ct.c_void_p, wt.LPARAM)
        def visit(handle, *_):
            d = _Display(ct.sizeof(_Display))
            x, y = wt.UINT(), wt.UINT()
            if self.display(handle, ct.byref(d)):
                self.dpi(handle, 0, ct.byref(x), ct.byref(y))
                result.append((bool(d.flags & 1), _rect(d.bounds), _rect(d.work), x.value or 96))
            return True
        if self.enum(None, None, visit, 0) and result:
            self.displays = sorted(result, key=lambda r: (not r[0], r[1]))
        if not self.displays:
            raise OSError('No display')

    def _place(self, prefs):
        index = prefs['screen']
        _, self.bounds, area, dpi = self.displays[index if 0 <= index < len(self.displays) else 0]
        x, y, w, h = layout(area, dpi, prefs)
        self.width, self.height, self.compact = w, h, prefs['compact']
        if not self.move(self.hwnd, -1, x, y, w, h, 0x0010):  # HWND_TOPMOST, SWP_NOACTIVATE
            raise OSError('Could not place meter')
        self.drawing.shape(self.hwnd, w, h)
        self.last_seq = -1

    def _fullscreen(self):
        target = self.active()
        if not target or target == self.hwnd:
            return False
        rect = wt.RECT()
        if not self.rect(target, ct.byref(rect)):
            return False
        left, top, right, bottom = self.bounds
        if rect.left > left or rect.top > top or rect.right < right or rect.bottom < bottom:
            return False
        name = ct.create_unicode_buffer(128)
        self.klass(target, name, 128)
        return name.value not in ('Progman', 'WorkerW', 'Shell_TrayWnd')

    def _update(self):
        prefs = self.monitor.prefs
        if self._stop.is_set() or not (self.light or prefs['widget']):
            self.destroy(self.hwnd)
            return
        key = tuple(prefs[k] for k in ('screen', 'x', 'y', 'compact'))
        if not self.drag and self.last_layout != key:
            self._screens()
            self._place(prefs)
            self.last_layout = key
        visible = self.drag is not None or not prefs['fullscreen'] or not self._fullscreen()
        if visible != self.showing:
            self.show(self.hwnd, 4 if visible else 0)  # SW_SHOWNOACTIVATE
            self.showing = visible
        data = self.monitor.meter()
        seq = data['seq'] if data else None
        if visible and self.last_seq != seq:
            self.last_seq = seq
            self.invalidate(self.hwnd, None, False)

    def _pointer(self):
        point = wt.POINT()
        if not self.mouse(ct.byref(point)):
            return None
        return point.x, point.y

    def _drag_move(self, finish):
        start_x, start_y, origin_x, origin_y = self.drag
        point = self._pointer()
        if point:
            x, y = point
            if max(abs(x - start_x), abs(y - start_y)) > 4:
                self.dragged = True
            if self.dragged:
                tx, ty = origin_x + x - start_x, origin_y + y - start_y
                if not finish:
                    self.move(self.hwnd, None, tx, ty, 0, 0, 0x0015)
                else:
                    for index, (_, bounds, work, dpi) in enumerate(self.displays):
                        if bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]:
                            self.monitor.configure(dict(screen=index, **position(work, dpi, self.monitor.prefs, tx, ty)))
                            break
        if finish:
            self.drag = None
            self.release()
            self.last_layout = None
            if point and not self.dragged:
                self._open()
            elif self.hwnd:
                self._update()

    def _open(self):
        if self.light:
            self.open_detail = True
            self.trend = self.monitor.trend()
            self.destroy(self.hwnd)
        else:
            self.on_open()

    def _menu(self):
        point, menu = self._pointer(), self.mkmenu()
        if not menu:
            return
        prefs = self.monitor.prefs
        try:
            if not point:
                return
            self.addmenu(menu, 0, 1, '打开性能监控')
            self.addmenu(menu, 8 if prefs['compact'] else 0, 2, '仅显示内存')
            self.addmenu(menu, 8 if prefs['fullscreen'] else 0, 3, '全屏时隐藏')
            self.addmenu(menu, 0, 4, '回到主屏右下角')
            self.addmenu(menu, 0x800, 0, None)
            self.addmenu(menu, 0, 5, '退出盘序' if self.light else '关闭悬浮窗')
            self.focus(self.hwnd)
            choice = self.track(menu, 0x102, *point, 0, self.hwnd, None)
            self.post(self.hwnd, 0, 0, 0)
        finally:
            self.rmmenu(menu)
        if choice == 1:
            self._open()
        elif choice in (2, 3):
            key = 'compact' if choice == 2 else 'fullscreen'
            self.monitor.configure({key: not prefs[key]})
        elif choice == 4:
            self.monitor.configure({'screen': -1, 'x': 1000, 'y': 1000})
        elif choice == 5:
            if not self.light:
                self.monitor.configure({'widget': False})
            self.destroy(self.hwnd)

    def _event(self, hwnd, msg, w, l):
        try:
            if msg == 2:  # WM_DESTROY, one message loop per meter
                self.hwnd = None
                return 0
            if not self.hwnd:
                return self.default(hwnd, msg, w, l)
            if msg == 0x113:
                self._update()
            elif msg == 0x0f:
                self.drawing.paint(hwnd, self.width, self.height, self.compact, self.monitor.meter(), self.demo)
            elif msg == 0x14:
                return 1  # erase handled by the offscreen buffer
            elif msg in (0x7e, 0x1a, 0x2e0):
                self.last_layout = None
            elif msg == 0x201:
                point, rect = self._pointer(), wt.RECT()
                if point and self.rect(hwnd, ct.byref(rect)):
                    self.drag, self.dragged = (*point, rect.left, rect.top), False
                    self.capture(hwnd)
            elif msg in (0x200, 0x202) and self.drag:
                self._drag_move(msg == 0x202)
            elif msg == 0x215:
                self.drag = self.last_layout = None
            elif msg == 0x205:
                self._menu()
            elif msg == OPEN and self.light:
                self._open()
            else:
                return self.default(hwnd, msg, w, l)
        except Exception:
            self.error = True
            self._stop.set()
            self.post(hwnd, 0x10, 0, 0)
            log.exception('Could not update native performance meter')
        return 0

    def run(self):
        registered, context = False, None
        try:
            self._bind()
            context = self.context(-4) if self.context else None  # Per-monitor v2, this UI thread only
            cls = _WindowClass(0, ct.cast(self.proc, ct.c_void_p), 0, 0, self.instance, None,
                               self.cursor(None, 32649), None, None, self._name)
            registered = self.register(ct.byref(cls))
            if not registered:
                raise ct.WinError(ct.get_last_error())
            self.hwnd = self.create(0x08000088, self._name, TITLES[int(self.demo)], 0x80000000,
                                    0, 0, 1, 1, None, None, self.instance, None)
            if not self.hwnd or not self.set_timer(self.hwnd, 1, 500, None):
                raise ct.WinError(ct.get_last_error())
            self._update()
            if self.hwnd:
                self.monitor.set_widget(True)
                self._ready.set()
            msg = wt.MSG()
            while self.hwnd and self.get(ct.byref(msg), None, 0, 0) > 0:
                self.dispatch(ct.byref(msg))
        except Exception:
            self.error = True
            log.exception('Native performance meter unavailable')
        finally:
            self.monitor.set_widget(False)
            if self.hwnd:
                self.destroy(self.hwnd)
            if registered:
                self.unregister(self._name, self.instance)
            if context:
                self.context(context)
            self._ready.set()
        return self.open_detail or self.error


class MeterController:
    """Only desktop windows attach a meter. Browser demos and unit tests stay windowless."""
    def __init__(self, monitor, controls, demo):
        self.monitor, self.controls, self.demo = monitor, controls, demo
        self.meter = None
        self._lock = threading.Lock()
        self.enabled = False
        self.navigation = 0

    def attach(self):
        self.enabled = sys.platform == 'win32'
        self.sync()

    def show_details(self):
        self.navigation += 1
        try:
            self.controls.show()
        except Exception:
            log.warning('Unable to restore the main window')

    def sync(self):
        with self._lock:
            if self.enabled and self.monitor.prefs['widget']:
                if self.meter and self.meter._thread.is_alive() and not self.meter._stop.is_set():
                    return
                if self.meter:
                    self.meter.join()
                self.meter = NativeMeter(self.monitor, demo=self.demo, on_open=self.show_details)
                self.meter.start()
            elif self.meter:
                self.meter.join()
                self.meter = None

    def state(self):
        return {'available': self.enabled, 'error': bool(self.meter and self.meter.error),
                'background': self.controls.background(), 'open': self.navigation, 'prefs': self.monitor.prefs}

    def close(self):
        self.enabled = False
        self.sync()
        self.monitor.stop()
