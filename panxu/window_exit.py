"""Coordinate the native close event and a single confirmation in the WebView."""
from __future__ import annotations

import logging
import threading
import uuid

from .jobs import UserError

log = logging.getLogger(__name__)


class WindowExit:
    def __init__(self, jobs, controls):
        self.jobs = jobs
        self.controls = controls
        self._lock = threading.Lock()
        self._pending = None
        self._stopping = False

    def reserve_restart(self):
        with self._lock:
            if self._stopping or self._pending or not self.jobs.begin_exit():
                raise UserError('请等当前任务结束后再重启盘序')
            self._stopping = True

    def release_restart(self, *, cancel=False):
        with self._lock:
            if cancel:
                self.jobs.abort_exit()
            self._stopping = False

    def closing(self):
        """The WinForms closing callback must return immediately and fail closed on errors."""
        try:
            with self._lock:
                if self._stopping or self._pending:
                    return False
                if self.jobs.begin_exit():
                    return True
                # Never include paths, credentials or copies of the scan results.
                self._pending = {
                    'ticket': uuid.uuid4().hex,
                    'jobs': self._tasks(),
                    'tray': self.controls.state().get('tray', False),
                }
        except Exception:
            log.exception('checking whether the window may close')
        return False

    def _tasks(self):
        tasks = []
        for job in self.jobs.running():
            progress = job.get('progress') or {}
            task = {'id': job['id'], 'kind': job['kind']}
            if job['kind'] == 'checkup' and progress.get('stage') == 'ai':
                task['reviewing'] = True
            done = progress.get('done')
            if type(done) is int and done > 0:
                task['done'] = done
            tasks.append(task)
        return tasks

    def pending(self):
        with self._lock:
            if self._pending and self._pending['jobs']:
                if {j['id'] for j in self._tasks()} != {j['id'] for j in self._pending['jobs']}:
                    self._pending = None
            return self._pending

    def reply(self, ticket, choice, timeout=5.0):
        """Wait on a bridge worker, not the UI thread needed for a recycle-bin prompt."""
        with self._lock:
            pending = self._pending
            if not pending or ticket != pending['ticket']:
                raise UserError('窗口状态已变化，请重新确认')
            if choice not in ('stay', 'tray', 'stop'):
                raise UserError('未知的退出选项')
            self._pending = None
            if choice == 'stop':
                expected = {j['id'] for j in pending['jobs']}
                if not expected or not self.jobs.begin_exit(expected):
                    raise UserError('任务已经变化，请重新查看进度后再决定是否退出')
                self._stopping = True
        if choice == 'stay':
            return {'state': 'open'}
        if choice == 'tray':
            self.controls.perform('tray')
            return {'state': 'tray'}
        closing = False
        try:
            if not self.jobs.stop(timeout=timeout):
                return {'state': 'waiting'}
            with self._lock:
                self._stopping = False
            self.controls.perform('close')
            closing = True
            return {'state': 'closing'}
        finally:
            if not closing:
                with self._lock:
                    self._stopping = False
                    self.jobs.abort_exit()
