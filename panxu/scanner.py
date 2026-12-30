"""Space analysis: a fast, multi-threaded directory-tree scan.

Only directories are kept as nodes (with rolled-up sizes); individual files
are not stored except for the largest few thousand, which feed the large-file
view. A directory's own files are re-listed on demand when the user opens it.
Memory scales mainly with folder count, path segments and concurrent work.
"""
from __future__ import annotations

import heapq
import ntpath
import os
import queue
import stat
import threading
import time
from collections import Counter
from typing import NamedTuple

from . import folder_review, fsops, paths, winapi
from .space_protection import Boundary, denied_note

TOP_FILES = 5000
ISSUE_SAMPLES = 60  # per reason, independent of the number of scanned entries
FLAG_DENIED = 1     # any partial directory read; see read_issues for the actual cause
FLAG_LINKS = 2      # contains junctions/symlinks that were not followed
FLAG_CLOUD = 4      # contains cloud-only (online) files
FLAG_PROGRAM = 8    # contains program files (.exe / .dll) somewhere below
FLAG_EXCLUDED = 16  # part of this subtree was intentionally omitted
FLAG_OTHER_DATA = 32  # at least one file is not recognisable as cache, log or temporary data
FLAG_CONTENT_DAT = 64  # ambiguous unless confirmed as a specific old IDE cache
PROGRAM_EXTS = ('.exe', '.dll')
COVERAGE = FLAG_DENIED | FLAG_LINKS | FLAG_CLOUD | FLAG_EXCLUDED
ROLLUP = COVERAGE | FLAG_PROGRAM | FLAG_OTHER_DATA | FLAG_CONTENT_DAT
_TEMP_EXTS = frozenset(('.cache', '.tmp', '.temp', '.log', '.dmp', '.etl'))


def _cache_candidate(path: str, ext: str) -> bool:
    """A necessary condition for preselecting a whole folder, never a cleanup rule."""
    if ext in _TEMP_EXTS:
        return True
    # An arbitrary archive may be a backup. Only recognise Unity's registry cache layout.
    return ext == '.tgz' and '/unity/cache/packages/packages.unity.com/' in path.replace('\\', '/').lower()


class Node:
    __slots__ = ('name', 'parent', 'children', 'size', 'logical_size', 'files', 'dirs', 'mtime', 'changed', 'flags', 'id', '_local')

    def __init__(self, name: str, parent: 'Node | None'):
        self.name = name
        self.parent = parent
        self.children = None
        self.size = 0
        self.logical_size = 0
        self.files = 0
        self.dirs = 0
        self.mtime = 0.0
        self.changed = 0.0
        self.flags = 0
        self.id = -1
        self._local = None


READ_OPERATIONS = ('attributes', 'list', 'enumerate', 'entry', 'unknown')


class ReadSample(NamedTuple):
    node: Node
    entry: str | None
    operation: str
    winerror: int | None


def issue_area(folder, env):
    """Local display hints only. A path cannot prove the cause of an access decision."""
    drive, tail = ntpath.splitdrive(paths.key(folder))
    if len(drive) == 2 and tail == '\\system volume information':
        return 'volume'
    for base, parent in (('ProgramFiles', ''), ('ProgramFiles(x86)', ''), ('ProgramData', 'Microsoft')):
        if env.get(base) and paths.is_within(folder, ntpath.join(env[base], parent, 'Windows Defender Advanced Threat Protection')):
            return 'defender'
    for base, code in (('SystemRoot', 'windows'), ('ProgramData', 'programdata'), ('ProgramFiles', 'programs'),
                       ('ProgramFiles(x86)', 'programs'), ('USERPROFILE', 'profile')):
        if env.get(base) and paths.is_within(folder, env[base]):
            return code
    return 'other'


class _WorkerState:
    __slots__ = ('dirs', 'files', 'bytes', 'top', 'exts', 'cloud_bytes', 'cloud_files', 'denied', 'issues', 'samples', 'protected')

    def __init__(self):
        self.dirs = self.files = self.bytes = self.cloud_bytes = self.cloud_files = self.denied = 0
        self.top: list = []          # min-heap of (occupied bytes, path, mtime, logical bytes)
        self.exts: dict = {}         # ext -> [count, bytes]
        self.issues = Counter()
        self.samples = {}
        self.protected = set()

    def omit(self, node, reason):
        node.flags |= FLAG_EXCLUDED
        if isinstance(reason, Boundary):
            self.protected.add(reason)

    def read_error(self, node, exc, entry=None, *, operation='unknown'):
        if not node.flags & FLAG_DENIED:
            node.flags |= FLAG_DENIED
            self.denied += 1
            reason = fsops.read_reason(exc)
            self.issues[reason] += 1
            # One example per affected directory. Do not retain exceptions,
            # absolute path strings or tracebacks for the entire tree.
            if self.issues[reason] <= ISSUE_SAMPLES:
                code = getattr(exc, 'winerror', None)
                code = code if type(code) is int and 0 < code <= 0xffffffff else None
                self.samples.setdefault(reason, []).append(ReadSample(node, entry, operation, code))


class SpaceScan:
    def __init__(self, root: str | list[str], threads: int = 6, skip=None):
        self.multiple = isinstance(root, list)
        # Keep non-overlapping absolute roots. A virtual overview has no filesystem path.
        self.roots = []
        for p in sorted(root if self.multiple else [root], key=len):
            p = os.path.abspath(p)
            if not any(paths.is_within(p, old) for old in self.roots):
                self.roots.append(p)
        self.root_path = '' if self.multiple else self.roots[0]
        self.skip = skip
        self.threads = max(1, threads)
        self.root = Node('本机磁盘' if self.multiple else self.root_path, None)
        self.nodes: list[Node] = [self.root]
        if self.multiple:
            self.root.children = [Node(p, self.root) for p in self.roots]
            self.nodes.extend(self.root.children)
        self.top_files: list[dict] = []
        self.exts: dict = {}
        self.stats: dict = {}
        self._read_samples: dict = {}
        self.protected: list[Boundary] = []
        self.folder_marks = bytearray()
        self.local_gaps = bytearray()
        self.root_ids = {}
        self.finished_at = 0.0
        self.before_elevation = False
        self.complete = False

    # -- scanning --------------------------------------------------------------
    def run(self, cancel: threading.Event | None = None, progress=None, preview=None) -> 'SpaceScan':
        started = time.time()
        work: queue.Queue = queue.Queue()
        stop = cancel if cancel is not None else threading.Event()
        for node in (self.root.children or ()) if self.multiple else [self.root]:
            work.put((node, self.path_of(node)))
        states = [_WorkerState() for _ in range(self.threads)]

        def worker(state: _WorkerState):
            while True:
                item = work.get()
                if item is None:
                    work.task_done()
                    return
                try:
                    if not stop.is_set():
                        self._scan_dir(item[0], item[1], work, state, stop)
                except Exception as exc:  # noqa: BLE001 - one bad directory must not stop the scan
                    state.read_error(item[0], exc)
                finally:
                    work.task_done()

        threads = [threading.Thread(target=worker, args=(s,), daemon=True, name=f'scan-{i}')
                   for i, s in enumerate(states)]
        for t in threads:
            t.start()
        try:
            while work.unfinished_tasks:
                time.sleep(0.15)
                if preview:
                    preview.space(states)
                if progress:
                    progress({'dirs': sum(s.dirs for s in states), 'files': sum(s.files for s in states),
                              'bytes': sum(s.bytes for s in states), 'elapsed': time.time() - started})
        except BaseException:
            stop.set()
            raise
        finally:
            for _ in threads:
                work.put(None)
            for t in threads:
                t.join()
        fsops.check_cancel(cancel)
        self._finish(states, started, cancel)
        if preview:
            preview.space(states, force=True)
        return self

    @staticmethod
    def root_id(st):
        return st.st_dev, st.st_ino, getattr(st, 'st_birthtime_ns', None)

    def _scan_dir(self, node: Node, path: str, work: queue.Queue, state: _WorkerState, cancel=None):
        state.dirs += 1
        try:
            if self.skip and (reason := self.skip(path)):
                state.omit(node, reason)
                return
            root_stat = os.lstat(fsops.long_path(path))
            if fsops.st_is_link(root_stat):
                node.flags |= FLAG_LINKS
                return
            if getattr(root_stat, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                node.flags |= FLAG_CLOUD
                return
        except OSError as exc:
            state.read_error(node, exc, operation='attributes')
            return
        try:
            it = os.scandir(fsops.long_path(path))
            if node is self.root or (self.multiple and node.parent is self.root):
                self.root_ids[path] = self.root_id(root_stat)
        except OSError as exc:
            state.read_error(node, exc, operation='list')
            return
        children = []
        size = logical_size = files = 0
        newest = changed = 0.0
        marks = []

        def entries(iterator):
            # A directory can disappear or become unreadable mid-enumeration.
            # Keep its visible children and bytes, and mark the result incomplete.
            try:
                yield from iterator
            except OSError as exc:
                state.read_error(node, exc, operation='enumerate')

        with it as iterator:
            for index, entry in enumerate(entries(iterator)):
                if cancel is not None and index & 1023 == 0 and cancel.is_set():
                    break
                # Prune before querying attributes. A policy omission is not a failed read.
                child_path = os.path.join(path, entry.name)
                if self.skip and (reason := self.skip(child_path)):
                    state.omit(node, reason)
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    state.read_error(node, exc, entry.name, operation='entry')
                    continue
                if fsops.st_is_link(st):
                    node.flags |= FLAG_LINKS
                    continue
                if stat.S_ISDIR(st.st_mode):
                    child = Node(entry.name, node)
                    children.append(child)
                    self.nodes.append(child)  # list.append is atomic; child index > parent index
                    work.put((child, child_path))
                    continue
                attrs = getattr(st, 'st_file_attributes', 0)
                logical_size += st.st_size
                files += 1
                state.files += 1
                if attrs & winapi.CLOUD_ATTRIBUTES:
                    node.flags |= FLAG_CLOUD
                    state.cloud_bytes += st.st_size
                    state.cloud_files += 1
                    continue  # online-only: occupies no local space
                marks.append(folder_review.member(entry.name, st))
                file_path = child_path
                fsize = fsops.file_size(file_path, st)
                size += fsize
                state.bytes += fsize
                if st.st_mtime > newest:
                    newest = st.st_mtime
                changed = max(changed, fsops.age_time(st))
                ext = os.path.splitext(entry.name)[1].lower()
                if ext in PROGRAM_EXTS:
                    node.flags |= FLAG_PROGRAM
                if ext == '.dat' and entry.name.lower() == 'content.dat':
                    node.flags |= FLAG_CONTENT_DAT
                elif not node.flags & FLAG_OTHER_DATA and not _cache_candidate(file_path, ext):
                    node.flags |= FLAG_OTHER_DATA
                slot = state.exts.get(ext)
                if slot is None:
                    state.exts[ext] = [1, fsize]
                else:
                    slot[0] += 1
                    slot[1] += fsize
                if len(state.top) < TOP_FILES:
                    heapq.heappush(state.top, (fsize, file_path, st.st_mtime, st.st_size))
                elif fsize > state.top[0][0]:
                    heapq.heapreplace(state.top, (fsize, file_path, st.st_mtime, st.st_size))
        node.children = children or None
        node.size = size
        node.logical_size = logical_size
        node.files = files
        node.mtime = newest
        node.changed = changed
        node._local = folder_review.local_mark(root_stat, marks)

    def folder_mark(self, node):
        """Metadata only. An incomplete or modified tree has no usable approval."""
        if node is None or node.id < 0 or node.flags & COVERAGE:
            return None
        offset = node.id * folder_review.WIDTH
        block = self.folder_marks[offset:offset + folder_review.WIDTH]
        if len(block) == folder_review.WIDTH and any(block):
            return block.hex()
        return None

    def _folder_count(self) -> int:
        # The roll-up counts descendants. Only a real root is also a scanned
        # folder. Detached nodes retain their IDs but are no longer included.
        return self.root.dirs if self.multiple else self.root.dirs + 1

    def _finish(self, states, started, cancel=None):
        nodes = self.nodes
        # Distinguish this directory's own gaps from its children's after roll-up.
        self.local_gaps = bytearray(len(nodes))
        for index, node in enumerate(nodes):
            if not index % 4096:
                fsops.check_cancel(cancel)
            node.id = index
            self.local_gaps[index] = node.flags & COVERAGE
        width = folder_review.WIDTH
        self.folder_marks = bytearray(width * len(nodes))
        for node in reversed(nodes):  # children always come after their parent
            # Retain a single packed digest per directory, never a full disk file index.
            if not node.id % 4096:
                fsops.check_cancel(cancel)
            if node._local and node.children:
                node._local = folder_review.tree_mark(node._local, [(c.name, c._local) for c in node.children])
            parent = node.parent
            if parent is not None:
                parent.size += node.size
                parent.logical_size += node.logical_size
                parent.files += node.files
                parent.dirs += 1 + node.dirs
                if node.mtime > parent.mtime:
                    parent.mtime = node.mtime
                parent.changed = max(parent.changed, node.changed)
                parent.flags |= node.flags & ROLLUP
        for node in nodes:
            if not node.id % 4096:
                fsops.check_cancel(cancel)
            if node._local:
                self.folder_marks[width * node.id:width * (node.id + 1)] = node._local
                node._local = None
            if node.children:
                node.children.sort(key=lambda n: n.size, reverse=True)
                node.children = tuple(node.children)
        merged = []
        exts: dict = {}
        for s in states:
            for reason, samples in s.samples.items():
                group = self._read_samples.setdefault(reason, [])
                group.extend(samples[:ISSUE_SAMPLES - len(group)])
            merged.extend(s.top)
            for ext, (count, size) in s.exts.items():
                slot = exts.setdefault(ext, [0, 0])
                slot[0] += count
                slot[1] += size
        merged = heapq.nlargest(TOP_FILES, merged)
        self.top_files = [{'path': p, 'size': size, 'logical_size': logical, 'mtime': mtime}
                          for size, p, mtime, logical in merged]
        self.exts = exts
        # Only the finite, built-in location catalogue can contribute here.
        self.protected = sorted(set().union(*(s.protected for s in states)), key=lambda b: (b.title, paths.key(b.path)))
        self.stats = {
            'dirs': self._folder_count(), 'files': self.root.files, 'bytes': self.root.size,
            'logical_bytes': self.root.logical_size,
            'cloud_files': sum(s.cloud_files for s in states), 'cloud_bytes': sum(s.cloud_bytes for s in states),
            'read_issues': dict(sum((s.issues for s in states), Counter())),
            'protected': len(self.protected),
            'denied': sum(s.denied for s in states), 'seconds': round(time.time() - started, 1),
            'roots': list(self.roots),
            'incomplete': bool(self.root.flags & COVERAGE),
        }
        fsops.check_cancel(cancel)
        self.finished_at = time.time()
        self.complete = True

    # -- queries -----------------------------------------------------------------
    def treemap(self, node, kind_of, *, depth=2, max_items=160) -> dict:
        """Budget real folders breadth first. Summary tiles conserve bytes at each depth."""
        def tile(n):
            return {'id': n.id, 'name': n.name, 'size': n.size, 'kind': kind_of(n),
                    'has_children': bool(n.children)}

        root = tile(node)
        layer = [(node, root)]
        remaining = min(320, max(1, int(max_items)))
        for level in range(min(3, max(0, int(depth)))):
            following = []
            for n, item in layer:
                if not remaining or not n.size:
                    continue
                kids = []
                own_bytes, own_files = n.size, n.files
                folded = count = 0
                for c in n.children or ():
                    own_bytes -= c.size
                    own_files -= c.files
                    if not c.size:
                        continue
                    if remaining and ((not level and len(kids) < 12) or c.size >= n.size * 0.004):
                        remaining -= 1
                        child = tile(c)
                        kids.append(child)
                        following.append((c, child))
                    else:
                        folded += c.size
                        count += 1
                if own_bytes > 0 and not (self.multiple and n is self.root):
                    kids.append({'id': None, 'name': '本层文件', 'size': own_bytes,
                                 'kind': 'direct', 'count': max(0, own_files)})
                if folded:
                    kids.append({'id': None, 'name': '其余文件夹', 'size': folded,
                                 'kind': 'folded', 'count': count})
                if kids:
                    item['children'] = sorted(kids, key=lambda k: k['size'], reverse=True)
            layer = following
            if not layer or not remaining:
                break
        return root

    def read_samples(self, env=None) -> list[dict]:
        """Expand examples only for the local drill-down, never for stats or logs."""
        rows = []
        for reason, samples in self._read_samples.items():
            for node, entry, operation, code in samples:
                folder = self.path_of(node)
                row = {'reason': reason, 'path': os.path.join(folder, entry) if entry else folder,
                       'folder': folder, 'entry': bool(entry), 'operation': operation}
                if code is not None:
                    row['winerror'] = code
                if reason == 'denied' and env is not None:
                    row['area'] = issue_area(folder, env)
                    if note := denied_note(folder, env):
                        row['note'] = note
                rows.append(row)
        return sorted(rows, key=lambda row: (row['reason'], row['path'].casefold()))

    def node(self, node_id: int) -> Node:
        if not isinstance(node_id, int) or not 0 <= node_id < len(self.nodes):
            raise KeyError(node_id)
        return self.nodes[node_id]

    def path_of(self, node: Node) -> str:
        if self.multiple and node is self.root:
            return ''
        parts = []
        while node.parent is not None and not (self.multiple and node.parent is self.root):
            parts.append(node.name)
            node = node.parent
        return os.path.join(node.name, *reversed(parts)) if parts else node.name

    def find(self, path: str) -> Node | None:
        """Locate the node for an absolute path inside this scan (case-insensitive)."""
        if not path:
            return None
        root = self.root
        if self.multiple:
            root = next((n for n in self.root.children or () if paths.is_within(path, n.name)), None)
            if root is None:
                return None
        try:
            rel = os.path.relpath(os.path.abspath(path), self.path_of(root))
        except ValueError:  # different drive / UNC share
            return None
        if rel == '.':
            return root
        if rel == '..' or rel.startswith('..' + os.sep):
            return None
        node = root
        for part in rel.split(os.sep):
            low = part.lower()
            node = next((c for c in node.children or () if c.name.lower() == low), None)
            if node is None:
                return None
        return node

    def ancestors(self, node: Node) -> list[Node]:
        chain = []
        while node is not None:
            chain.append(node)
            node = node.parent
        return chain[::-1]

    def own_files(self, node: Node, limit: int = 300, *, issues: dict | None = None) -> tuple[list[dict], int, int]:
        """List a directory's files live: (largest ``limit`` files, total count, rest bytes)."""
        path = self.path_of(node)
        if not path:  # virtual drive overview
            return [], 0, 0
        if issues is None:
            issues = {}
        reason = 'excluded_path' if self.skip and self.skip(path) else fsops.path_issue(path, directory=True)
        if reason:
            issues.update(read_issue=reason, unavailable=True)
            return [], 0, 0
        limit = max(0, int(limit))
        top = []
        count = total = 0
        try:
            with os.scandir(fsops.long_path(path)) as it:
                for entry in it:
                    file_path = os.path.join(path, entry.name)
                    if self.skip and self.skip(file_path):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        issues.setdefault('read_issue', fsops.read_reason(exc))
                        continue
                    if stat.S_ISDIR(st.st_mode) or fsops.st_is_link(st):
                        continue
                    attrs = getattr(st, 'st_file_attributes', 0)
                    cloud = bool(attrs & winapi.CLOUD_ATTRIBUTES)
                    size = 0 if cloud else fsops.file_size(file_path, st)
                    count += 1
                    total += size
                    if not limit or (len(top) == limit and size <= top[0][0]):
                        continue
                    # Prefer earlier entries on ties, exactly like a stable full sort.
                    item = (size, -count, {'name': entry.name, 'path': file_path, 'size': size,
                                           'logical_size': st.st_size, 'mtime': st.st_mtime, 'cloud': cloud})
                    if len(top) < limit:
                        heapq.heappush(top, item)
                    else:
                        heapq.heapreplace(top, item)
        except OSError as exc:
            issues.update(read_issue=fsops.read_reason(exc), unavailable=not count)
        rows = [item[2] for item in sorted(top, reverse=True)]
        return rows, count, total - sum(row['size'] for row in rows)

    def ext_summary(self) -> list[dict]:
        cats: dict = {}
        for ext, (count, size) in self.exts.items():
            cat = paths.category_of('x' + ext)
            slot = cats.setdefault(cat, {'category': cat, 'label': paths.category_label(cat), 'count': 0, 'bytes': 0,
                                         'top_exts': []})
            slot['count'] += count
            slot['bytes'] += size
            slot['top_exts'].append((size, ext or '(无扩展名)'))
        out = sorted(cats.values(), key=lambda c: c['bytes'], reverse=True)
        for c in out:
            c['top_exts'] = [e for _, e in sorted(c['top_exts'], reverse=True)[:6]]
        return out

    def search_dirs(self, query: str, limit: int = 60) -> tuple[list[Node], int]:
        """Find live directories matching ``query`` (by folder name, or full path when ``\\`` is in ``query``),
        sorted largest first."""
        q = (query or '').strip().lower().replace('/', '\\')
        if not q:
            return [], 0
        by_path = '\\' in q or ':' in q
        roots = (self.root.children or ()) if self.multiple else (self.root,)
        count = 0

        def matches():
            nonlocal count
            # Keep one iterator per level, even if a folder has millions of siblings.
            stack = [(reversed(roots), '')]
            while stack:
                nodes, prefix = stack[-1]
                node = next(nodes, None)
                if node is None:
                    stack.pop()
                    continue
                value = prefix + node.name.lower() if by_path else node.name.lower()
                if q in value and (by_path or node is not self.root):
                    count += 1
                    yield node
                if node.children:
                    stack.append((reversed(node.children), value.rstrip('\\') + '\\' if by_path else ''))

        top = heapq.nlargest(max(1, int(limit)), matches(), key=lambda n: n.size)
        return top, count

    def remove_path(self, path: str, removed_bytes: int, removed_files: int, logical_size: int | None = None):
        self.remove_paths([path], {path: (removed_bytes, logical_size, removed_files)})

    def remove_paths(self, removed: list[str], measured: dict | None = None):
        """Update a batch once. Never charge a changed file to its siblings or subfolders."""
        by_key = {paths.key(p): p for p in removed}
        gone = set(by_key)
        parents = {}
        volume_roots = {paths.key(n.name) for n in self.root.children or ()} if self.multiple else set()
        for key, path in by_key.items():
            if key in volume_roots:
                parents.setdefault('', ('', {}))[1][key] = path
                continue
            parent = os.path.dirname(path.rstrip('\\/'))
            if not parent or paths.within_any(parent, gone):
                continue  # A removed ancestor already accounts for this subtree.
            parents.setdefault(paths.key(parent), (parent, {}))[1][key] = path
        if not parents:
            return

        # Only the largest files are individually indexed. Reserve their scanned
        # bytes before trying to account for files outside that bounded list.
        indexed, reserved, keep = {}, {}, []
        changes = {}

        def type_change(path, size):
            slot = changes.setdefault(os.path.splitext(path)[1].lower(), [0, 0])
            slot[0] += 1
            slot[1] += size

        for f in self.top_files:
            key = paths.key(f['path'])
            indexed[key] = f
            folder = paths.key(os.path.dirname(f['path']))
            used, logical, count = reserved.get(folder, (0, 0, 0))
            reserved[folder] = used + f['size'], logical + f['logical_size'], count + 1
            if paths.key_within_any(key, gone):
                type_change(f['path'], f['size'])
            else:
                keep.append(f)

        touched = set()
        removed_count = 0
        for parent, targets in parents.values():
            node = self.find(parent) if parent else self.root
            if node is None:
                continue
            children = node.children or ()
            known, lengths, indexed_count = reserved.get(paths.key(parent), (0, 0, 0))
            own, logical, count = node.size - known, node.logical_size - lengths, node.files - indexed_count
            used_drop = logical_drop = file_drop = dir_drop = 0
            remaining = []
            for child in children:
                own -= child.size
                logical -= child.logical_size
                count -= child.files
                if targets.pop(paths.key(os.path.join(parent, child.name)), None) is None:
                    remaining.append(child)
                else:
                    used_drop += child.size
                    logical_drop += child.logical_size
                    file_drop += child.files
                    dir_drop += 1 + child.dirs
            if dir_drop:
                node.children = tuple(remaining) or None
            for key, path in targets.items():
                if key in indexed:
                    row = indexed[key]
                    used_drop += row['size']
                    logical_drop += row['logical_size']
                    file_drop += 1
                    continue
                # The live listing can include files created after the scan.
                # Use measured sizes only if they fit the unindexed direct files.
                used, length, n = (measured or {}).get(path, (0, None, 0))
                length = used if length is None else length
                if (n != 1 or count <= 0 or not 0 <= used <= own or not 0 <= length <= logical
                        or (count == 1 and (used, length) != (own, logical))):
                    self.stats['needs_rescan'] = True
                    continue
                own -= used
                logical -= length
                count -= 1
                used_drop += used
                logical_drop += length
                file_drop += 1
                type_change(path, used)
                self.stats['estimated_change'] = True
            removed_count += file_drop
            while node is not None:
                node.size -= used_drop
                node.logical_size -= logical_drop
                node.files -= file_drop
                node.dirs -= dir_drop
                touched.add(node)
                node = node.parent
        if not touched:
            return
        self.top_files = keep
        for node in touched:
            offset = node.id * folder_review.WIDTH
            if offset + folder_review.WIDTH <= len(self.folder_marks):
                self.folder_marks[offset:offset + folder_review.WIDTH] = bytes(folder_review.WIDTH)
            if node.children:
                node.children = tuple(sorted(node.children, key=lambda c: c.size, reverse=True))

        # Per-extension totals have no per-folder index. If a subtree was only
        # partly indexed, keep the last consistent breakdown and label it.
        if not self.stats.get('types_stale'):
            if (sum(n for n, _ in changes.values()) != removed_count
                    or any(ext not in self.exts or n > self.exts[ext][0] or size > self.exts[ext][1]
                           or (n == self.exts[ext][0] and size != self.exts[ext][1])
                           for ext, (n, size) in changes.items())):
                self.stats['types_stale'] = True
            else:
                for ext, (n, size) in changes.items():
                    slot = self.exts[ext]
                    slot[0] -= n
                    slot[1] -= size
                    if not slot[0]:
                        del self.exts[ext]
        self.stats.update(bytes=self.root.size, logical_bytes=self.root.logical_size, files=self.root.files,
                          dirs=self._folder_count(),
                          revision=self.stats.get('revision', 0) + 1)
