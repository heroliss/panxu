"""Per-instance consent and conservative working-set eligibility. No persistent app history."""
from __future__ import annotations

import math
import ntpath
import secrets
from collections import deque
from dataclasses import dataclass, field

from .jobs import UserError

MIB = 1024 * 1024
OBSERVE = 4                # seconds between desktop application samples
MAX_GAP = 12               # a sleeping PC or hidden monitor does not count as observed idle
LIMIT = 8
MIN_WORKING = 64 * MIB
COOLDOWN = 300
CLOSE_WAIT = 8
CLOSE_EXPIRY = 120
REASONS = {
    'panxu': '盘序及其界面始终受保护',
    'system': '系统、服务或受保护的应用',
    'identity': '无法安全确认应用身份或权限',
    'foreground': '正在前台使用',
    'visible': '还有未最小化的窗口',
    'busy': '近期有处理器、读写或图形活动',
    'small': '驻留内存不足 64 MiB，无需整理',
    'observing': '正在观察空闲状态',
    'recent': '近期使用过，暂时保留',
    'cooldown': '刚整理过，5 分钟内不会重复整理',
    'rebound': '整理后很快恢复占用，本次保留',
    'changed': '应用已退出、重新打开或状态已变化',
    'denied': 'Windows 未允许整理，已跳过',
    'stale': '需要重新观察空闲状态',
    'closing': '已请求关闭，暂停整理',
    'cancelled': '已停止或撤回允许',
    'ok': '已请求 Windows 缩减工作集',
}


@dataclass(frozen=True)
class App:
    pid: int
    born: int
    image: str
    working: int
    private: int
    cpu_time: float
    io: int
    minimized: bool
    foreground: bool = False
    protected: str = ''
    gpu: float | None = None

    @property
    def name(self):
        return ntpath.basename(self.image)

    @property
    def identity(self):
        return self.pid, self.born, self.image.casefold()


def instantaneous(app: App):
    if app.protected:
        return app.protected
    if app.pid <= 4 or not app.born or not app.image or app.io < 0 or not math.isfinite(app.cpu_time):
        return 'identity'
    if app.foreground:
        return 'foreground'
    if not app.minimized:
        return 'visible'
    if app.working < MIN_WORKING:
        return 'small'
    if app.gpu is not None and app.gpu >= 1:
        return 'busy'
    return ''


def activity(previous, current, elapsed):
    """Fail closed on a changed process, a reset counter or a missing observation."""
    if current.identity != previous.identity:
        return 'changed'
    if reason := instantaneous(current):
        return reason
    if elapsed < 0 or elapsed > MAX_GAP:
        return 'stale'
    cpu, io = current.cpu_time - previous.cpu_time, current.io - previous.io
    if cpu < 0 or io < 0:
        return 'changed'
    # One core, not a fraction of the whole computer. A busy thread on a many-core
    # workstation must not be mistaken for an idle process.
    if cpu > 0.02 * elapsed or io > 64 * 1024 * elapsed:
        return 'busy'
    return ''


@dataclass
class Observation:
    app: App
    token: str
    sampled: float
    since: float | None = None
    foreground_at: float | None = None
    cpu: float | None = None
    allowed: bool = False
    last_trim: float | None = None
    trimmed_from: int = 0
    trimmed_to: int = 0
    rebound: bool = False
    state: str = ''
    grant: str = ''
    # Only live measurements for this instance. Never a timeline of windows, titles or paths.
    recent: deque = field(default_factory=lambda: deque(maxlen=16))
    io_rate: float | None = None
    close_at: float | None = None
    close_window: tuple | None = None

    def closing(self, now):
        return self.close_at is not None and 0 <= now - self.close_at < CLOSE_EXPIRY

    def close_sent(self, now, window):
        self.revoke()
        self.close_at, self.close_window = now, window
        self.since = None

    def forget_window(self):
        """A later view must start with a fresh close request, never reuse an earlier one."""
        self.close_at = self.close_window = None

    def observe(self, app, now, adapt):
        gap = now - self.sampled
        self.state = activity(self.app, app, gap)
        self.cpu = (round((app.cpu_time - self.app.cpu_time) * 100 / gap, 1)
                    if 0 < gap <= MAX_GAP and app.cpu_time >= self.app.cpu_time else None)
        self.io_rate = (round((app.io - self.app.io) / gap)
                        if 0 < gap <= MAX_GAP and app.io >= self.app.io and app.protected != 'identity' else None)
        if not 0 < gap <= MAX_GAP:
            self.recent.clear()
            self.forget_window()
        self.recent.append((now, app.working, self.cpu, self.io_rate))
        while now - self.recent[0][0] > 60:
            self.recent.popleft()
        if self.state:
            self.since = None
        elif self.since is None:
            self.since = now
        if app.foreground and adapt:
            self.foreground_at = now
        if app.protected:
            self.revoke()
            self.forget_window()
        # Observe a quick return only for an allowed app, without retaining a
        # timeline or any window titles. The signal can only remove eligibility.
        if adapt and self.allowed and self.last_trim is not None and 0 < now - self.last_trim <= 60:
            drop = self.trimmed_from - self.trimmed_to
            if drop >= 32 * MIB and app.working - self.trimmed_to >= drop * 0.75:
                self.rebound = True
        self.app, self.sampled = app, now

    def reason(self, now, idle_seconds, adapt):
        if self.closing(now):
            return 'closing'
        if reason := instantaneous(self.app):
            return reason
        if not 0 <= now - self.sampled <= MAX_GAP:
            return 'stale'
        if adapt and self.rebound:
            return 'rebound'
        if self.last_trim is not None and now - self.last_trim < COOLDOWN:
            return 'cooldown'
        if adapt and self.foreground_at is not None and now - self.foreground_at < 300:
            return 'recent'
        if self.state and self.state != 'stale':
            return self.state
        if self.since is None or self.sampled - self.since < idle_seconds:
            return 'observing'
        return ''

    def revoke(self):
        self.allowed, self.grant, self.rebound = False, '', False
        self.trimmed_from = self.trimmed_to = 0

    def result(self, now, before, after):
        self.last_trim = now
        self.trimmed_from, self.trimmed_to = before, after or 0
        if after is None:
            self.trimmed_from = 0
        self.since = None

    def public(self, now, prefs, cores):
        reason = self.reason(now, prefs['idle'], prefs['adapt'])
        from .resource_tasks import guidance
        return dict(token=self.token, pid=self.app.pid, name=self.app.name, role=guidance(self.app)[0],
                    working=self.app.working,
                    private=self.app.private, cpu=round(self.cpu / cores, 1) if self.cpu is not None else None,
                    protected=bool(self.app.protected or self.closing(now)), allowed=self.allowed, reason=reason,
                    status=REASONS.get(reason, '符合空闲条件'),
                    idle=max(0, int(self.sampled - self.since)) if self.since is not None else 0,
                    grant=self.grant if self.allowed and not reason else '')


class AppPolicy:
    """All mutations are under the monitor's lock. Tokens never survive process replacement."""
    def __init__(self):
        self.entries = {}

    def observe(self, apps, now, adapt):
        old = {row.app.identity: row for row in self.entries.values()}
        new = {}
        for app in apps:
            row = old.get(app.identity)
            if row is None:
                row = Observation(app, secrets.token_hex(12), now)
            row.observe(app, now, adapt)
            new[row.token] = row
        self.entries = new

    def permitted(self):
        return [row for row in self.entries.values() if row.allowed]

    def allow(self, token, allowed, now):
        if type(allowed) is not bool or type(token) is not str:
            raise UserError('请从当前应用列表选择')
        row = self.entries.get(token)
        if row is None:
            if not allowed:
                return
            raise UserError('应用已变化，请刷新列表后重新选择')
        if not allowed:
            row.revoke()
            return
        if row.app.protected or row.closing(now) or not 0 <= now - row.sampled <= MAX_GAP:
            raise UserError('这个应用受保护或需要重新观察')
        if not row.allowed:
            if len(self.permitted()) >= LIMIT:
                raise UserError(f'本次最多允许 {LIMIT} 个应用，请先撤回不需要的应用')
            row.allowed = True
            row.grant = secrets.token_hex(16)

    def forget_observations(self):
        for row in self.entries.values():
            row.foreground_at = None
            row.rebound = False
            row.trimmed_from = row.trimmed_to = 0


def memory_advice(samples):
    """Check memory first, then point out other sustained loads. Never start an action."""
    if not samples:
        return 'waiting', '正在读取内存', '取得系统读数后会在这里显示建议。'
    recent = samples[-3:]
    def low(s):
        return s['available'] < min(2 * 1024 * MIB, 0.10 * s['total'])
    def high_commit(s):
        return bool(s.get('limit') and s.get('commit', 0) >= 0.9 * s['limit'])
    s = recent[-1]
    if high_commit(s):
        return ('commit', '提交量接近系统上限',
                '请先保存工作，检查持续增长的应用。整理工作集不会降低已提交量，也不会更改虚拟内存。')
    if low(s):
        if len(recent) == 3 and all(low(row) for row in recent):
            return ('low', '可用内存持续偏低',
                    '先保存工作，关闭确实不用的窗口。也可以整理已允许的空闲应用，重新切回时可能稍慢。')
        return 'watch', '可用内存偏低', '先观察趋势。短时波动可能来自应用启动或文件加载。'
    if s['available'] < min(4 * 1024 * MIB, 0.2 * s['total']):
        return 'watch', '内存余量不多', '关注可用内存是否持续下降。待机缓存已计入可用内存，无需单独清空。'
    def high(key):
        return len(recent) == 3 and all(point.get(key) is not None and point[key] >= 90 for point in recent)
    if high('cpu'):
        if high('gpu'):
            return ('watch', 'CPU 和 GPU 近期负载较高',
                    '最近 3 次采样中，CPU 和最忙的 GPU 引擎都达到 90% 以上。请先看渲染、游戏或计算任务。内存仍有余量。')
        return ('watch', 'CPU 近期负载较高',
                '最近 3 次 CPU 读数都达到 90% 以上。内存仍有余量，可在下方按 CPU 排序，再到应用里检查后台任务。')
    if high('gpu'):
        return ('watch', 'GPU 近期负载较高',
                '最近 3 次采样中最忙的 GPU 引擎都达到 90% 以上。先检查游戏、视频或渲染任务。内存仍有余量。')
    return 'normal', '内存余量充足', 'Windows 会按需复用待机缓存。现在无需整理，保留缓存能让应用更快恢复。'
