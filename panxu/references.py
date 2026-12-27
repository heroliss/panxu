"""Local, bounded reference searches. A paused search retains paths and counts only."""
from __future__ import annotations

import os
import stat
import time
from collections import Counter, deque

from . import fsops, paths, winapi

BUILD_DIRS = {'out', 'dist', 'build', 'target', 'bin', 'obj', 'release', 'debug', '.next', '.nuxt', '.godot', 'coverage'}
REF_EXTS = {
    '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.json', '.css', '.scss', '.sass', '.less', '.html', '.htm', '.vue',
    '.svelte', '.astro', '.md', '.mdx', '.txt', '.py', '.ipynb', '.rb', '.php', '.java', '.kt', '.kts', '.gradle',
    '.cs', '.csproj', '.vb', '.c', '.cc', '.cpp', '.h', '.hpp', '.go', '.rs', '.swift', '.dart', '.lua', '.gd',
    '.tscn', '.tres', '.godot', '.unity', '.prefab', '.asset', '.mat', '.meta', '.xml', '.yaml', '.yml', '.toml',
    '.ini', '.cfg', '.conf', '.properties', '.plist', '.sh', '.bat', '.cmd', '.ps1', '.sql', '.csv', '.tex', '.svg',
    '.ass', '.srt', '.vtt', '.cmake', '.mk'}
REF_SKIP_DIRS = {'node_modules', '.git', '.svn', '.hg', '__pycache__', '.venv', 'venv', '.cache'} | BUILD_DIRS
REF_IGNORE_BIG_FILES = {'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'cargo.lock', 'composer.lock', 'poetry.lock'}
REF_MAX_FILE = 2 * 1024 * 1024
REF_MAX_FILES = 20000
REF_MAX_BYTES = 200 * 1024 * 1024
REF_SLICE_SECONDS = 0.15


def decode_source(raw: bytes) -> str:
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16', 'ignore')
    if b'\x00' in raw[:512]:
        try:
            return raw.decode('utf-16-le')
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('gb18030', 'ignore')


def _eligible(name):
    lower = name.lower()
    return not lower.startswith(paths.PROFILE_REGISTRY_PREFIXES) and os.path.splitext(lower)[1] in REF_EXTS


def _stamp(st):
    return st.st_size, st.st_mtime_ns


class _Location:
    """Walk one directory at a time. No generator, open handle or source text survives a pause."""

    def __init__(self, root, files):
        self.root = root
        self.directories = [root]
        self.sources = deque()
        self.issues = set()
        self.searched = self.bytes = 0
        self.hits = Counter()
        self.examples = {}
        self.self_hits = set()
        self.children = []
        self.parents = ()
        self.pause_reason = 'timeout'
        # Common suffixes eliminate most substring searches in asset-heavy projects.
        self.suffixes = {}
        for name in {os.path.basename(f['path']).lower() for f in files}:
            self.suffixes.setdefault(os.path.splitext(name)[1], []).append(name)

    @property
    def finished(self):
        return not self.directories and not self.sources

    def scope(self):
        """Include a child only after actually reaching it through this location's safe walk."""
        stack = [self]
        while stack:
            loc = stack.pop()
            yield loc
            stack.extend(loc.children)

    def coverage(self):
        locations = list(self.scope())
        finished = all(loc.finished for loc in locations)
        return {'searched': sum(loc.searched for loc in locations), 'bytes': sum(loc.bytes for loc in locations),
                'finished': finished, 'complete': finished and not any(loc.issues for loc in locations)}

    def _list(self, skip, cancel, shared):
        folder = self.directories[-1]
        child = shared.get(os.path.normcase(os.path.abspath(folder))) if shared else None
        if skip and skip(folder):
            self.issues.add('excluded')
        elif child is not None and self in child.parents:
            if fsops.has_reparse_ancestor(folder):
                self.issues.add('link')
            else:
                self.children.append(child)
        elif fsops.has_reparse_ancestor(os.path.dirname(os.path.abspath(folder))):
            self.issues.add('link')
        else:
            # Check exclusions on directories before descent and on eligible
            # files before opening. Dependencies and build output are outside
            # the documented scope; don't turn .git into a user exclusion.
            def denied(_path, _exc):
                self.issues.add('unreadable')

            for _, files, dirs in fsops.walk_files(folder, cancel, recursive=False, skip_dirs=REF_SKIP_DIRS,
                                                   on_error=denied, on_omitted=self.issues.add):
                if paths.sandbox_layout([e.name for e in files], [e.name for e in dirs]):
                    self.issues.add('excluded')
                    break
                sources = []
                for i, entry in enumerate(files):
                    if not i % 256:
                        fsops.check_cancel(cancel)
                    if not _eligible(entry.name):
                        continue
                    path = os.path.join(folder, entry.name)
                    if skip and skip(path):
                        self.issues.add('excluded')
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        self.issues.add('unreadable')
                        continue
                    if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        self.issues.add('offline')
                    elif st.st_size > REF_MAX_FILE:
                        if entry.name.lower() not in REF_IGNORE_BIG_FILES:
                            self.issues.add('large')
                    else:
                        sources.append((path, _stamp(st)))
                self.directories.pop()
                self.directories.extend(os.path.join(folder, d.name) for d in dirs)
                self.sources.extend(sources)
                return
        self.directories.pop()

    def _read(self, path, stamp, decode, cancel):
        try:
            st = os.lstat(fsops.long_path(path))
            if fsops.st_is_link(st):
                self.issues.add('link')
                return
            if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                self.issues.add('offline')
                return
            if _stamp(st) != stamp:
                self.issues.add('changed')
                return
            with open(fsops.long_path(path), 'rb') as fh:
                raw = fh.read(stamp[0] + 1)
                stable = _stamp(os.fstat(fh.fileno())) == stamp
        except OSError:
            self.issues.add('unreadable')
            return
        self.bytes += min(len(raw), stamp[0])
        if not stable or len(raw) != stamp[0]:
            self.issues.add('changed')
            return
        text = decode(raw).lower()
        matched = []
        for suffix, names in self.suffixes.items():
            if suffix and suffix not in text:
                continue
            for i, name in enumerate(names):
                if not i % 128:
                    fsops.check_cancel(cancel)
                if name in text:
                    matched.append(name)
        self.searched += 1
        for name in matched:
            self.hits[name] += 1
            examples = self.examples.setdefault(name, [])
            if len(examples) < 6:
                examples.append(path)
            if os.path.basename(path).lower() == name:
                self.self_hits.add(paths.key(path))

    def step(self, skip, cancel, decode, allowance, limited, shared):
        if not self.sources:
            self._list(skip, cancel, shared)
            return None
        path, stamp = self.sources[0]
        if limited and (self.searched >= REF_MAX_FILES or self.bytes + stamp[0] > REF_MAX_BYTES):
            return 'location_limit'
        if allowance is not None and stamp[0] > allowance:
            return 'budget'
        self._read(path, stamp, decode, cancel)
        self.sources.popleft()
        return None

    def evidence(self, path):
        name, mine = os.path.basename(path).lower(), paths.key(path)
        found, issues, count, searched = [], set(), 0, 0
        for loc in self.scope():
            if len(found) < 5:
                found.extend(p for p in loc.examples.get(name, ()) if paths.key(p) != mine)
            count += loc.hits[name] - int(mine in loc.self_hits)
            searched += loc.searched
            issues.update(loc.issues)
            if not loc.finished:
                issues.add(loc.pause_reason)
        result = {'found': [os.path.relpath(p, self.root) for p in found[:5]],
                  'count': count, 'searched': searched, 'complete': not issues}
        if issues:
            result['issues'] = sorted(issues)
        return result


class ReferenceScan:
    """Shared by the automatic check and explicit follow-up. Only the latter can retain a cursor."""

    def __init__(self, targets):
        self.locations = {key: _Location(files[0]['place_root'], files) for key, files in targets.items()}
        self.pending = deque(self.locations)
        self.searched = self.bytes = 0
        self.paused = False
        self.reasons = {}
        self.passes = 0
        self.visited = 0
        self.shared = {}

    def _share_nested(self):
        # Explicit reviews have one global per-round budget. Keep first-pass
        # location limits independent. A selected child may run before its
        # parent reaches it, so match candidate names up front. No source text
        # is retained. The parent only gets results if its own walk reaches
        # the child (e.g. never through node_modules, a link or an exclusion).
        roots = {os.path.normcase(os.path.abspath(loc.root)): loc for loc in self.locations.values()}
        for root, loc in roots.items():
            ancestors, folder = [], root
            while (parent := os.path.dirname(folder)) != folder:
                if os.path.basename(folder).lower() in REF_SKIP_DIRS:
                    break
                if parent in roots:
                    ancestors.append(roots[parent])
                folder = parent
            if ancestors:
                loc.parents = tuple(ancestors)
                self.shared[root] = loc
                for ancestor in ancestors:
                    for suffix, names in ancestor.suffixes.items():
                        loc.suffixes[suffix] = list(dict.fromkeys([*loc.suffixes.get(suffix, ()), *names]))

    @property
    def unfinished(self):
        return sum(any(not part.finished for part in loc.scope()) for loc in self.locations.values())

    def evidence(self, key, path):
        return self.locations[key].evidence(path)

    def advance(self, *, skip=None, cancel=None, progress=None, max_bytes=None, max_files=None,
                max_seconds=None, follow_up=False, decode=decode_source):
        self.passes += 1
        if self.passes == 1 and follow_up and len(self.locations) > 1:
            self._share_nested()
        self.reasons.clear()
        self.paused = False
        deadline = time.monotonic() + max_seconds if max_seconds is not None else None
        start_bytes, start_files = self.bytes, self.searched
        count = len(self.locations)
        quantum = min(2 * 1024 ** 2, max(1, max_bytes // max(1, len(self.pending)))) if max_bytes is not None else None
        next_report, rotate_at, rotate_bytes = 0, 0, 0
        delayed = []
        reason = 'timeout'
        # Nothing from a previous call is opened until the parent chain and
        # exclusions have been checked again. All queued files share one parent.
        revalidate = set(self.pending) if self.passes > 1 else set()
        try:
            while self.pending:
                fsops.check_cancel(cancel)
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    break
                left = max_bytes - (self.bytes - start_bytes) if max_bytes is not None else None
                if (left is not None and left <= 0) or (max_files is not None and self.searched - start_files >= max_files):
                    reason = 'budget'
                    break
                key = self.pending[0]
                loc = self.locations[key]
                if key in revalidate:
                    revalidate.remove(key)
                    if loc.sources:
                        folder = os.path.dirname(loc.sources[0][0])
                        excluded = skip and skip(folder)
                        if excluded or fsops.has_reparse_ancestor(folder):
                            loc.issues.add('excluded' if excluded else 'link')
                            loc.sources.clear()
                            loc.directories.clear()
                if progress and now >= next_report:
                    progress({'phase': 'refs', 'done': count - self.unfinished, 'total': count,
                              'current': loc.root, 'searched': self.searched, 'bytes': self.bytes, 'steps': self.visited})
                    fsops.check_cancel(cancel)
                    next_report = now + REF_SLICE_SECONDS
                if not rotate_at:
                    rotate_at = now + REF_SLICE_SECONDS
                    rotate_bytes = self.bytes
                if not loc.finished:
                    old_b, old_n = loc.bytes, loc.searched
                    try:
                        blocked = loc.step(skip, cancel, decode, left, not follow_up, self.shared)
                        if not blocked:
                            # A large tree may consume an entire slice before the next eligible source.
                            self.visited += 1
                    finally:
                        self.bytes += loc.bytes - old_b
                        self.searched += loc.searched - old_n
                if loc.finished:
                    self.pending.popleft()
                elif blocked:
                    self.reasons[key] = blocked
                    delayed.append(self.pending.popleft())
                elif len(self.pending) > 1 and ((deadline is not None and time.monotonic() >= rotate_at)
                                                or (quantum is not None and self.bytes - rotate_bytes >= quantum)):
                    self.pending.rotate(-1)
                else:
                    continue
                rotate_at = 0
            fsops.check_cancel(cancel)
        except fsops.Cancelled:
            if not follow_up:
                raise
            self.paused = True
            reason = 'stopped'
        self.pending.extend(delayed)
        for key in self.pending:
            self.locations[key].pause_reason = self.reasons.setdefault(key, reason)
        completed = sum(loc.coverage()['complete'] for loc in self.locations.values())
        return {'bytes': self.bytes, 'searched': self.searched, 'locations': count,
                'completed': completed, 'complete': completed == count}
