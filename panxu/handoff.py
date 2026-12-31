"""One-use, short-lived JSON hand-off for an explicitly requested elevated restart.

No executable objects, settings, keys or jobs are restored. The expected digest travels
with the launch arguments; the file is consumed only by the replacement process.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import re
import stat
import time
import uuid

from . import __version__, file_review, folder_review, fsops, paths
from .scanner import ISSUE_SAMPLES, READ_OPERATIONS, Node, ReadSample, SpaceScan
from .space_protection import Boundary

MAX_BYTES = 256 * 1024 ** 2
TTL = 600
FIELDS = ('ai_results', 'dups', 'junk_rows', 'startup_ai', 'app_ai', 'service_ai',
          'app_residues', 'insights', 'file_ai', 'large_ai', 'dup_ai', 'plan')
PAGES = ('home', 'junk', 'space', 'mine', 'large', 'dups', 'resources', 'apps', 'startup', 'history', 'settings')
VALUES = ('name', 'size', 'logical_size', 'files', 'dirs', 'mtime', 'changed', 'flags')


def ui_state(selection=None, page='home'):
    selection = selection if isinstance(selection, dict) else {}
    return {'page': page if page in PAGES else 'home', 'selection': {
        k: list(dict.fromkeys(v for v in selection.get(k, []) if isinstance(v, str)))
        if isinstance(selection.get(k), list) else [] for k in ('rules', 'paths', 'items')}}


def identity(backend):
    return [paths.key(backend.env.get('USERPROFILE', '')),
            paths.key(backend.sandbox.root) if backend.sandbox else None]


def scan_data(scan):
    if scan is None or not scan.complete:
        return None
    return {**{k: getattr(scan, k) for k in ('multiple', 'roots', 'root_path', 'top_files', 'exts', 'stats', 'finished_at')},
            # Keep the operation and numeric error but never the name of an unread file.
            'folder_marks': base64.b64encode(scan.folder_marks).decode('ascii'),
            'read_folders': {k: [[s.node.id, s.operation, s.winerror] for s in v] for k, v in scan._read_samples.items()},
            'protected': [b.path for b in scan.protected],
            # Keep explicit child lists: removed directories remain in nodes for stable IDs.
            'nodes': [[*[getattr(n, k) for k in VALUES], n.parent.id if n.parent else None,
                       [c.id for c in n.children or ()]] for n in scan.nodes]}


def restore_scan(data, backend):
    if data is None:
        return None
    scan = SpaceScan(data['roots'] if data['multiple'] else data['root_path'])
    scan.nodes = []
    for i, row in enumerate(data['nodes']):
        node = Node(row[0], None)
        for k, value in zip(VALUES, row[:8]):
            setattr(node, k, value)
        node.id = i
        scan.nodes.append(node)
    for node, row in zip(scan.nodes, data['nodes']):
        node.parent = scan.nodes[row[8]] if row[8] is not None else None
        if node.parent is not None and node.parent.id >= node.id:
            raise ValueError('invalid parent')
    for node, row in zip(scan.nodes, data['nodes']):
        node.children = tuple(scan.nodes[i] for i in row[9]) or None
        if any(c.parent is not node for c in node.children or ()):
            raise ValueError('invalid children')
    scan.root = scan.nodes[0]
    marks = base64.b64decode(data['folder_marks'], validate=True)
    if len(marks) != len(scan.nodes) * folder_review.WIDTH:
        raise ValueError('invalid folder review data')
    scan.folder_marks = bytearray(marks)
    for k in ('top_files', 'exts', 'stats', 'finished_at'):
        setattr(scan, k, data[k])
    scan.before_elevation = True
    for reason, samples in data.get('read_folders', {}).items():
        if reason not in scan.stats['read_issues'] or len(samples) > ISSUE_SAMPLES:
            raise ValueError('invalid space issue references')
        scan._read_samples[reason] = []
        for i, op, code in samples:
            if (type(i) is not int or op not in READ_OPERATIONS
                    or (code is not None and not (type(code) is int and 0 < code <= 0xffffffff))):
                raise ValueError('invalid space issue details')
            scan._read_samples[reason].append(ReadSample(scan.node(i), None, op, code))
    from .checkup import space_skip
    scan.skip = space_skip(backend.env, backend.policy(), backend.app_dirs)
    for path in data['protected']:
        item = scan.skip(path)
        if not isinstance(item, Boundary) or paths.key(item.path) != paths.key(path):
            raise ValueError('invalid protected location')
        scan.protected.append(item)
    if len(set(scan.protected)) != scan.stats['protected'] or len(scan.protected) != scan.stats['protected']:
        raise ValueError('invalid protected count')
    scan.complete = True
    return scan


def _file(data_dir, ticket):
    if not isinstance(ticket, str) or not re.fullmatch(r'[0-9a-f]{32}:[0-9a-f]{64}', ticket):
        raise ValueError('invalid hand-off ticket')
    return os.path.join(data_dir, 'restart-' + ticket[:32] + '.json.gz')


def _ordinary(filename):
    if fsops.has_reparse_ancestor(filename):
        return False
    st = os.lstat(filename)
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def sweep_stale(data_dir: str) -> None:
    """Only expired, single-use hand-offs, never a similarly named archive or link."""
    now = time.time()
    if fsops.has_reparse_ancestor(data_dir):
        return
    try:
        with os.scandir(data_dir) as it:
            for e in it:
                if re.fullmatch(r'restart-[0-9a-f]{32}\.json\.gz', e.name):
                    try:
                        if not _ordinary(e.path) or now - e.stat(follow_symlinks=False).st_mtime <= TTL:
                            continue
                        # Gzip stores the original base name in our generated files.
                        with open(e.path, 'rb') as stream:
                            header = stream.read(80)
                        if header.startswith(b'\x1f\x8b\x08\x08') and header[10:].startswith(
                                e.name[:-3].encode('ascii') + b'\x00'):
                            fsops.remove_file(e.path, fsops.DeleteStats())
                    except OSError:
                        pass
    except OSError:
        pass


def discard(data_dir, ticket):
    try:
        path = _file(data_dir, ticket)
        if _ordinary(path):
            fsops.remove_file(path, fsops.DeleteStats())
    except (FileNotFoundError, ValueError, OSError):
        pass


def save(backend):
    if fsops.has_reparse_ancestor(backend.data_dir):
        raise ValueError('检查结果保存位置不可用，请关闭后手动以管理员身份启动')
    sweep_stale(backend.data_dir)
    ticket = uuid.uuid4().hex + ':' + '0' * 64
    filename = _file(backend.data_dir, ticket)
    payload = {'version': __version__, 'created': time.time(), 'identity': identity(backend),
               'ui': ui_state(**backend.restart_ui), 'scan': scan_data(backend.scan),
               'results': {k: getattr(backend, k) for k in FIELDS}}
    payload['file_inventories'] = file_review.export_inventories(payload['results'])
    created = False
    try:
        with gzip.open(filename, 'xt', encoding='utf-8', compresslevel=1) as fh:
            created = True
            json.dump(payload, fh, ensure_ascii=False, separators=(',', ':'))
            fh.flush()
            if fh.buffer.tell() > MAX_BYTES:
                raise ValueError('检查结果过大，无法保留结果重启；请先关闭后以管理员身份打开')
        digest = hashlib.sha256()
        with open(filename, 'rb') as fh:
            while chunk := fh.read(1024 * 1024):
                digest.update(chunk)
        return ticket[:33] + digest.hexdigest()
    except Exception:
        if created:
            discard(backend.data_dir, ticket)
        raise


def consume(backend, ticket):
    filename = _file(backend.data_dir, ticket)
    try:
        if not _ordinary(filename):
            raise ValueError('invalid hand-off file')
        st = os.lstat(filename)
        if fsops.st_is_link(st) or st.st_size > MAX_BYTES:
            raise ValueError('invalid hand-off file')
        # Read and verify the exact bytes that are decompressed, avoiding a path reopen race.
        with open(filename, 'rb') as fh:
            compressed = fh.read(MAX_BYTES + 1)
        if len(compressed) > MAX_BYTES or hashlib.sha256(compressed).hexdigest() != ticket[33:]:
            raise ValueError('hand-off checksum mismatch')
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as fh:
            raw = fh.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('hand-off too large')
        data = json.loads(raw)
        if data['version'] != __version__ or not 0 <= time.time() - data['created'] < TTL or data['identity'] != identity(backend):
            raise ValueError('expired or incompatible hand-off')
        scan = restore_scan(data['scan'], backend)
        results = {k: data['results'][k] for k in FIELDS}
        results['ai_results'] = {int(k): v for k, v in results['ai_results'].items()}
        file_review.restore_inventories(results, data.get('file_inventories', {}))
        ui = ui_state(**data['ui'])
        backend.scan = scan
        for k, v in results.items():
            setattr(backend, k, v)
        backend._forget_dup_backlog()  # only this process can own a pending read queue
        if backend.app_residues and backend.plan:
            by_id = {i['id']: i for i in backend.plan['items']}
            backend.app_residues['items'] = [by_id.get(i['id'], i) for i in backend.app_residues['items']]
        backend.resume = {**ui, 'restored': True, 'refresh_pending': backend.admin,
                          'message': '已保留提权前的检查结果和勾选。空间扫描中未读取的位置仍标为不完整，可按需重扫该目录。'}
        if backend.plan:
            backend.plan['resumed'] = True
    finally:
        discard(backend.data_dir, ticket)
        sweep_stale(backend.data_dir)
