"""Bounded comparisons of completed space scans. No file names, file content or deletion authority.

A frame covers one scan root. A heap of the next-largest siblings uses the
existing size-sorted tree, without walking the disk again. Root paths and live
node IDs stay in the session. Only the explicitly enabled store can retain
relative directory names, protected by the current Windows account.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
import ntpath
import os
import stat
import tempfile
import threading
import time
import uuid
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass

from . import fsops, paths, winapi
from .scanner import COVERAGE, FLAG_DENIED

DAYS = 30
PER_SCOPE = 12
TOTAL = 48
NODES = 3072
DEPTH = 64
PAGE = 50
MAX_FILE = 6 * 1024 ** 2
MAX_RAW = 20 * 1024 ** 2
_MAX_NAMES = 256 * 1024
_MARKER = b'PanXu/space-history/1\0'
_PLAIN = b'PXSH-1\0'
_INVALID = '空间记录已变化，请返回「占用变化」重新选择。'
_CANNOT_WRITE = '本次比较仍可用，未能安全保存到本机。请检查数据目录和 Windows 账户。'
_CANNOT_READ = '未能读取本机记录，已暂停写入。可以清除旧记录后重试。'


def _digest(*parts):
    return hashlib.sha256(repr(parts).encode('utf-8', 'surrogatepass')).hexdigest()


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8', 'surrogatepass')


def _volume(root):
    """One local volume reading. A folder does not have its own free space."""
    sim = winapi.simulation()
    if sim:
        base = next((d for d in sim.drive_roots if paths.is_within(root, d)), None)
        if not base:
            return None
        fixed = True
    elif winapi.IS_WINDOWS:
        drive = ntpath.splitdrive(root)[0]
        if len(drive) != 2 or drive[1] != ':':
            return None
        base = drive + '\\'
        kind = winapi.drive_type(base)
        if kind not in (winapi.DRIVE_FIXED, winapi.DRIVE_REMOVABLE, winapi.DRIVE_RAMDISK):
            return None
        fixed = kind == winapi.DRIVE_FIXED
    else:
        return 'session', None, False
    identity = winapi.volume_id(base)
    if not identity:
        return None
    free = None
    if paths.key(base) == paths.key(root):
        try:
            free = winapi.disk_usage(base).free
        except OSError:
            pass
    return identity, free, fixed


# A row is [parent index, relative name, bytes, files, subtree gaps, local gaps, omitted children].
_PARENT, _NAME, _SIZE, _FILES, _GAP, _LOCAL, _SKIPPED = range(7)


@dataclass
class Current:
    data: dict
    root: str
    nodes: tuple[int, ...]
    fixed: bool


def _capture(scan, node, root, scope, free, fixed, cancel):
    rows, ids, heap = [], [], []
    label_bytes = 0

    def offer(parent, peer, children, level):
        if peer < len(children) and level <= DEPTH:
            n = children[peer]
            heapq.heappush(heap, (-n.size, parent, peer, level, children))

    def append(entry, parent, name, level):
        children = entry.children or ()
        rows.append([parent, name, entry.size, entry.files, entry.flags & COVERAGE,
                     scan.local_gaps[entry.id], len(children)])
        ids.append(entry.id)
        offer(len(rows) - 1, 0, children, level + 1)

    append(node, -1, '', 0)
    while heap and len(rows) < NODES:
        if not len(rows) % 128:
            fsops.check_cancel(cancel)
        _, parent, peer, depth, siblings = heapq.heappop(heap)
        child = siblings[peer]
        label_bytes += len(_encode(child.name))
        if label_bytes > _MAX_NAMES:
            break
        rows[parent][_SKIPPED] -= 1
        append(child, parent, child.name, depth)
        offer(parent, peer + 1, siblings, depth)
    data = {'id': uuid.uuid4().hex, 'at': scan.finished_at, 'location': _digest(paths.key(root)),
            'scope': scope, 'free': free, 'rows': rows}
    return Current(data, root, tuple(ids), fixed)


def _info(frame):
    row = frame['rows'][0]
    return {'id': frame['id'], 'at': frame['at'], 'size': row[_SIZE], 'files': row[_FILES],
            'free': frame['free'], 'gaps': row[_GAP], 'nodes': len(frame['rows']),
            'limited': any(r[_SKIPPED] for r in frame['rows'])}


def _children(rows):
    result = defaultdict(dict)
    for i, row in enumerate(rows[1:], 1):
        result[row[_PARENT]][row[_NAME]] = i
    return result


def compare(old, live, direction='all', offset=0):
    """Partition each side into disjoint regions. Match by name within the same parent.

    Disappearing from a bounded top list is *not* evidence of deletion. Fold
    those children into a shared remainder. Never turn a coverage gap into
    apparent growth or savings. Shared unaffected children remain comparable.
    """
    current = live.data
    if (old['scope'] != current['scope'] or old['at'] >= current['at']
            or direction not in ('all', 'up', 'down') or type(offset) is not int or offset < 0):
        raise ValueError(_INVALID)
    before, after = old['rows'], current['rows']
    left, right = _children(before), _children(after)
    changes = []
    unknown = {'areas': 0, 'before': 0, 'after': 0}

    def record(path, kind, a, b, target, gap):
        if gap:
            unknown['areas'] += 1
            unknown['before'] += a
            unknown['after'] += b
        elif a != b:
            changes.append({'path': path, 'kind': kind, 'before': a, 'after': b, 'delta': b - a,
                            'node_id': live.nodes[target]})

    stack = [(0, 0, live.root)]
    while stack:
        ia, ib, path = stack.pop()
        a, b = before[ia], after[ib]
        ca, cb = left[ia], right[ib]
        ra, rb = a[_SIZE], b[_SIZE]
        folded = bool(a[_SKIPPED] or b[_SKIPPED])
        gap = (a[_GAP] if a[_SKIPPED] else a[_LOCAL]) | (b[_GAP] if b[_SKIPPED] else b[_LOCAL])
        for name, i in ca.items():
            if name in cb:
                j = cb[name]
                ra -= before[i][_SIZE]
                rb -= after[j][_SIZE]
                stack.append((i, j, os.path.join(path, name)))
            elif not b[_SKIPPED] and not b[_LOCAL]:
                ra -= before[i][_SIZE]
                record(os.path.join(path, name), 'absent', before[i][_SIZE], 0, ib, before[i][_GAP])
            else:
                gap |= before[i][_GAP]
                folded = True
        for name, j in cb.items():
            if name in ca:
                continue
            if not a[_SKIPPED] and not a[_LOCAL]:
                rb -= after[j][_SIZE]
                record(os.path.join(path, name), 'appeared', 0, after[j][_SIZE], j, after[j][_GAP])
            else:
                gap |= after[j][_GAP]
                folded = True
        record(path, 'rest' if folded else 'own', ra, rb, ib, gap)
    changes.sort(key=lambda row: (-abs(row['delta']), row['path'].casefold(), row['path']))
    up = [row for row in changes if row['delta'] > 0]
    down = [row for row in changes if row['delta'] < 0]
    items = {'all': changes, 'up': up, 'down': down}[direction]
    net = after[0][_SIZE] - before[0][_SIZE]
    return {'previous': _info(old), 'delta': net, 'unknown': unknown,
            'free_delta': current['free'] - old['free'] if None not in (current['free'], old['free']) else None,
            'increase': sum(item['delta'] for item in up), 'decrease': -sum(item['delta'] for item in down),
            'counts': {'all': len(changes), 'up': len(up), 'down': len(down)},
            'largest': abs(items[0]['delta']) if items else 0, 'offset': offset, 'limit': PAGE,
            'items': items[offset:offset + PAGE]}


def _number(x):
    return type(x) is int and 0 <= x <= (1 << 64) - 1


def _hex(x, size):
    return isinstance(x, str) and len(x) == size and all(c in '0123456789abcdef' for c in x)


def _valid(frame):
    """Validate shape, signs, names, bounds and tree totals before displaying any stored data."""
    if (not isinstance(frame, dict) or set(frame) != {'id', 'at', 'location', 'scope', 'free', 'rows'}
            or not _hex(frame['id'], 32) or not _hex(frame['location'], 64) or not _hex(frame['scope'], 64)
            or type(frame['at']) not in (float, int) or not math.isfinite(frame['at']) or frame['at'] <= 0
            or (frame['free'] is not None and not _number(frame['free']))
            or not isinstance(frame['rows'], list) or not 1 <= len(frame['rows']) <= NODES):
        return False
    seen, depths, unused = set(), [], []
    for i, row in enumerate(frame['rows']):
        if not isinstance(row, list) or len(row) != 7 or not all(_number(v) for v in row[2:]):
            return False
        parent, name, size, files, gap, local, missed = row
        if (type(parent) is not int or not isinstance(name, str) or gap & ~COVERAGE or local & ~gap
                or len(name) > 1024 or (parent, name) in seen):
            return False
        if i == 0:
            if parent != -1 or name:
                return False
            depth = 0
        else:
            if (not 0 <= parent < i or name in ('', '.', '..') or any(c in name for c in '/\\:\0')
                    or gap & ~frame['rows'][parent][_GAP]):
                return False
            depth = depths[parent] + 1
            unused[parent][0] -= size
            unused[parent][1] -= files
            if depth > DEPTH or min(unused[parent]) < 0:
                return False
        depths.append(depth)
        unused.append([size, files])
        seen.add((parent, name))
    return True


class _HistoryFile:
    def __init__(self, directory, protect, unprotect):
        self.directory = os.path.abspath(directory)
        self.path = os.path.join(self.directory, 'space-history-v1.bin')
        self.size = 0
        self.protect, self.unprotect = protect, unprotect

    def _inspect(self):
        if fsops.path_issue(self.directory, directory=True):
            raise ValueError
        try:
            st = os.lstat(self.path)
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or fsops.st_is_link(st)
                or st.st_size > MAX_FILE or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES):
            raise ValueError
        with open(self.path, 'rb') as fh:
            if not os.path.samestat(st, os.fstat(fh.fileno())) or fh.read(len(_MARKER)) != _MARKER:
                raise ValueError
        return st

    def read(self):
        st = self._inspect()
        if st is None:
            return []
        self.size = st.st_size
        with open(self.path, 'rb') as fh:
            if not os.path.samestat(st, os.fstat(fh.fileno())) or fh.read(len(_MARKER)) != _MARKER:
                raise ValueError
            blob = fh.read(MAX_FILE + 1)
        if not blob or len(blob) + len(_MARKER) != st.st_size:
            raise ValueError
        plain = self.unprotect(blob, 'dpapi')
        if not plain.startswith(_PLAIN) or len(plain) > MAX_FILE:
            raise ValueError
        unpack = zlib.decompressobj()
        raw = unpack.decompress(plain[len(_PLAIN):], MAX_RAW + 1)
        if not unpack.eof or unpack.unused_data or len(raw) > MAX_RAW:
            raise ValueError
        frames = json.loads(raw.decode('utf-8', 'surrogatepass'))
        if (not isinstance(frames, list) or len(frames) > TOTAL or not all(map(_valid, frames))
                or len({item['id'] for item in frames}) != len(frames)):
            raise ValueError
        return frames

    def remove(self):
        st = self._inspect()
        if st is not None:
            def unchanged(_, current):
                return (os.path.samestat(st, current) and current.st_nlink == 1
                        and (st.st_size, st.st_mtime_ns) == (current.st_size, current.st_mtime_ns))

            if not fsops.remove_file(self.path, fsops.DeleteStats(), reviewed=unchanged):
                raise OSError
        self.size = 0

    def write(self, frames):
        if not frames:
            self.remove()
            return set()
        # Keep the newest records within both plaintext and encrypted byte limits.
        parts = []
        size = 2
        for frame in frames:
            encoded = _encode(frame)
            size += len(encoded) + 1
            if size > MAX_RAW:
                break
            parts.append(encoded)
        while parts:
            payload = _PLAIN + zlib.compress(b'[' + b','.join(parts) + b']', 3)
            if len(payload) + 2048 < MAX_FILE:
                break
            del parts[max(0, len(parts) * 4 // 5):]
        if not parts:
            raise ValueError
        blob, scheme = self.protect(payload)
        if scheme != 'dpapi' or not blob or len(blob) + len(_MARKER) > MAX_FILE:
            raise ValueError
        self._inspect()
        fd, tmp = tempfile.mkstemp(prefix='px-space-', suffix='.part', dir=self.directory)
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(_MARKER)
                fh.write(blob)
                fh.flush()
                os.fsync(fh.fileno())
            self._inspect()
            os.replace(tmp, self.path)
            self.size = len(_MARKER) + len(blob)
        finally:
            if os.path.lexists(tmp) and not fsops.path_issue(self.directory, directory=True):
                fsops.remove_file(tmp, fsops.DeleteStats())
        return {frame['id'] for frame in frames[:len(parts)]}


class SpaceHistory:
    def __init__(self, data_dir, remember=False, *, allow_disk=False, clock=time.time,
                 volume=None, protect=None, unprotect=None):
        self.store = _HistoryFile(data_dir, protect or winapi.protect_secret, unprotect or winapi.unprotect_secret)
        self.allow_disk = allow_disk
        self.remember = bool(allow_disk and remember)
        self.loaded = not self.remember
        self.clock, self.volume = clock, volume or _volume
        self.lock = threading.RLock()
        self.frames = []
        self.save_ids = set()
        self.stored_ids = set()
        self.active = {}
        self.active_at = None
        self.warning = ''
        self.broken = False
        self.skipped = 0

    def _trim(self):
        now, counts, keep = self.clock(), Counter(), []
        for frame in sorted(self.frames, key=lambda f: f['at'], reverse=True):
            scope = frame['scope']
            if (0 <= now - frame['at'] < DAYS * 86400 and counts[scope] < PER_SCOPE
                    and len(keep) < TOTAL):
                counts[scope] += 1
                keep.append(frame)
        ids = {f['id'] for f in keep}
        self.save_ids.intersection_update(ids)
        self.active = {key: val for key, val in self.active.items() if key in ids}
        self.frames = keep

    def _load(self):
        if not self.loaded:
            self.loaded = True
            try:
                self.frames = self.store.read()
                self.stored_ids = {f['id'] for f in self.frames}
                self.save_ids = self.stored_ids.copy()
            except (OSError, ValueError, zlib.error, RecursionError, OverflowError):
                self.warning = _CANNOT_READ
                self.broken = True
        self._trim()
        if self.stored_ids - self.save_ids:
            self._save()

    def _save(self):
        if not self.remember or self.broken:
            return
        try:
            self.stored_ids = self.store.write([f for f in self.frames if f['id'] in self.save_ids])
            self.warning = ''
        except (OSError, ValueError, zlib.error, OverflowError):
            self.warning = _CANNOT_WRITE

    def clear(self):
        """Forget both the session and the encrypted file, never the scan or the operation log."""
        with self.lock:
            if self.allow_disk:
                try:
                    self.store.remove()
                except (OSError, ValueError) as exc:
                    raise ValueError('无法安全清除本机记录。请检查目录权限和文件是否被占用。') from exc
            self.loaded = True
            self.broken = False
            self.warning = ''
            self.frames.clear()
            self.stored_ids.clear()
            self.save_ids.clear()
            self.active.clear()
            self.active_at = None
            self.skipped = 0

    def configure(self, enabled, save_setting):
        if type(enabled) is not bool or not self.allow_disk:
            raise ValueError('请在自己的 Windows 账户中选择是否保存空间记录。')
        with self.lock:
            if not enabled:
                self.clear()
                self.remember = False
                save_setting(False)
                return
            # A repeated enable can arrive before the first read on startup.
            # Never treat the not-yet-loaded history as an empty file to save.
            self._load()
            if self.remember:
                return
            # Build the opt-in set only after the preference actually commits.
            # A failed attempt must never make an earlier scan eligible later.
            save_setting(True)
            self.remember = True
            self.save_ids.update(key for key, row in self.active.items() if row.fixed)
            if self.save_ids:
                self._save()

    def prepare(self, scan, *, admin, exclusions, profile, cancel=None):
        """Take the readings at scan time. Commit separately, only after the whole job succeeds."""
        if not scan.complete or scan.stats.get('revision'):
            return []
        roots = scan.root.children if scan.multiple else (scan.root,)
        settings = (bool(admin), tuple(sorted(set(map(paths.key, exclusions)))), paths.key(profile))
        snapshots = []
        for node in roots or ():
            fsops.check_cancel(cancel)
            root = scan.path_of(node)
            identity = scan.root_ids.get(root)
            if (not identity or not identity[1] or
                    (scan.local_gaps[node.id] & FLAG_DENIED and not node.files and not node.children)):
                continue
            try:
                volume = self.volume(root)
                if not volume or fsops.path_issue(root, directory=True):
                    continue
                if identity != scan.root_id(os.lstat(fsops.long_path(root))):
                    continue
                disk_id, free, fixed = volume
                # A newly excluded service tree must not appear as reclaimed bytes
                # relative to a scan that still measured it. Keep unrelated scopes.
                omitted = sorted(paths.key(b.path) for b in scan.protected if paths.is_within(b.path, root))
                config = (*settings, omitted) if omitted else settings
                scope = _digest('scope-v1', paths.key(root), disk_id, identity, config)
                snapshots.append(_capture(scan, node, root, scope, free, fixed, cancel))
            except (OSError, ValueError, OverflowError):
                continue
            if len(snapshots) == TOTAL:
                break
        return snapshots

    def commit(self, scan, snapshots):
        with self.lock:
            self._load()
            self.active = {row.data['id']: row for row in snapshots}
            self.active_at = scan.finished_at
            self.skipped = max(0, len(scan.roots) - len(snapshots))
            self.frames.extend(row.data for row in snapshots)
            if self.remember:
                self.save_ids.update(row.data['id'] for row in snapshots if row.fixed)
            self._trim()
            if self.stored_ids != self.save_ids:
                self._save()

    def invalidate(self):
        with self.lock:
            self.active.clear()
            self.active_at = None
            self.skipped = 0

    def _valid_scan(self, scan):
        return (scan is not None and scan.complete and scan.finished_at == self.active_at
                and not any(scan.stats.get(k) for k in ('revision', 'needs_rescan', 'estimated_change')))

    def _prior(self, frame):
        return [f for f in self.frames if f['scope'] == frame['scope'] and f['at'] < frame['at']]

    def info(self, scan=None):
        with self.lock:
            self._load()
            scopes = []
            valid = self._valid_scan(scan)
            if valid:
                for key, live in self.active.items():
                    frame = live.data
                    older = self._prior(frame)
                    other = any(f['location'] == frame['location'] and f['scope'] != frame['scope']
                                for f in self.frames)
                    scopes.append({**_info(frame), 'root': live.root, 'fixed': live.fixed, 'prior': len(older),
                                   'different': other, 'saved': key in self.stored_ids,
                                   'delta': frame['rows'][0][_SIZE] - older[0]['rows'][0][_SIZE] if older else None})
            return {'remember': self.remember, 'allow_disk': self.allow_disk, 'frames': len(self.frames),
                    'stored': len(self.stored_ids), 'bytes': self.store.size, 'warning': self.warning,
                    'skipped': self.skipped if valid else 0, 'scopes': scopes,
                    'stale': scan is not None and not valid, 'days': DAYS, 'per_scope': PER_SCOPE,
                    'total': TOTAL, 'max_nodes': NODES, 'max_bytes': MAX_FILE}

    def contains(self, scan, token, node_id):
        with self.lock:
            live = self.active.get(token) if isinstance(token, str) else None
            return bool(live and self._valid_scan(scan) and type(node_id) is int and node_id in live.nodes)

    def detail(self, scan, token, baseline=None, direction='all', offset=0):
        with self.lock:
            self._load()
            live = self.active.get(token) if isinstance(token, str) else None
            if not live or not self._valid_scan(scan):
                raise ValueError(_INVALID)
            previous = self._prior(live.data)
            old = next((f for f in previous if baseline is None or f['id'] == baseline), None)
            if not old:
                raise ValueError(_INVALID)
            return {'id': token, 'trend': [_info(f) for f in [*reversed(previous), live.data]],
                    **compare(old, live, direction, offset)}
