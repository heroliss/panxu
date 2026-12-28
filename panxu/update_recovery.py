"""Retire interrupted transactions only when their exact files can still be proved."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat

from . import downloads, fsops, winapi
from .installation import INDEX, PRODUCT, read_small, regular
from .updater import DIGEST_RE, UpdateError

_UNPROVEN = '上次更新留下的文件无法完整核对，已保留在程序旁的 PanXu 更新目录，请手动核对'


def _reject(error):
    raise UpdateError(_UNPROVEN) from error


def _index(folder, version):
    raw = read_small(folder / INDEX)
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or doc.get('schema') != 1 or doc.get('product') != PRODUCT
            or doc.get('version') != version or not isinstance(doc.get('files'), dict)):
        raise UpdateError(_UNPROVEN)
    rows = doc['files']
    rows[INDEX] = {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    return rows


def _inspect(folder, rows, allowed):
    """Walk actual names, never join a directory to a path supplied by a receipt."""
    files, directories = [], [folder]
    parents = {d.as_posix() for rel in allowed for d in Path(rel).parents if d.parts}
    for base, subdirs, names in os.walk(folder, onerror=_reject, followlinks=False):
        for name in subdirs:
            child = Path(base) / name
            st = child.lstat()
            if (child.relative_to(folder).as_posix() not in parents or not stat.S_ISDIR(st.st_mode)
                    or fsops.st_is_link(st) or getattr(st, 'st_file_attributes', 0) & (fsops.REPARSE | winapi.CLOUD_ATTRIBUTES)):
                raise UpdateError(_UNPROVEN)
            directories.append(child)
        for name in names:
            file = Path(base) / name
            rel = file.relative_to(folder).as_posix()
            row = rows.get(rel)
            if (rel not in allowed or not isinstance(row, dict) or type(row.get('size')) is not int
                    or not DIGEST_RE.fullmatch(str(row.get('sha256')))):
                raise UpdateError(_UNPROVEN)
            st = regular(file, 256 << 20)
            if (row['size'] != st.st_size or
                    (st.st_size and not downloads._content_matches(file, st.st_size, row['sha256']))
                    or (not st.st_size and row['sha256'] != hashlib.sha256(b'').hexdigest())):
                raise UpdateError(_UNPROVEN)
            files.append((file, st))
    # Keep the identification file until every other known file has gone.
    return sorted(files, key=lambda pair: pair[0].name == INDEX), reversed(directories)


def retire(installation, current, pending, snapshot, elevated):
    """No pattern matching or recursive delete. Both siblings use the transfer's 128-bit nonce."""
    root = installation.root
    if fsops.has_reparse_ancestor(str(root.parent)):
        raise UpdateError(_UNPROVEN)
    for side in ('incoming', 'previous'):
        folder = root.parent / f'PanXu-{side}-{pending.token}'
        if not os.path.lexists(folder):
            continue
        if elevated or fsops.has_reparse_ancestor(str(folder)) or not folder.is_dir():
            raise UpdateError(_UNPROVEN)
        try:
            if side == 'previous':
                # A rename retains the old directory's identity. Never remove the only usable copy.
                st = folder.lstat()
                if (current != pending.version or not st.st_ino or snapshot['volume'] != st.st_dev
                        or snapshot['directory'] != st.st_ino or not isinstance(snapshot['files'], dict)):
                    raise UpdateError(_UNPROVEN)
                active = _index(root, current)
                if active[INDEX]['sha256'] != pending.index_sha:
                    raise UpdateError(_UNPROVEN)
                allowed = set(active)
                if not installation.portable:
                    allowed.update(('Uninstall.exe', 'PanXu.install'))
                rows = snapshot['files']
            else:
                if downloads._empty(folder) and fsops.remove_dir(str(folder)):
                    continue
                rows = _index(folder, pending.version)
                if rows[INDEX]['sha256'] != pending.index_sha:
                    raise UpdateError(_UNPROVEN)
                allowed = set(rows)
            files, directories = _inspect(folder, rows, allowed)
            for file, st in files:
                if fsops.has_reparse_ancestor(str(file)):
                    raise UpdateError(_UNPROVEN)
                after = regular(file, 256 << 20)
                if (not os.path.samestat(st, after) or after.st_mtime_ns != st.st_mtime_ns
                        or not fsops.remove_file(str(file), fsops.DeleteStats())):
                    raise UpdateError(_UNPROVEN)
            for directory in directories:
                if fsops.has_reparse_ancestor(str(directory)) or not fsops.remove_dir(str(directory)):
                    raise UpdateError(_UNPROVEN)
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            _reject(exc)
