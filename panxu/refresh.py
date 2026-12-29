"""A single verified, disposable update per installed copy. No executable paths in settings."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time

from . import downloads, fsops, updater, winapi
from .installation import Installation, read_small, regular
from .updater import UpdateError

MAX_AGE = 48 * 3600  # after this a fresh signed announcement is required
RETENTION = 30 * 86400
_STAGES = ('preparing', 'ready', 'applying')
_INVALID = '自动更新记录无法核验，已保留原文件，请检查更新缓存或手动更新'
_CHANGED = '自动更新文件有变化或仍在使用，已保留原文件，稍后可重试'
_MANUAL = '此版本未提供可验证的自动更新，请使用下方的手动下载'


@dataclass(frozen=True)
class Pending:
    stage: str
    previous: str
    version: str
    prepared: float
    token: str
    package: dict
    index_sha: str

    def usable(self, current, now):
        return self.previous == current and 0 <= now - self.prepared < MAX_AGE

    def retained(self, current, now):
        return self.previous == current and 0 <= now - self.prepared < RETENTION

    def confirmed(self, document):
        """A repeat announcement must identify the very same package AND installed inventory."""
        try:
            return bool(document) and signed_package(document, self.previous) == (
                self.version, self.package, self.index_sha)
        except (UpdateError, ValueError, TypeError, RecursionError):
            return False


def signed_package(document, previous):
    fields = updater.verify_stable(document)
    markers = [match for line in fields['body'].splitlines() if (match := updater.REFRESH_MARKER.fullmatch(line))]
    if (len(markers) != 1
            or not re.fullmatch(r'v[0-9]{1,4}(?:\.[0-9]{1,4}){2}', fields['tag_name'])):
        raise UpdateError(_MANUAL)
    release = updater.parse_release_payload(fields, previous)
    if not release['has_update']:
        raise UpdateError('已停止重复更新或降级')
    package = next(p for p in release['packages'] if p['kind'] == 'setup')
    return release['latest_version'], dict(package, mirror=True), markers[0].group(1)


def _remove_file(path):
    if fsops.has_reparse_ancestor(str(path)) or not fsops.remove_file(str(path), fsops.DeleteStats()):
        raise UpdateError(_CHANGED)


def _remove_empty(folder):
    if not fsops.has_reparse_ancestor(str(folder)) and downloads._empty(folder):
        fsops.remove_dir(str(folder))


class RefreshStore:
    def __init__(self, profile, installation: Installation, current, *, clock=time.time, transfer=downloads.download,
                 launch=winapi.shell_execute, hold=winapi.hold_update, elevated=winapi.is_admin, space=shutil.disk_usage):
        self.profile = Path(profile)
        self.installation = installation
        self.current = current
        self.root = self.profile / 'refresh' / installation.key
        self.clock = clock
        self.transfer = transfer
        self.launch = launch
        self.hold = hold
        self.elevated = elevated
        self.space = space
        self._maintained = False

    def maintain(self):
        if not self._maintained:
            from .update_cache import maintain
            maintain(self)
            self._maintained = True

    def _receipt(self, stage):
        return self.root / (stage + '.json')

    def _folder(self, pending):
        return self.root / 'updates' / pending.package['sha256']

    def _target(self, pending):
        return self._folder(pending) / pending.package['name']

    def read(self):
        """Only accept a signed release. Rebuild every filename, URL, size and hash from it."""
        for folder in (self.profile, self.root.parent, self.root):
            if not os.path.lexists(folder):
                return None
            if fsops.has_reparse_ancestor(str(folder)) or not folder.is_dir():
                raise UpdateError(_INVALID)
        stages = [stage for stage in _STAGES if os.path.lexists(self._receipt(stage))]
        if not stages:
            return None
        if len(stages) != 1:
            raise UpdateError(_INVALID)
        stage = stages[0]
        try:
            row = json.loads(read_small(self._receipt(stage)))
            previous, token = row['previous'], row['token']
            created = updater._timestamp(row['prepared'])
            if (not created or not re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){2}', previous)
                    or not re.fullmatch('[0-9a-f]{32}', token) or row['copy'] != self.root.name):
                raise UpdateError(_INVALID)
            target, package, index_sha = signed_package(row['release'], previous)
            return Pending(stage, previous, target, created, token, package, index_sha)
        except (OSError, KeyError, TypeError, ValueError, RecursionError, UpdateError):
            raise UpdateError(_INVALID) from None

    def _move(self, pending, stage):
        if self.read() != pending or os.path.lexists(self._receipt(stage)):
            raise UpdateError(_INVALID)
        self._receipt(pending.stage).rename(self._receipt(stage))

    def discard(self, pending):
        """Never sweep a directory. Clean only the signed file, this transfer's part and its receipt."""
        if self.read() != pending:
            raise UpdateError(_INVALID)
        if pending.stage == 'applying':
            if self.root.name != self.installation.key:
                raise UpdateError(_INVALID)
            from .update_recovery import retire
            snapshot = json.loads(read_small(self._receipt('applying'))).get('previous_files')
            retire(self.installation, self.current, pending, snapshot, self.elevated())
        folder = self._folder(pending)
        for directory in (folder.parent, folder):
            if os.path.lexists(directory) and fsops.has_reparse_ancestor(str(directory)):
                raise UpdateError(_INVALID)
        part = folder / f'panxu-{pending.token}.part'
        if os.path.lexists(part):
            regular(part, pending.package['size'])
            _remove_file(part)
        target = self._target(pending)
        if os.path.lexists(target):
            # Windows can change the Internet zone after a confirmed launch. Require the signed bytes
            # for disposal too, even when that alternate data stream no longer exists.
            if not downloads._content_matches(target, pending.package['size'], pending.package['sha256']):
                raise UpdateError(_CHANGED)
            _remove_file(target)
        _remove_empty(folder)
        _remove_empty(folder.parent)
        if self.read() != pending:
            raise UpdateError(_INVALID)
        _remove_file(self._receipt(pending.stage))
        self.prune()

    def prune(self):
        _remove_empty(self.root)
        _remove_empty(self.root.parent)

    def _check_space(self, package, download):
        # Staging must fit alongside the running copy. Keep headroom for normal disk activity.
        reserve = max(160 << 20, 5 * package['size'])
        if (self.space(self.installation.root).free < reserve + (package['size'] if download else 0)
                or (download and self.space(self.profile).free < package['size'] + (64 << 20))):
            raise UpdateError('可用空间不足，暂未更新。请先为新版和回退文件留出空间')

    def _begin(self, document, prepared, snapshot):
        if self.root.name != self.installation.key:
            raise UpdateError(_INVALID)
        downloads._folder(downloads._folder(self.profile, 'refresh'), self.installation.key)
        if not downloads._empty(self.root):
            raise UpdateError('更新目录有其他文件，已保留。请检查自动更新缓存')
        token = secrets.token_hex(16)
        row = {'previous': self.current, 'copy': self.installation.key, 'token': token,
               'prepared': prepared, 'release': document, 'previous_files': snapshot}
        # Flush before creating the uniquely named part. A crash cannot turn a partial file into a ready one.
        with self._receipt('preparing').open('xb') as fh:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
            fh.flush()
            os.fsync(fh.fileno())
        return self.read()

    def prepare(self, document, job):
        target, package, _ = signed_package(document, self.current)
        if self.read() is not None:
            raise UpdateError('已有待处理的更新')
        self._check_space(package, True)
        job.update(stage='preflight', stage_label='检查程序目录', total=package['size'])
        self.installation.verify(self.current, job.cancel)
        fsops.check_cancel(job.cancel)
        pending = self._begin(document, self.clock(), self.installation.snapshot())
        try:
            self.transfer(self.root, dict(package, _refresh_token=pending.token), job)
            fsops.check_cancel(job.cancel)
            self._move(pending, 'ready')
        except Exception:
            self.discard(pending)
            raise
        return target

    def _inspect(self, pending):
        count = self.installation.verify(self.current)
        if (self.installation.snapshot() != json.loads(read_small(self._receipt('ready'))).get('previous_files')
                or any(os.path.lexists(self.installation.root.parent / f'PanXu-{side}-{pending.token}')
                       for side in ('incoming', 'previous'))):
            raise UpdateError(_CHANGED)
        package = pending.package
        self._check_space(package, False)
        target = self._target(pending)
        if fsops.has_reparse_ancestor(str(target)):
            raise UpdateError(_CHANGED)
        return count, target

    @staticmethod
    def _verify_target(target, package):
        if (not downloads._marked(target)
                or not downloads._content_matches(target, package['size'], package['sha256'])):
            raise UpdateError(_CHANGED)

    def check_restart(self, pending):
        if self.root.name != self.installation.key or pending.stage != 'ready' or self.read() != pending:
            raise UpdateError(_INVALID)
        _, target = self._inspect(pending)
        with self.hold(str(target)):
            self._verify_target(target, pending.package)

    def apply(self, pending, reopen, *, confirmation=None):
        """Only the normal user's process, at a window boundary, can hand off a signed update."""
        now = self.clock()
        if (self.elevated() or self.root.name != self.installation.key or not pending or pending.stage != 'ready'
                or pending.previous != self.current or pending.prepared > now or self.read() != pending
                or not (pending.usable(self.current, now) or pending.confirmed(confirmation))):
            return False
        count, target = self._inspect(pending)
        params = ['/S', f'/PXUPDATE={self.current}', f'/PXCOUNT={count}', f'/PXPID={os.getpid()}',
                  f'/PXOPEN={int(reopen)}']
        params.append('/PXKIND=portable' if self.installation.portable else '/PXKIND=setup')
        params.append(f'/PXID={pending.token}')
        command = subprocess.list2cmdline(params)
        if self.installation.portable:
            command += f' /PXPORTABLE="{self.installation.root}"'
        # Keep the Mark of the Web and let Windows decide whether to prompt. Never runas.
        with self.hold(str(target)):
            self._verify_target(target, pending.package)
            self._move(pending, 'applying')
            if not self.launch(str(target), command):
                raise UpdateError('Windows 没有启动更新，已保留当前版本。可以手动重试')
        return True

    def finish(self, *, attempts=8, pause=time.sleep):
        """The short-lived post-exit process cannot install anything or open a window."""
        if self.elevated():
            return False
        for index in range(attempts):
            try:
                pending = self.read()
                if not pending or pending.stage != 'applying' or pending.version != self.current:
                    return False
                self.discard(pending)
                return True
            except (OSError, UpdateError):
                # The NSIS process may still have its image mapped. Retry once more at next normal launch.
                if index + 1 < attempts:
                    pause(0.25)
        return False
