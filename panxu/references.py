"""Local, bounded reference searches. A paused search retains paths and counts only."""
from __future__ import annotations

import os
import stat
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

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
REF_LARGE_FILE = 16 * 1024 * 1024  # explicit second pass only, not a larger automatic budget
REF_MAX_FILES = 20000
REF_MAX_BYTES = 200 * 1024 * 1024
REF_SLICE_SECONDS = 0.15
REF_READERS = 4
REF_BATCH_BYTES = 1024 * 1024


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


def _read_source(path, stamp, cancel):
    """Return raw bytes for the caller to consume in order. Workers never change the scan."""
    fsops.check_cancel(cancel)
    try:
        st = os.lstat(fsops.long_path(path))
        if fsops.st_is_link(st):
            return None, 'link', 0
        if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
            return None, 'offline', 0
        if _stamp(st) != stamp:
            return None, 'changed', 0
        fsops.check_cancel(cancel)
        with open(fsops.long_path(path), 'rb') as fh:
            raw = fh.read(stamp[0] + 1)
            stable = _stamp(os.fstat(fh.fileno())) == stamp
    except OSError:
        return None, 'unreadable', 0
    if not stable or len(raw) != stamp[0]:
        return None, 'changed', min(len(raw), stamp[0])
    return raw, None, len(raw)


def combine_large_evidence(original, extra, finished):
    """Join disjoint size ranges without losing earlier hits or other gaps."""
    issues = set(original.get('issues', ())) | set(extra.get('issues', ()))
    if finished:
        issues.discard('large')
        if not original.get('inventory') or original['inventory'] != extra.get('inventory'):
            issues.add('changed')
    found = list(dict.fromkeys([*original.get('found', ()), *extra.get('found', ())]))
    count = original.get('count', 0) + extra['count']
    if 'changed' in issues:
        # A source could have crossed the size threshold between the two walks.
        count = max(len(found), original.get('count', 0), extra['count'])
    result = {'found': found[:5], 'count': count, 'searched': original.get('searched', 0) + extra['searched'],
              'complete': finished and not issues}
    if issues:
        result['issues'] = sorted(issues)
    exclusions = set(original.get('exclusions', ())) | set(extra.get('exclusions', ()))
    if exclusions:
        result['exclusions'] = sorted(exclusions)
    return result


class _Location:
    """Walk one directory at a time. No generator, open handle or source text survives a pause."""

    def __init__(self, root, files, large_only=False):
        self.root = root
        self.large_only = large_only
        self.listed = self.inventory = 0
        self.directories = [root]
        self.sources = deque()
        self.issues = set()
        self.exclusions = set()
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

    def exclude(self, skip=None, path=None, *, kind=None):
        self.issues.add('excluded')
        explain = getattr(skip, 'explain_exclusion', None)
        code = kind or (explain(path) if explain and path else None)
        if code in ('excluded_path', 'managed_path', 'dot_path', 'protected_path', 'practice', 'protected_copy'):
            self.exclusions.add(code)

    def _list(self, skip, cancel, shared):
        folder = self.directories[-1]
        child = shared.get(os.path.normcase(os.path.abspath(folder))) if shared else None
        if skip and skip(folder):
            self.exclude(skip, folder)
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
                    self.exclude(kind='practice')
                    break
                sources = []
                for i, entry in enumerate(files):
                    if not i % 256:
                        fsops.check_cancel(cancel)
                    if not _eligible(entry.name):
                        continue
                    path = os.path.join(folder, entry.name)
                    if skip and skip(path):
                        self.exclude(skip, path)
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        self.issues.add('unreadable')
                        continue
                    if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        self.issues.add('offline')
                        continue
                    large = st.st_size > REF_MAX_FILE
                    if large and entry.name.lower() in REF_IGNORE_BIG_FILES:
                        continue
                    if st.st_size > REF_LARGE_FILE:
                        self.issues.add('oversized')
                        continue
                    # One session-local change detector over both size ranges. The shared
                    # nested walk can visit files in a different order from the first scan.
                    stamp = _stamp(st)
                    self.listed += 1
                    self.inventory ^= hash((path, stamp))
                    if large == self.large_only:
                        sources.append((path, stamp))
                    elif large:
                        self.issues.add('large')
                self.directories.pop()
                self.directories.extend(os.path.join(folder, d.name) for d in dirs)
                self.sources.extend(sources)
                return
        self.directories.pop()

    def _match(self, path, raw, decode, cancel):
        fsops.check_cancel(cancel)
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

    def step(self, skip, cancel, decode, allowance, limited, shared, readers, slots):
        if not self.sources:
            self._list(skip, cancel, shared)
            return None
        path, stamp = self.sources[0]
        if limited and (self.searched >= REF_MAX_FILES or self.bytes + stamp[0] > REF_MAX_BYTES):
            return 'location_limit'
        if allowance is not None and stamp[0] > allowance:
            return 'budget'
        # Only an explicit continuous review may overlap reads. Limit one group
        # to a single directory, four files and 1 MiB, inside BOTH round caps.
        batch = []
        if readers:
            folder = os.path.dirname(path)
            link = fsops.has_reparse_ancestor(folder)
            if link or (skip and skip(folder)):
                if link:
                    self.issues.add('link')
                else:
                    self.exclude(skip, folder)
                self.sources.clear()
                self.directories.clear()
                return None
            left = min(REF_BATCH_BYTES, allowance) if allowance is not None else REF_BATCH_BYTES
            for item in islice(self.sources, slots):
                if item[1][0] > left:
                    break
                batch.append(item)
                left -= item[1][0]
        if len(batch) > 1:
            results = readers.map(lambda pair: _read_source(*pair, cancel), batch)
        else:
            results = (_read_source(path, stamp, cancel),)
        for raw, issue, amount in results:
            self.bytes += amount
            if issue:
                self.issues.add(issue)
            else:
                self._match(self.sources[0][0], raw, decode, cancel)
            # Pending or interrupted reads stay queued. Raw data never enters the cursor.
            self.sources.popleft()
        return None

    def evidence(self, path):
        name, mine = os.path.basename(path).lower(), paths.key(path)
        found, issues, count, searched = [], set(), 0, 0
        exclusions = set()
        listed = inventory = 0
        for loc in self.scope():
            if len(found) < 5:
                found.extend(p for p in loc.examples.get(name, ()) if paths.key(p) != mine)
            count += loc.hits[name] - int(mine in loc.self_hits)
            searched += loc.searched
            listed += loc.listed
            inventory ^= loc.inventory
            issues.update(loc.issues)
            exclusions.update(loc.exclusions)
            if not loc.finished:
                issues.add(loc.pause_reason)
        result = {'found': [os.path.relpath(p, self.root) for p in found[:5]],
                  'count': count, 'searched': searched, 'complete': not issues}
        if issues:
            result['issues'] = sorted(issues)
        if exclusions:
            result['exclusions'] = sorted(exclusions)
        if self.large_only or 'large' in issues:
            result['inventory'] = f'{listed}:{inventory:x}'
        return result


class ReferenceScan:
    """Shared by the automatic check and explicit follow-up. Only the latter can retain a cursor."""

    def __init__(self, targets, *, large_only=False):
        self.large_only = large_only
        self.locations = {key: _Location(files[0]['place_root'], files, large_only) for key, files in targets.items()}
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
                max_seconds=None, follow_up=False, decode=decode_source, concurrent_reads=False):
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
        readers = ThreadPoolExecutor(max_workers=REF_READERS, thread_name_prefix='reference') \
            if follow_up and concurrent_reads and not self.large_only else None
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
                            if excluded:
                                loc.exclude(skip, folder)
                            else:
                                loc.issues.add('link')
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
                    queued = len(loc.sources)
                    slots = REF_READERS if max_files is None else min(REF_READERS, max_files - (self.searched - start_files))
                    try:
                        blocked = loc.step(skip, cancel, decode, left, not follow_up, self.shared, readers, slots)
                        if not queued and not blocked:
                            # A large tree may consume an entire slice before the next eligible source.
                            self.visited += 1
                    finally:
                        if queued:
                            self.visited += queued - len(loc.sources)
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
        finally:
            if readers:
                readers.shutdown(wait=True, cancel_futures=True)
        self.pending.extend(delayed)
        for key in self.pending:
            self.locations[key].pause_reason = self.reasons.setdefault(key, reason)
        completed = sum(loc.coverage()['complete'] for loc in self.locations.values())
        return {'bytes': self.bytes, 'searched': self.searched, 'locations': count,
                'completed': completed, 'complete': completed == count}
