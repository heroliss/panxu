"""Duplicate-file finder: size → partial hash → full hash.

Cloud-only placeholders are skipped (hashing them would download them), and
hard links to the same physical file are not reported as duplicates. A copy
inside a program's folder or a code project is marked with where it is
(``place``): the same DLL in two portable programs, or a font two projects each
load from their own folder, may be needed in both places.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import time
import uuid
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, field

from . import fsops, paths, winapi
from .insights import file_caution, is_program_dir, is_project_dir, steam_content_root
from .references import BUILD_DIRS, REF_MAX_FILE, REF_SKIP_DIRS, ReferenceScan, decode_source as _decode_source

CHUNK = 1024 * 1024
EDGE = 64 * 1024
SAMPLE_BYTES = 16  # BLAKE2b digest length, also the whole-file digest for files <= 2 * EDGE
FULL_BYTES = 20
# A rebuild may wipe build outputs. Never rely on one as the only durable copy.
PLACE_RANK = {'program': 0, 'project': 1, 'near': 2, None: 3, 'build': 4}
IN_USE = ('program', 'project', 'build')  # inside a program's folder or a project: the copy it may load


def copy_caution(path: str, beside_meta: bool = False, *, loose: bool = True) -> str:
    """An exported asset can be outside the project tree. Content identity alone is insufficient."""
    warning = file_caution(path, loose=loose)
    if beside_meta and not warning:
        return '旁边有对应的 .meta 文件，可能是工程素材。请先核对工程引用和原始路径。'
    return warning


def place_label(f: dict) -> str:
    """'代码工程「萍萍瑜伽故事\\代码工程」' for a copy with a place: two levels, so that two projects whose own
    folder has the same name can be told apart."""
    parts = [p for p in re.split(r'[\\/]', f.get('place_root') or '') if p and not p.endswith(':')]
    name = '\\'.join(parts[-2:])
    if f.get('place') == 'build':
        return f'工程「{name}」的构建输出'
    if f.get('place') == 'near':
        return f'「{name}」里的代码工程旁边'
    return {'program': '程序文件夹', 'project': '代码工程'}.get(f.get('place'), '') + f'「{name}」'


AI_RANK = {'keep': 0, 'careful': 1, None: 1, 'delete': 2}


def must_stay(f: dict, ai: dict | None = None) -> bool:
    """A copy a group keeps whatever else goes: a program's own, one its project's files mention, or one the
    model says to keep."""
    return (f.get('place') == 'program' or bool(f.get('manual_reason') or (f.get('refs') or {}).get('count'))
            or (ai or {}).get('verdict') == 'keep')


def removal_score(f: dict, ai: dict | None = None) -> tuple[int, str | None]:
    """建议清理度 (0-100) for recycling this copy while another one stays, and what holds it back (None: a
    loose copy, nothing does). The model's advice (``ai``, see Analyst.review_duplicates) lowers it freely but
    raises it only a little and never past what 盘序 itself found (a program's copy, a mentioned one)."""
    place, refs = f.get('place'), f.get('refs') or {}
    name = os.path.basename(f['path'])
    if place == 'program':
        score, why = 20, f'「{name}」在{place_label(f)}里：程序可能加载它，删掉后可能不能运行'
    elif refs.get('count'):
        more = f' 等 {refs["count"]} 个文件' if refs['count'] > 1 else ''
        kind = (refs.get('kinds') or ['name'])[0]
        how = {'unity': '中匹配到 Unity 资源标识', 'path': '中提到了工程相对路径'}.get(kind, '中提到了同名文件')
        score, why = 20, f'「{name}」在「{refs["found"][0]}」{more}{how}，请在工程中确认用途并优先保留'
    elif f.get('manual_reason'):
        score, why = 25, f'「{name}」{f["manual_reason"]}'
    elif place in ('project', 'near') and refs.get('complete'):
        score = 60 if place == 'project' else 70
        why = (f'「{name}」在{place_label(f)}{"里" if place == "project" else ""}，但那里的代码和设置都没有提到这个文件名'
               f'（搜索了 {refs["searched"]} 个文件），很可能没在用；运行时拼出来的文件名搜不到，请你确认')
    elif place == 'project':
        score, why = 30, f'「{name}」在{place_label(f)}里：工程可能引用它' + ('（文件太多，没有搜完）' if refs else '')
    elif place == 'near':
        score, why = 50, f'「{name}」在{place_label(f)}：可能是工程的素材来源，例如脚本从那里读取'
    elif place == 'build':
        score, why = 50, f'「{name}」在{place_label(f)}里：重新构建时会再生成'
    else:
        score, why = 85, None
    verdict = (ai or {}).get('verdict')
    if verdict == 'keep':
        score = min(score, 20)
    elif verdict == 'careful':
        score = min(score, 40)
    elif verdict == 'delete' and score > 20 and not f.get('manual_reason'):
        score = max(score, min(score + 10, 70))
    return score, why


def place_of(path: str, homes: dict, near: dict | None = None) -> dict | None:
    """{'place': 'program' | 'project' | 'build', 'place_root': folder} for a file inside a program's folder or
    a code project (the nearest one); 'near' for one elsewhere in the folder that holds a project
    (萍萍瑜伽故事\\audio next to 萍萍瑜伽故事\\代码工程: often the project's source material); None for a loose
    file. ``homes``: folder key -> (kind, folder); ``near``: key of a folder holding a project -> folder."""
    # Resource-only installations and workshop content often have no DLL or executable marker.
    game = steam_content_root(os.path.dirname(path))
    if game:
        return {'place': 'program', 'place_root': game}
    # An intermediate output may contain its own DLLs or generated project files.
    # Only a known Unity root and a precise relative layout can override those inner markers.
    if 'bee' in path.lower() or 'playerfeedback' in path.lower():
        probe = os.path.dirname(path)
        while probe and probe != os.path.dirname(probe):
            parent, name = os.path.split(probe)
            if name.lower() in ('library', 'usersettings'):
                evidence = homes.get(paths.key(parent))
                if evidence and evidence[0] == 'unity':
                    parts = os.path.relpath(path, parent).lower().split(os.sep)
                    if parts[:3] == ['library', 'bee', 'artifacts']:
                        return {'place': 'build', 'place_root': parent,
                                'manual_reason': 'Unity 构建产物。请通过对应工程重建或清理，不建议逐个移除。'}
                    if parts[0] == 'usersettings' and parts[1].startswith('playerfeedback'):
                        return {'place': 'project', 'place_root': parent,
                                'manual_reason': '可能是 Unity 诊断记录。先确认是否还要排查问题。'}
            probe = parent
    d, below, beside = os.path.dirname(path), [], None
    while True:
        k = paths.key(d)
        found = homes.get(k)
        if found:
            kind, root = found
            if kind == 'unity':
                # Names like Assets/Build or UserSettings/Debug are not proof of generated content.
                kind = 'project'
                if below and below[-1].lower() in ('assets', 'projectsettings', 'usersettings', 'packages'):
                    return {'place': kind, 'place_root': root}
            if kind == 'project' and any(p.lower() in BUILD_DIRS for p in below):
                kind = 'build'
            return {'place': kind, 'place_root': root}
        if beside is None and near and k in near:
            beside = near[k]
        up = os.path.dirname(d)
        if up == d:
            return {'place': 'near', 'place_root': beside} if beside else None
        below.append(os.path.basename(d))
        d = up


def _hash_partial(path: str, size: int, *, handle=None) -> bytes | None:
    try:
        with (nullcontext(handle) if handle is not None else open(fsops.long_path(path), 'rb')) as fh:
            h = hashlib.blake2b(digest_size=SAMPLE_BYTES)
            if size <= 2 * EDGE:
                block = fh.read(size + 1)
                if len(block) != size:
                    return None
                h.update(block)  # small file: this covers all of it
            else:
                head = fh.read(EDGE)
                fh.seek(size - EDGE)
                tail = fh.read(EDGE)
                if len(head) != EDGE or len(tail) != EDGE:
                    return None
                h.update(head)
                h.update(tail)
            return h.digest()
    except OSError:
        return None


def _hash_full(path: str, cancel=None, progress=None, expected_size=None, deadline=None, *, handle=None) -> bytes | None:
    try:
        with (nullcontext(handle) if handle is not None else open(fsops.long_path(path), 'rb')) as fh:
            h = hashlib.blake2b(digest_size=FULL_BYTES)
            read = 0
            while True:
                fsops.check_cancel(cancel)
                if deadline is not None and time.monotonic() >= deadline:
                    return None
                block = fh.read(CHUNK if expected_size is None else min(CHUNK, expected_size - read + 1))
                if not block:
                    break
                read += len(block)
                if expected_size is not None and read > expected_size:
                    return None
                h.update(block)
                if progress:
                    progress(len(block))
            return h.digest() if expected_size is None or read == expected_size else None
    except OSError:
        return None


# -- does the project use it? -------------------------------------------------------------------------------
# A project names the files it loads in its code and settings (url('../lib/fonts/NotoSerifJP-600.woff'),
# staticFile('mix_master.wav'), a Unity .meta, a Godot .tscn). Searching those for a copy's file name is read-only
# and local, and tells far better than any guess whether deleting the copy breaks the project. A name built at run
# time cannot be found, so 「not mentioned」 lowers the risk but does not prove the file unused.
def check_references(groups: list[dict], cancel=None, progress=None, skip=None, max_bytes=None, max_seconds=None,
                     memo=None, fast=False, estimates=None) -> dict:
    """Search once per location. Only publish evidence after a successful pass."""
    targets, priority = {}, set()
    for group in groups:
        mixed = any(not f.get('place') for f in group['files'])
        for f in group['files']:
            if f.get('place') in ('project', 'near'):
                key = paths.key(f['place_root'])
                targets.setdefault(key, []).append(f)
                if mixed:
                    priority.add(key)
    scan = ReferenceScan(targets, memo=memo, priority=priority, fast=fast, estimates=estimates)
    stats = scan.advance(skip=skip, cancel=cancel, progress=progress, max_bytes=max_bytes, max_seconds=max_seconds,
                         decode=_decode_source)
    for key, files in targets.items():
        for f in files:
            f['refs'] = scan.evidence(key, f['path'])
    return stats


def _batch_rank(items, homes, ranks, cancel):
    """Classify only *whole* size/volume buckets, after hard-link deduplication.

    Files beside a project still count as outside it. A project in a sibling
    folder is not enough to defer an otherwise ordinary photo or download.
    """
    result = 2
    for index, (path, *_) in enumerate(items):
        if not index % 512:
            fsops.check_cancel(cancel)
        parent = os.path.dirname(path)
        if parent not in ranks:
            place = (place_of(path, homes) or {}).get('place')
            ranks[parent] = 2 if place == 'program' else 1 if place in IN_USE else 0
        result = min(result, ranks[parent])
        if not result:
            break
    return result


def _split_batches(batches, homes, cancel):
    """No filesystem access. A mixed batch always keeps all its peers."""
    outside, internal, ranks = [], [], {}
    for batch in batches:
        (internal if _batch_rank(batch[1], homes, ranks, cancel) else outside).append(batch)
    return outside, internal


def _upper_bytes(batches):
    return sum(_read_cost(size) * len(items) for size, items in batches)


def _candidate_batches(candidates, homes, bounded, cancel, max_hash_bytes=None):
    """Prefer batches that can help with loose files before comparing only app/project internals.

    Keep equal-size files together, including mixed groups across directories or drives.
    Unbounded folder searches retain the original largest-first order.
    """
    batches = sorted(candidates.items(), reverse=True)
    if not bounded or not homes:
        return batches
    priority = {}
    buckets = ([], [], [])
    for batch in batches:
        buckets[_batch_rank(batch[1], homes, priority, cancel)].append(batch)
    if max_hash_bytes:
        # Give many smaller project batches a chance before a few very large files consume
        # the whole pass. An impossible pair can still be ruled out by a cheap edge probe.
        def costly(batch):
            (size, _), peers = batch
            return 2 * size <= max_hash_bytes and _read_cost(size) * len(peers) > max_hash_bytes // 256
        for bucket in buckets[1:]:
            bucket.sort(key=costly)
    return [batch for bucket in buckets for batch in bucket]


def _deferred_locations(items, homes, near, containers, counter, cancel):
    """Suggest small, coherent follow-up searches, without touching the disk.

    A single folder is useful only if it contains a pair. For pairs split across
    two folders, keep both. Avoid promoting a build subfolder out of its project
    or discarding the context of files next to a project.
    """
    counts = Counter()
    for path, *_ in items:
        fsops.check_cancel(cancel)
        place = place_of(path, homes, near) or {}
        if place.get('place') in ('program', 'near'):
            continue
        root = place.get('place_root') or os.path.dirname(path)
        if not root or paths.is_drive_root(root) or paths.key(root) in containers:
            continue
        counts[root] += 1
    if len(counts) == 2:
        a, b = sorted(counts, key=paths.key)
        roots = (a,) if paths.is_within(b, a) else (a, b)
        counter[roots] += counts[a] + counts[b]
    else:
        for root, count in counts.items():
            if count >= 2:
                counter[(root,)] += count


@dataclass
class DuplicateBacklog:
    """A private, session-only list of unverified batches. Never accept paths from the UI."""
    excluded: frozenset = field(default_factory=frozenset)
    batches: list = field(default_factory=list)
    homes: dict = field(default_factory=dict)
    near: dict = field(default_factory=dict)
    containers: set = field(default_factory=set)
    paired_assets: set = field(default_factory=set)
    estimates: dict = field(default_factory=dict)
    review_ids: tuple = ()
    token: str = field(default_factory=lambda: uuid.uuid4().hex)


def _mismatch_reason(st, size):
    if (not stat.S_ISREG(st.st_mode) or fsops.st_is_link(st)
            or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES):
        return 'protected'
    return 'size' if st.st_size != size else 'mtime'


@dataclass
class _ReadIssues:
    """Only counts travel with coverage. Keep a few paths in the local tool for inspection."""
    counts: Counter = field(default_factory=Counter)
    examples: list = field(default_factory=list)

    def add(self, stage, path, reason):
        self.counts[stage + ':' + reason] += 1
        if len(self.examples) < 30:
            self.examples.append({'stage': stage, 'reason': reason, 'path': path})

    def extend(self, other):
        self.counts.update(other.counts)
        self.examples.extend(other.examples[:30 - len(self.examples)])


def _reference_work(directories, homes, near, cancel):
    """Approximate tree sizes from the existing enumeration, never eligibility.

    Children usually follow their parent in the walk. Overlapping roots may
    change this order, which is fine for hints. The reference walk still checks
    every boundary independently. Only per-location counts survive this call.
    """
    work = {}
    for index, folder in enumerate(reversed(directories)):
        if not index % 512:
            fsops.check_cancel(cancel)
        parent, leaf = os.path.split(folder)
        if parent in directories and parent != folder and leaf.lower() not in REF_SKIP_DIRS:
            directories[parent] += directories[folder]
    for key, (kind, root) in homes.items():
        if kind in ('project', 'unity'):
            work[key] = directories.get(os.path.normcase(os.path.abspath(root)), 0)
    for key, root in near.items():
        work[key] = directories.get(os.path.normcase(os.path.abspath(root)), 0)
    return work


def find_duplicates(roots: list[str], *, min_size: int = 1024 * 1024, skip=None, ref_skip=None, cancel=None, progress=None,
                    container_roots=(), max_files: int | None = None, max_hash_bytes: int | None = None,
                    max_reference_bytes: int | None = None, max_hash_seconds=None, max_reference_seconds=None,
                    cross_drives: bool = True, drive_roots=(), backlog: DuplicateBacklog | None = None, memo=None,
                    preview=None, split_managed: bool = False, fast_references: bool = False) -> dict:
    """Return {'groups': [...], 'stats': {...}}.

    ``skip(path) -> bool`` excludes directories (system folders, user exclusions).
    """
    started = time.time()
    by_size: dict[tuple[int, str], list] = {}
    drive_keys = sorted((paths.key(r) for r in drive_roots if r), key=len, reverse=True)

    def volume_of(path, device):
        if cross_drives:
            return ''
        key = paths.key(path)
        return next((root for root in drive_keys if paths.is_within(key, root)),
                    os.path.splitdrive(key)[0] or str(device))
    seen_dirs = {}
    homes: dict[str, tuple[str, str]] = {}  # programs' folders and code projects met on the way
    paired_assets = set()
    files_seen = 0
    truncated = False
    issues = _ReadIssues()
    containers = {paths.key(r) for r in container_roots if r}
    listing_done = False

    def report(phase, **extra):
        if progress:
            progress({'phase': phase, 'files': files_seen, 'elapsed': time.time() - started, **extra})

    def unreadable(path, exc):
        if not skip or not skip(path):
            issues.add('directory', path, fsops.read_reason(exc))

    for root in roots:
        if listing_done:
            break
        for dirpath, files, dirs in fsops.walk_files(root, cancel, on_error=unreadable, skip_tree=skip):
            dkey = os.path.normcase(os.path.abspath(dirpath))
            if dkey in seen_dirs:
                dirs.clear()
                continue
            seen_dirs[dkey] = 1 + len(files)
            if paths.sandbox_layout([e.name for e in files], [d.name for d in dirs]):
                dirs.clear()  # a 演练环境: its look-alike system files are 盘序's own test data, not the user's copies
                continue
            if paths.key(dirpath) not in containers:
                unity = {'assets', 'projectsettings'} <= {d.name.lower() for d in dirs}
                kind = ('unity' if unity else 'program' if is_program_dir(files, dirs)
                        else 'project' if is_project_dir(files, dirs) else None)
                if kind:
                    homes[paths.key(dirpath)] = (kind, dirpath)
            sidecars = {e.name[:-5].lower() for e in files if e.name.lower().endswith('.meta')}
            for entry in files:
                file_path = os.path.join(dirpath, entry.name)
                if skip and skip(file_path):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    issues.add('entry', file_path, fsops.read_reason(exc))
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_size < min_size:
                    continue
                if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                    continue
                if max_files is not None and files_seen >= max_files:
                    truncated = listing_done = True
                    break
                files_seen += 1
                if entry.name.lower() in sidecars:
                    paired_assets.add(file_path)
                bucket = (st.st_size, volume_of(file_path, st.st_dev))
                by_size.setdefault(bucket, []).append([file_path, st.st_mtime,
                                                      fsops.file_size(file_path, st)])
            if files_seen % 500 == 0:
                report('listing')
            if listing_done:
                break

    candidates = {s: v for s, v in by_size.items() if len(v) > 1}
    # drop hard links to the same physical file
    for bucket, items in list(candidates.items()):
        unique, ids = [], set()
        for item in items:
            fsops.check_cancel(cancel)
            try:
                st = os.lstat(fsops.long_path(item[0]))
                if not _matches(st, bucket[0], item[1]):
                    issues.add('identity', item[0], _mismatch_reason(st, bucket[0]))
                    continue
                ident = (st.st_dev, st.st_ino) if st.st_ino else None
            except OSError as exc:
                issues.add('identity', item[0], fsops.read_reason(exc))
                continue
            if ident and ident in ids:
                continue
            if ident:
                ids.add(ident)
            unique.append((*item, ident, st.st_mtime_ns))
        if len(unique) > 1:
            candidates[bucket] = unique
        else:
            del candidates[bucket]

    total_candidates = sum(len(v) for v in candidates.values())
    bounded = max_hash_seconds is not None or max_hash_bytes is not None
    ordered = _candidate_batches(candidates, homes, bounded, cancel, max_hash_bytes)
    batches = [(size, items) for (size, _), items in ordered]
    held = ()
    # A normal small search should still finish in one pass. Split only when
    # the internal batches alone could exceed a whole-disk pass. Never throw
    # away a batch or strand it in a call with no private continuation queue.
    if split_managed and backlog is not None and max_hash_bytes and _upper_bytes(batches) > max_hash_bytes:
        outside, internal = _split_batches(batches, homes, cancel)
        if _upper_bytes(internal) > max_hash_bytes:
            batches, held = outside, internal

    # folders that hold a code project (never a folder the user chose to search, one of the user's own folders such
    # as Documents, nor a drive): what else lies in them is often the project's material
    chosen = {paths.key(r) for r in roots} | containers
    near = {}
    for kind, home in homes.values():
        parent = os.path.dirname(home)
        if kind in ('project', 'unity') and paths.key(parent) not in chosen and os.path.dirname(parent) != parent:
            near[paths.key(parent)] = parent

    queue = backlog if backlog is not None else DuplicateBacklog()
    queue.homes, queue.near = homes, near
    queue.containers, queue.paired_assets = containers, paired_assets
    if (max_reference_seconds is not None or backlog is not None) and len(homes) + len(near) >= 4:
        queue.estimates = _reference_work(seen_dirs, homes, near, cancel)
    seen_dirs.clear()
    stats = {'files': files_seen, 'roots': list(roots), 'min_size': min_size, 'file_limit': max_files,
             'managed_build_counts': dict(Counter(getattr(skip, 'managed_builds', {}).values())),
             'file_limit_reached': truncated, 'candidates': total_candidates, 'read_errors': sum(issues.counts.values()),
             'split_requested': split_managed, 'fast_references': fast_references,
             'cross_drives': cross_drives, 'hash_seconds_limit': max_hash_seconds, 'hash_limit': max_hash_bytes}
    result = _compare(batches, queue, stats, [], cancel, report,
                      ref_skip, max_reference_bytes, max_reference_seconds,
                      max_hash_bytes=max_hash_bytes, max_hash_seconds=max_hash_seconds, issues=issues,
                      memo=memo, preview=preview, held=held)
    if backlog is None:
        result['stats'].pop('continuation_id', None)
    result['stats']['seconds'] = round(time.time() - started, 1)
    return result


def continue_duplicates(previous, backlog, *, cancel=None, progress=None, skip=None, ref_skip=None,
                        max_reference_bytes=1024 ** 3, max_reference_seconds=120, memo=None, preview=None,
                        outside_only=False):
    """Compare only outstanding batches. Publish fresh results and a new token atomically."""
    stats = previous['stats'].copy()
    if not backlog.batches or stats.get('continuation_id') != backlog.token:
        raise ValueError('重复文件结果已变化，请重新查找')
    started = time.time()
    remaining = DuplicateBacklog(backlog.excluded, homes=backlog.homes, near=backlog.near,
                                 containers=backlog.containers, paired_assets=backlog.paired_assets,
                                 estimates=backlog.estimates, review_ids=backlog.review_ids)

    def report(phase, **extra):
        if progress:
            progress({'phase': phase, 'elapsed': time.time() - started, 'files': stats['files'], **extra})

    issues = _ReadIssues(Counter(stats.get('read_issue_counts', {})), list(previous.get('read_examples', ())))
    batches, held = backlog.batches, ()
    if outside_only:
        batches, held = _split_batches(batches, remaining.homes, None)
        if not batches:
            raise ValueError('没有包含外部文件的待比对候选')
    result = _compare(batches, remaining, stats, previous['groups'], cancel, report,
                      ref_skip, max_reference_bytes, max_reference_seconds, resuming=True, skip=skip, issues=issues, memo=memo,
                      preview=preview, held=held)
    stats['seconds'] = round(stats['seconds'] + time.time() - started, 1)
    return result, remaining if remaining.batches else None


def _matches(st, size, mtime):
    return (stat.S_ISREG(st.st_mode) and not fsops.st_is_link(st)
            and not getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES
            and st.st_size == size and st.st_mtime == mtime)


def _candidate_issue(item, size, resuming, skip):
    path, mtime, _, identity, mtime_ns = item
    if resuming and skip and skip(path):
        return 'protected'
    if fsops.has_reparse_ancestor(path):
        # The guard also fails closed for a missing leaf. Diagnose only if
        # its parent chain is safe. Never retry the actual content read.
        if not fsops.has_reparse_ancestor(os.path.dirname(os.path.abspath(path))):
            try:
                os.lstat(fsops.long_path(path))
            except OSError as exc:
                return fsops.read_reason(exc)
        return 'protected'
    try:
        st = os.lstat(fsops.long_path(path))
    except OSError as exc:
        return fsops.read_reason(exc)
    if fsops.st_is_link(st) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
        return 'protected'
    if identity is not None and identity != (st.st_dev, st.st_ino):
        return 'replaced'
    if not _matches(st, size, mtime) or st.st_mtime_ns != mtime_ns:
        return _mismatch_reason(st, size)
    return None


def _read_cost(size):
    return size + (2 * EDGE if size > 2 * EDGE else 0)


class _HashDeadline(Exception):
    pass


class _BudgetChanged(Exception):
    """A possible index hit turned out to require a real read beyond the current limit."""


class _Comparison:
    """Read one size / volume batch at a time. Never publish half of a batch."""

    def __init__(self, batches, queue, cancel, report, resuming, skip, limit, seconds, memo=None):
        self.memo = memo
        self.queue, self.cancel, self.report = queue, cancel, report
        self.resuming, self.skip = resuming, skip
        self.limit = limit
        self.total = sum(len(items) for _, items in batches)
        self.upper = _upper_bytes(batches)
        if limit is not None:
            self.upper = min(self.upper, limit)
        self.deadline = time.monotonic() + seconds if seconds is not None else None
        self.read = self.sampled = self.completed = self.errors = 0
        self.issues = _ReadIssues()
        self.next_report = 0
        self.probe_left = (limit or 0) // 64
        self.groups = []

    def check(self):
        fsops.check_cancel(self.cancel)
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise _HashDeadline

    def fits(self, cost):
        return self.limit is None or self.read + cost <= self.limit

    def on_bytes(self, n):
        self.read += n
        if self.read % (64 * CHUNK) < n:
            self.report('full', bytes_done=self.read, bytes_total=self.upper, completed_files=self.completed,
                        total_files=self.total, confirmed=len(self.groups))

    def missing(self, items, size, full, count=None):
        needed = len(items) if count is None else count
        if not self.memo or not self.memo.index.rows:
            return needed
        for i, item in enumerate(items):
            if i % 256 == 0:
                self.check()
            if self.memo.estimate(item, size, full):
                needed -= 1
                if not needed:
                    break
        return needed

    def digest(self, item, size, full):
        cost = size if full else min(size, 2 * EDGE)

        def compute(handle):
            # A stale or missing revision is never a free read.
            if not self.fits(cost):
                raise _BudgetChanged
            opts = {'handle': handle} if handle is not None else {}
            if full:
                return _hash_full(item[0], self.cancel, self.on_bytes, expected_size=size, deadline=self.deadline, **opts)
            self.read += cost
            return _hash_partial(item[0], size, **opts)

        return self.memo.read(item, size, full, compute, cost) if self.memo else compute(None)

    def matching(self, items, size, issues, *, full):
        buckets = {}
        stage = 'full' if full else 'sample'
        for item in items:
            self.check()
            reason = _candidate_issue(item, size, self.resuming, self.skip)
            if reason:
                issues.add(stage, item[0], reason)
                continue
            digest = self.digest(item, size, full)
            if not full:
                self.sampled += 1
                if self.sampled % 200 == 0:
                    self.report('quick', done=self.sampled, total=self.total, completed_files=self.completed,
                                total_files=self.total, confirmed=len(self.groups), bytes_done=self.read)
            self.check()
            reason = _candidate_issue(item, size, self.resuming, self.skip)
            if digest is not None and not reason:
                buckets.setdefault(digest, []).append(item)
            else:
                issues.add(stage, item[0], reason or 'unreadable')
        return [(digest, matches) for digest, matches in buckets.items() if len(matches) > 1]

    def group(self, size, digest, items):
        files = []
        for p, mtime, used, *_ in sorted(items, key=lambda it: it[1]):
            copy = {'path': p, 'mtime': mtime, 'size': used, 'logical_size': size,
                    **(place_of(p, self.queue.homes, self.queue.near) or {})}
            warning = copy_caution(p, p in self.queue.paired_assets or
                                   (self.resuming and os.path.lexists(fsops.long_path(p + '.meta'))),
                                   loose=not copy.get('place'))
            if warning:
                copy.setdefault('manual_reason', warning)
            files.append(copy)
        return {'content_id': digest.hex(), 'size': size, 'files': files,
                'wasted': sum(f['size'] for f in files[1:])}

    def compare(self, size, items):
        self.check()
        if self.resuming and time.monotonic() >= self.next_report:
            self.next_report = time.monotonic() + 0.35
            self.report('quick', completed_files=self.completed, total_files=self.total,
                        confirmed=len(self.groups), bytes_done=self.read, batch_files=len(items))
            self.check()
        # Sampling only part of the batch could strand a lone peer in the next pass.
        if self.limit is not None:
            probe = self.missing(items, size, False) * min(size, 2 * EDGE)
            minimum = probe + (self.missing(items, size, True, 2) * size if size > 2 * EDGE else 0)
            if not self.fits(minimum):
                if (size <= 2 * EDGE or 2 * size <= self.limit or probe > self.probe_left
                        or not self.fits(probe)):
                    self.queue.batches.append((size, items))
                    return
                self.probe_left -= probe
        issues = _ReadIssues()
        quick = self.matching(items, size, issues, full=False)
        verified, pending = [], []
        for prefix, peers in quick:
            if size <= 2 * EDGE:
                verified.append(self.group(size, prefix, peers))
            elif self.limit is None or self.fits(size * self.missing(peers, size, True)):
                complete = self.matching(peers, size, issues, full=True)
                verified.extend(self.group(size, digest, group) for digest, group in complete)
            else:
                pending.append((size, peers))
        self.groups.extend(verified)
        self.queue.batches.extend(pending)
        # A stopped batch will be retried. Publish its diagnostics only on commit.
        self.issues.extend(issues)
        self.errors += sum(issues.counts.values())
        self.completed += len(items) - sum(len(peers) for _, peers in pending)


def update_reference_coverage(stats, groups):
    """Count each root once, including unfinished descendants and earlier batches."""
    by_root, excluded_by, keys = {}, {}, set()
    for group in groups:
        for f in group['files']:
            if f.get('place') not in ('project', 'near') or not f.get('place_root'):
                continue
            root = paths.key(f['place_root'])
            reasons = by_root.setdefault(root, set())
            evidence = f.get('refs') or {}
            if not evidence.get('complete'):
                if f.get('ref_key'):
                    keys.add(f['ref_key'])
                reasons.update(evidence.get('issues') or ['stopped'])
                excluded_by.setdefault(root, set()).update(evidence.get('exclusions', []))
    if 'recovered_reference_keys' in stats:
        stats['recovered_reference_keys'] = [key for key in stats['recovered_reference_keys'] if key in keys]
    stopped = {'budget', 'timeout', 'stopped', 'location_limit'}
    gaps = [reasons for reasons in by_root.values() if reasons]
    interrupted = sum(bool(reasons & stopped) for reasons in gaps)
    stats.update(
        references_complete=not gaps, reference_locations=len(by_root), reference_completed=len(by_root) - len(gaps),
        reference_cut_short=interrupted, reference_finished_with_gaps=len(gaps) - interrupted,
        reference_skipped=sum(bool(reasons - stopped) for reasons in gaps),
        reference_protected=sum(reasons == {'excluded'} for reasons in gaps),
        reference_issue_counts=dict(Counter(code for reasons in gaps for code in reasons)),
        reference_exclusions=dict(Counter(code for reasons in excluded_by.values() for code in reasons)))


def _compare(batches, queue, stats, existing, cancel, report, ref_skip, max_reference_bytes,
             max_reference_seconds, *, issues, resuming=False, skip=None, max_hash_bytes=None, max_hash_seconds=None,
             memo=None, preview=None, held=()):
    reserved = sum(len(items) for _, items in held)
    if memo:
        memo.split_managed = bool(reserved)
    reader = _Comparison(batches, queue, cancel, report, resuming, skip, max_hash_bytes, max_hash_seconds, memo)
    timed_out = paused = False
    for index, (size, items) in enumerate(batches):
        try:
            if memo:
                memo.checkpoint(reserved + reader.total - reader.completed)
            before = len(reader.groups)
            reader.compare(size, items)
            if preview and len(reader.groups) != before:
                # Only committed batches. A same-size bucket or a quick hash is not a match.
                preview.duplicates(reader.groups[before:])
        except _BudgetChanged:
            queue.batches.append((size, items))
        except (_HashDeadline, fsops.Cancelled) as exc:
            paused = isinstance(exc, fsops.Cancelled)
            if paused and not resuming:
                if memo:
                    memo.checkpoint(reserved + reader.total - reader.completed, finish=True)
                raise
            timed_out = not paused
            # The in-flight batch was never published, even if some reads finished.
            queue.batches.extend(batches[index:])
            break

    # During a selective continuation the unrequested batches remain pending,
    # even if the user pauses before the first read. They never enter previews.
    queue.batches.extend(held)
    if memo:
        memo.checkpoint(sum(len(items) for _, items in queue.batches), finish=True)
        stats['reused_digests'] = stats.get('reused_digests', 0) + memo.hits
        stats['saved_reads'] = stats.get('saved_reads', 0) + memo.saved_bytes
    if preview:
        preview.flush('dups')
    added = sorted(reader.groups, key=lambda g: g['wasted'], reverse=True)
    first_id = max((g['id'] for g in existing), default=-1) + 1
    for index, group in enumerate(added, start=first_id):
        group['id'] = index
        if resuming:
            group['continued'] = True
    locations = Counter()
    for _, items in queue.batches:
        _deferred_locations(items, queue.homes, queue.near, queue.containers, locations,
                            None if resuming else cancel)
    try:
        refs = check_references(added, cancel, lambda p: report(**p, completed_files=reader.completed,
                                total_files=reader.total, candidate_errors=reader.errors, confirmed=len(added)),
                                skip=ref_skip, memo=memo.index.references(memo.volumes) if memo else None,
                                max_bytes=max_reference_bytes, max_seconds=max_reference_seconds,
                                fast=stats.get('fast_references', False), estimates=queue.estimates)
    except fsops.Cancelled:
        if not resuming:
            raise
        paused = True
        # Leave every interrupted reference check explicitly unknown, including on first read.
        refs = check_references(added, max_bytes=0)
        for group in added:
            for f in group['files']:
                if f.get('refs'):
                    f['refs']['issues'] = ['stopped']

    groups = sorted([*existing, *added], key=lambda g: g['wasted'], reverse=True)
    ref_tokens = {paths.key(f['place_root']): f['ref_key'] for g in existing
                  for f in g['files'] if f.get('ref_key')}
    for group in added:
        for f in group['files']:
            if f.get('place') in ('project', 'near') and not (f.get('refs') or {}).get('complete'):
                # Bind an on-demand check to a scanned location, never a UI-supplied path.
                root = paths.key(f['place_root'])
                if root not in ref_tokens:
                    ref_tokens[root] = uuid.uuid4().hex
                f['ref_key'] = ref_tokens[root]
    update_reference_coverage(stats, groups)
    pending = sum(len(items) for _, items in queue.batches)
    _, internal = _split_batches(queue.batches, queue.homes, None if resuming else cancel)
    failed = stats.get('candidate_errors', 0) + reader.errors
    issues.extend(reader.issues)
    stats.update(
        scan_id=uuid.uuid4().hex, read_issue_counts=dict(issues.counts),
        groups=len(groups), wasted=sum(g['wasted'] for g in groups),
        truncated=bool(stats['file_limit_reached'] or pending), timed_out=timed_out, paused=paused,
        sampled_files=stats.get('sampled_files', 0) + reader.sampled, read_errors=stats['read_errors'] + reader.errors,
        checked_files=stats['candidates'] - pending - failed, candidate_errors=failed,
        hashed_bytes=stats.get('hashed_bytes', 0) + reader.read, deferred_files=pending,
        split_managed=bool(reserved), deferred_managed_files=sum(len(items) for _, items in internal),
        deferred_managed_bytes=_upper_bytes(internal), read_upper_bytes=_upper_bytes(queue.batches),
        deferred_scopes=[{'roots': list(folders), 'files': count} for folders, count in locations.most_common(3)],
        reference_bytes=stats.get('reference_bytes', 0) + refs['bytes'],
        reference_files=stats.get('reference_files', 0) + refs['searched'],
        reference_shared=stats.get('reference_shared', 0) + refs.get('shared_files', 0),
        reference_reused=stats.get('reference_reused', 0) + refs.get('reused', 0),
        reference_saved_bytes=stats.get('reference_saved_bytes', 0) + refs.get('saved_bytes', 0))
    if resuming:
        stats['added_groups'] = len(added)
        stats['supplemental_groups'] = stats.get('supplemental_groups', 0) + len(added)
    if pending:
        stats['continuation_id'] = queue.token
    else:
        stats.pop('continuation_id', None)
    return {'groups': groups, 'stats': stats, 'read_examples': issues.examples}


def verify_unchanged(path: str, size: int, mtime: float) -> bool:
    try:
        st = os.lstat(fsops.long_path(path))
    except OSError:
        return False
    return _matches(st, size, mtime)


def verify_group(files: list[dict], size: int, content_id: str | None, cancel=None) -> bool:
    """Recheck both sides of a proposed move, including every keeper. Never rely on dates alone."""
    if len(files) < 2 or not content_id:
        return False
    for f in files:
        fsops.check_cancel(cancel)
        path = f['path']
        if fsops.has_reparse_ancestor(path):
            return False
        if not verify_unchanged(path, size, f['mtime']):
            return False
        digest = _hash_partial(path, size) if size <= 2 * EDGE else _hash_full(path, cancel, expected_size=size)
        if not digest or digest.hex() != content_id or not verify_unchanged(path, size, f['mtime']):
            return False
    return True
