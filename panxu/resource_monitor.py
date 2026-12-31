"""On-demand performance sampling shared by the desktop meter and the details page."""
from __future__ import annotations

from collections import deque, OrderedDict
import logging
import os
import secrets
import threading
import time

from .jobs import UserError
from .meter_styles import reading
from .resource_policy import AppPolicy, CLOSE_EXPIRY, CLOSE_WAIT, LIMIT, MAX_GAP, MIB, OBSERVE, REASONS, memory_advice
from .settings import monitor_setting

log = logging.getLogger(__name__)
METRICS = ('ram', 'cpu', 'gpu', 'read', 'write', 'receive', 'send')


class WindowsSource:
    def __init__(self, env):
        from .resource_metrics import WindowsMetrics
        self.metrics = WindowsMetrics()
        self.windows = env.get('SystemRoot')
        self.cores = os.cpu_count() or 1
        self.desktop = None

    def apps(self, restrict):
        if self.desktop is None:
            from .resource_apps import DesktopApps
            self.desktop = DesktopApps(self.metrics, self.windows)
        return self.desktop.read(restrict)

    @staticmethod
    def icon_path(app):
        # The browser supplies opaque row tokens, never paths. Check the drive
        # before any filesystem operation to avoid accessing a network share.
        import re
        from . import fsops, winapi
        path = app.image
        if (app.protected == 'identity' or not isinstance(path, str)
                or not re.fullmatch(r'[A-Za-z]:\\[^:/\0]+\.exe', path, re.I)
                or winapi.drive_type(path[:3]) != winapi.DRIVE_FIXED or fsops.path_issue(path)):
            return None
        return path

    def close(self):
        self.metrics.close()


class ResourceMonitor:
    """A short, renewable page lease keeps a lost WebView from leaving a worker running."""
    def __init__(self, settings, factory, clock=time.monotonic):
        self.settings, self.factory, self.clock = settings, factory, clock
        self.prefs = settings.get()['monitor']
        self._lock = threading.RLock()
        self._read_lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = self._source = None
        self._closed = self._widget = False
        self._page_until = self._read_at = self._apps_at = None
        self._seq = self._apps_seq = self._revision = 0
        self._error = self._app_error = False
        self._history = deque(maxlen=301)
        self._facts = OrderedDict()
        self._detail = None
        self._watch = None
        self._policy = AppPolicy()
        self._cores = 1
        self._latest = {}
        self._outcome = None
        self._advice = memory_advice([])
        self._widget_view = None

    def preferences(self):
        with self._lock:
            return dict(self.prefs, metrics=list(self.prefs['metrics']))

    def trend(self):
        """In-process hand-off when opening the full window. No app information or authority."""
        with self._lock:
            return list(self._history)

    def restore_trend(self, samples):
        # Seed the graph only, never a reading that would permit an action.
        with self._lock:
            if self._thread or self._latest:
                return
            now = self.clock()
            self._history.extend((at, row) for at, row in samples if 0 <= now - at <= 300)

    def configure(self, changes):
        if (not isinstance(changes, dict) or not changes
                or not all(monitor_setting(k, v) for k, v in changes.items())):
            raise UserError('请选择有效的监控选项')
        with self._lock:
            previous = self.prefs
            self.prefs = self.settings.update({'monitor': changes})['monitor']
            if previous['adapt'] and not self.prefs['adapt']:
                self._policy.forget_observations()
            self._revision += 1
            self._wake.set()
            return self.preferences()

    def _start(self):
        if not self._closed and self.factory and self._thread is None:
            self._thread = threading.Thread(target=self._run, name='PanXu-Monitor', daemon=True)
            self._thread.start()

    def set_widget(self, enabled):
        with self._lock:
            self._widget = bool(enabled)
            if self._widget:
                self._start()
            self._wake.set()

    def meter(self):
        # UI thread. No PDH calls or waits for process handles on this path.
        view = self._widget_view
        return view if view and 0 <= self.clock() - view['at'] <= 12 else None

    def can_release(self):
        with self._lock:
            return not (self._outcome or self._watch or self._policy.permitted()
                        or any(r.last_trim is not None or r.close_at is not None for r in self._policy.entries.values()))

    def icons(self, tokens, read):
        if not isinstance(tokens, list) or len(tokens) > 16 or any(type(t) is not str for t in tokens):
            raise UserError('请从当前应用列表选择至多 16 个图标')
        with self._lock:
            source = self._source
            if not hasattr(source, 'icon_path'):
                return {}
            apps = {}
            for token in set(tokens):
                try:
                    apps[token] = self._active_row(token).app
                except UserError:
                    pass
        # Icon resources can be slow. Never hold up the performance sampler.
        result = {}
        for token, app in apps.items():
            try:
                path = source.icon_path(app)
                if path and (url := read(path)):
                    result[token] = url
            except (OSError, ValueError):
                pass
        return result

    def leave(self):
        with self._lock:
            self._drop_actions()
            self._page_until = None
            self._wake.set()

    def _drop_actions(self):
        self._detail = None
        self._drop_watch()
        for entry in self._policy.entries.values():
            if entry.close_at is not None:
                entry.forget_window()
                self._revision += 1

    def _drop_watch(self):
        if self._watch:
            self._watch[2].close()
            self._watch = None

    def own_memory(self):
        """Exclude this slower, one-shot check from the resident sampling loop."""
        with self._lock:
            if (not self._source or self._closed or self._page_until is None
                    or self.clock() > self._page_until):
                raise UserError('请先开启性能监控并等待第一份读数')
            metrics = self._source.metrics
        try:
            return metrics.own_memory()
        except (AttributeError, OSError, RuntimeError):
            raise UserError('Windows 暂时无法提供盘序的专用驻留内存') from None

    def stop(self):
        with self._lock:
            self._closed = True
            self._drop_actions()
            thread = self._thread
            self._wake.set()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _reading(self, now, sample):
        total, available = sample['total'], sample['available']
        if not 0 <= available <= total or not total:
            raise ValueError('Unsupported memory readings')
        sample = dict(sample, ram=round(100 * (total - available) / total, 1))
        if self._history and not 0 <= now - self._history[-1][0] <= 15:
            self._history.clear()
        while self._history and now - self._history[0][0] > 300:
            self._history.popleft()
        self._history.append((now, sample))
        self._latest, self._read_at, self._error = sample, now, False
        self._seq += 1
        self._advice = memory_advice([self._history[-n][1] for n in range(min(len(self._history), 3), 0, -1)])
        load = self._advice[1].split('近期', 1)[0] + '繁忙' if '近期' in self._advice[1] else ''
        first = self.prefs['metrics'][0]
        trend = []
        if self.prefs['style'] == 'board':
            for at, point in reversed(self._history):
                value = reading(point, first)
                if value is None or now - at > 60:
                    break
                trend.append(value)
        self._widget_view = dict(sample, at=now, seq=self._seq, level=self._advice[0],
                                 load=load, history=trend[::-1], history_key=first)

    def _tick(self, now, details):
        """Worker only. Never hold the public state lock during counter collection."""
        with self._read_lock:
            if self._source is None:
                self._source = self.factory()
                self._cores = max(self._source.cores, 1)
                if hasattr(self._source, 'seed'):
                    with self._lock:
                        self._source.seed(self, now)
            source = self._source
            with self._lock:
                keys = set(self.prefs['metrics'])
                full = details or bool(self._policy.permitted())
            if not full and not keys.intersection(('cpu', 'gpu', 'dedicated', 'disk', 'network', 'read', 'write',
                                                    'send', 'receive')) and hasattr(source.metrics, 'ram_only'):
                sample = source.metrics.ram_only()
            elif not full and hasattr(source.metrics, 'selected'):
                sample = source.metrics.selected(keys)
            else:
                sample = source.metrics.sample()
            if hasattr(source.metrics, 'extras'):
                sample.update(source.metrics.extras(keys))
            now = self.clock()
            with self._lock:
                self._reading(now, sample)
                if self._watch and (not details or not 0 <= now - self._watch[1] < CLOSE_EXPIRY):
                    self._drop_watch()
                if self._apps_at is not None and 0 <= now - self._apps_at < OBSERVE - 0.1:
                    return
                allowed = {row.app.pid for row in self._policy.permitted()}
                if not (details or allowed):
                    return
            try:
                # In widget-only mode do not enumerate app metrics unless watching
                # instances which the user actually allowed during this session.
                apps = source.apps(None if details else allowed)
            except Exception:
                with self._lock:
                    self._drop_actions()
                    self._app_error, self._apps_at = True, now
                    self._apps_seq += 1
                    for entry in self._policy.entries.values():
                        entry.since = None
                        entry.state = 'stale'
                return
            with self._lock:
                self._policy.observe(apps, self.clock(), self.prefs['adapt'])
                self._apps_at, self._app_error = self.clock(), False
                self._apps_seq += 1

    def _run(self):
        try:
            while True:
                with self._lock:
                    self._wake.clear()
                    now = self.clock()
                    details = self._page_until is not None and now <= self._page_until
                    if self._closed or not (details or self._widget):
                        return
                    interval = self.prefs['interval']
                    due = not self._read_at or now - self._read_at >= interval - 0.02
                    if details and self._apps_at is None:
                        due = True
                if due:
                    try:
                        self._tick(now, details)
                    except Exception:
                        with self._lock:
                            self._drop_actions()
                            if not self._error:
                                log.warning('Performance counters temporarily unavailable')
                            self._error = True
                            self._widget_view = None
                            self._read_at = self.clock()
                            self._apps_at = self._read_at
                            self._seq += 1
                with self._lock:
                    wait = max(0.1, interval - (self.clock() - (self._read_at or now)))
                self._wake.wait(wait)
        finally:
            with self._read_lock:
                source, self._source = self._source, None
                if source:
                    try:
                        source.close()
                    except Exception:
                        log.warning('Could not close performance counters')
            with self._lock:
                self._thread = None
                self._read_at = self._apps_at = self._widget_view = None
                self._history.clear()
                self._drop_actions()
                self._latest = {}
                self._advice = memory_advice([])
                self._policy.entries = {key: row for key, row in self._policy.entries.items()
                                        if row.allowed or row.last_trim is not None}
                for entry in self._policy.entries.values():
                    entry.since = None
                    entry.state = 'stale'
                    entry.recent.clear()
                    entry.forget_window()
                # A new subscriber may have appeared during PDH shutdown.
                if self._widget or self._page_until is not None and self.clock() <= self._page_until:
                    self._start()

    def _blocked(self, now):
        return bool(self._error or self._app_error or self._source is None or not self._latest
                    or self._read_at is None or not 0 <= now - self._read_at <= 12)

    def status(self, previous=None):
        with self._lock:
            if not self.factory or self._closed:
                raise UserError('当前环境无法读取 Windows 性能指标')
            now = self.clock()
            if self._page_until is None or now > self._page_until:
                self._drop_actions()
                self._apps_at = None
                self._wake.set()
            self._page_until = now + 12
            self._start()
            blocked = self._blocked(now)
            revision = f'{self._seq}:{self._apps_seq}:{self._revision}:{int(blocked)}'
            if type(previous) is str and revision == previous:
                return {'same': True}
            rows = [r.public(now, self.prefs, self._cores) for r in self._policy.entries.values()]
            if blocked:
                for row in rows:
                    row['grant'] = ''
                    row['status'] = '等待读数恢复'
                    row['reason'] = 'stale'
            history = [[round(self._history[-1][0] - at, 2)] + [s.get(k) for k in METRICS] for at, s in self._history]
            return dict(revision=revision, prefs=dict(self.prefs), sample=self._latest, history=history,
                        advice=self._advice, error=self._error or bool(blocked and self._latest and not self._app_error),
                        app_error=self._app_error, apps=rows, apps_seq=self._apps_seq,
                        outcome=self._outcome, widget=self._widget)

    def allow(self, token, allowed):
        with self._lock:
            if allowed and self._blocked(self.clock()):
                raise UserError('请等到能核实应用状态后再允许')
            self._policy.allow(token, allowed, self.clock())
            self._revision += 1

    def revoke_all(self):
        with self._lock:
            for row in self._policy.permitted():
                row.revoke()
            self._revision += 1

    def order(self, grants):
        """Only the exact subset of eligible, already permitted instances on the page."""
        if (not isinstance(grants, list) or not 1 <= len(grants) <= LIMIT
                or not all(type(g) is str and len(g) == 32 for g in grants) or len(set(grants)) != len(grants)):
            raise UserError('请先允许需要整理的空闲应用')
        with self._lock:
            now = self.clock()
            eligible = {r.grant: (r.token, r.app.name) for r in self._policy.permitted()
                        if not r.reason(now, self.prefs['idle'], self.prefs['adapt'])}
            if (self._blocked(now) or self._page_until is None or now > self._page_until
                    or not set(grants) <= eligible.keys()):
                raise UserError('可整理范围已变化，请重新核对')
            return [(g, *eligible[g]) for g in grants]

    def tidy(self, job, order):
        results = []
        with self._read_lock:
            source = self._source

            def available():
                try:
                    return source.metrics.memory()['available'] if source else None
                except (OSError, KeyError, RuntimeError):
                    return None

            before = available()
            for grant, token, name in order:
                # Revocation can take effect between every two instances.
                with self._lock:
                    row = self._policy.entries.get(token)
                    now = self.clock()
                    first = last = None
                    if not row or not row.allowed or grant != row.grant or job.cancel.is_set() or self._closed:
                        reason = 'cancelled'
                    elif not source or self._blocked(now):
                        reason = 'stale'
                    else:
                        reason = row.reason(now, self.prefs['idle'], self.prefs['adapt'])
                        if not reason:
                            try:
                                reason, first, last = source.desktop.trim(row.app, row.sampled)
                            except OSError:
                                reason = 'denied'
                            if reason == 'ok':
                                row.result(self.clock(), first, last)
                            else:
                                row.since = None
                                row.state = reason
                    results.append(dict(name=name, reason=reason, status=REASONS[reason], before=first, after=last))
                job.update(done=len(results), total=len(order))
            after = available()
        with self._lock:
            self._outcome = dict(time=int(time.time()), before=before, after=after, items=results,
                                 done=sum(item['reason'] == 'ok' for item in results))
            self._read_at = self._apps_at = None
            self._revision += 1
            self._wake.set()
            return self._outcome

    def _active_row(self, token):
        now = self.clock()
        row = self._policy.entries.get(token) if type(token) is str else None
        if (not row or self._closed or self._page_until is None or now > self._page_until
                or self._blocked(now) or not 0 <= now - row.sampled <= MAX_GAP):
            raise UserError('无法再核实原窗口。它可能已退出、转到后台或读数已过期，请回到列表复查。')
        return row

    def _completion(self, token, *, no_window=False):
        """A missing window alone cannot tell us whether the process has actually exited."""
        if not self._watch or self._watch[0] != token:
            return None
        now = self.clock()
        _, sent, handle, operation = self._watch
        if (self._closed or self._page_until is None or now > self._page_until
                or not 0 <= now - sent < CLOSE_EXPIRY):
            self._drop_watch()
            return None
        exited = handle.poll()
        if exited is True:
            self._policy.entries.pop(token, None)
            self._drop_watch()
            self._revision += 1
            return dict(outcome='exited')
        if no_window or token not in self._policy.entries or operation == 'force':
            if token in self._policy.entries:
                self._policy.entries[token].forget_window()
            state = 'unknown' if exited is None else 'running' if operation == 'force' else 'background'
            return dict(outcome=state, wait=max(0, CLOSE_WAIT - int(now - sent)))
        return None

    def detail(self, token):
        from .resource_tasks import describe
        with self._read_lock:
            with self._lock:
                self._detail = None
                if result := self._completion(token):
                    return result
                row = self._active_row(token)
                app, source = row.app, self._source
            try:
                info = source.desktop.inspect_desktop(app)
            except OSError:
                with self._lock:
                    row.forget_window()
                    if result := self._completion(token, no_window=True):
                        return result
                raise UserError('应用已变化或 Windows 拒绝读取详情，请返回列表重新核对。') from None
            with self._lock:
                if result := self._completion(token, no_window=info.get('windows') == 0):
                    return result
                row = self._active_row(token)
                if app.identity != row.app.identity:
                    raise UserError('应用已变化，请重新选择。')
                now = self.clock()
                data = describe(row, now, self.prefs, self._cores, self._latest, info)
                if row.closing(now) and (info.get('block') or row.close_window != info.get('window')):
                    # A save prompt, changed window or ambiguous state invalidates
                    # escalation, even if the same window is restored later.
                    row.forget_window()
                    self._revision += 1
                ticket = secrets.token_hex(16)
                self._detail = (token, ticket, now, data['action'], info.get('window'), dict(data['about']))
                return dict(data, ticket=ticket)

    def _checked_detail(self, token, ticket):
        if (not self._detail or type(token) is not str or type(ticket) is not str
                or self._detail[:2] != (token, ticket) or not 0 <= self.clock() - self._detail[2] <= 60):
            raise UserError('详情已变化或超过 1 分钟，请刷新后再操作。')
        return self._active_row(token)

    def detail_preview(self, token, ticket):
        with self._lock:
            self._checked_detail(token, ticket)
            return self._freeze('进程快照', self._detail[5])

    def control(self, token, ticket, operation, confirm=False, accept_loss=False):
        """Only the exact action shown for this one instance. No PID, path, batch or automatic escalation."""
        from .resource_tasks import decision
        with self._read_lock, self._lock:
            row = self._checked_detail(token, ticket)
            _, _, _, action, window, _ = self._detail
            self._detail = None
            if (confirm is not True or operation not in ('close', 'force') or not window
                    or operation != action or accept_loss is not (operation == 'force')
                    or decision(row, self.clock(), window, '')[0] != operation):
                raise UserError('需要先核对当前窗口并单独确认对应操作。')
            try:
                result = self._source.desktop.inspect_desktop(row.app, operation, window)
            except OSError:
                row.forget_window()
                self._revision += 1
                raise UserError('窗口、权限或前台状态已变化，或 Windows 已拒绝请求。请切回应用检查保存提示。') from None
            exited = bool(result['exited'])
            now = self.clock()
            self._drop_watch()
            if result.get('watch') is not None:
                self._watch = (token, now, result['watch'], operation)
            row.close_sent(now, window if not exited and operation == 'close' else None)
            if exited:
                self._policy.entries.pop(token, None)
            self._apps_at = None
            self._revision += 1
            self._wake.set()
            return {'exited': exited, 'operation': operation}

    def _freeze(self, kind, about):
        token = secrets.token_hex(12)
        self._facts[token] = (self.clock(), dict(about), kind)
        while len(self._facts) > 6:
            self._facts.popitem(last=False)
        return {'token': token, 'about': dict(about)}

    def preview(self, metric='ram', seconds=60):
        """Freeze the selected chart and a small, fixed set of related system counters."""
        names = {'ram': '内存', 'cpu': 'CPU', 'gpu': 'GPU', 'disk': '磁盘读写', 'net': '网络收发'}
        if type(metric) is not str or metric not in names or type(seconds) is not int or seconds not in (60, 300):
            raise UserError('请从性能图表选择指标和时间范围')
        with self._lock:
            now = self.clock()
            if not self._latest or self._error or self._read_at is None or not 0 <= now - self._read_at <= 12:
                raise UserError('请先等待新的性能读数')
            row = self._latest
            about = {'本次关注': names[metric], '图表范围': f'近 {seconds // 60} 分钟'}
            for key, label in [('ram', '内存使用率'), ('cpu', 'CPU 使用率'), ('gpu', '最忙 GPU 引擎')]:
                if row.get(key) is not None:
                    about[label] = f'{row[key]:.1f}%'
            for key, label in [('total', '物理内存'), ('available', '可用内存'), ('commit', '已提交'),
                               ('limit', '提交上限'), ('dedicated', '专用显存占用')]:
                if row.get(key) is not None:
                    about[label] = f'{row[key] / MIB:.0f} MiB'
            for one, two, label in [('read', 'write', '磁盘读写合计'), ('send', 'receive', '网络传输合计')]:
                if row.get(one) is not None and row.get(two) is not None:
                    about[label] = f'{(row[one] + row[two]) / MIB:.2f} MiB/s'
            temp = metric + '_temp'
            if metric in ('cpu', 'gpu') and temp in self.prefs['metrics'] and row.get(temp) is not None:
                label = 'CPU 封装温度' if metric == 'cpu' else '可读 GPU 最高主温度'
                about[label] = f'{row[temp]:.1f} °C'
            last = [(at, point) for at, point in self._history if 0 <= self._read_at - at <= seconds]
            values = [(at, reading(point, 'network' if metric == 'net' else metric)) for at, point in last]
            valid = [(at, value) for at, value in values if value is not None]
            about['该项有效采样'] = f'{len(valid)} / {len(last)} 次'
            if len(valid) >= 2:
                about['最近观测时长'] = f'{valid[-1][0] - valid[0][0]:.0f} 秒'
            if len(valid) >= 3:
                def fmt(n):
                    if metric in ('disk', 'net'):
                        return f'{n / MIB:.2f} MiB/s'
                    return f'{n:.1f}%'
                series = [value for _, value in valid]
                about[names[metric] + ' 样本均值'] = fmt(sum(series) / len(series))
                about[names[metric] + ' 观测峰值'] = fmt(max(series))
                if metric in ('cpu', 'gpu'):
                    tail = [value for _, value in values[-3:]]
                    if None not in tail:
                        about['该项最近 3 次'] = ' → '.join(map(fmt, tail))
            if len(last) >= 3:
                about['期间最低可用内存'] = f"{min(point['available'] for _, point in last) / MIB:.0f} MiB"
            return self._freeze('性能快照', about)

    def facts(self, token, kind='性能快照'):
        with self._lock:
            value = self._facts.get(token) if type(token) is str else None
            if not value or value[2] != kind or not 0 <= self.clock() - value[0] <= 600:
                raise UserError('性能快照已过期，请回到「性能监控」重新查看摘要')
            return {'type': kind, **value[1]}
