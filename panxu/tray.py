"""A transient WinForms notification icon. No agent, auto-start or hidden helper process."""
from __future__ import annotations

import logging
import time
import uuid

log = logging.getLogger(__name__)

_NAMES = {
    'checkup': '体检', 'dup_scan': '查重', 'dup_continue': '比对副本', 'dup_references': '补查工程引用',
    'space_scan': '分析空间', 'insights_scan': '整理文件', 'junk_scan': '扫描缓存',
    'junk_clean': '清理文件', 'delete': '处理文件', 'plan_execute': '执行方案',
    'chatgpt_login': '等待浏览器授权', 'chatgpt_logout': '退出账号', 'ai_ask': '等待 AI 回答',
    'update_download': '下载更新',
    'resource_tidy': '整理空闲应用内存',
}


def caption(title, active):
    if not active:
        return title + ' · 点击打开'
    name = active[0].get('kind', '')
    label = _NAMES.get(name, 'AI 复核' if 'ai' in name else '执行任务')
    extra = f' 等 {len(active)} 项' if len(active) > 1 else ''
    return f'{title} · {label}{extra}'


class TrayIcon:
    """All methods and events on the form's UI thread. Never hide before the icon is ready."""
    def __init__(self, form, running):
        from System.Windows.Forms import ContextMenuStrip, MouseButtons, NotifyIcon, Timer
        self.form = form
        self.running = running
        self.numeric_tray = lambda: False
        self.background = lambda: True
        self.visible = False
        self.previous = False
        self.quitting = False
        self._suspend = self._hidden_at = None
        self._ticket = ''
        self.was_maximized = False
        self.title = str(form.Text)[:28]
        self.menu = ContextMenuStrip()
        self.status = self.menu.Items.Add(self.title)
        self.status.Enabled = False
        self.menu.Items.Add('打开盘序').Click += self.restore
        self.menu.Items.Add('退出盘序').Click += self.quit
        self.icon = NotifyIcon()
        self.icon.Icon = form.Icon
        self.icon.ContextMenuStrip = self.menu
        self.icon.MouseClick += lambda s, e: self.restore() if e.Button == MouseButtons.Left else None
        self.icon.BalloonTipClicked += self.restore
        self.timer = Timer()
        self.timer.Interval = 1500
        self.timer.Tick += self._update
        form.VisibleChanged += self._shown
        form.FormClosed += self.dispose

    def monitor_link(self, callback, options=None):
        button = self.menu.Items.Add('打开性能监控')
        self.menu.Items.Remove(button)
        self.menu.Items.Insert(2, button)
        button.Click += lambda *_: callback()
        if options:
            item = self.menu.Items.Add('自定义桌面监控…')
            self.menu.Items.Remove(item)
            self.menu.Items.Insert(3, item)
            item.Click += lambda *_: options()

    @property
    def idle_ticket(self):
        if self._hidden_at is not None and time.monotonic() - self._hidden_at >= 6:
            return self._ticket
        return ''

    def owns(self, ticket):
        return bool(ticket and self.visible and self._ticket == ticket and not self.quitting)

    def rest(self, ticket):
        # Returning to the icon during a launch cancels this request. Keep the
        # DOM intact when there is any state we cannot safely reconstruct.
        from System import Action
        def suspend():
            if not self.owns(ticket) or self.running():
                return
            self._hidden_at = None
            try:
                self._suspend = self.form.webview.CoreWebView2.TrySuspendAsync()
            except Exception:
                log.debug('Using low-memory target on this WebView2 runtime')
        self.form.BeginInvoke(Action(suspend))

    def _inactive(self, hidden):
        # An engine hint, never a process trim. Keep task polling and close/restart
        # confirmations alive. Older runtimes can safely ignore this optimization.
        try:
            core = self.form.webview.CoreWebView2
            if not hidden and self._suspend is not None:
                self._suspend = None
                core.Resume()
            level = type(core.MemoryUsageTargetLevel)
            core.MemoryUsageTargetLevel = level.Low if hidden else level.Normal
        except Exception:
            pass

    def _update(self, *_):
        try:
            if self.visible:
                # A second launch may have called ShowWindow on this HWND.
                if not self.background():
                    self.restore()
                    return
                if self.icon.Visible == self.numeric_tray():
                    self.icon.Visible = not self.numeric_tray()
            active = self.running()
            value = caption(self.title, active)
            if self.status.Text != value:
                self.icon.Text = value
                self.status.Text = value
            if self.previous and not active and self.icon.Visible:
                self.icon.ShowBalloonTip(3500, self.title, '本轮任务已结束，点击图标查看结果。', self.icon.BalloonTipIcon)
            self.previous = bool(active)
        except Exception:
            log.exception('could not refresh tray status')
            self.timer.Stop()

    def hide(self, was_maximized=False):
        if self.visible:
            return
        if self.icon.Icon is None:
            raise RuntimeError('missing application icon')
        self.was_maximized = was_maximized or str(self.form.WindowState) == 'Maximized'
        self.previous = False
        self._update()
        self.icon.Visible = not self.numeric_tray()
        if not self.icon.Visible and not self.numeric_tray():
            raise RuntimeError('tray not available')
        self.visible = True
        self._ticket = uuid.uuid4().hex
        self._hidden_at = time.monotonic()
        self.timer.Start()
        self.form.Hide()
        self._inactive(True)

    def _shown(self, *_):
        if self.form.Visible and self.visible:
            self._ticket = ''
            self._hidden_at = None
            self._inactive(False)
            self.visible = False
            self.timer.Stop()
            self.icon.Visible = False

    def restore(self, *_):
        from System.Windows.Forms import FormWindowState
        self.form.Show()
        if str(self.form.WindowState) == 'Minimized':
            self.form.WindowState = FormWindowState.Maximized if self.was_maximized else FormWindowState.Normal
        self.form.Activate()
        self._shown()

    def quit(self, *_):
        if self.quitting or self.form.IsDisposed:
            return
        self.quitting = True
        try:
            self.form.Close()
        finally:
            self.quitting = False

    def dispose(self, *_):
        self.visible = False
        self._ticket = ''
        self._hidden_at = None
        self.timer.Stop()
        self.timer.Dispose()
        self.icon.Visible = False
        self.icon.Dispose()
        self.menu.Dispose()
