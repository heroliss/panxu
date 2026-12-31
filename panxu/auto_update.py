"""Release scheduling lives with the window, including when minimized to the tray."""
from __future__ import annotations

import logging
import random
import threading
import time

from . import downloads, fsops, updater, winapi
from .jobs import Job
from .settings import DEFAULTS
from .updater import UpdateError

log = logging.getLogger(__name__)
MODES = ('default', 'auto', 'notify', 'manual')
_FAILED = '上次未能切换版本，当前程序仍可使用。退出其他盘序窗口后，可手动重试'
_CACHE = '无法安全处理自动更新缓存，已保留原文件。请检查文件权限或手动更新'


def _mode(settings, store):
    portable = store and store.installation.portable
    raw = settings.get('portable_update_mode' if portable else 'update_mode')
    if raw == 'default':
        return 'auto' if store and not portable else 'notify'
    if raw == 'auto' and not store:
        return 'notify'
    return raw if raw in MODES else 'manual'


def _key(store):
    return 'portable_update_prepare' if store and store.installation.portable else 'update_prepare'


def _eligible(settings, store, version, once=''):
    state = settings.get('update_state', {})
    return (bool(version) and (_mode(settings, store) == 'auto' or version == once)
            and state.get('ignored_version') != version
            and state.get('latest_version') == version and updater.is_newer(version, store.current))


def _record(settings, store, version='', message='', *, retry_at=0, attempt=0):
    key = _key(store)
    row = dict(DEFAULTS[key], version=version, message=message, retry_at=retry_at,
               attempt=attempt, blocked=bool(message and not retry_at))
    if settings.get().get(key) != row:
        settings.update({key: row})


def apply_ready(settings, store, *, reopen, confirm=None, ticket=''):
    """Run before UAC or after a normal quit, never on restart-for-elevation or inside a scan."""
    if not store or store.elevated():
        return False
    pending = None
    try:
        if reopen:
            store.maintain()
        pending = store.read()
        if ticket and (not reopen or not pending or pending.token != ticket or pending.stage != 'ready'):
            return False
        once = pending.version if ticket else ''
        if reopen and pending and pending.stage == 'applying':
            if pending.version == store.current:
                store.finish(attempts=4)
            elif pending.previous == store.current:
                _record(settings, store, pending.version, _FAILED)
                store.discard(pending)
            return False
        prefs = settings.get()
        row = prefs.get(_key(store), {})
        now = store.clock()
        if (pending and pending.stage == 'ready' and pending.previous == store.current and pending.prepared <= now
                and _eligible(prefs, store, pending.version, once)
                and not (row.get('version') == pending.version and row.get('blocked'))):
            document = None
            if not pending.usable(store.current, now):
                state = prefs['update_state']
                if not confirm or any(now < updater._timestamp(state.get(k)) <= now + 86400
                                      for k in ('retry_at', 'limited_until')):
                    return False
                try:
                    document = confirm(store.current)
                except (OSError, UpdateError):
                    return False
                if not _eligible(settings.get(), store, pending.version, once):
                    return False
            return store.apply(pending, reopen, confirmation=document)
    except (OSError, UpdateError, ValueError) as exc:
        # Keep a failed handoff from re-triggering on every start, even if disposal must wait.
        if pending:
            try:
                _record(settings, store, pending.version, str(exc) if isinstance(exc, UpdateError) else _FAILED)
                current = store.read()
                if current and current.token == pending.token:
                    store.discard(current)
            except (OSError, UpdateError):
                log.warning('Update cleanup deferred')
    return False


class AutoUpdate:
    def __init__(self, checker, *, store=None, busy=lambda: False, clock=time.time,
                 network=winapi.unrestricted_network, jitter=random.uniform, admin=False):
        self.checker = checker
        self.settings = checker.settings
        self.store = store
        self.busy = busy
        self.clock = clock
        self.network = network
        self.admin = admin
        self._jitter = jitter
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.RLock()
        self._gate = threading.Lock()
        self._handoff = None
        self._parking = False
        self._once = ''
        self._job = None
        self._requested = ''
        self._state = {}
        self._deadline = None
        self._grace = clock() + jitter(3, 8)
        self._recheck = 0
        self._request_until = 0
        self._allow_metered = False

    def start(self):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name='panxu-auto-update')
            self._thread.start()

    def stop(self):
        self._stop.set()
        self.changed()
        if self._thread:
            self._thread.join(timeout=1.5)
            if self._thread.is_alive():
                return False
        if self._handoff:
            return True
        # A mode change / skip immediately followed by closing the window must also drop a prepared file.
        if self.store:
            try:
                current = self.store.read()
                if current and current.stage != 'applying' and (current.stage != 'ready'
                        or not _eligible(self.settings.get(), self.store, current.version)
                        or not current.retained(self.store.current, self.clock())):
                    self.store.discard(current)
            except (UpdateError, OSError):
                log.warning('Update cleanup deferred')
                return False
        return True

    def changed(self):
        with self._lock:
            if self._job:
                self._job.cancel.set()
            self._requested = self._once = ''
            self._grace = 0
            self._recheck = 0
        self._wake.set()

    def check(self, force=True):
        self.checker.check(force=force)
        self._wake.set()
        return self.status()

    def retry(self, version):
        if not self.store or not isinstance(version, str) or not _eligible(self.settings.get(), self.store, version):
            raise UpdateError('请先开启自动更新并重新检查版本')
        with self._lock:
            if self._job:
                return self.status()
            self._requested = version
            self._allow_metered = True
            self._request_until = self.clock() + 120
            self._grace = self._recheck = 0
        self._wake.set()
        return self.status()

    def prepare_now(self, version, *, metered=False):
        """Opt in for this version and window only. Never turn on unattended updates."""
        with self._lock:
            if (not self.store or not isinstance(version, str) or self._handoff or self._stop.is_set()
                    or not _eligible(self.settings.get(), self.store, version, version)):
                raise UpdateError('此版本已变化或不可用，请重新检查更新')
            if self._job:
                if version != self._state.get('version') or self._job.cancel.is_set():
                    raise UpdateError('正在结束上一次下载，请稍后重试')
                return self.status()
            if self._state.get('phase') == 'ready' and version == self._state.get('version'):
                return self.status()
            self._once = self._requested = version
            self._request_until = self.clock() + 120
            self._allow_metered = metered is True
            self._grace = self._recheck = 0
            self._show('waiting', version, '正在核对更新条件', reason='starting')
        self._wake.set()
        return self.status()

    def restart(self, version, offer):
        """Reserve a ready receipt. The desktop process still needs an explicit exit signal."""
        if not self._gate.acquire(timeout=.3):
            raise UpdateError('正在核对更新状态，请稍后重试')
        try:
            with self._lock:
                if (not self.store or self._handoff or self._stop.is_set() or self.busy()
                        or not isinstance(version, str) or self._state.get('phase') != 'ready'
                        or version != self._state.get('version')):
                    raise UpdateError('目前无法重启，请等任务完成并检查更新状态')
                prefs = self.settings.get()
                if not _eligible(prefs, self.store, version, self._once) or self._blocked(prefs, version):
                    raise UpdateError('版本或更新偏好已更改，请重新检查')
            pending = self.store.read()
            if (not pending or pending.version != version or pending.stage != 'ready'
                    or not pending.retained(self.store.current, self.clock())
                    or not (pending.usable(self.store.current, self.clock())
                            or pending.confirmed(self.checker.signed_release()))):
                self._wake.set()
                raise UpdateError('更新包需要重新核对，请检查更新')
            # Verify before launching even our own installed binary. The ordinary
            # process repeats inventory, package and signature checks before swapping.
            self.store.check_restart(pending)
            signal = offer(self.store, pending)
            with self._lock:
                if (self._stop.is_set() or self.busy()
                        or not _eligible(self.settings.get(), self.store, version, self._once)):
                    signal.close()
                    raise UpdateError('状态已变化，未重启盘序')
                self._handoff = signal
                self._show('restarting', version, '正在重启盘序并切换版本')
        finally:
            self._gate.release()

    def finish_restart(self, *, commit):
        with self._lock:
            signal, self._handoff = self._handoff, None
            if not signal:
                return False
            try:
                if commit:
                    signal.send()
                else:
                    self._show()
                    self._wake.set()
            finally:
                signal.close()
            return True

    def _show(self, phase='idle', version='', message='', **extra):
        with self._lock:
            self._state = dict(phase=phase, version=version, message=message, **extra)

    def status(self):
        # A hot path for the window's activity poll. No filesystem, network, COM or hash work here.
        result = self.checker.status()
        mode = _mode(self.settings.get(), self.store)
        with self._lock:
            info = {'phase': 'idle', 'version': '', 'message': '', **self._state}
            if self._job:
                progress = self._job.snapshot()['progress']
                info.update(received=progress.get('received', 0), total=progress.get('total', 0),
                            message=progress.get('stage_label', '') or '正在准备更新')
            info.update(busy=bool(self.busy()) if result.get('has_update') else False,
                        once=bool(self._once and self._once == result.get('latest_version')),
                        supported=bool(self.store), portable=bool(self.store and self.store.installation.portable),
                        mode=mode, admin=self.admin, next_check=self._deadline if mode != 'manual' else None)
        result['automatic'] = info
        return result

    def _run(self):
        while not self._stop.is_set():
            self._wake.clear()
            try:
                delay = self.tick()
            except Exception:  # keep the window usable on any unexpected updater failure
                log.exception('Background update deferred')
                self._show('blocked', message=_CACHE)
                delay = 1800
            self._wake.wait(max(1, min(delay, 300)))  # re-evaluate the wall clock after sleep / time changes

    def _schedule(self, mode, now):
        status = self.checker.status()
        if status['state'] == 'checking':
            self._deadline = None
            return 1
        if mode == 'manual':
            self._deadline = None
            return 300
        if self._grace > now + 8:  # clock moved backwards
            self._grace = 0
        due = max(self._grace, self.checker.next_check(now))
        # Stagger long running clients once per interval. A cold start, an elapsed
        # deadline and a server retry must never gain another five minutes here.
        if not status['check_id'] or status['state'] == 'error':
            self._deadline = due
        elif self._deadline is None or (self._deadline < due and due > now) or self._deadline > due + 300:
            self._deadline = due + (self._jitter(0, 300) if due > now else 0)
        if now >= self._deadline:
            self.checker.check(force=False)
            self._deadline = None
            return 1
        return self._deadline - now

    def _reconcile(self, prefs, now):
        self.store.maintain()
        pending = self.store.read()
        if not pending:
            self.store.prune()
            return False
        if pending.stage == 'applying':
            if pending.version == self.store.current:
                if not self.store.finish(attempts=4):
                    self.store.discard(pending)
                _record(self.settings, self.store)
                self._show('updated', pending.version, '新版已生效，自动下载的更新文件已清理')
                return True
            if pending.previous == self.store.current:
                _record(self.settings, self.store, pending.version, _FAILED)
        if (pending.stage == 'ready' and pending.retained(self.store.current, now)
                and _eligible(prefs, self.store, pending.version, self._once)
                and not self._blocked(prefs, pending.version)):
            if not pending.usable(self.store.current, now):
                document = self.checker.signed_release()
                if not pending.confirmed(document):
                    if document:
                        # The same version no longer designates this exact file and inventory.
                        self.store.discard(pending)
                        _record(self.settings, self.store, pending.version, '正式版清单已变化，请重新检查后手动重试')
                        self._show('blocked', pending.version, '正式版清单已变化，请重新检查后手动重试')
                    else:
                        self._show('waiting', pending.version, '更新包已保留，等待重新核对正式版清单')
                    return True
            message = ('更新已校验。可立即重启盘序，或在下次普通启动时更新' if self.admin
                       else '更新已校验。可立即重启盘序，或在完全退出后更新')
            if _mode(prefs, self.store) != 'auto':
                message = '更新已校验。可在本次使用期间重启更新，直接退出会清除下载'
            self._show('ready', pending.version, message)
            return True
        self.store.discard(pending)
        self._show()
        return False

    def _blocked(self, prefs, version):
        row = prefs.get(_key(self.store), {})
        return row.get('version') == version and row.get('blocked') is True

    def reserve_resident(self):
        """Never interrupt work, a ready update or one-off permission to download."""
        if not self._gate.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if (self._handoff or self._parking or self._job or self._once or self._requested
                        or self._state.get('phase') in ('ready', 'preparing')
                        or self.checker.status().get('state') == 'checking'):
                    return False
                self._parking = True
                return True
        finally:
            self._gate.release()

    def cancel_resident(self):
        with self._lock:
            self._parking = False
        self._wake.set()

    def tick(self):
        """One iteration. All downloads and file cleanup run serially on this worker."""
        with self._gate:
            if self._handoff or self._parking:
                return 300
            return self._tick()

    def _tick(self):
        now = self.clock()
        mode = _mode(self.settings.get(), self.store)
        delay = self._schedule(mode, now)
        if not self.store:
            return delay
        prefs = self.settings.get()
        try:
            if self._reconcile(prefs, now):
                return min(delay, 300)
        except (UpdateError, OSError) as exc:
            self._show('blocked', message=str(exc) if isinstance(exc, UpdateError) else _CACHE)
            return min(300, delay)
        status = self.checker.status()
        version = status['latest_version']
        with self._lock:
            requested = bool(version and version == self._requested and now <= self._request_until)
            if not requested:
                self._requested = ''
            if self._once and version != self._once:
                self._once = ''
            allow_metered = requested and self._allow_metered
        if not _eligible(prefs, self.store, version, self._once):
            if self._state.get('phase') != 'updated':
                self._show()
            return delay
        if self._stop.is_set() or status['state'] == 'checking':
            return delay
        row = self.settings.get().get(_key(self.store), {})
        if not requested and row.get('version') == version:
            retry_at = updater._timestamp(row.get('retry_at'))
            if row.get('blocked') or now < retry_at <= now + 86400:
                self._show('blocked' if row.get('blocked') else 'waiting', version,
                           str(row.get('message', ''))[:160], retry_at=retry_at)
                return min(delay, retry_at - now) if not row.get('blocked') else delay
        if self.busy():
            self._show('waiting', version, '等待当前任务完成，再准备更新', reason='busy')
            return min(delay, 30)
        if not allow_metered and not self.network():
            self._show('metered', version, '当前网络按流量计费，或无法确认计费方式。已暂停自动下载')
            return min(delay, 60)
        document = self.checker.signed_release()
        if not document:
            # Display metadata survives a restart, the live signature does not. Reacquire it once
            # when a transfer becomes possible, without bypassing rate limits or trusting settings.
            if not self._recheck and (requested or status['source'] in ('cloud', 'site')):
                due = max(self._grace, status['limited_until'] or 0,
                          (status['checked_at'] or 0) + updater.MANUAL_INTERVAL
                          if (status['checked_at'] or 0) <= now else 0)
                retry = status['retry_at'] or 0
                if not requested and now < retry <= now + 86400:
                    due = max(due, retry)
                if due > now:
                    # A short, local reuse interval should not cancel a visible one-shot request.
                    # A server limit or an actual error still needs fresh consent.
                    reason = 'starting' if requested and status['state'] != 'error' else ''
                    self._show('waiting', version, '等待重新核对正式版清单', retry_at=due, reason=reason)
                    return min(delay, due - now)
                self._recheck = True
                self.checker.check(force=True)
                return 1
            with self._lock:
                self._requested = ''
            self._show('waiting', version, '暂未取得已签名的新版清单。下次检查会再核对，也可以手动下载', reason='unsigned')
            return delay
        with self._lock:
            self._requested = ''
            if self._stop.is_set() or not _eligible(self.settings.get(), self.store, version, self._once):
                return 1
            self._show('preparing', version)
            self._job = job = Job('update_download', 'update')
        try:
            if updater.clean_version(document.get('tag_name')) != version:
                raise UpdateError('版本清单已变化，请重新检查')
            self.store.prepare(document, job)
            _record(self.settings, self.store)
            self._reconcile(self.settings.get(), self.clock())
        except fsops.Cancelled:
            self._show()
        except (UpdateError, OSError) as exc:
            previous = row.get('attempt') if row.get('version') == version and not requested else 0
            attempt = previous + 1 if type(previous) is int and 0 <= previous < 3 else 1
            transient = isinstance(exc, downloads._Unavailable) and attempt <= 2
            retry_at = self.clock() + (1800 if attempt == 1 else 7200) if transient else 0
            reason = str(exc) if isinstance(exc, UpdateError) else _CACHE
            _record(self.settings, self.store, version, reason, attempt=attempt, retry_at=retry_at)
            self._show('waiting' if transient else 'blocked', version, reason, retry_at=retry_at)
        finally:
            with self._lock:
                self._job = None
        return 1
