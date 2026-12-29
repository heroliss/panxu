"""Local, ephemeral evidence for one whole-folder decision.

The space scanner records a compact metadata digest per directory, with no
extra opens for individual files. Only a selected subtree is revisited. Its
confirmation also includes the live file identities that DirEntry.stat on
Windows cannot supply. No content reads, removal or persisted inventories.
"""
from __future__ import annotations

import hashlib
import os
import stat
import time
from dataclasses import dataclass

from . import file_review, fsops, paths, winapi

WIDTH = 16
CHANGED = '文件夹或深层内容已变化，已保留整个目录。请重新扫描后核对'
INCOMPLETE = '有位置无法读取，已保留整个目录。请在「空间分析」重新扫描'
UNREVIEWED = '整目录核对已失效，已保留。请重新选择后确认'
MISSING = '原位置已变化或不再是文件，已保留。请重新检查'
LIMIT = '文件太多，无法逐份核对，已保留。请选择更小的子目录'
RISK_MARKERS = frozenset({'.git', '.hg', '.svn', 'cargo.toml', 'package.json', 'pyproject.toml',
                          'projectsettings', 'project.godot', 'cmakelists.txt'})


def _hash(*parts):
    return hashlib.blake2b(repr(parts).encode('utf-8', 'surrogatepass'), digest_size=WIDTH).digest()


def _born(st):
    return getattr(st, 'st_birthtime_ns', st.st_ctime_ns)


def member(name, st):
    """Same stat source at both ends. Use the exact spelling, including case."""
    return _hash(name, st.st_mode, st.st_size, st.st_mtime_ns, _born(st), getattr(st, 'st_file_attributes', 0))


def _directory_stamp(st):
    return (st.st_dev, st.st_ino, st.st_mtime_ns, _born(st), getattr(st, 'st_file_attributes', 0))


def local_mark(st, files):
    files.sort()
    h = hashlib.blake2b(digest_size=WIDTH)
    h.update(_hash(*_directory_stamp(st), len(files)))
    for digest in files:
        h.update(digest)
    return h.digest()


def tree_mark(local, children):
    """A child's name is bound to its full subtree. Enumeration order is immaterial."""
    if not local:
        return None
    if not children:
        return local
    h = hashlib.blake2b(local, digest_size=WIDTH, person=b'PanXu-folder-v1')
    for name, digest in sorted(children):
        if not digest:
            return None
        h.update(_hash(name, digest))
    return h.digest()


class Unverified(Exception):
    pass


def _unsafe(code):
    reason = {'link': '包含链接或重解析点', 'offline': '包含未下载的云端内容',
              'excluded': '包含排除项或受保护的位置', 'denied': '有位置拒绝访问',
              'special': '包含无法确认类型的文件'}.get(code)
    raise Unverified(reason + '，已保留整个目录。请改选可核对的子项' if reason else INCOMPLETE)


def _dir_id(path, st):
    # Deleting a reviewed child changes a directory's mtime/ctime. Its identity must still match.
    return _hash(path, st.st_dev, st.st_ino, getattr(st, 'st_birthtime_ns', None))


@dataclass
class Evidence:
    mark: str
    size: int
    logical_size: int
    files: int
    dirs: int
    newest: float
    risk: str
    inventory: file_review.FileReview | None
    folders: set
    pieces: dict

    def signature(self):
        return (self.mark, self.size, self.logical_size, self.files, self.dirs,
                self.inventory['inventory'] if self.inventory is not None else None)

    def directory_allowed(self, path):
        if fsops.path_issue(path, directory=True):
            return False
        try:
            current = os.lstat(fsops.long_path(path))
        except OSError:
            return False
        return stat.S_ISDIR(current.st_mode) and _dir_id(path, current) in self.folders

    def file_allowed(self, path, st):
        return (self.inventory is not None and self.inventory.allows(path, st)
                and self.directory_allowed(os.path.dirname(path)))


def inspect(root, *, cancel=None, skip=None, strong=False, progress=None, pieces=False, empty=False):
    """Rebuild just the selected subtree. Anything omitted invalidates the entire operation."""
    if not os.path.isabs(root) or fsops.path_issue(root, directory=True):
        raise Unverified(CHANGED)
    size = logical = count = 0
    newest = next_report = 0.0
    risk = ''
    inventory = file_review.Inventory() if strong else None
    folders, pending, subtree = set(), [], {}

    def excluded(path):
        if skip and skip(path):
            _unsafe('excluded')
        return False

    def before_folder(path):
        issue = fsops.path_issue(path, directory=True)
        if issue:
            _unsafe(issue)
        return False

    def failed(_path, exc):
        _unsafe(fsops.read_reason(exc))

    try:
        for folder, files, children in fsops.walk_files(root, cancel, on_error=failed, skip=excluded,
                                                        skip_tree=before_folder, on_omitted=_unsafe):
            st = os.lstat(fsops.long_path(folder))
            if not st.st_ino or fsops.st_is_link(st) or not stat.S_ISDIR(st.st_mode):
                raise Unverified(CHANGED)
            if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                _unsafe('offline')
            if empty and files:
                raise Unverified('空文件夹已有文件，已保留。请重新检查')
            if strong:
                folders.add(_dir_id(folder, st))
            if any(d.name.lower() in RISK_MARKERS for d in children):
                risk = '含工程标记，可能影响项目的运行或版本管理'
            marks = []
            for entry in files:
                fsops.check_cancel(cancel)
                path = os.path.join(folder, entry.name)
                item = entry.stat(follow_symlinks=False)
                if fsops.st_is_link(item):
                    _unsafe('link')
                if getattr(item, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                    _unsafe('offline')
                if not stat.S_ISREG(item.st_mode):
                    _unsafe('special')
                if strong:
                    live = os.lstat(fsops.long_path(path))
                    if (item.st_size, item.st_mtime_ns) != (live.st_size, live.st_mtime_ns):
                        raise Unverified(CHANGED)
                    accepted = inventory.add(path, live)
                    if not accepted:
                        raise Unverified(LIMIT if inventory.overflow else INCOMPLETE)
                name = entry.name.lower()
                if name in RISK_MARKERS or name.endswith(('.sln', '.csproj')):
                    risk = '含工程标记，可能影响项目的运行或版本管理'
                elif not risk and name.endswith(('.exe', '.dll', '.sys')):
                    risk = '含程序文件，移走后软件可能无法启动'
                marks.append(member(entry.name, item))
                count += 1
                logical += item.st_size
                size += fsops.file_size(path, item)
                newest = max(newest, item.st_mtime)
                if progress and not count % 128 and time.monotonic() >= next_report:
                    progress(count, len(pending) + 1, size)
                    next_report = time.monotonic() + .18
            if progress and time.monotonic() >= next_report:
                progress(count, len(pending) + 1, size)
                next_report = time.monotonic() + .18
            pending.append((folder, _directory_stamp(st), local_mark(st, marks), [d.name for d in children]))
    except OSError as exc:
        _unsafe(fsops.read_reason(exc))
    # A parent can change while one of its descendants is being inspected.
    # Recheck it on the way back, including the top-level directory last.
    for folder, stamp, local, names in reversed(pending):
        fsops.check_cancel(cancel)
        try:
            if fsops.path_issue(folder, directory=True) or stamp != _directory_stamp(os.lstat(fsops.long_path(folder))):
                raise Unverified(CHANGED)
        except OSError as exc:
            _unsafe(fsops.read_reason(exc))
        digest = tree_mark(local, [(name, subtree.get(os.path.join(folder, name))) for name in names])
        if not digest:
            raise Unverified(INCOMPLETE)
        subtree[folder] = digest
    if root not in subtree or fsops.path_issue(root, directory=True):
        raise Unverified(CHANGED)
    result = Evidence(subtree[root].hex(), size, logical, count, len(pending) - 1, newest, risk,
                      inventory.finish({}) if inventory is not None else None, folders, subtree if pieces else {})
    fsops.check_cancel(cancel)
    return result


@dataclass(frozen=True)
class Approval:
    path: str
    version: str
    signature: tuple
    permanent: bool
    source: str
    generation: tuple
    created: float

    def valid(self, path, source, generation):
        return (path == self.path and source == self.source and generation == self.generation
                and 0 <= time.monotonic() - self.created < 15 * 60)


class FolderGuard:
    """Called after usage checks. At no point may a confirmation expand its scope."""

    def __init__(self, policy, path, cancel, *, mark=None, signature=None, skip=None, empty=False,
                 pieces=False, permanent=False, progress=None):
        self.policy = policy
        self.root = path
        self.cancel = cancel
        self.mark = mark
        self.signature = signature
        self.skip = skip
        self.empty = empty
        self.pieces = pieces
        self.permanent = permanent
        self.progress = progress
        self.review = None
        self.changed = False
        self.amounts = {}

    def __call__(self, path):
        reason = self._verify(path)
        if reason and self.pieces:
            self.changed = True
        return reason

    def _verify(self, path):
        fsops.check_cancel(self.cancel)
        if reason := self.policy.reason(path):
            return reason
        if path != self.root:
            if not self.pieces or not self.review or not paths.is_within(path, self.root):
                return UNREVIEWED
            # A busy Temp root can be split. Only entries from its verified
            # snapshot may be retried, including each subdirectory's subtree.
            digest = self.review.pieces.get(path)
            if not digest:
                current, _ = file_review.manual_target(path)
                if not current or not self.review.file_allowed(path, current):
                    return CHANGED
                self.amounts[path] = (fsops.file_size(path, current), 1)
                return None
            expected = digest.hex()
        else:
            expected = self.mark
        if not (expected or self.empty):
            return UNREVIEWED
        try:
            evidence = inspect(path, cancel=self.cancel, skip=self.skip, strong=self.signature is not None or self.pieces,
                               pieces=self.pieces and path == self.root, empty=self.empty, progress=self.progress)
        except Unverified as exc:
            return str(exc)
        if not expected:
            return UNREVIEWED
        if expected != evidence.mark:
            return CHANGED
        if path == self.root:
            if self.signature is not None and self.signature != evidence.signature():
                return CHANGED
            if self.pieces or self.permanent:
                self.review = evidence
        elif self.pieces:
            self.amounts[path] = (evidence.size, evidence.files)
        return None
