"""Private, bounded record of the specific cache files included in an estimate.

Paths are never recovered from the index. The live rule, exclusions and busy
checks still decide which files may be considered. A match can only narrow it.
"""
from __future__ import annotations

import base64
import hashlib
import os
import stat

from . import fsops, paths, winapi

WIDTH = 16
MAX_FILES = 1_000_000  # 16 MB packed per rule, regardless of path lengths


def _stamp(path: str, st: os.stat_result, *, allow_dir=False) -> bytes | None:
    # Use lstat at both ends. On Windows a cached DirEntry.stat has no file ID.
    supported = stat.S_ISREG(st.st_mode) or (allow_dir and stat.S_ISDIR(st.st_mode))
    if (not st.st_ino or not supported or fsops.st_is_link(st)
            or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES):
        return None
    version = (paths.key(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns,
               getattr(st, 'st_birthtime_ns', st.st_ctime_ns))
    return hashlib.blake2b(repr(version).encode('utf-8', 'surrogatepass'), digest_size=WIDTH).digest()


def manual_target(path: str) -> tuple[os.stat_result | None, str | None]:
    """Identity of a selected path, not a content inventory of a manually chosen subtree."""
    if not os.path.isabs(path) or fsops.path_issue(os.path.dirname(path), directory=True):
        return None, None
    try:
        st = os.lstat(fsops.long_path(path))
    except (OSError, ValueError):
        return None, None
    token = _stamp(path, st, allow_dir=True)
    return st, token.hex() if token else None


class FileReview(dict):
    """Only the ordinary dictionary (including a small revision) crosses the WebView bridge."""

    __slots__ = ('packed',)

    def __init__(self, scope: dict, packed: bytes):
        super().__init__(scope, inventory=hashlib.sha256(packed).hexdigest())
        self.packed = packed

    def allows(self, path: str, st: os.stat_result) -> bool:
        stamp = _stamp(path, st)
        if stamp is None:
            return False
        # A binary search avoids expanding the index into a set at cleanup.
        lo, hi = 0, len(self.packed) // WIDTH
        while lo < hi:
            mid = (lo + hi) // 2
            item = self.packed[mid * WIDTH:(mid + 1) * WIDTH]
            if item == stamp:
                return True
            if item < stamp:
                lo = mid + 1
            else:
                hi = mid
        return False


class Inventory:
    """Deduplicate short tokens, sort one bucket at a time and release it immediately."""

    def __init__(self):
        self.buckets = {}
        self.count = 0
        self.overflow = False

    def add(self, path: str, st: os.stat_result) -> bool | None:
        token = _stamp(path, st)
        if token is None:
            return None
        if self.overflow:
            return False
        bucket = self.buckets.setdefault(token[0], set())
        if token in bucket:
            return False
        if self.count >= MAX_FILES:
            self.overflow = True
            self.buckets.clear()
            return False
        bucket.add(token)
        self.count += 1
        return True

    def finish(self, scope: dict) -> FileReview:
        if self.overflow:
            raise ValueError('incomplete file inventory')
        return FileReview(scope, b''.join(b''.join(sorted(self.buckets.pop(i))) for i in sorted(self.buckets)))


def _rules(results):
    yield from results.get('junk_rows') or ()
    for item in (results.get('plan') or {}).get('items', ()):
        if item.get('kind') == 'rule':
            yield item


def export_inventories(results: dict) -> dict:
    """The private part travels once in the one-use, verified elevation hand-off."""
    out = {}
    for row in _rules(results):
        review = row.get('review')
        if isinstance(review, FileReview) and review['inventory'] not in out:
            out[review['inventory']] = base64.b64encode(review.packed).decode('ascii')
    return out


def restore_inventories(results: dict, payload: dict):
    decoded = {}
    for row in _rules(results):
        scope = row.get('review') or {}
        token = scope.get('inventory')
        if token is None:
            continue
        if token not in decoded:
            encoded = payload.get(token)
            if not isinstance(encoded, str) or len(encoded) > ((WIDTH * MAX_FILES + 2) // 3) * 4:
                raise ValueError('missing or oversized file inventory')
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) % WIDTH or hashlib.sha256(raw).hexdigest() != token:
                raise ValueError('invalid file inventory')
            decoded[token] = raw
        row['review'] = FileReview(scope, decoded[token])
