"""File-system walking and deletion primitives.

Two deletion paths exist on purpose:

* ``delete_*``  permanently removes files. Only used for rule-vetted junk
  (temp files, caches) or when the user explicitly picks "直接删除".
* ``recycle``   moves user-selected items to the Recycle Bin.

Neither path ever follows a junction or symbolic link: links are skipped
while walking, and a link selected directly is removed as a link only.
"""
from __future__ import annotations

import os
import stat
import threading
import time
from dataclasses import dataclass, field

from . import winapi

REPARSE = winapi.FILE_ATTRIBUTE_REPARSE_POINT
MAX_RECORDED_FAILURES = 200


def long_path(path: str) -> str:
    """Prefix long Windows paths with \\\\?\\ so they work without LongPathsEnabled."""
    if not winapi.IS_WINDOWS or len(path) < 240 or path.startswith('\\\\?\\'):
        return path
    full = os.path.abspath(path)
    if full.startswith('\\\\'):
        return '\\\\?\\UNC\\' + full[2:]
    return '\\\\?\\' + full


def entry_attrs(entry: os.DirEntry) -> int:
    try:
        return getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0)
    except OSError:
        return 0


NAME_SURROGATE = 0x20000000  # reparse-tag bit: "this points at another name" (junction, symlink, ...)


def st_is_link(st: os.stat_result) -> bool:
    """Decide from an lstat result whether this entry is a link we must not cross.

    Cloud-file reparse points (OneDrive) are *not* links: their tag lacks the
    name-surrogate bit, so their contents are scanned normally. A reparse
    point whose tag is unknown is treated as a link, to stay on the safe side.
    """
    if stat.S_ISLNK(st.st_mode):
        return True
    if not getattr(st, 'st_file_attributes', 0) & REPARSE:
        return False
    tag = getattr(st, 'st_reparse_tag', 0)
    return not tag or bool(tag & NAME_SURROGATE)


def is_link(entry: os.DirEntry) -> bool:
    """True for symlinks, junctions and other name-surrogate reparse points."""
    try:
        if entry.is_symlink():
            return True
        return st_is_link(entry.stat(follow_symlinks=False))
    except OSError:
        return True


def path_is_link(path: str) -> bool:
    """Fails closed: anything we cannot inspect is treated as a link."""
    try:
        return st_is_link(os.lstat(long_path(path)))
    except FileNotFoundError:
        return False
    except OSError:
        return True


def read_reason(exc: Exception) -> str:
    """A path-free, stable category for failures reported by Windows or POSIX."""
    code = getattr(exc, 'winerror', None)
    if code in (32, 33) or getattr(exc, 'errno', None) == 16:
        return 'busy'
    if code == 5 or isinstance(exc, PermissionError):
        return 'denied'
    if code in (2, 3) or isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return 'missing'
    return 'unreadable'


def path_issue(path: str, *, directory=False) -> str | None:
    """Check parents first. Never probe a descendant of a junction or placeholder."""
    cur = os.path.abspath(path)
    chain = []
    while True:
        chain.append(cur)
        up = os.path.dirname(cur)
        if up == cur or not up:
            break
        cur = up
    for entry in reversed(chain):
        try:
            st = os.lstat(long_path(entry))
        except OSError as exc:
            return read_reason(exc)
        except ValueError:
            return 'unreadable'
        if st_is_link(st):
            return 'link'
        if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
            return 'offline'
        if directory and not stat.S_ISDIR(st.st_mode):
            return 'missing'
    return None


def has_reparse_ancestor(path: str) -> bool:
    return path_issue(path) is not None


def file_size(path: str, st: os.stat_result | None = None) -> int:
    """Local disk bytes, with no extra system call for ordinary files.

    Sparse/compressed Windows files use their allocated size; if the filesystem
    cannot report it, fall back to logical size. Ordinary files use logical
    size (cluster slack and shared hard-link storage are not accounted for).
    Links and online-only placeholders contribute no local bytes. ``st`` must
    come from lstat/stat(follow_symlinks=False), never a followed link.
    """
    if st is None:
        st = os.lstat(long_path(path))
    attrs = getattr(st, 'st_file_attributes', 0)
    if st_is_link(st) or attrs & winapi.CLOUD_ATTRIBUTES or not stat.S_ISREG(st.st_mode):
        return 0
    if attrs & (winapi.FILE_ATTRIBUTE_SPARSE_FILE | winapi.FILE_ATTRIBUTE_COMPRESSED):
        allocated = winapi.file_allocation_size(long_path(path))
        if allocated is not None:
            return allocated
    return st.st_size


def age_time(st: os.stat_result) -> float:
    """When a file last changed *on this machine*.

    Files unpacked from archives or installers keep an old mtime, so on Windows
    the creation time (st_birthtime, or st_ctime before Python 3.12) counts too.
    """
    if not winapi.IS_WINDOWS:
        return st.st_mtime
    created = getattr(st, 'st_birthtime', None) or st.st_ctime
    return max(st.st_mtime, created)


def remove_dir(path: str, *, reviewed=None) -> bool:
    """rmdir that also handles folders Windows marked read-only (customised folders)."""
    target = long_path(path)
    if reviewed is not None and not reviewed(path):
        return False
    try:
        os.rmdir(target)
        return True
    except PermissionError:
        if reviewed is not None and not reviewed(path):
            return False
        try:
            os.chmod(target, stat.S_IWRITE)
            if reviewed is not None and not reviewed(path):
                return False
            os.rmdir(target)
            return True
        except OSError:
            return False
    except OSError:
        return False


def error_reason(exc: OSError) -> str:
    code = getattr(exc, 'winerror', None)
    if code in (32, 33) or exc.errno == 16:
        return '正在被其他程序使用'
    if code == 5 or isinstance(exc, PermissionError):
        return '没有权限（可能需要管理员）'
    if code == 145 or exc.errno == 39:
        return '目录不为空'
    if code in (2, 3) or isinstance(exc, FileNotFoundError):
        return '已不存在'
    return exc.strerror or str(exc)


@dataclass
class DeleteStats:
    files: int = 0
    dirs: int = 0
    bytes: int = 0
    failed: int = 0
    in_use: int = 0
    failures: list = field(default_factory=list)
    outside_review: int = 0  # eligible now, but absent or different at scan time
    # Only an explicit result can establish permanent deletion. An absent
    # Windows receipt is ambiguous, and must never count as released space.
    permanent: list = field(default_factory=list)
    permanent_bytes: int = 0
    unconfirmed: list = field(default_factory=list)
    unconfirmed_bytes: int = 0
    receipt_interval: tuple[float, float] | None = None
    split_in_bin: set = field(default_factory=set)
    # Successfully removed selections: path -> (disk bytes, logical bytes, files).
    # Internal accounting for updating scans/plans; not part of the public result.
    measured: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    # recycle(): folders that went to the Recycle Bin except for files a program has open:
    # path -> {'left': files still there, 'bytes': disk bytes moved, 'files': files moved}. Their bytes and files
    # are counted above; they are not among the failures (nothing went wrong: what is in use is skipped, as the
    # cleanup rules do) and not among the paths reported as gone.
    partial: dict = field(default_factory=dict)
    # recycle(): what a running program is using and was therefore not touched at all: path -> program names
    held: dict = field(default_factory=dict)
    # recycle(): the item being moved right now and how many are done, for a progress display
    current: str = ''
    done_items: int = 0
    total_items: int = 0

    def hold(self, path: str, programs: list[str] | None = None):
        """``path`` is left exactly as it is because a program is using it (recycle()): on record with the
        program's name, counted as in use -- not as a failure."""
        names = '、'.join(programs[:3]) + (' 等' if len(programs) > 3 else '') if programs else ''
        self.in_use += 1
        self.held[path] = list(programs or [])
        if len(self.failures) < MAX_RECORDED_FAILURES:
            self.failures.append({'path': path, 'in_use': True, 'by': list(programs or []),
                                  'reason': f'「{names}」正在使用，已整个跳过' if names else '正在被其他程序使用，已整个跳过'})

    def fail(self, path: str, exc_or_reason):
        reason = exc_or_reason if isinstance(exc_or_reason, str) else error_reason(exc_or_reason)
        self.failed += 1
        if reason == '正在被其他程序使用':
            self.in_use += 1
        if len(self.failures) < MAX_RECORDED_FAILURES:
            self.failures.append({'path': path, 'reason': reason})

    def merge(self, other: 'DeleteStats'):
        self.files += other.files
        self.dirs += other.dirs
        self.bytes += other.bytes
        self.failed += other.failed
        self.outside_review += other.outside_review
        self.in_use += other.in_use
        room = MAX_RECORDED_FAILURES - len(self.failures)
        if room > 0:
            self.failures.extend(other.failures[:room])
        self.permanent.extend(other.permanent)
        self.permanent_bytes += other.permanent_bytes
        self.unconfirmed.extend(other.unconfirmed)
        self.unconfirmed_bytes += other.unconfirmed_bytes
        if other.receipt_interval:
            self.receipt_interval = other.receipt_interval
        self.split_in_bin.update(other.split_in_bin)
        self.measured.update(other.measured)
        self.partial.update(other.partial)
        self.held.update(other.held)

    def skipped(self) -> list[dict]:
        """What was left where it is because a program has it open -- not a failure: the folders that went
        except for such files (``partial``), and single files in use. {'path', 'reason', 'left'}."""
        out = [{'path': path, 'left': info['left'], 'by': [],
                'reason': ('部分内容已变化，未核对的项目已保留。' if info.get('changed') else
                          f'{info["left"]} 项正在使用，已跳过。') +
                          ('其余文件还原状态待核实' if info.get('unconfirmed') else '其余已移到回收站')}
               for path, info in self.partial.items() if not info.get('stopped')]
        out += [{'path': f['path'], 'left': 1, 'by': f.get('by', []),
                 'reason': f['reason'] if f.get('in_use') else '正在使用，已跳过'} for f in self.failures if _is_in_use(f)]
        return out

    def problems(self) -> list[dict]:
        """The failures that are not just 「in use」 (see skipped)."""
        return [f for f in self.failures if not _is_in_use(f)]

    def recycle_details(self, limit=None):
        return {'permanent': self.permanent[:limit], 'permanent_bytes': self.permanent_bytes,
                'permanent_count': len(self.permanent), 'unconfirmed': self.unconfirmed[:limit],
                'unconfirmed_count': len(self.unconfirmed), 'unconfirmed_bytes': self.unconfirmed_bytes}

    def recycle_log(self, done):
        """Index outcomes by the logged paths, including any beyond the 200 examples."""
        from .oplog import MAX_ITEMS_PER_ENTRY

        info = self.recycle_details(200)
        if not self.receipt_interval:
            return info
        items = (done + list(self.partial))[:MAX_ITEMS_PER_ENTRY]
        # Store no recycle folder names, user IDs or payload locations.
        permanent, uncertain = set(self.permanent), set(self.unconfirmed)
        info['receipt_interval'] = list(self.receipt_interval)
        info['outcomes'] = ''.join('p' if p in permanent else 's' if p in self.split_in_bin
                                   else '?' if p in uncertain else 'b' for p in items)
        return info

    def recycle_title(self, done):
        binned = len(done) + len(self.partial) - len(self.permanent) - len(self.unconfirmed)
        parts = [f'移到回收站 {binned} 项'] if binned > 0 else []
        if self.permanent:
            parts.append(f'{len(self.permanent)} 项已直接删除')
        if self.unconfirmed:
            parts.append(f'{len(self.unconfirmed)} 项还原状态待核实')
        return '，'.join(parts) or '未移入回收站'

    def as_dict(self) -> dict:
        return {'files': self.files, 'dirs': self.dirs, 'bytes': self.bytes, 'failed': self.failed,
                'in_use': self.in_use, 'failures': self.failures}


def _is_in_use(failure: dict) -> bool:
    return bool(failure.get('in_use')) or failure['reason'].endswith('正在被其他程序使用')


class Cancelled(Exception):
    pass


def check_cancel(cancel: threading.Event | None):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def remove_file(path: str, stats: DeleteStats, size: int = 0, *, reviewed=None) -> bool:
    target = long_path(path)
    try:
        # DirEntry.stat() doesn't supply a reliable link count on Windows.
        # Re-read it just before unlinking. Other names may be outside this
        # cleanup, for example an installed package hard-linked to a cache.
        st = os.lstat(target)
        if st_is_link(st) or not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
            stats.fail(path, '文件类型或本机可用状态已变化，已保留')
            return False
    except FileNotFoundError:
        return False
    except OSError as exc:
        stats.fail(path, exc)
        return False
    if reviewed is not None and not reviewed(path, st):
        stats.outside_review += 1
        return False
    shared = st.st_nlink > 1
    try:
        os.remove(target)
    except FileNotFoundError:
        return False
    except PermissionError as exc:
        # Never change attributes on a file reachable through another name.
        if shared or not getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY:
            stats.fail(path, exc)
            return False
        try:
            current = os.lstat(target)
            if (not os.path.samestat(st, current) or current.st_nlink > 1
                    or (reviewed is not None and not reviewed(path, current))):
                stats.fail(path, '文件已变化，已保留')
                return False
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            stats.fail(path, exc)
            return False
        try:
            os.remove(target)
        except OSError:
            try:
                if os.path.samestat(st, os.lstat(target)):
                    os.chmod(target, stat.S_IREAD)
            except OSError:
                pass
            stats.fail(path, exc)
            return False
    except OSError as exc:
        stats.fail(path, exc)
        return False
    stats.files += 1
    if not shared:
        stats.bytes += size
    return True


def remove_link(path: str, stats: DeleteStats) -> bool:
    """Remove a junction/symlink itself, never its target."""
    target = long_path(path)
    try:
        if os.path.isdir(target) and not os.path.islink(target):
            os.rmdir(target)  # junction: rmdir removes the link only
        else:
            os.remove(target)
    except OSError as exc:
        try:
            os.rmdir(target)
        except OSError:
            stats.fail(path, exc)
            return False
    stats.dirs += 1
    return True


def walk_files(root: str, cancel=None, recursive=True, skip_dirs: frozenset = frozenset(), skip=None, on_error=None,
               prune=None, on_omitted=None, skip_tree=None):
    """Yield (dirpath, files, subdirs) top-down; files/subdirs are DirEntry lists.

    Links are reported in neither list, so callers never cross them.
    ``skip_dirs`` holds lower-case folder names that are never entered.
    skip_tree checks a directory just before entry. Its name stays visible
    in the parent for project detection, even if its contents must be skipped.
    prune sees direct child names (even excluded markers), a root flag and the
    directory's name before anything is yielded. True protects its subtree.
    on_omitted receives a reason when an evidence search would silently lose
    coverage to a link or an offline directory. Never descend to investigate it.
    """
    stack = [root]
    while stack:
        check_cancel(cancel)
        current = stack.pop()
        if skip_tree and skip_tree(current):
            continue
        files, dirs = [], []
        try:
            if skip and skip(current):
                continue
            st = os.lstat(long_path(current))
            if st_is_link(st) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                if on_omitted:
                    on_omitted('link' if st_is_link(st) else 'offline')
                continue
            names = set() if prune else None
            with os.scandir(long_path(current)) as it:
                for index, entry in enumerate(it):
                    if index % 512 == 0:
                        check_cancel(cancel)
                    if names is not None:
                        names.add(entry.name.lower())
                    try:
                        entry_path = os.path.join(current, entry.name)
                        if skip and skip(entry_path):
                            continue
                        if is_link(entry):
                            if on_omitted:
                                on_omitted('link')
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() not in skip_dirs:
                                dirs.append(entry)
                        else:
                            files.append(entry)
                    except OSError:
                        if on_omitted:
                            on_omitted('unreadable')
                        continue
        except OSError as exc:
            if on_error:
                on_error(current, exc)
            continue
        if prune and prune(names, current == root, os.path.basename(current)):
            continue
        yield current, files, dirs
        if recursive:
            stack.extend(os.path.join(current, d.name) for d in dirs)


def delete_matching(root: str, accept, *, min_age_seconds: float = 0, remove_empty_dirs: bool = True,
                    recursive: bool = True, skip_dirs: frozenset = frozenset(), cancel=None,
                    progress=None, stats: DeleteStats | None = None, skip=None, prune=None, accept_path=None,
                    check_busy=False, reviewed=None) -> DeleteStats:
    """Permanently delete files under ``root`` for which ``accept(name)`` is true.

    ``root`` itself is never removed. Empty sub-directories older than the age
    limit are removed afterwards, deepest first. Pass ``stats`` to accumulate
    into an existing object (keeps partial results if cancelled).
    """
    stats = stats if stats is not None else DeleteStats()
    now = time.time()
    visited_dirs = []
    touched = set()
    for dirpath, files, dirs in walk_files(root, cancel, recursive=recursive, skip_dirs=skip_dirs, skip=skip,
                                          prune=prune):
        if dirpath != root and remove_empty_dirs:
            visited_dirs.append(dirpath)
        for entry in files:
            check_cancel(cancel)
            if not accept(entry.name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                continue
            age = now - age_time(st)
            if age < min_age_seconds or (accept_path and not accept_path(root, dirpath, entry.name, age)):
                continue
            path = os.path.join(dirpath, entry.name)
            if check_busy:
                idle = winapi.can_open_exclusive(long_path(path))
                if idle is not True:
                    stats.fail(path, '正在被其他程序使用' if idle is False else '无法确认占用，已保留')
                    continue
            if not remove_file(path, stats, file_size(path, st), reviewed=reviewed):
                continue
            if reviewed is not None and remove_empty_dirs:
                touched.add(dirpath)
            if progress and stats.files % 200 == 0:
                progress(stats)
    if remove_empty_dirs:
        for dirpath in sorted(visited_dirs, key=len, reverse=True):
            check_cancel(cancel)
            # Do not remove unrelated empty directories encountered by a fresh walk.
            if reviewed is not None and dirpath not in touched:
                continue
            try:
                current = os.lstat(long_path(dirpath))
                if st_is_link(current) or min_age_seconds and now - age_time(current) < min_age_seconds:
                    continue
            except OSError:
                continue
            if reviewed is not None:
                try:
                    # Never change attributes on a directory just to remove it.
                    os.rmdir(long_path(dirpath))
                except OSError:
                    continue
                touched.add(os.path.dirname(dirpath))
                stats.dirs += 1
            elif remove_dir(dirpath):
                stats.dirs += 1
    return stats


def delete_path(path: str, *, cancel=None, progress=None, stats: DeleteStats | None = None, review=None,
                file_guard=None) -> DeleteStats:
    """Permanently delete one file or directory tree (links removed as links)."""
    check_cancel(cancel)
    stats = stats if stats is not None else DeleteStats()
    if review is not None:
        return _delete_reviewed(path, review, stats, cancel, progress)
    if path_is_link(path):
        if file_guard:
            stats.fail(path, '确认后类型已变化，已保留')
        else:
            remove_link(path, stats)
        return stats
    if not os.path.isdir(long_path(path)):
        try:
            st = os.lstat(long_path(path))
            size = file_size(path, st)
        except OSError as exc:
            stats.fail(path, exc)
            return stats
        before, missed = stats.bytes, stats.outside_review
        if remove_file(path, stats, size, reviewed=file_guard):
            stats.measured[path] = (stats.bytes - before, st.st_size, 1)
        elif file_guard and stats.outside_review > missed:
            stats.fail(path, '确认后文件已变化，已保留')
        return stats
    if file_guard:
        stats.fail(path, '文件变成了文件夹，已保留')
        return stats
    dirs = []
    initial_bytes, initial_files = stats.bytes, stats.files
    logical = 0
    for dirpath, files, subdirs in walk_files(path, cancel):
        dirs.append(dirpath)
        for entry in files:
            check_cancel(cancel)
            try:
                st = entry.stat(follow_symlinks=False)
                size = file_size(os.path.join(dirpath, entry.name), st)
                file_logical = st.st_size
            except OSError:
                size = file_logical = 0
            if remove_file(os.path.join(dirpath, entry.name), stats, size):
                logical += file_logical
            if progress and stats.files and stats.files % 200 == 0:
                progress(stats)
        check_cancel(cancel)
        # Links inside the tree are removed as links so the parent can go.
        try:
            with os.scandir(long_path(dirpath)) as it:
                for entry in it:
                    check_cancel(cancel)
                    if is_link(entry):
                        remove_link(os.path.join(dirpath, entry.name), stats)
        except OSError:
            pass
    for dirpath in sorted(dirs, key=len, reverse=True):
        check_cancel(cancel)
        if remove_dir(dirpath):
            stats.dirs += 1
        elif dirpath == path and os.path.lexists(long_path(path)):
            stats.fail(path, '部分内容无法删除，目录已保留')
    if not os.path.lexists(long_path(path)):
        stats.measured[path] = (stats.bytes - initial_bytes, logical, stats.files - initial_files)
    return stats


def _delete_reviewed(path, review, stats, cancel, progress):
    """Only remove confirmed names/identities. Never sweep a new link or a late addition."""
    initial_bytes, initial_files = stats.bytes, stats.files
    missed = stats.outside_review
    logical, dirs = 0, []

    def changed(*_):
        stats.outside_review += 1

    def skip(folder):
        if not review.directory_allowed(folder):
            changed()
            return True
        return False

    for folder, files, _ in walk_files(path, cancel, skip_tree=skip, on_error=changed, on_omitted=changed):
        dirs.append(folder)
        for entry in files:
            check_cancel(cancel)
            target = os.path.join(folder, entry.name)
            try:
                st = entry.stat(follow_symlinks=False)
                size = file_size(target, st)
            except OSError as exc:
                stats.fail(target, exc)
                continue
            if remove_file(target, stats, size, reviewed=review.file_allowed):
                logical += st.st_size
            if progress and stats.files and not stats.files % 200:
                progress(stats)
    for folder in reversed(dirs):
        check_cancel(cancel)
        if remove_dir(folder, reviewed=review.directory_allowed):
            stats.dirs += 1
    if not os.path.lexists(long_path(path)):
        stats.measured[path] = (stats.bytes - initial_bytes, logical, stats.files - initial_files)
    elif stats.outside_review > missed:
        stats.fail(path, '处理时内容变化或无法核对，未确认的项目已保留。请重新扫描')
    else:
        stats.fail(path, '部分内容无法删除，目录已保留')
    return stats


def path_sizes(path: str, cancel=None) -> tuple[int, int, int]:
    """(local disk bytes, logical bytes, file count), without following links."""
    check_cancel(cancel)
    if path_is_link(path):
        return 0, 0, 0
    if not os.path.isdir(long_path(path)):
        try:
            st = os.lstat(long_path(path))
            return file_size(path, st), st.st_size, 1
        except OSError:
            return 0, 0, 0
    total = logical = count = 0
    for dirpath, files, _ in walk_files(path, cancel):
        for entry in files:
            try:
                st = entry.stat(follow_symlinks=False)
                total += file_size(os.path.join(dirpath, entry.name), st)
                logical += st.st_size
                count += 1
            except OSError:
                pass
    return total, logical, count


def path_size(path: str, cancel=None) -> tuple[int, int]:
    """(local disk bytes, file count), without following links."""
    size, _, count = path_sizes(path, cancel)
    return size, count


def _receipt_key(path):
    return os.path.normcase(os.path.abspath(path))


def _arrived_in_bin(gone, since, cancel=None):
    """Poll only metadata, once per affected volume, with one delay budget for the whole operation."""
    waiting: dict[str, set[str]] = {}
    for p in gone:
        waiting.setdefault(winapi.volume_root(p), set()).add(_receipt_key(p))
    arrived = set()
    for delay in (0, .05, .15, .4):
        if not waiting:
            break
        if delay:
            if winapi.simulation() is not None or not winapi.IS_WINDOWS:
                break
            if cancel is None:
                time.sleep(delay)
            elif cancel.wait(delay):
                break
        for vol, wanted in list(waiting.items()):
            found = winapi.recycled_since(vol, since)
            if found is None:
                del waiting[vol]
                continue
            matched = wanted.intersection(map(_receipt_key, found))
            arrived.update(matched)
            wanted.difference_update(matched)
            if not wanted:
                del waiting[vol]
    return arrived


def _classify_recycled(stats, done, pieces, since, cancel):
    roots = [*done, *stats.partial]
    names = [name for root in roots for name in pieces.get(root, (root,))]
    stats.receipt_interval = since, time.time()
    stats.split_in_bin.update(pieces)
    arrived = _arrived_in_bin(names, since, cancel)
    # Only the sandbox knows exactly which files it permanently discarded.
    simulated = winapi.simulation() is not None
    for root in roots:
        items = pieces.get(root, (root,))
        matched = sum(_receipt_key(name) in arrived for name in items)
        if items and matched == len(items):
            continue
        size = stats.partial[root]['bytes'] if root in stats.partial else stats.measured[root][0]
        if simulated and not matched and root not in pieces:
            stats.permanent.append(root)
            stats.permanent_bytes += size
        else:
            stats.unconfirmed.append(root)
            stats.unconfirmed_bytes += size
            if root in stats.partial:
                stats.partial[root]['unconfirmed'] = True


IN_USE = '正在被其他程序使用'
# A program that is running may be using a folder it is asked to give up -- a cache it reads right now. Two
# things were measured on a real PC:
# * One shell call takes a whole batch and stops at the first item it cannot move: a folder with one locked file
#   in it does not move at all (code 124), and the items after it in the batch are not processed.
# * A file a program opened while allowing others to delete it is NOT locked: Windows moves it away, and the
#   program loses a file it is using.
# So before anything moves, the Restart Manager is asked who has files of each item open (programs_using); what
# a program uses stays exactly as it is, with the program's name on record. Whatever the shell still leaves
# behind is tried again one by one. Only for folders that are a mixed bag by nature (``piecewise``: a Temp
# folder at the top of a drive) the entries nobody uses are moved one by one.
# What a question costs was measured too: about a tenth of a second when nobody uses the files, however many
# are asked about -- and roughly that much again for EVERY file somebody has open. So questions that are
# expected to say 「nobody」 are asked in large rounds, and one that said 「somebody」 is narrowed down in small
# pieces that stop at the first hit.
USE_CHECK_FILES = 20000   # files of one item the Restart Manager is asked about (most are far smaller)
USE_CHECK_CHUNK = 2000
USE_CHECK_PIECE = 100
PIECE_DEPTH = 6
PIECE_CALLS = 400


def _files_to_ask_about(path: str, cancel=None, limit: int = USE_CHECK_FILES) -> list[str]:
    if path_is_link(path):
        return []
    if not os.path.isdir(long_path(path)):
        return [path]
    files: list[str] = []
    for dirpath, entries, _ in walk_files(path, cancel):
        files.extend(os.path.join(dirpath, e.name) for e in entries)
        if len(files) >= limit:
            break
    return files[:limit]


def _ask(files: list[str], cancel=None, chunk: int = USE_CHECK_CHUNK, first_hit: bool = False) -> list[str] | None:
    """Who has any of ``files`` open. ``first_hit``: stop at the first piece somebody uses (the names are then
    those of that piece: enough to say who, and far cheaper than asking about every open file)."""
    names: list[str] = []
    for start in range(0, len(files), chunk):
        check_cancel(cancel)
        found = winapi.programs_using(files[start:start + chunk])
        if found is None:
            return None
        names.extend(n for n in found if n not in names)
        if names and first_hit:
            break
    return names


def programs_using(path: str, cancel=None, limit: int = USE_CHECK_FILES) -> list[str] | None:
    """The programs that have a file of ``path`` (a file, or a folder at any depth; links are not entered) open
    right now: [] when nobody, None when it could not be told (off Windows, the Restart Manager failed)."""
    return _ask(_files_to_ask_about(path, cancel, limit), cancel, USE_CHECK_PIECE, first_hit=True)


def programs_using_each(items: list[str], cancel=None) -> dict[str, list[str] | None]:
    """``programs_using`` for many items. One question costs about half a second whatever it asks, so the items
    are asked about together; only when somebody uses something are the items of that round asked one by one."""
    out: dict[str, list[str] | None] = {}
    round_items: list[tuple[str, list[str]]] = []
    count = 0

    def settle():
        nonlocal round_items, count
        files = [f for _, own in round_items for f in own]
        found = _ask(files, cancel, first_hit=True) if files else []
        for path, own in round_items:
            if found == [] or found is None:
                out[path] = found
            elif len(round_items) == 1:
                out[path] = found
            else:
                out[path] = _ask(own, cancel, USE_CHECK_PIECE, first_hit=True)
        round_items, count = [], 0
    for path in items:
        own = _files_to_ask_about(path, cancel)
        round_items.append((path, own))
        count += len(own)
        if count >= USE_CHECK_CHUNK:
            settle()
    if round_items:
        settle()
    return out


def _shell_recycle(items: list[str], hwnd, cancel=None, guard=None) -> tuple[dict[str, int | str], bool]:
    """Recycle ``items``: one call for all, then one each for what that left. ({path still there: the shell's
    code for it}, user aborted)."""
    if cancel is not None and cancel.is_set():
        return {p: 1223 for p in items}, True
    try:
        rc, aborted = winapi.recycle_paths(items, hwnd)
    except OSError:
        rc, aborted = -1, False
    left = [p for p in items if os.path.lexists(long_path(p))]
    if aborted or not left or len(items) == 1:
        return {p: rc for p in left}, aborted
    still: dict[str, int | str] = {}
    for index, path in enumerate(left):
        if cancel is not None and cancel.is_set():
            still.update({q: rc for q in left[index:]})
            break
        if guard and (reason := guard(path)):
            still[path] = reason
            continue
        try:
            rc, aborted = winapi.recycle_paths([path], hwnd)
        except OSError:
            rc, aborted = -1, False
        if os.path.lexists(long_path(path)):
            still[path] = rc
        if aborted:
            still.update({q: rc for q in left[index + 1:] if os.path.lexists(long_path(q))})
            break
    return still, aborted


def _recycle_pieces(folder: str, hwnd, cancel, budget: list, moved: list, depth: int = 0, verify=None) -> bool:
    """For a folder that is a mixed bag (see ``piecewise``): move its entries that nobody is using, and for a
    sub-folder that will not go, that folder's entries. What a program uses is left alone, whole. Never enters
    a link. Returns True when the user aborted in Windows' own dialog."""
    if depth and verify and verify(folder):
        return False
    try:
        with os.scandir(long_path(folder)) as entries:
            children = [os.path.join(folder, e.name) for e in entries]
    except OSError:
        return False
    if budget[0] <= 0 or (cancel is not None and cancel.is_set()):
        return False
    children = [c for c in children if len(c) < 260]
    users = programs_using_each(children, cancel)
    free = [c for c in children if not users[c]]   # nobody has it open (or it cannot be told: the shell decides)
    # A subfolder's verification can take time. Give it a separate call so
    # a different folder cannot change while waiting in the same batch.
    folders = verify.review.pieces if verify else {}
    files = [p for p in free if p not in folders]
    batches = [files[i:i + 64] for i in range(0, len(files), 64)]
    batches.extend([p] for p in free if p in folders)
    for chunk in batches:
        if budget[0] <= 0 or (cancel is not None and cancel.is_set()):
            return False
        if verify:
            chunk = [p for p in chunk if not verify(p)]
        if not chunk:
            continue
        budget[0] -= 1
        still, aborted = _shell_recycle(chunk, hwnd, cancel, verify)
        moved.extend(p for p in chunk if p not in still)
        budget[0] -= len(still)
        if aborted:
            return True
        for child in still:
            if isinstance(still[child], str):
                continue
            if depth + 1 < PIECE_DEPTH and budget[0] > 0 and os.path.isdir(long_path(child)) and not path_is_link(child):
                if _recycle_pieces(child, hwnd, cancel, budget, moved, depth + 1, verify):
                    return True
    return False


def recycle(paths: list[str], *, batch: int = 64, cancel=None, progress=None, hwnd=None,
            piecewise: set | frozenset = frozenset(), guard=None, verify_folders=None) -> tuple[DeleteStats, list[str]]:
    """Move paths to the Recycle Bin. Returns (stats, list of paths gone from their place).

    Paths must already be validated by the caller's ProtectionPolicy. ``hwnd``
    parents Windows' own "cannot recycle, delete permanently?" prompt; what the
    shell moved without a verifiable receipt is in ``stats.unconfirmed``. A
    returned path has left its original location regardless of its destination.

    What a running program is using is not touched (``stats.held``, with the program's name), and it never
    costs the other items (see the notes above). ``piecewise``: paths (``paths.key`` values are not needed, the
    strings as passed) that are a mixed bag by nature; of those, the entries nobody uses still go
    (``stats.partial``).
    """
    stats = DeleteStats()
    done: list[str] = []
    pending = []
    for path in paths:
        check_cancel(cancel)
        if guard and (reason := guard(path)):
            stats.fail(path, reason)
            continue
        if not os.path.lexists(long_path(path)):
            stats.fail(path, '已不存在')
            continue
        receipt = getattr((verify_folders or {}).get(path), 'signature', None)
        size, logical, count = receipt[1:4] if receipt else path_sizes(path, cancel)
        pending.append((path, size, logical, count))
    stats.total_items = len(pending)
    pieces = {}
    started = time.time()
    for start in range(0, len(pending), batch):
        if cancel is not None and cancel.is_set():
            for path, _, _, _ in pending[start:]:
                stats.fail(path, '已取消')
            break
        chunk = pending[start:start + batch]
        long_ones = [p for p in chunk if len(p[0]) >= 260]
        for path, _, _, _ in long_ones:
            stats.fail(path, '路径过长，回收站无法处理')
        chunk = [p for p in chunk if len(p[0]) < 260]
        if not chunk:
            continue
        stats.current = chunk[0][0]
        if progress:
            progress(stats)  # what is being moved now: one large folder can take minutes
        # who is using what, before anything moves
        try:
            users = programs_using_each([p[0] for p in chunk], cancel)
        except Cancelled:
            # Earlier batches may already have moved. Finish their receipts.
            for path, _, _, _ in pending[start:]:
                stats.fail(path, '已取消')
            break
        if guard:
            unchanged = []
            for row in chunk:
                reason = guard(row[0])
                if reason:
                    stats.fail(row[0], reason)
                    stats.done_items += 1
                else:
                    unchanged.append(row)
            chunk = unchanged
        free = [p for p in chunk if not users[p[0]]]
        # Validate each folder immediately before the shell sees it. A long
        # check of a second tree must not age the decision on the first one.
        batches, files = [], []
        for p, *_ in free:
            if verify_folders and p in verify_folders:
                batches.append([p])
            else:
                files.append(p)
        if files:
            batches.insert(0, files)
        stuck, aborted = {}, False
        for paths_now in batches:
            p = paths_now[0]
            if aborted or (cancel is not None and cancel.is_set()):
                stuck.update({q: 1223 for q in paths_now})
                continue
            if verify_folders and p in verify_folders:
                try:
                    reason = verify_folders[p](p) or (guard and guard(p))
                except Cancelled:
                    reason = '已取消'
                if reason:
                    stuck[p] = reason
                    continue
            left, aborted = _shell_recycle(paths_now, hwnd, cancel, guard)
            stuck.update(left)
        for path, size, logical, count in free:
            if path in stuck:
                continue
            stats.files += count
            stats.bytes += size
            stats.measured[path] = (size, logical, count)
            done.append(path)
        stopped = cancel is not None and cancel.is_set()
        for path, size, logical, count in chunk:
            busy = users[path]
            if not busy and path not in stuck:
                continue
            if aborted or stopped:
                stats.fail(path, '已取消')
                continue
            if isinstance(stuck.get(path), str):
                stats.fail(path, stuck[path])
                continue
            folder = os.path.isdir(long_path(path)) and not path_is_link(path)
            if not (folder and path in piecewise):
                if busy:
                    stats.hold(path, busy)
                elif stuck[path] in (124, 32):
                    # the shell found it locked although nobody was listed (or that could not be asked)
                    try:
                        stats.hold(path, programs_using(path, cancel) or [])
                    except Cancelled:
                        aborted = True
                        stats.fail(path, '已取消')
                else:
                    stats.fail(path, f'移到回收站失败（代码 {stuck[path]}）')
                continue
            stats.current = path
            if progress:
                progress(stats)
            pieces[path] = []
            try:
                verify = verify_folders.get(path) if verify_folders else None
                if verify and (reason := verify(path) or (guard and guard(path))):
                    stats.fail(path, reason)
                    continue
                aborted = _recycle_pieces(path, hwnd, cancel, [PIECE_CALLS], pieces[path], verify=verify)
            except Cancelled:
                aborted = True
            aborted = aborted or (cancel is not None and cancel.is_set())
            if not aborted and os.path.lexists(long_path(path)):
                if verify:
                    if not verify.review.directory_allowed(path):
                        verify.changed = True
                    if not verify.changed:
                        remove_dir(path, reviewed=verify.review.directory_allowed)
                else:
                    remove_dir(path)
            if verify:
                # Never infer our work from a before/after delta in an actively
                # changing directory. Account only for entries the shell moved.
                moved = sum(verify.amounts[p][0] for p in pieces[path])
                files_moved = sum(verify.amounts[p][1] for p in pieces[path])
                left = max(0, count - files_moved)
                if verify.changed:
                    stats.fail(path, '分批处理时内容发生变化，未确认的项目已保留。请重新扫描')
                    if pieces[path]:
                        stats.files += files_moved
                        stats.bytes += moved
                        stats.partial[path] = {'left': left, 'bytes': moved, 'files': files_moved, 'changed': True}
                    continue
            else:
                after, _, left = path_sizes(path) if os.path.lexists(long_path(path)) else (0, 0, 0)
                moved, files_moved = max(0, size - after), max(0, count - left)
            if not os.path.lexists(long_path(path)):
                stats.files += count
                stats.bytes += size
                stats.measured[path] = (size, logical, count)
                done.append(path)
            elif files_moved and left > 0:
                stats.files += files_moved
                stats.bytes += moved
                stats.partial[path] = {'left': left, 'bytes': moved, 'files': files_moved}
                if aborted:
                    stats.partial[path]['stopped'] = True
                else:
                    stats.in_use += 1
            elif files_moved:
                stats.files += files_moved
                stats.bytes += moved
                stats.measured[path] = (moved, logical, files_moved)
                done.append(path)
            elif aborted:
                stats.fail(path, '已取消')
            else:
                stats.hold(path, busy or [])
        stats.done_items += len(chunk)
        if progress:
            progress(stats)
        if aborted:
            if cancel is not None:
                cancel.set()  # a Windows cancellation also stops later plan stages
            for path, _, _, _ in pending[start + batch:]:
                stats.fail(path, '已取消')
            break
    if done or stats.partial:
        _classify_recycled(stats, done, pieces, started, cancel)
    return stats, done
