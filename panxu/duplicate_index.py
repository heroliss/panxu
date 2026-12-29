"""Bounded, optional cross-session duplicate read cache. Never used to authorise removal."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import os
import stat
import struct
import tempfile
import threading
import time
import uuid

from . import fsops, paths, winapi

# An opaque file ID, change stamp, creation time of the entry, digest length and digest.
_RECORD = struct.Struct('<20sQIB20s')
_MAX_RECORDS = 100_000
# A zero-length digest is a separate, bounded reference miss, never a content hash.
_MAX_REFERENCES = 12_000
_MAX_HEADER = 32 * 1024
_MAX_FILE = 6 * 1024 * 1024
_TTL = 14 * 86400
_MARKER = b'PanXu-duplicate-index-v1\n'
_PLAIN = b'PanXu-duplicate-content-v1\n'


def _same_file(st, item, size):
    return (stat.S_ISREG(st.st_mode) and not fsops.st_is_link(st) and st.st_nlink >= 1
            and not getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES
            and (st.st_dev, st.st_ino) == item[3] and st.st_mtime_ns == item[4] and st.st_size == size)


def _identifier(item, size, full):
    return _identity_key(item[3], item[4], size, full)


def _identity_key(identity, mtime_ns, size, full):
    # The same path can be reused by another file. No filename, path or source data in this key.
    if not identity or not all(identity):
        return None
    raw = f'{identity[0]}:{identity[1]}:{size}:{mtime_ns}:{int(full)}'.encode('ascii')
    return hashlib.blake2b(raw, digest_size=20, person=b'PanXu-files-v1').digest()


def _local_path(path):
    if (not isinstance(path, str) or not 0 < len(path) <= 32767 or '\0' in path
            or path.startswith(('\\\\', '//')) or not os.path.isabs(path)
            or os.path.normpath(path) != path):
        return False
    if os.name != 'nt':
        return True
    drive, tail = os.path.splitdrive(path)
    return (len(drive) == 2 and drive[0].isalpha() and drive[1] == ':' and ':' not in tail
            and not any(part.endswith((' ', '.')) for part in tail.split('\\')))


def _root_ids(roots):
    """Bind consent to the original folders, even if a drive letter or folder name gets reused."""
    result = []
    for root in roots:
        if fsops.has_reparse_ancestor(root):
            return None
        try:
            st = os.lstat(fsops.long_path(root))
        except (OSError, ValueError):
            return None
        if (not stat.S_ISDIR(st.st_mode) or not st.st_dev or not st.st_ino or fsops.st_is_link(st)
                or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES):
            return None
        raw = f'{st.st_dev}:{st.st_ino}'.encode('ascii')
        result.append(hashlib.blake2b(raw, digest_size=16, person=b'PanXu-roots-v1').hexdigest())
    return result


def _location(roots, volumes):
    if not roots or len(roots) > 64 or not all(isinstance(r, str) and os.path.isabs(r) for r in roots):
        return None
    # Only retain the outermost selected locations. The next enumeration applies today's folder priorities.
    top = []
    for root in sorted(roots, key=len):
        root = os.path.normpath(root)
        if not _local_path(root) or not paths.within_any(root, volumes):
            return None
        if not any(paths.is_within(root, parent) for parent in top):
            top.append(root)
    ids = _root_ids(top)
    return {'roots': top, 'root_ids': ids} if ids else None


def _valid_scope(scope, now):
    if not isinstance(scope, dict):
        return False
    fields = {'id', 'roots', 'root_ids', 'min_size', 'cross_drives', 'pending', 'saved'}
    if 'split_managed' in scope:
        if scope['split_managed'] is not True:
            return False
        fields.add('split_managed')
    review = scope.get('review_ids')
    if 'review_ids' in scope:
        if (not isinstance(review, list) or not 1 <= len(review) <= 256
                or not all(isinstance(v, str) and len(v) == 32 and all(ch in '0123456789abcdef' for ch in v) for v in review)
                or len(review) != len(set(review))):
            return False
        fields.add('review_ids')
    return (set(scope) == fields
            and isinstance(scope['id'], str) and len(scope['id']) == 32 and isinstance(scope['roots'], list)
            and 1 <= len(scope['roots']) <= 64 and all(_local_path(r) for r in scope['roots'])
            and isinstance(scope['root_ids'], list) and len(scope['roots']) == len(scope['root_ids'])
            and all(isinstance(key, str) and len(key) == 32 for key in scope['root_ids'])
            and type(scope['min_size']) is int and 0 < scope['min_size'] <= 2 ** 43
            and type(scope['pending']) is int and (0 if review else 1) <= scope['pending'] <= 2 ** 31
            and type(scope['saved']) is int and now - _TTL < scope['saved'] <= now + 300
            and type(scope['cross_drives']) is bool)


class DuplicateIndex:
    """One per backend. Persistence requires opt-in and Windows user protection."""

    def __init__(self, data_dir, remember=False, *, clock=time.time, protect=None, unprotect=None,
                 allow_disk=True):
        self.directory = os.path.abspath(data_dir)
        self.path = os.path.join(self.directory, 'duplicate-index-v1.bin')
        self.clock = clock
        self.protect = protect or winapi.protect_secret
        self.unprotect = unprotect or winapi.unprotect_secret
        self.allow_disk = allow_disk
        self.remember = allow_disk and remember
        self.lock = threading.RLock()
        self.generation = 0
        self.rows = OrderedDict()
        self.ref_rows = OrderedDict()
        self.scope = None
        self.loaded = not self.remember
        self.size = 0
        self.warning = ''

    def _inspect(self):
        if fsops.has_reparse_ancestor(self.directory):
            raise ValueError
        try:
            st = os.lstat(self.path)
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or fsops.st_is_link(st)
                or st.st_size > _MAX_FILE or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES):
            raise ValueError
        with open(self.path, 'rb') as f:
            if not os.path.samestat(st, os.fstat(f.fileno())) or f.read(len(_MARKER)) != _MARKER:
                raise ValueError
        return st

    def _read(self):
        st = self._inspect()
        if st is None:
            return
        with open(self.path, 'rb') as f:
            if not os.path.samestat(st, os.fstat(f.fileno())) or f.read(len(_MARKER)) != _MARKER:
                raise ValueError
            blob = f.read(_MAX_FILE + 1)
        if not blob or len(blob) + len(_MARKER) != st.st_size:
            raise ValueError
        raw = self.unprotect(blob, 'dpapi')
        if not raw.startswith(_PLAIN) or len(raw) > _MAX_FILE:
            raise ValueError
        length, = struct.unpack_from('<I', raw, len(_PLAIN))
        pos = len(_PLAIN) + 4
        if length > _MAX_HEADER or pos + length > len(raw):
            raise ValueError
        scope = json.loads(raw[pos:pos + length].decode('utf-8'))
        rows = memoryview(raw)[pos + length:]
        if len(rows) > (_MAX_RECORDS + _MAX_REFERENCES) * _RECORD.size or len(rows) % _RECORD.size:
            raise ValueError
        now = self.clock()
        result, misses = OrderedDict(), OrderedDict()
        for key, revision, saved, n, digest in _RECORD.iter_unpack(rows):
            if revision and n in (16, 20) and now - _TTL < saved <= now + 300:
                result[key] = (revision, saved, digest[:n])
            elif revision and n == 0 and now - _TTL < saved <= now + 300:
                misses[key] = (revision, saved)
        if len(misses) > _MAX_REFERENCES or len(result) > _MAX_RECORDS:
            raise ValueError
        self.ref_rows = misses
        self.rows = result
        self.scope = scope if _valid_scope(scope, now) else None
        self.size = st.st_size
        if not self.scope and not self.rows and not self.ref_rows:
            self._discard()

    def _load(self):
        if not self.loaded:
            self.loaded = True
            try:
                self._read()
            except (OSError, ValueError, struct.error, RecursionError, OverflowError):
                self.warning = '无法读取已保存的查重缓存，本次直接核对文件。'

    def _discard(self):
        if self.allow_disk and self._inspect() and not fsops.remove_file(self.path, fsops.DeleteStats()):
            raise OSError
        self.size = 0

    def _write(self):
        if not self.remember:
            return
        try:
            if not self.rows and not self.scope and not self.ref_rows:
                self._discard()
                self.warning = ''
                return
            self._inspect()
            header = json.dumps(self.scope, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
            if len(header) > _MAX_HEADER:
                raise ValueError
            payload = bytearray(_PLAIN + struct.pack('<I', len(header)) + header)
            for key, (revision, saved, digest) in self.rows.items():
                payload.extend(_RECORD.pack(key, revision, saved, len(digest), digest))
            for key, (revision, saved) in self.ref_rows.items():
                payload.extend(_RECORD.pack(key, revision, saved, 0, b''))
            blob, scheme = self.protect(bytes(payload))
            if scheme != 'dpapi' or not blob or len(blob) + len(_MARKER) > _MAX_FILE:
                raise ValueError
            fd, tmp = tempfile.mkstemp(prefix='px-dup-', suffix='.part', dir=self.directory)
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(_MARKER)
                    f.write(blob)
                    f.flush()
                    os.fsync(f.fileno())
                self._inspect()
                os.replace(tmp, self.path)
                self.size = len(_MARKER) + len(blob)
                self.warning = ''
            finally:
                if os.path.lexists(tmp) and not fsops.has_reparse_ancestor(self.directory):
                    fsops.remove_file(tmp, fsops.DeleteStats())
        except (OSError, ValueError, struct.error, OverflowError):
            self.warning = '无法安全保存查重进度，请在退出前完成比对。已保留本次内存缓存。'

    def info(self):
        with self.lock:
            self._load()
            scope = self.scope if self.remember and _valid_scope(self.scope, self.clock()) else None
            resume = dict(scope, roots=list(scope['roots'])) if scope else None
            if resume:
                resume.pop('root_ids')
                if markers := resume.pop('review_ids', None):
                    resume['references'] = len(markers)
            return {'entries': len(self.rows) + len(self.ref_rows), 'reference_entries': len(self.ref_rows),
                    'bytes': self.size, 'remember': self.remember,
                    'resume': resume, 'warning': self.warning, 'allow_disk': self.allow_disk}

    def confirms_full_read(self, st, revision, content_id):
        """Allow a bounded preview read only for the exact file previously hashed in full."""
        if not revision or st.st_nlink != 1:
            return False
        key = _identity_key((st.st_dev, st.st_ino), st.st_mtime_ns, st.st_size, True)
        with self.lock:
            row = self.rows.get(key)
            now = int(self.clock())
            return bool(row and row[0] == revision and now - _TTL < row[1] <= now + 300
                        and len(row[2]) == 20 and row[2].hex() == content_id)

    def matches(self, ticket, roots):
        """Check at the time of the confirmed restore, never probe saved locations on page load."""
        with self.lock:
            self._load()
            return (self.remember and _valid_scope(self.scope, self.clock()) and self.scope['id'] == ticket
                    and roots == self.scope['roots'] and _root_ids(roots) == self.scope['root_ids'])

    def review_ids(self, ticket):
        """Private identities, consumed only after confirmation of an existing recovery scope."""
        with self.lock:
            if not self.remember or not _valid_scope(self.scope, self.clock()) or self.scope['id'] != ticket:
                return ()
            return tuple(self.scope.get('review_ids', ()))

    def review_checkpoint(self, scan, stats):
        """A restart re-enumerates the authorized search. Never persist a list of copies or hits."""
        if not self.remember or not scan.memo or scan.memo.generation != self.generation:
            return 0
        locations = [loc.root for loc in scan.locations.values() if any(not part.finished for part in loc.scope())]
        markers = ()
        if locations:
            if not all(paths.within_any(p, scan.memo.volumes) for p in locations):
                return 0
            markers = _root_ids(locations)
            if not markers:
                return 0
        with self.lock:
            if not self.remember or scan.memo.generation != self.generation:
                return 0
            scope = self.scope
            if not markers:
                if scope and scope.pop('review_ids', None):
                    if not scope['pending']:
                        self.scope = None
                    self._write()
                return 0
            location = _location(stats.get('roots', []), scan.memo.volumes)
            if not location or not stats.get('min_size'):
                return 0
            pending = stats.get('deferred_files', 0)
            candidate = dict(location, id=uuid.uuid4().hex, min_size=stats['min_size'],
                             cross_drives=stats.get('cross_drives', True), pending=pending,
                             review_ids=list(dict.fromkeys(markers)), saved=int(self.clock()))
            if stats.get('split_managed'):
                candidate['split_managed'] = True
            if (not _valid_scope(candidate, self.clock())
                    or len(json.dumps(candidate, ensure_ascii=False).encode('utf-8')) > _MAX_HEADER):
                return 0
            self.scope = candidate
            self._write()
            return 0 if self.warning else len(candidate['review_ids'])

    def mark_recovered(self, result, markers):
        """Only mark fresh, currently visible projects whose directory identity still matches."""
        if not markers:
            return
        roots = {f['ref_key']: f['place_root'] for g in result['groups'] for f in g['files']
                 if f.get('ref_key') and not f.get('blocked') and not f.get('account')}
        wanted = set(markers)
        keys = []
        for key, root in roots.items():
            if (identity := _root_ids([root])) and identity[0] in wanted:
                keys.append(key)
                wanted.remove(identity[0])
                if not wanted:
                    break
        result['stats']['recovered_reference_keys'] = keys
        if not result['stats'].get('deferred_files') and wanted:
            with self.lock:
                if self.scope and tuple(self.scope.get('review_ids', ())) == tuple(markers):
                    matched = [m for m in markers if m not in wanted]
                    if matched:
                        self.scope['review_ids'] = matched
                    else:
                        self.scope = None
                    self._write()

    def clear(self):
        with self.lock:
            self.generation += 1
            self.loaded = True
            self.rows.clear()
            self.ref_rows.clear()
            self.scope = None
            self.warning = ''
            try:
                self._discard()
            except (OSError, ValueError):
                self.warning = '内存缓存已清空，未能移除本机的查重缓存文件。'
            return self.info()

    def configure(self, enabled):
        with self.lock:
            if self.allow_disk and enabled != self.remember:
                self.remember = enabled
                if enabled:
                    self._write()
                else:
                    self.clear()
            return self.info()

    def references(self, volumes):
        with self.lock:
            self._load()
            return ReferenceMemo(self, volumes) if volumes else None

    def begin(self, roots, minimum, cross_drives, volumes):
        with self.lock:
            self._load()
            return IndexPass(self, roots, minimum, cross_drives, volumes)


class ReferenceMemo:
    """Cache only a validated miss, never a file name, source, positive hit or permission."""
    MIN_BYTES = 64 * 1024

    def __init__(self, index, volumes):
        self.index, self.generation = index, index.generation
        self.volumes = {paths.key(root) for root in volumes}
        self.dirty = False
        self.hits = self.saved_bytes = 0
        self.next_save = time.monotonic() + 30

    def probe(self, path, fh, st, patterns):
        if (st.st_nlink != 1 or st.st_size < self.MIN_BYTES or not paths.within_any(path, self.volumes)):
            return None
        revision = winapi.file_revision(fh, st)
        if not revision:
            return None
        identity = _identity_key((st.st_dev, st.st_ino), st.st_mtime_ns, st.st_size, False)
        if not identity:
            return None
        # A renamed source might become a Unity scene or .meta file. A different
        # query, parser version, source type or file version must miss.
        ext = os.path.splitext(path)[1].lower().encode('utf-8', 'surrogatepass')
        key = hashlib.blake2b(identity + patterns.query_id() + ext, digest_size=20, person=b'PanXu-ref-v1').digest()
        now = int(self.index.clock())
        with self.index.lock:
            if self.index.generation != self.generation:
                return None
            saved = self.index.ref_rows.get(key)
            hit = bool(saved and saved[0] == revision and now - _TTL < saved[1] <= now + 300)
        return key, revision, hit

    def accept(self, ticket, size):
        """Only called after rechecking the opened handle and committing a full match pass."""
        key, revision, hit = ticket
        with self.index.lock:
            if self.index.generation != self.generation:
                return
            rows = self.index.ref_rows
            if hit:
                self.hits += 1
                self.saved_bytes += size
                if key in rows:
                    rows.move_to_end(key)
            else:
                rows[key] = (revision, int(self.index.clock()))
                rows.move_to_end(key)
                if len(rows) > _MAX_REFERENCES:
                    rows.popitem(last=False)
                self.dirty = True

    def save(self, finish=False):
        if not self.dirty or not self.index.remember or not finish and time.monotonic() < self.next_save:
            return
        with self.index.lock:
            if self.index.generation == self.generation:
                self.index._write()
                self.next_save = time.monotonic() + 30
                self.dirty = False


class IndexPass:
    """One search. An estimate is not a hit until the opened file's revision is rechecked."""

    def __init__(self, index, roots, minimum, cross_drives, volumes):
        self.index, self.generation = index, index.generation
        self.minimum, self.cross = minimum, cross_drives
        self.recovering_review = ()
        self.split_managed = False
        self.volumes = {paths.key(root) for root in volumes}
        self.location = _location(list(roots), self.volumes)
        self.next_save = time.monotonic() + 30
        self.hits = self.saved_bytes = 0

    def eligible(self, path):
        return paths.within_any(path, self.volumes)

    def estimate(self, item, size, full):
        return _identifier(item, size, full) in self.index.rows and self.eligible(item[0])

    def read(self, item, size, full, compute, cost):
        key = _identifier(item, size, full)
        if not key or not self.eligible(item[0]):
            return compute(None)
        try:
            with open(fsops.long_path(item[0]), 'rb') as fh:
                st = os.fstat(fh.fileno())
                if not _same_file(st, item, size):
                    return None
                if st.st_nlink > 1:
                    return compute(fh)  # never memoize a hard link
                revision = winapi.file_revision(fh, st)
                if not revision:
                    return compute(fh)
                with self.index.lock:
                    cached = self.index.rows.get(key)
                now = int(self.index.clock())
                hit = (cached and cached[0] == revision and now - _TTL < cached[1] <= now + 300
                       and len(cached[2]) == (20 if full else 16))
                if cached and not hit:
                    with self.index.lock:
                        self.index.rows.pop(key, None)
                digest = cached[2] if hit else compute(fh)
                end = os.fstat(fh.fileno())
                if (not digest or end.st_nlink != 1 or not _same_file(end, item, size)
                        or winapi.file_revision(fh, end) != revision):
                    return None
                with self.index.lock:
                    if self.index.generation == self.generation:
                        self.index.rows[key] = cached if hit else (revision, now, digest)
                        self.index.rows.move_to_end(key)
                        if len(self.index.rows) > _MAX_RECORDS:
                            self.index.rows.popitem(last=False)
                if hit:
                    self.hits += 1
                    self.saved_bytes += cost
                return digest
        except OSError:
            return None

    def checkpoint(self, pending, *, finish=False):
        if not finish and (not self.index.remember or time.monotonic() < self.next_save):
            return
        self.next_save = time.monotonic() + 30
        with self.index.lock:
            if self.index.generation != self.generation:
                return
            self.index.scope = None
            if (pending or self.recovering_review) and self.location:
                self.index.scope = dict(self.location, id=uuid.uuid4().hex, min_size=self.minimum,
                                        cross_drives=self.cross, pending=pending, saved=int(self.index.clock()))
                if self.split_managed:
                    self.index.scope['split_managed'] = True
                if self.recovering_review:
                    self.index.scope['review_ids'] = list(self.recovering_review)
            self.index._write()
