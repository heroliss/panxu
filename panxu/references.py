"""Local, bounded reference searches. A paused search retains paths and counts only."""
from __future__ import annotations

import codecs
import os
import re
import stat
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

from . import fsops, paths, winapi
from .live_scan import ReferencePreview
from .reference_match import UNITY_TYPES, Patterns, SourceMatches, UnityLinks, merge_examples, summarize

BUILD_DIRS = {'out', 'dist', 'build', 'target', 'bin', 'obj', 'release', 'debug', '.next', '.nuxt', '.godot', 'coverage'}
REF_EXTS = {
    '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.json', '.css', '.scss', '.sass', '.less', '.html', '.htm', '.vue',
    '.svelte', '.astro', '.md', '.mdx', '.txt', '.py', '.ipynb', '.rb', '.php', '.java', '.kt', '.kts', '.gradle',
    '.cs', '.csproj', '.vb', '.c', '.cc', '.cpp', '.h', '.hpp', '.go', '.rs', '.swift', '.dart', '.lua', '.gd',
    '.tscn', '.tres', '.godot', '.unity', '.prefab', '.asset', '.mat', '.meta', '.xml', '.yaml', '.yml', '.toml',
    '.ini', '.cfg', '.conf', '.properties', '.plist', '.sh', '.bat', '.cmd', '.ps1', '.sql', '.csv', '.tex', '.svg',
    '.ass', '.srt', '.vtt', '.cmake', '.mk'} | UNITY_TYPES
REF_SKIP_DIRS = {'node_modules', '.git', '.svn', '.hg', '__pycache__', '.venv', 'venv', '.cache'} | BUILD_DIRS
REF_IGNORE_BIG_FILES = {'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'cargo.lock', 'composer.lock', 'poetry.lock'}
REF_MAX_FILE = 2 * 1024 * 1024
REF_LARGE_FILE = 16 * 1024 * 1024  # explicit second pass only, not a larger automatic budget
REF_EXTENDED_FILE = 128 * 1024 * 1024  # separate explicit consent
REF_BLOCK = 512 * 1024
REF_MAX_FILES = 20000
REF_MAX_BYTES = 200 * 1024 * 1024
REF_SLICE_SECONDS = 0.15
REF_READERS = 4
REF_BATCH_BYTES = 1024 * 1024
# Upper bound on additional target entries when matching nested locations.
MAX_INHERITED_TARGETS = 65_536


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


_PRIVATE_FILE = re.compile(
    r'(?:^|[_.-])(?:secrets?|credentials?|passwords?|tokens?|client[_-]?secret|api[_-]?keys?|'
    r'auth|service[_-]?account|private[_-]?key|keyfile|local|env)(?:[_.-]|$)', re.I)
_PRIVATE_TYPES = {'.json', '.yml', '.yaml', '.toml', '.ini', '.cfg', '.conf', '.properties', '.txt', '.csv', '.xml'}


def _private(name):
    return (name.startswith('.') or
            os.path.splitext(name)[1].lower() in _PRIVATE_TYPES and _PRIVATE_FILE.search(name) is not None)


def _eligible(name):
    lower = name.lower()
    return not lower.startswith(paths.PROFILE_REGISTRY_PREFIXES) and os.path.splitext(lower)[1] in REF_EXTS


def _stamp(st):
    return st.st_size, st.st_mtime_ns


def _encoding(head):
    if head.startswith((b'\xff\xfe', b'\xfe\xff')):
        return 'utf-16'
    if b'\x00' in head[:512]:
        return 'utf-16-le'
    try:
        codecs.getincrementaldecoder('utf-8')().decode(head, final=False)
        return 'utf-8'
    except UnicodeDecodeError:
        return 'gb18030'


def _read_chunks(fh, path, size, patterns, cancel):
    """Carry enough decoded characters across blocks for a path or Unity reference."""
    match = SourceMatches(path)
    overlap = min(131072, max(256, patterns.max_length * 2 + 96))
    decoder, tail, amount = None, '', 0
    while amount < size:
        fsops.check_cancel(cancel)
        block = fh.read(min(REF_BLOCK, size - amount))
        if not block:
            return None, 'changed', amount
        if not decoder:
            decoder = codecs.getincrementaldecoder(_encoding(block))('strict')
        first = not amount
        amount += len(block)
        try:
            text = tail + decoder.decode(block, final=amount == size)
        except UnicodeError:
            # A partial scan of an undecodable source cannot support a negative result.
            return None, 'encoding', amount
        match.feed(patterns, text, cancel, first=first, final=amount == size)
        tail = text[-overlap:]
    return match, None, amount


def _read_source(path, stamp, cancel, patterns, memo):
    """Workers never mutate evidence. Large documents are never materialized in memory."""
    fsops.check_cancel(cancel)
    amount = 0
    try:
        st = os.lstat(fsops.long_path(path))
        if fsops.st_is_link(st):
            return None, 'link', 0, None
        if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
            return None, 'offline', 0, None
        if _stamp(st) != stamp:
            return None, 'changed', 0, None
        fsops.check_cancel(cancel)
        with open(fsops.long_path(path), 'rb') as fh:
            opened = os.fstat(fh.fileno())
            if not os.path.samestat(st, opened) or _stamp(opened) != stamp:
                return None, 'changed', 0, None
            ticket = memo.probe(path, fh, opened, patterns) if memo else None
            reused = ticket and ticket[2]
            if reused:
                raw = SourceMatches(path)
            elif stamp[0] > REF_MAX_FILE:
                raw, issue, amount = _read_chunks(fh, path, stamp[0], patterns, cancel)
                if issue:
                    return None, issue, amount, None
            else:
                raw = fh.read(stamp[0] + 1)
                amount = len(raw)
            end = os.fstat(fh.fileno())
            stable = (_stamp(end) == stamp and (not ticket or
                      (end.st_nlink == 1 and winapi.file_revision(fh, end) == ticket[1])))
    except OSError as exc:
        return None, fsops.read_reason(exc), amount, None
    if not stable or (not reused and amount != stamp[0]):
        return None, 'changed', min(amount, stamp[0]), None
    return raw, None, amount, ticket


def combine_large_evidence(original, extra, finished, extended_size=False):
    """Join disjoint size ranges without losing earlier hits or other gaps."""
    issues = set(original.get('issues', ())) | set(extra.get('issues', ()))
    if finished:
        issues.discard('large')
        if extended_size:
            issues.discard('oversized')
        if not original.get('inventory') or original['inventory'] != extra.get('inventory'):
            issues.add('changed')
    found, kinds = merge_examples(original, extra)
    count = original.get('count', 0) + extra['count']
    if 'changed' in issues:
        # A source could have crossed the size threshold between the two walks.
        count = max(len(found), original.get('count', 0), extra['count'])
    result = {'found': found[:5], 'count': count, 'searched': original.get('searched', 0) + extra['searched'],
              'complete': finished and not issues}
    if kinds:
        result['kinds'] = kinds
    if issues:
        result['issues'] = sorted(issues)
    exclusions = set(original.get('exclusions', ())) | set(extra.get('exclusions', ()))
    if exclusions:
        result['exclusions'] = sorted(exclusions)
    return result


class _Location:
    """Walk one directory at a time. No generator, open handle or source text survives a pause."""

    def __init__(self, root, files, unity, large_only=False, extended_size=False, memo=None):
        self.root = root
        self.explicit = False
        self.large_only = large_only
        self.extended_size = extended_size
        self.memo = memo
        self.listed = self.inventory = 0
        self.directories = [root]
        self.sources = deque()
        self.issues = set()
        self.exclusions = set()
        self.searched = self.bytes = 0
        self.hits = Counter()
        self.examples = {}
        self.self_hits = set()
        self.preview = None
        self.children = []
        self.parents = ()
        self.pause_reason = 'timeout'
        self.patterns = Patterns(root, files)
        self.paths = {}
        self.unity = unity
        self.assets = {paths.key(f['path']): f['unity_token'] for f in files if f.get('unity_token')}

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

    def limit_shared_coverage(self):
        """Combine only whole child walks that fit this location's own automatic allowance.

        Nested roots qualify for independent searches. A child reaching its
        own cap must not spend its parent's allowance, or vice versa. Drop
        over-budget edges from the parent only, never declare it complete.
        Called bottom-up after the last automatic read, before any evidence.
        """
        count, size = self.searched, self.bytes
        accepted = []
        for child in self.children:
            extra = child.coverage()
            if count + extra['searched'] > REF_MAX_FILES or size + extra['bytes'] > REF_MAX_BYTES:
                self.issues.add('location_limit')
                continue
            accepted.append(child)
            count += extra['searched']
            size += extra['bytes']
        self.children = accepted

    def coverage(self):
        locations = list(self.scope())
        finished = all(loc.finished for loc in locations)
        return {'searched': sum(loc.searched for loc in locations), 'bytes': sum(loc.bytes for loc in locations),
                'finished': finished, 'complete': finished and not any(loc.issues for loc in locations)}

    def exclude(self, skip=None, path=None, *, kind=None):
        self.issues.add('excluded')
        explain = getattr(skip, 'explain_exclusion', None)
        code = kind or (explain(path) if explain and path else None)
        if code in ('excluded_path', 'managed_path', 'dot_path', 'protected_path', 'practice', 'protected_copy', 'private_config'):
            self.exclusions.add(code)

    @staticmethod
    def _config(folder):
        parent, name = os.path.split(folder)
        name = name.lower()
        if name in ('.github', '.vscode'):
            return name
        if name == 'workflows' and os.path.basename(parent).lower() == '.github':
            return 'workflows'
        return None

    def _blocked(self, skip, folder):
        kind = self._config(folder)
        if kind:
            anchor = os.path.dirname(folder) if kind == 'workflows' else folder
            permitted = getattr(skip, 'reference_config', None)
            if not permitted or not permitted(anchor) or (kind == 'workflows' and skip(folder)):
                return True
            return False if self.explicit else 'project_config'
        return bool(skip and skip(folder))

    def _list(self, skip, cancel, shared):
        folder = self.directories[-1]
        child = shared.get(os.path.normcase(os.path.abspath(folder))) if shared else None
        config = self._config(folder)
        blocked = self._blocked(skip, folder)
        if blocked == 'project_config':
            self.issues.add('project_config')
        elif blocked:
            self.exclude(skip, folder)
        elif child is not None and self in child.parents:
            if issue := fsops.path_issue(folder, directory=True):
                self.issues.add(issue)
            else:
                self.children.append(child)
        elif issue := fsops.path_issue(os.path.dirname(os.path.abspath(folder)), directory=True):
            self.issues.add(issue)
        else:
            # Check exclusions on directories before descent and on eligible
            # files before opening. Dependencies and build output are outside
            # the documented scope; don't turn .git into a user exclusion.
            def denied(_path, exc):
                self.issues.add(fsops.read_reason(exc))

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
                    name = entry.name.lower()
                    if _private(name):
                        self.exclude(kind='dot_path' if name.startswith('.') else 'private_config')
                        continue
                    if (config == '.github' or config == '.vscode' and name not in ('tasks.json', 'extensions.json')
                            or config == 'workflows' and not name.endswith(('.yaml', '.yml'))):
                        self.exclude(kind='dot_path')
                        continue
                    path = os.path.join(folder, entry.name)
                    if skip and skip(path):
                        self.exclude(skip, path)
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        self.issues.add(fsops.read_reason(exc))
                        continue
                    if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        self.issues.add('offline')
                        continue
                    large = st.st_size > REF_MAX_FILE
                    if large and entry.name.lower() in REF_IGNORE_BIG_FILES:
                        continue
                    if st.st_size > REF_EXTENDED_FILE:
                        self.issues.add('too_large')
                        continue
                    # One session-local change detector over both size ranges. The shared
                    # nested walk can visit files in a different order from the first scan.
                    stamp = _stamp(st)
                    self.listed += 1
                    self.inventory ^= hash((path, stamp))
                    if st.st_size > REF_LARGE_FILE and not self.extended_size:
                        self.issues.add('oversized')
                    elif large == self.large_only:
                        sources.append((path, stamp))
                    elif large:
                        self.issues.add('large')
                self.directories.pop()
                for d in dirs:
                    if config and not (config == '.github' and d.name.lower() == 'workflows'):
                        self.exclude(kind='dot_path')
                        continue
                    self.directories.append(os.path.join(folder, d.name))
                self.sources.extend(sources)
                return
        self.directories.pop()

    def _match(self, path, raw, decode, cancel):
        if isinstance(raw, SourceMatches):
            match = raw
        else:
            match = SourceMatches(path)
            match.feed(self.patterns, decode(raw), cancel)
        self.searched += 1
        source = os.path.basename(path)
        own_name = source.lower()
        if self.preview and any(name != own_name for name in match.names):
            self.preview.add(source)
        for name in match.names:
            self.hits[name] += 1
            examples = self.examples.setdefault(name, [])
            if len(examples) < 6:
                examples.append(path)
            if own_name == name:
                self.self_hits.add(paths.key(path))
        for target in match.exact:
            exact = self.paths.setdefault(target, [])
            if len(exact) < 6:
                exact.append(path)
        self.unity.record(self, path, match)
        return match.negative

    def step(self, skip, cancel, decode, allowance, limited, shared, readers, slots):
        if not self.sources:
            self._list(skip, cancel, shared)
            return None
        path, stamp = self.sources[0]
        if limited and (self.searched >= REF_MAX_FILES or self.bytes + stamp[0] > REF_MAX_BYTES):
            return 'location_limit'
        if allowance is not None and stamp[0] > allowance:
            return 'budget'
        # Never take a file from the next directory. The opt-in first pass
        # fits two small reads inside both the location and the round limits.
        if limited:
            slots = min(slots, REF_MAX_FILES - self.searched)
            allowance = min(REF_MAX_BYTES - self.bytes, allowance if allowance is not None else REF_MAX_BYTES)
        batch = []
        if readers:
            folder = os.path.dirname(path)
            issue = fsops.path_issue(folder, directory=True)
            if issue or self._blocked(skip, folder):
                if issue:
                    self.issues.add(issue)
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
            results = readers.map(lambda pair: _read_source(*pair, cancel, self.patterns, self.memo), batch)
        else:
            results = (_read_source(path, stamp, cancel, self.patterns, self.memo),)
        for raw, issue, amount, ticket in results:
            self.bytes += amount
            if issue:
                self.issues.add(issue)
            else:
                negative = self._match(self.sources[0][0], raw, decode, cancel)
                if negative and ticket:
                    self.memo.accept(ticket, self.sources[0][1][0])
            # Pending or interrupted reads stay queued. Raw data never enters the cursor.
            self.sources.popleft()
        return None

    def evidence(self, path):
        name, mine = os.path.basename(path).lower(), paths.key(path)
        examples, exact, issues, count, searched = [], [], set(), 0, 0
        exclusions = set()
        listed = inventory = 0
        scope, asset = list(self.scope()), None
        for loc in scope:
            if len(examples) < 5:
                examples.extend(p for p in loc.examples.get(name, ()) if paths.key(p) != mine)
            if len(exact) < 5:
                exact.extend(p for p in loc.paths.get(mine, ()) if paths.key(p) != mine)
            asset = loc.assets.get(mine, asset)
            count += loc.hits[name] - int(mine in loc.self_hits)
            searched += loc.searched
            listed += loc.listed
            inventory ^= loc.inventory
            issues.update(loc.issues)
            exclusions.update(loc.exclusions)
            if not loc.finished:
                issues.add(loc.pause_reason)
        added, scenes = self.unity.additional(asset, set(scope), name, mine) if asset else (0, [])
        found, kinds = summarize((('unity', scenes), ('path', exact), ('name', examples)))
        result = {'found': [os.path.relpath(p, self.root) for p in found],
                  'count': count + added, 'searched': searched, 'complete': not issues}
        if kinds:
            result['kinds'] = kinds
        if issues:
            result['issues'] = sorted(issues)
        if exclusions:
            result['exclusions'] = sorted(exclusions)
        if self.large_only or issues.intersection(('large', 'oversized')):
            result['inventory'] = f'{listed}:{inventory:x}'
            if asset:
                result['unity_token'] = asset
        return result


class ReferenceScan:
    """Shared by the automatic check and explicit follow-up. Only the latter can retain a cursor."""

    def __init__(self, targets, *, large_only=False, extended_size=False, memo=None, priority=(), fast=False, estimates=None):
        if extended_size and not large_only:
            raise ValueError('extended size requires a separate large text review')
        self.large_only = large_only
        self.extended_size = extended_size
        self.memo = memo
        unity = UnityLinks()
        self.locations = {key: _Location(files[0]['place_root'], files, unity, large_only, extended_size, memo)
                          for key, files in targets.items()}
        self.fast = fast
        self.priority = frozenset(priority).intersection(self.locations)
        work = estimates or {}
        ordered = sorted(self.locations, key=lambda k: work.get(k) or float('inf'))
        self.short = frozenset(k for k in ordered[:len(ordered) // 4] if work.get(k))
        self.pending = deque(sorted(ordered, key=lambda key: key not in self.priority))
        self.searched = self.bytes = 0
        self.paused = False
        self.reasons = {}
        self.passes = 0
        self.visited = 0
        self.shared = {}
        self.preview = ReferencePreview()

    def _share_nested(self, cancel):
        # A selected child may run first. Its parent only gets evidence when
        # its own walk actually reaches that child through permitted folders.
        roots = {os.path.normcase(os.path.abspath(loc.root)): loc for loc in self.locations.values()}
        sizes = {loc: sum(map(len, loc.patterns.targets.values())) for loc in roots.values()}
        capacity, links = MAX_INHERITED_TARGETS, []
        for root, loc in roots.items():
            fsops.check_cancel(cancel)
            ancestors, folder = [], root
            while (parent := os.path.dirname(folder)) != folder:
                if os.path.basename(folder).lower() in REF_SKIP_DIRS:
                    break
                if parent in roots:
                    ancestors.append(roots[parent])
                folder = parent
            if ancestors:
                capacity -= sum(sizes[parent] for parent in ancestors)
                if capacity < 0:
                    return  # Broad fan-out: fall back to independent walks without partial aliases.
                links.append((root, loc, tuple(ancestors)))
        # Children first so an ancestor contributes only its original targets.
        for root, loc, parents in sorted(links, key=lambda row: len(row[2]), reverse=True):
            self.shared[root] = loc
            loc.parents = parents
            for parent in parents:
                loc.patterns.include(parent.patterns)

    @property
    def unfinished(self):
        return sum(any(not part.finished for part in loc.scope()) for loc in self.locations.values())

    def evidence(self, key, path):
        return self.locations[key].evidence(path)

    def advance(self, *, skip=None, cancel=None, progress=None, max_bytes=None, max_files=None,
                max_seconds=None, follow_up=False, decode=decode_source, concurrent_reads=False):
        self.passes += 1
        if self.passes == 1:
            for loc in self.locations.values():
                loc.explicit = follow_up
                if follow_up and progress:
                    loc.preview = self.preview
        self.reasons.clear()
        self.paused = False
        deadline = time.monotonic() + max_seconds if max_seconds is not None else None
        start_bytes, start_files = self.bytes, self.searched
        count = len(self.locations)
        quantum = min(2 * 1024 ** 2, max(1, max_bytes // max(1, len(self.pending)))) if max_bytes is not None else None
        # Favour the few locations with ordinary copies. Everyone else still
        # gets a turn. Never change the global time, byte, or file limits.
        weight = 1 if follow_up or not self.priority else min(4, max(1, count // (2 * len(self.priority))))
        # First give each location a short turn. Then allow the smallest
        # quarter longer runs to finish. Estimates never mark a location done.
        warm = count if not follow_up and self.short and max_seconds is not None else 0
        next_report, rotate_at, rotate_bytes = 0, 0, 0
        delayed = []
        reason = 'timeout'
        # Nothing from a previous call is opened until the parent chain and
        # exclusions have been checked again. All queued files share one parent.
        revalidate = set(self.pending) if self.passes > 1 else set()
        workers = REF_READERS if follow_up else 2
        readers = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='reference') \
            if (follow_up and concurrent_reads or not follow_up and self.fast) and not self.large_only else None
        try:
            if self.passes == 1 and len(self.locations) > 1:
                self._share_nested(cancel)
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
                        excluded = loc._blocked(skip, folder)
                        issue = None if excluded else fsops.path_issue(folder, directory=True)
                        if excluded or issue:
                            if excluded:
                                loc.exclude(skip, folder)
                            else:
                                loc.issues.add(issue)
                            loc.sources.clear()
                            loc.directories.clear()
                if progress and now >= next_report:
                    progress({'phase': 'refs', 'done': count - self.unfinished, 'total': count,
                              'current': loc.root, 'searched': self.searched, 'bytes': self.bytes, 'steps': self.visited,
                              'mentions': self.preview.snapshot(now)})
                    fsops.check_cancel(cancel)
                    next_report = now + REF_SLICE_SECONDS
                if not rotate_at:
                    factor = weight if key in self.priority else 1
                    if warm:
                        warm -= 1
                        factor = min(1, max_seconds / (3 * count * REF_SLICE_SECONDS)) if REF_SLICE_SECONDS else 1
                    elif not follow_up and key in self.short:
                        factor = 4
                    rotate_at = now + factor * REF_SLICE_SECONDS
                    rotate_bytes = self.bytes
                if not loc.finished:
                    old_b, old_n = loc.bytes, loc.searched
                    queued = len(loc.sources)
                    slots = workers if max_files is None else min(workers, max_files - (self.searched - start_files))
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
                                                or (quantum is not None and self.bytes - rotate_bytes >= factor * quantum)):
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
        if not follow_up and self.shared:
            for loc in sorted(self.locations.values(), key=lambda x: len(x.parents), reverse=True):
                if loc.children:
                    loc.limit_shared_coverage()
        coverage = [loc.coverage() for loc in self.locations.values()]
        completed = sum(row['complete'] for row in coverage)
        if self.memo:
            self.memo.save(finish=not self.pending or self.paused or not follow_up)
        return {'bytes': self.bytes, 'searched': self.searched, 'locations': count,
                'shared_files': sum(row['searched'] for row in coverage) - self.searched,
                'reused': self.memo.hits if self.memo else 0, 'saved_bytes': self.memo.saved_bytes if self.memo else 0,
                'completed': completed, 'complete': completed == count}
