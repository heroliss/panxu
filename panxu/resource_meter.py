"""A single native, non-activating meter. Also runs alone without .NET or WebView2."""
from __future__ import annotations

import ctypes as ct
import logging
import sys
import threading
from ctypes import wintypes as wt

from .meter_drawing import MeterDrawing
from .meter_styles import FIELDS, PALETTES, SIDES, STYLES, dimensions, formatted, summary, tray_slots
from .native_tray import NativeTray, TRAY_MESSAGE
from .resource_metrics import _function

log = logging.getLogger(__name__)
OPEN = 0x8000 + 47
REFRESH = 0x8000 + 48
CLASS = 'PanXu.ResourceMeter'
TITLES = ('盘序 · 性能悬浮窗', '盘序 · 性能悬浮窗（演练）')


def layout(area, dpi, prefs):
    """Position is stored relative to available space, never over a taskbar or off-screen."""
    left, top, right, bottom = area
    ratio = max(0.75, min(5, dpi / 96))
    base_w, base_h, _ = dimensions(prefs)
    ratio = min(ratio * prefs['scale'] / 100, (right - left) / base_w, (bottom - top) / base_h)
    width, height = max(1, round(base_w * ratio)), max(1, round(base_h * ratio))
    pad = 0 if prefs['style'] == 'edge' else round(14 * ratio)
    width, height = min(width, right - left), min(height, bottom - top)
    px, py = min(pad, (right - left - width) // 2), min(pad, (bottom - top - height) // 2)
    x = left + px + round((right - left - width - 2 * px) * prefs['x'] / 1000)
    y = top + py + round((bottom - top - height - 2 * py) * prefs['y'] / 1000)
    if prefs['style'] == 'edge':
        side = prefs['side']
        x = left if side == 'left' else right - width if side == 'right' else x
        y = top if side == 'top' else bottom - height if side == 'bottom' else y
    return x, y, width, height


def position(area, dpi, prefs, x, y):
    first = layout(area, dpi, {**prefs, 'x': 0, 'y': 0})
    last = layout(area, dpi, {**prefs, 'x': 1000, 'y': 1000})
    def clamp(value, low, high):
        return max(0, min(1000, round(1000 * (value - low) / max(1, high - low))))
    return {'x': clamp(x, first[0], last[0]) if first[0] != last[0] else prefs['x'],
            'y': clamp(y, first[1], last[1]) if first[1] != last[1] else prefs['y']}


def drop_position(area, dpi, prefs, x, y, pointer):
    if prefs['style'] != 'edge':
        return position(area, dpi, prefs, x, y)
    left, top, right, bottom = area
    px, py = pointer
    distances = {'top': py - top, 'bottom': bottom - py, 'left': px - left, 'right': right - px}
    side = min(distances, key=distances.get)
    after = dict(prefs, side=side)
    _, _, w, h = layout(area, dpi, after)
    if side != prefs['side']:
        x, y = px - w // 2, py - h // 2
    return dict(position(area, dpi, after, x, y), side=side)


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
    def __init__(self, monitor, *, demo, on_open=None, on_command=None):
        self.monitor, self.demo, self.on_open = monitor, demo, on_open
        self.light = on_open is None
        self.tray = self.drawing = None
        self._extra = []
        self.on_command, self.target = on_command, 'home'
        self._sampling = self._menu_open = False
        self._tip_at = self._icon_key = None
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
        self.kill_timer = _function(u, 'KillTimer', b, h, ct.c_size_t)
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
        self.width, self.height = w, h
        if not self.move(self.hwnd, -1, x, y, w, h, 0x0010):  # HWND_TOPMOST, SWP_NOACTIVATE
            raise OSError('Could not place meter')
        self.drawing.shape(self.hwnd, w, h, prefs)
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

    def _new_icon(self, slot):
        icon = NativeTray(self.u, self.hwnd, self.demo, slot)
        try:
            icon.add()
            return icon
        except Exception:
            icon.close()
            raise

    def _tray(self, count):
        while self._extra and len(self._extra) + 1 > count:
            self._extra.pop().close()
        if count:
            if not self.tray:
                self.tray = self._new_icon(1)
            while len(self._extra) + 1 < count:
                self._extra.append(self._new_icon(len(self._extra) + 2))
        elif self.tray:
            self.tray.close()
            self.tray = None
            self._icon_key = self._tip_at = None

    def refresh(self):
        if self.hwnd and not self._stop.is_set():
            self.post(self.hwnd, REFRESH, 0, 0)

    def _update(self):
        prefs = self.monitor.prefs
        if self._stop.is_set() or not (self.light or prefs['widget']):
            self.destroy(self.hwnd)
            return
        numeric = prefs['style'] == 'tray' and prefs['widget']
        slots = list(tray_slots(prefs)) if numeric else []
        self._tray(len(slots) or int(self.light))
        if self._sampling != prefs['widget']:
            self._sampling = prefs['widget']
            self.monitor.set_widget(self._sampling)
            if self._sampling:
                if not self.set_timer(self.hwnd, 1, 500, None):
                    raise OSError('Could not start meter')
            else:
                self.kill_timer(self.hwnd, 1)
        if not prefs['widget'] or numeric:
            if self.showing:
                self.show(self.hwnd, 0)
            self.showing = False
            self.last_layout = self._tip_at = None
            if numeric:
                data = self.monitor.meter() or {}
                tip = summary(prefs['metrics'], data)
                key = (prefs['palette'], prefs['metrics'], len(slots), data.get('seq'))
                if self._icon_key != key:
                    for icon, slot in zip([self.tray, *self._extra], slots):
                        field = slot['metrics'][0]
                        label = FIELDS[field][0] + ' ' + formatted(data, field)
                        icon.reading(slot, data, tip if slot['slot'] == 1 else label, self.drawing)
                    self._icon_key = key
            elif self.tray and self._icon_key != 'off':
                self.tray.reset('桌面监控已隐藏')
                self._icon_key = 'off'
            return
        if self._icon_key:
            self._icon_key = None
            if self.tray:
                self.tray.reset('等待读数')
        key = tuple(prefs[k] for k in ('screen', 'x', 'y', 'scale', 'palette', 'style', 'metrics', 'side'))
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
        if self.tray and data and (self._tip_at is None or data['at'] - self._tip_at >= 10):
            self._tip_at = data['at']
            self.tray.describe(summary(prefs['metrics'], data))
        if self.tray and not data and self._tip_at is not None:
            self.tray.describe('等待读数')
            self._tip_at = None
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
            if self.dragged and not self.monitor.prefs['locked']:
                tx, ty = origin_x + x - start_x, origin_y + y - start_y
                if not finish:
                    self.move(self.hwnd, None, tx, ty, 0, 0, 0x0015)
                else:
                    for index, (_, bounds, work, dpi) in enumerate(self.displays):
                        if bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]:
                            self.monitor.configure(dict(screen=index, **drop_position(work, dpi, self.monitor.prefs, tx, ty, point)))
                            break
        if finish:
            self.drag = None
            self.release()
            self.last_layout = None
            if point and not self.dragged:
                self._open()
            elif self.hwnd:
                self._update()

    def _open(self, target='resources'):
        if self.light:
            self.target = target
            self.open_detail = True
            self.trend = self.monitor.trend()
            self.destroy(self.hwnd)
        elif target == 'resources':
            self.on_open()
        elif self.on_command:
            self.on_command(target)

    def _submenu(self, menu, title, items, selected, offset):
        sub = self.mkmenu()
        if not sub:
            return
        if not self.addmenu(menu, 0x10, sub, title):
            self.rmmenu(sub)
            return
        for i, (key, value) in enumerate(items.items()):
            enabled = key in selected if isinstance(selected, list) else key == selected
            flags = 8 if enabled else 0
            if enabled and isinstance(selected, list) and len(selected) == 1:
                flags |= 1
            self.addmenu(sub, flags, offset + i, value[0] if isinstance(value, tuple) else value)

    def _menu(self):
        if self._menu_open:
            return
        point, menu = self._pointer(), self.mkmenu()
        if not menu:
            return
        prefs = self.monitor.prefs
        self._menu_open = True
        try:
            if not point:
                return
            self.addmenu(menu, 0, 8, '打开盘序（演练）' if self.demo else '打开盘序')
            self.addmenu(menu, 0, 1, '查看性能与应用')
            self.addmenu(menu, 0, 9, '解读当前负载…')
            self.addmenu(menu, 0x800, 0, None)
            self._submenu(menu, '显示方式', STYLES, prefs['style'], 20)
            sample = self.monitor.meter() or {}
            fields = {k: v[0] + ('   ' + formatted(sample, k) if k in prefs['metrics'] else '')
                      for k, v in FIELDS.items()}
            self._submenu(menu, '选择指标', fields, prefs['metrics'], 60)
            if prefs['style'] == 'edge':
                self._submenu(menu, '停靠边缘', SIDES, prefs['side'], 80)
            if prefs['style'] == 'tray':
                self._submenu(menu, '任务栏图标', {n: f'最多 {n} 个' for n in range(1, 5)}, prefs['tray_count'], 90)
            self._submenu(menu, '配色', PALETTES, prefs['palette'], 40)
            if prefs['style'] != 'tray':
                self.addmenu(menu, 8 if prefs['locked'] else 0, 2, '锁定位置')
                self.addmenu(menu, 8 if prefs['fullscreen'] else 0, 3, '全屏时隐藏')
                self.addmenu(menu, 0, 4, '回到主屏右下角')
            self.addmenu(menu, 0, 7, '自定义桌面监控…')
            self.addmenu(menu, 0x800, 0, None)
            self.addmenu(menu, 0, 5, '隐藏桌面监控' if prefs['widget'] else '显示桌面监控')
            self.addmenu(menu, 0, 6, '退出盘序')
            self.focus(self.hwnd)
            choice = self.track(menu, 0x102, *point, 0, self.hwnd, None)
            self.post(self.hwnd, 0, 0, 0)
        finally:
            self._menu_open = False
            self.rmmenu(menu)
        if not self.hwnd or self._stop.is_set() or not choice:
            return
        if choice in (1, 7, 8, 9):  # navigation only
            self._open({1: 'resources', 7: 'options', 8: 'restore', 9: 'advice'}[choice])
            return
        if choice == 6:
            if self.light:
                self.destroy(self.hwnd)
            elif self.on_command:
                self.on_command('quit')
            return
        changes = {}
        if choice in (2, 3, 5):
            key = {2: 'locked', 3: 'fullscreen', 5: 'widget'}[choice]
            changes[key] = not prefs[key]
        elif choice == 4:
            changes.update(screen=-1, x=1000, y=1000)
            if prefs['style'] == 'edge':
                changes['side'] = 'bottom'
        elif 20 <= choice < 20 + len(STYLES):
            changes.update(style=list(STYLES)[choice - 20], widget=True)
        elif 40 <= choice < 40 + len(PALETTES):
            changes['palette'] = list(PALETTES)[choice - 40]
        elif 60 <= choice < 60 + len(FIELDS):
            field = list(FIELDS)[choice - 60]
            selected = prefs['metrics']
            new = [k for k in selected if k != field] if field in selected else [*selected, field]
            if new:
                changes.update(metrics=new, widget=True)
        elif 80 <= choice < 80 + len(SIDES):
            changes.update(side=list(SIDES)[choice - 80], widget=True)
        elif 90 <= choice < 94:
            changes.update(tray_count=choice - 89, widget=True)
        if changes:
            self.monitor.configure(changes)
            self._update()

    def _event(self, hwnd, msg, w, l):
        try:
            if msg == 2:  # WM_DESTROY, one message loop per meter
                self._tray(0)
                self.hwnd = None
                return 0
            if not self.hwnd:
                return self.default(hwnd, msg, w, l)
            if self.tray and msg == self.tray.created:
                for icon in [self.tray, *self._extra]:
                    icon.add()
            elif self.tray and msg == TRAY_MESSAGE:
                action = self.tray.action(l)
                if action == 'open':
                    self._open('resources' if self.monitor.prefs['style'] == 'tray'
                               and self.monitor.prefs['widget'] else 'restore')
                elif action == 'menu':
                    self._menu()
            elif msg in (0x113, REFRESH):
                self._update()
            elif msg == 0x0f:
                self.drawing.paint(hwnd, self.width, self.height, self.monitor.prefs, self.monitor.meter(), self.demo)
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
                self._open('restore')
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
            if not self.hwnd:
                raise ct.WinError(ct.get_last_error())
            self.width = self.height = 1
            self._update()
            if self.hwnd:
                self._ready.set()
            msg = wt.MSG()
            while self.hwnd and self.get(ct.byref(msg), None, 0, 0) > 0:
                self.dispatch(ct.byref(msg))
        except Exception:
            self.error = True
            log.exception('Native performance meter unavailable')
        finally:
            self.monitor.set_widget(False)
            self._tray(0)
            if self.drawing:
                self.drawing.close()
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
        self.navigation, self.target = 0, 'resources'

    def attach(self):
        self.enabled = sys.platform == 'win32'
        self.sync()

    def has_numeric_icon(self):
        return bool(self.meter and self.meter.tray and self.meter.hwnd and not self.meter.error)

    def show_details(self):
        self.command('resources')

    def command(self, target):
        if target == 'quit':
            self.controls.quit()
            return
        if target in ('resources', 'options', 'advice'):
            self.target = target
            self.navigation += 1
        try:
            self.controls.show()
        except Exception:
            log.warning('Unable to restore the main window')

    def sync(self):
        with self._lock:
            if self.enabled and self.monitor.prefs['widget']:
                if self.meter and self.meter._thread.is_alive() and not self.meter._stop.is_set():
                    self.meter.refresh()
                    return
                if self.meter:
                    self.meter.join()
                self.meter = NativeMeter(self.monitor, demo=self.demo, on_open=self.show_details, on_command=self.command)
                self.meter.start()
            elif self.meter:
                self.meter.join()
                self.meter = None

    def state(self):
        return {'available': self.enabled, 'error': bool(self.meter and self.meter.error),
                'background': self.controls.background(), 'open': self.navigation, 'target': self.target, 'prefs': self.monitor.prefs}

    def close(self):
        self.enabled = False
        self.sync()
        self.monitor.stop()
