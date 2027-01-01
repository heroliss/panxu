"""App-owned window controls. No desktop settings are changed; a fake window can be injected."""
from __future__ import annotations

import ctypes
import logging
import sys

from .jobs import UserError

log = logging.getLogger(__name__)


class WindowControls:
    def __init__(self, provider=None, running=None, minimize_to_tray=None, tray_factory=None):
        self.provider = provider or (lambda: None)
        self.running = running or (lambda: [])
        self.minimize_to_tray = minimize_to_tray or (lambda: False)
        self.tray_factory = tray_factory
        self.close_to_tray = self.exiting = lambda: False
        self.confirm_exit = lambda: True
        self._native_closing = False
        self._tray_failed = False
        self.tray = None
        self.on_performance = self.on_meter_options = None
        self.numeric_tray = lambda: False
        self.maximized = False
        self.custom = True
        self._frame_ready = False
        self._is_hidden = None

    def bind(self, window):
        window.events.maximized += lambda: self._maximized(True)
        window.events.restored += lambda: self._maximized(False)
        window.events.shown += lambda: self._prepare_frame(window)
        window.events.minimized += self._minimized

    def closing(self):
        # On WinForms we need the close reason, especially during system shutdown.
        # Other platforms and a failed native setup still guard live jobs.
        return True if self._native_closing else self.confirm_exit()

    def _form_closing(self, form, event):
        if event.Cancel:
            return
        event.Cancel = True
        try:
            if (str(event.CloseReason) == 'UserClosing' and self.tray and not self.tray.quitting
                    and not self.exiting() and self.close_to_tray()):
                try:
                    self.tray.hide(self.maximized)
                    return
                except Exception:
                    self._tray_failed = True
                    log.warning('Notification icon unavailable. Keeping taskbar access.')
                    from System.Windows.Forms import FormWindowState
                    form.Show()
                    form.WindowState = FormWindowState.Minimized
                    return
            event.Cancel = not self.confirm_exit()
            if event.Cancel and self.tray and self.tray.visible:
                self.tray.restore()
        except Exception:
            log.exception('Native window close cancelled')

    def quit(self):
        """An explicit Exit bypasses hide-on-close but never the job guard."""
        window = self.provider()
        if not window:
            raise UserError('请在盘序桌面版中退出')
        if self.tray:
            from System import Action
            window.native.BeginInvoke(Action(self.tray.quit))
        else:
            window.destroy()

    def complete_transfer(self, ticket):
        """Last visibility check and close in one UI turn. Restore wins races."""
        from System import Action
        native = self.provider().native
        closed = False
        def close():
            nonlocal closed
            if self.tray and self.tray.owns(ticket) and not native.Visible:
                native.Close()
                closed = native.IsDisposed
        native.Invoke(Action(close))
        return closed

    def _minimized(self):
        if self.tray and not self._tray_failed and self.minimize_to_tray():
            try:
                self._to_tray(self.provider(), minimized=True)
            except UserError:
                log.warning('keeping the taskbar button because the tray was unavailable')

    def _to_tray(self, window, minimized=False):
        if not self.tray or not window:
            raise UserError('系统托盘暂不可用，可以用最小化保留任务')
        try:
            from System import Action
            def hide():
                if not minimized or str(window.native.WindowState) == 'Minimized':
                    self.tray.hide(self.maximized)
            window.native.Invoke(Action(hide))
        except Exception:
            log.exception('could not minimize to the system tray')
            raise UserError('未能收起到托盘，窗口仍在任务栏中') from None

    def _maximized(self, value):
        self.maximized = value

    def background(self):
        # WinForms.Hide can leave document.hidden false in a windowed WebView2.
        # The HWND belongs to this form. Never query a different app's state here.
        return self._is_hidden() if self._is_hidden else False

    def show(self):
        """Restore on the WinForms UI thread, including a hidden or maximized main window."""
        from System import Action
        from System.Windows.Forms import FormWindowState
        form = self.provider().native
        def restore():
            if self.tray:
                self.tray.restore()
            else:
                form.Show()
                if str(form.WindowState) == 'Minimized':
                    form.WindowState = FormWindowState.Normal
                form.Activate()
        form.BeginInvoke(Action(restore))

    def state(self):
        return {'available': self.provider() is not None, 'maximized': self.maximized, 'custom': self.custom,
                'tray': self.tray is not None, 'tray_failed': self._tray_failed,
                'idle_ticket': getattr(self.tray, 'idle_ticket', '')}

    def hwnd(self):
        if sys.platform != 'win32':
            return None
        window = self.provider()
        if window is None:
            return None
        try:
            return window.native.Handle.ToInt64()
        except Exception:  # noqa: BLE001
            return None

    def _prepare_frame(self, window):
        if sys.platform != 'win32':
            return
        try:
            # A borderless WinForms form otherwise loses its resize frame. Retain the native
            # sizing/system-menu styles without WS_CAPTION, and maximize inside the work area.
            from System import Action
            from System.Drawing import Rectangle
            from System.Windows.Forms import Screen
            native = window.native
            def update_max_bounds(*_):
                screen = Screen.FromHandle(native.Handle)
                wa, bounds = screen.WorkingArea, screen.Bounds
                # WinForms copies MaximizedBounds.Location into MINMAXINFO.ptMaxPosition, which is monitor-relative.
                native.MaximizedBounds = Rectangle(wa.X - bounds.X, wa.Y - bounds.Y, wa.Width, wa.Height)
            def configure():
                user = _user32()
                hwnd = native.Handle.ToInt64()
                self._is_hidden = lambda: not user.IsWindowVisible(hwnd) or bool(user.IsIconic(hwnd))
                if not self._frame_ready:
                    style = user.GetWindowLongPtrW(hwnd, -16)
                    user.SetWindowLongPtrW(hwnd, -16, (style | 0x00040000 | 0x00020000 | 0x00010000 | 0x00080000) & ~0x00C00000)
                    user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0027)  # frame changed, no move/size/z-order
                    self._preserve_restore_size(native, user)
                    native.Move += lambda s, e: update_max_bounds() if str(native.WindowState) == 'Normal' else None
                    self._frame_ready = True
                    try:
                        from .tray import TrayIcon
                        self.tray = (self.tray_factory or TrayIcon)(native, self.running)
                        self.tray.numeric_tray = self.numeric_tray
                        self.tray.background = self.background
                        native.FormClosing += self._form_closing
                        self._native_closing = True
                        if self.on_performance and hasattr(self.tray, 'monitor_link'):
                            self.tray.monitor_link(self.on_performance, self.on_meter_options)
                    except Exception:
                        log.exception('system tray unavailable, keeping taskbar controls')
                update_max_bounds()
            native.Invoke(Action(configure))
        except Exception:
            log.exception('custom window frame unavailable; restoring the system frame')
            self.custom = False
            try:
                from System import Action
                from System.Windows.Forms import FormBorderStyle
                window.native.Invoke(Action(lambda: setattr(window.native, 'FormBorderStyle', FormBorderStyle.Sizable)))
            except Exception:
                log.exception('restoring system frame failed')

    def perform(self, action):
        if action not in ('minimize', 'toggle_maximize', 'close', 'tray', 'quit'):
            raise UserError('未知窗口操作')
        window = self.provider()
        if window is None:
            raise UserError('窗口操作只在桌面程序中可用')
        if action == 'minimize':
            window.minimize()
        elif action == 'tray':
            self._to_tray(window)
        elif action == 'toggle_maximize':
            target = not self.maximized
            if not target:
                window.restore()
            else:
                # Re-evaluate the current monitor after the window has been moved.
                self._prepare_frame(window)
                window.maximize()
            self.maximized = target
        elif action == 'quit':
            self.quit()
        elif action == 'close':
            window.destroy()  # emits the existing closing event, including cleanup confirmation
        return self.state()

    @staticmethod
    def _preserve_restore_size(native, user):
        # WinForms caches client dimensions for a borderless form. Our native sizing
        # frame must not be subtracted again every time the window is restored.
        from System import Action
        normal = [native.Width, native.Height]
        state = [str(native.WindowState)]
        pending = [False]
        def resized(sender, event):
            current = str(native.WindowState)
            previous, state[0] = state[0], current
            if current != 'Normal' or pending[0]:
                return
            if previous == 'Normal':
                normal[:] = [native.Width, native.Height]
                return
            expected = tuple(normal)
            pending[0] = True
            def repair():
                try:
                    actual = (native.Width, native.Height)
                    frame = (native.Width - native.ClientSize.Width, native.Height - native.ClientSize.Height)
                    # Only repair this known border discrepancy. A snap to a different
                    # size or a move to a differently scaled monitor remains Windows-owned.
                    if restore_size_needed(expected, actual, frame):
                        user.SetWindowPos(native.Handle.ToInt64(), None, 0, 0, *expected, 0x0016)
                    normal[:] = [native.Width, native.Height]
                finally:
                    pending[0] = False
            native.BeginInvoke(Action(repair))
        native.Resize += resized


def restore_size_needed(previous, current, frame):
    return any(frame) and all(abs(old - new - edge) <= 1 for old, new, edge in zip(previous, current, frame))


def _user32():
    from ctypes import wintypes
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user.SetWindowPos.restype = wintypes.BOOL
    for fn in (user.IsWindowVisible, user.IsIconic):
        fn.argtypes = [wintypes.HWND]
        fn.restype = wintypes.BOOL
    return user
