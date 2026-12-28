"""Narrow recognizers for development caches. No tool or project code is run."""
from __future__ import annotations

import ntpath
import os
import re
import stat

from . import fsops, paths, winapi


def local_directory(path: str, env: dict) -> bool:
    """Do not even probe UNC, drive-relative paths, device names or network drives."""
    if not path or any(c in path for c in '*?%\0"<>|') or path.startswith(('\\\\', '//')):
        return False
    drive, tail = ntpath.splitdrive(path)
    parts = [p for p in re.split(r'[\\/]', tail) if p]
    if not parts or ':' in tail or any(p.endswith(('.', ' ')) for p in parts):
        return False
    if winapi.IS_WINDOWS:
        if not re.fullmatch('[a-zA-Z]:', drive) or not tail.startswith(('\\', '/')):
            return False
        if not paths.simulated_drives() and winapi.drive_type(drive + '\\') != winapi.DRIVE_FIXED:
            return False
    elif not os.path.isabs(path):
        return False
    simulated = paths.simulated_drives()
    if simulated and not any(paths.is_within(path, d) for d in simulated):
        return False
    for name in ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'TEMP'):
        if env.get(name) and paths.is_within(path, env[name]):
            return False
    if not env.get('SystemRoot'):
        return False
    # A cache hint must never point at a system root, another account, private
    # folders or an ancestor of a protected location, including on other disks.
    home = env.get('USERPROFILE')
    if home and paths.is_within(path, ntpath.dirname(home)) and not paths.is_within(path, home):
        return False
    if any(p.lower() in {'.git', '.ssh', '.gnupg', 'onedrive', 'secrets', 'credentials'} for p in parts):
        return False
    # Check each ancestor from the top down, before probing children or resolving.
    base = drive + os.sep
    try:
        for part in parts:
            base = os.path.join(base, part)
            st = os.lstat(fsops.long_path(base))
            if not stat.S_ISDIR(st.st_mode) or getattr(st, 'st_file_attributes', 0) & (
                    winapi.FILE_ATTRIBUTE_REPARSE_POINT | winapi.CLOUD_ATTRIBUTES):
                return False
    except (OSError, ValueError):
        return False
    policy = paths.ProtectionPolicy(env, drive_roots=list(simulated))
    _, relative = policy._split_root(path)
    if not relative:
        return False
    if relative[0].lower() in ('users', 'program files', 'program files (x86)', 'windows', 'programdata'):
        if not home or not paths.is_within(path, home):
            return False
    return paths.key(os.path.realpath(path)) == paths.key(path) and policy.reason(path) is None


# Relative to the HTTP cache only. No _npx, installed packages, local wheels,
# virtualenvs, .lock files or arbitrary files in a user-specified directory.
_FORMATS = {
    'vsix': re.compile(r'(?:[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9._-]*-\d+\.\d+\.\d+'
                       r'(?:-(?:win32|linux|darwin)-(?:x64|arm64|ia32)|-web)?'
                       r'|\.[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12})', re.ASCII),
    'npm': re.compile(r'(?:content-v2/sha512/[\da-f]{2}/[\da-f]{2}/[\da-f]{124}'
                      r'|index-v5/[\da-f]{2}/[\da-f]{2}/[\da-f]{60})', re.ASCII),
    'pip': re.compile(r'(?:[\da-f]/){5}([\da-f]{56})(?:\.body)?', re.ASCII),
    'nuget': re.compile(r'[\da-f]{40}\$[^/]+/(?:list|nupkg|vuln|repository|service|registration)_'
                        r'[^/]+\.dat', re.ASCII),
}
_HINTS = {'npm': 'NPM_CONFIG_CACHE', 'pip': 'PIP_CACHE_DIR', 'nuget': 'NUGET_HTTP_CACHE_PATH'}


def accepts(layout: str, root: str, directory: str, name: str) -> bool:
    rel = os.path.relpath(os.path.join(directory, name), root).replace(os.sep, '/').lower()
    match = _FORMATS[layout].fullmatch(rel)
    if not match:
        return False
    return layout != 'pip' or rel[:10].replace('/', '') == match[1][:5]


def relocated(layout: str, template: str, env: dict) -> str | None:
    """Only add an exact cache subdirectory, never a glob or a supplied parent."""
    if layout not in _HINTS:
        return None
    base = env.get(_HINTS[layout])
    if not base or not local_directory(base, env):
        return None
    if layout == 'nuget':
        if env.get('NUGET_PACKAGES') and paths.is_within(base, env['NUGET_PACKAGES']):
            return None
        # The override points to the HTTP cache itself. An unrelated folder
        # must not be traversed or hidden from personal-file scans by a typo.
        if any(re.fullmatch(r'[\da-f]{40}\$[^/]+', os.path.basename(d), re.ASCII | re.I) for d in _children(base)):
            return base
        return None
    return os.path.join(base, ntpath.basename(template))


def _plain(path: str, *, directory=False) -> bool:
    """Probe a direct child of a verified parent, without reading any contents."""
    try:
        st = os.lstat(fsops.long_path(path))
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        return expected(st.st_mode) and not getattr(st, 'st_file_attributes', 0) & (
            winapi.FILE_ATTRIBUTE_REPARSE_POINT | winapi.CLOUD_ATTRIBUTES)
    except OSError:
        return False


def _children(path: str, limit=96):
    """Bounded structural check. Never follow a junction or a cloud placeholder."""
    try:
        with os.scandir(fsops.long_path(path)) as it:
            for index, entry in enumerate(it):
                if index >= limit:
                    break
                child = os.path.join(path, entry.name)
                if _plain(child, directory=True):
                    yield child
    except OSError:
        return


def _nuget_packages(root: str) -> bool:
    return any(_plain(os.path.join(version, '.nupkg.metadata'))
               for package in _children(root, 16) for version in _children(package, 4))


# Descriptive entries only. Do not treat all bytes in a cache as a saving.
DESCRIPTIONS = {
    'uv': ('uv 共享缓存', '可能与虚拟环境共用文件。先用 uv cache dir 确认位置，停止相关任务后再考虑 uv cache prune。它会移除未使用的条目，也可能移除需重建的集中式环境。'),
    'packages': ('NuGet 全局包', '项目可能直接引用这里的包。与 HTTP 下载缓存分开统计，不建议手动删除。'),
    'upm': ('Unity 包管理器缓存', '项目可能依赖本机缓存。请在 Unity 包管理器中检查缓存设置，确认离线依赖后再处理。'),
    'cargo': ('Rust 开发构建', '增量编译、依赖和调试符号会占用空间。停止构建后，在该工程的 Cargo.toml 所在目录运行离线预览，检查清单中有无自存文件。若 Cargo 拒绝清理，请保留目录。'),
    'external_cargo': ('Rust 构建目录（需核对）', '可能属于独立编译或测试，未确认工程或缓存标记。请先核对目标目录，在对应工程中用 Cargo 预览清理范围。'),
    'unity': ('Unity 工程导入缓存', '由编辑器管理，可能含有本地状态和包。关闭编辑器并确认工程、资源和包都能恢复后，再决定是否重新导入。'),
}


def managed(env: dict):
    """Return only specific, existing tool-managed directories, not arbitrary environment values."""
    seen = set()
    for kind, path in (
        ('uv', env.get('UV_CACHE_DIR')),
        ('uv', paths.expand(r'%LOCALAPPDATA%\uv\cache', env)),
        ('packages', env.get('NUGET_PACKAGES')),
        ('packages', paths.expand(r'%USERPROFILE%\.nuget\packages', env)),
        ('upm', env.get('UPM_CACHE_ROOT')),
    ):
        if not path:
            continue
        path = paths.native(path)
        if paths.key(path) in seen or not local_directory(path, env):
            continue
        if kind == 'uv' and not _plain(os.path.join(path, 'CACHEDIR.TAG')):
            continue
        if kind == 'packages' and not _nuget_packages(path):
            continue
        if kind == 'upm' and not _plain(os.path.join(path, 'db'), directory=True):
            continue
        seen.add(paths.key(path))
        yield kind, path


def build_kind(path: str) -> str:
    """Identify a build directory by its siblings and metadata, never its name alone."""
    name = os.path.basename(path).lower()
    if name not in ('debug', 'library'):
        return ''
    parent = os.path.dirname(path)
    if not _plain(path, directory=True):
        return ''
    if name == 'library':
        # Some Unity projects have Bee/artifacts but no Library/Artifacts.
        # Require both editor DBs in that layout and check each parent before
        # probing its children. Never open, hash or clean individual DBs here.
        if (_plain(os.path.join(parent, 'Assets'), directory=True)
                and _plain(os.path.join(parent, 'ProjectSettings'), directory=True)
                and _plain(os.path.join(parent, 'ProjectSettings', 'ProjectVersion.txt'))
                and (_plain(os.path.join(path, 'Artifacts'), directory=True)
                     or (_plain(os.path.join(path, 'ArtifactDB'))
                         and _plain(os.path.join(path, 'SourceAssetDB'))
                         and _plain(os.path.join(path, 'Bee'), directory=True)
                         and _plain(os.path.join(path, 'Bee', 'artifacts'), directory=True)))):
            return 'unity'
        return ''
    if not (_plain(os.path.join(parent, '.rustc_info.json'))
            and _plain(os.path.join(path, '.cargo-lock'))
            and any(_plain(os.path.join(path, d), directory=True) for d in ('incremental', 'build', 'deps'))):
        return ''
    if (os.path.basename(parent).lower() == 'target' and _plain(os.path.join(parent, 'CACHEDIR.TAG'))
            and _plain(os.path.join(os.path.dirname(parent), 'Cargo.toml'))):
        return 'cargo'
    return 'external_cargo'


def from_scan(scan):
    """Reuse the completed space tree. Probe only plausible nodes instead of walking the drives again."""
    if scan is None or not scan.complete:
        return
    for node in getattr(scan, 'nodes', ()):
        if not node.size or node.parent is None or node.name.lower() not in ('debug', 'library'):
            continue
        path = scan.path_of(node)
        kind = build_kind(path)
        if kind:
            yield kind, path, node
