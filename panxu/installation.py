"""Identify the running distribution and refuse to replace a modified program folder."""
from __future__ import annotations

import configparser
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from . import downloads, fsops, paths, winapi
from .updater import DIGEST_RE, UpdateError

INDEX = 'PanXu.files.json'
PRODUCT = 'heroliss.panxu.1'
# Reserve the full transaction ID and room for the longest NSIS payload paths.
SWAP_DIR_UNITS = 173
_TOP = {'PanXu.exe', 'PanXu.exe.config', 'QuickStart.html', 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md'}
_SETUP = {'Uninstall.exe', 'PanXu.install'}
_CHANGED = '程序目录中有新增、缺少或改动过的文件，已保留原目录。请核对后手动更新'
_UNSAFE = '程序目录包含链接、云端文件或无法安全替换的内容，请手动更新'


def regular(path: Path, limit: int):
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or fsops.st_is_link(st) or st.st_nlink != 1 or st.st_size > limit
            or getattr(st, 'st_file_attributes', 0) & (fsops.REPARSE | winapi.CLOUD_ATTRIBUTES)):
        raise UpdateError(_UNSAFE)
    return st


def read_small(path: Path, limit=256 * 1024):
    if fsops.has_reparse_ancestor(str(path)):
        raise UpdateError(_UNSAFE)
    st = regular(path, limit)
    with path.open('rb') as src:
        if not os.path.samestat(st, os.fstat(src.fileno())):
            raise UpdateError(_UNSAFE)
        content = src.read(limit + 1)
    if len(content) != st.st_size:
        raise UpdateError(_CHANGED)
    return content


def _raise(error):
    raise error


@dataclass(frozen=True)
class Installation:
    root: Path
    portable: bool

    @property
    def key(self):
        return hashlib.sha256(os.fsencode(os.path.normcase(self.root))).hexdigest()[:24]

    @classmethod
    def detect(cls, data_dir, *, debug=False):
        """No path from the WebView, cached preferences or a release is an execution target."""
        if (debug or not getattr(sys, 'frozen', False) or not winapi.IS_WINDOWS
                or winapi.simulation() is not None or paths.is_foreign_user()):
            return None
        local = Path(os.environ.get('LOCALAPPDATA', ''))
        profile = local / 'PanXu'
        exe = Path(sys.executable)
        root = exe.parent
        if (not local.is_absolute() or Path(data_dir) != profile or not exe.is_absolute()
                or exe.name.lower() != 'panxu.exe' or root.drive.startswith('\\')
                or len(str(root)) > 140 or winapi.drive_type(root.anchor) != winapi.DRIVE_FIXED
                or winapi.drive_type(local.anchor) != winapi.DRIVE_FIXED
                or root.is_relative_to(profile) or profile.is_relative_to(root)):
            return None
        installed = local / 'Programs' / 'PanXu' / 'app'
        if root != installed:
            # Only the dedicated folder produced by the official ZIP, never an arbitrary working directory.
            if (root.name.lower() != 'panxu' or len(root.parts) < 3 or root == installed.parent
                    or '"' in str(root) or any(part.endswith((' ', '.')) for part in root.parts)):
                return None
        return cls(root, root != installed)

    def snapshot(self):
        """Only for validating a previous copy if the native cleanup itself was interrupted."""
        index = read_small(self.root / INDEX)
        files = json.loads(index)['files']
        files[INDEX] = {'size': len(index), 'sha256': hashlib.sha256(index).hexdigest()}
        if not self.portable:
            for name in _SETUP:
                data = read_small(self.root / name, 16 << 20)
                files[name] = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        st = self.root.lstat()
        return {'volume': st.st_dev, 'directory': st.st_ino, 'files': files}

    def verify(self, version, cancel=None):
        """Use the index only to detect changes. NSIS has a separate, compiled removal allowlist."""
        try:
            return self._verify(version, cancel)
        except (OSError, ValueError, TypeError, RecursionError, configparser.Error):
            raise UpdateError(_CHANGED) from None

    def _verify(self, version, cancel):
        sibling = self.root.parent / ('PanXu-incoming-' + '0' * 32)
        if len(str(sibling).encode('utf-16-le', 'surrogatepass')) // 2 > SWAP_DIR_UNITS:
            advice = ('完全退出盘序，把整个 PanXu 文件夹移到较浅的本机目录后重试'
                      if self.portable else '请下载免安装版，完整解压到较浅的本机目录')
            raise UpdateError(f'程序路径过长，无法安全准备更新和回退文件。{advice}')
        if fsops.has_reparse_ancestor(str(self.root)):
            raise UpdateError(_UNSAFE)
        doc = json.loads(read_small(self.root / INDEX))
        if (not isinstance(doc, dict) or doc.get('schema') != 1 or doc.get('product') != PRODUCT
                or doc.get('version') != version or not isinstance(doc.get('files'), dict)):
            raise UpdateError(_CHANGED)
        files = doc['files']
        if not _TOP <= files.keys() or len(files) > 2048:
            raise UpdateError(_CHANGED)
        if not self.portable:
            config = configparser.ConfigParser(interpolation=None)
            data = read_small(self.root / 'PanXu.install', 4096)
            config.read_string(data.decode('utf-16' if data.startswith(b'\xff\xfe') else 'utf-8-sig'))
            if (config.get('PanXu', 'Product') != PRODUCT or config.get('PanXu', 'Version') != version
                    or not regular(self.root / 'Uninstall.exe', 16 << 20).st_size):
                raise UpdateError(_CHANGED)
        remaining = set(files)
        expected_dirs = {d.as_posix() for name in files for d in Path(name).parents if d.parts}
        metadata = {INDEX} if self.portable else {INDEX, *_SETUP}
        for base, dirs, names in os.walk(self.root, onerror=_raise, followlinks=False):
            folder = Path(base)
            fsops.check_cancel(cancel)
            for name in dirs:
                path = folder / name
                rel = path.relative_to(self.root)
                if rel.parts[0] not in ('_internal', 'licenses') or rel.as_posix() not in expected_dirs:
                    raise UpdateError(_CHANGED)
                st = path.lstat()
                if (not stat.S_ISDIR(st.st_mode) or fsops.st_is_link(st)
                        or getattr(st, 'st_file_attributes', 0) & (fsops.REPARSE | winapi.CLOUD_ATTRIBUTES)):
                    raise UpdateError(_UNSAFE)
            for name in names:
                path = folder / name
                rel = path.relative_to(self.root).as_posix()
                if rel in metadata:
                    metadata.remove(rel)
                    continue
                if rel not in remaining or not (rel in _TOP or rel.startswith(('_internal/', 'licenses/'))):
                    raise UpdateError(_CHANGED)
                row = files[rel]
                if (not isinstance(row, dict) or type(row.get('size')) is not int
                        or not DIGEST_RE.fullmatch(str(row.get('sha256')))):
                    raise UpdateError(_CHANGED)
                size = row['size']
                if (regular(path, 256 << 20).st_size != size
                        or (size and not downloads._content_matches(path, size, row['sha256'], cancel))
                        or (not size and row['sha256'] != hashlib.sha256(b'').hexdigest())):
                    raise UpdateError(_CHANGED)
                remaining.remove(rel)
        if remaining or metadata:
            raise UpdateError(_CHANGED)
        return len(files) + 1
