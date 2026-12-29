"""Rule-based junk cleanup: a vetted catalogue of caches and temporary data.

Files matched by these rules are *permanently* deleted (they are rebuilt by
Windows or the owning app), which is why every target here must be a
well-known location whose contents are disposable. Anything not covered by a
rule goes through the Recycle Bin path instead (see ``fsops.recycle``).
"""
from __future__ import annotations

import fnmatch
import hashlib
import ntpath
import os
import threading
import time
from dataclasses import dataclass, field

from . import devcache, fsops, paths, winapi
from .file_review import FileReview, Inventory

HOUR = 3600.0
DAY = 24 * HOUR
MAX_OMISSIONS = 1024  # bounded even when the review travels through a UAC handoff


def _omission_key(path: str) -> str:
    """Stable comparison within one reviewed rule. Never send the skipped filenames to the UI."""
    return hashlib.blake2s(paths.key(path).encode('utf-8', 'surrogatepass'), digest_size=16).hexdigest()


@dataclass(frozen=True)
class Target:
    path: str                 # %VAR% template; '*' allowed inside components
    pattern: str = '*'        # file-name globs separated by '|'
    min_age_hours: float = 0  # skip files modified more recently than this
    recursive: bool = True
    admin: bool = False       # needs elevation to read/delete
    single_file: bool = False
    skip_dirs: tuple = ()     # lower-case sub-folder names never touched
    guard_workspaces: bool = False
    layout: str = ''          # narrow on-disk format for a relocated download cache

    def accepts(self, name: str) -> bool:
        if self.guard_workspaces and _temp_keep(name.lower()):
            return False
        if self.pattern == '*':
            return True
        lowered = name.lower()
        return any(fnmatch.fnmatchcase(lowered, p.strip().lower()) for p in self.pattern.split('|'))

    def accepts_path(self, root: str, directory: str, name: str, age: float) -> bool:
        if self.guard_workspaces and name.lower().endswith(('.log', '.etl')) and age < 7 * DAY:
            return False
        return not self.layout or devcache.accepts(self.layout, root, directory, name)


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    group: str
    description: str
    targets: tuple = ()
    default: bool = True
    admin: bool = False        # whole rule needs elevation
    processes: tuple = ()      # must be closed before cleaning
    mode: str = 'files'        # files | recycle_bin | cleanmgr | command
    handlers: tuple = ()       # cleanmgr VolumeCaches handler names
    command: tuple = ()        # argv template for mode=command (%VAR% expanded)
    note: str = ''             # shown as a caution in the UI
    slow: bool = False
    finder: str = ''           # FINDERS key: locations found by their structure instead of a fixed path


GROUPS = [
    ('system', '系统垃圾'),
    ('browser', '浏览器缓存'),
    ('app', '应用缓存'),
    ('dev', '开发工具缓存'),
    ('advanced', '系统深度清理'),
]


def _chromium(rule_id, name, user_data, exe, default=True):
    subdirs = ('Cache', 'Code Cache', 'GPUCache', 'DawnCache', 'DawnGraphiteCache', 'DawnWebGPUCache')
    targets = tuple(Target(f'{user_data}\\*\\{d}') for d in subdirs)
    targets += (Target(f'{user_data}\\ShaderCache'), Target(f'{user_data}\\GrShaderCache'),
                Target(f'{user_data}\\GraphiteDawnCache'))
    return Rule(rule_id, name, 'browser', f'{name} 的网页缓存和图形缓存。不影响书签、密码、历史记录和登录状态。',
                targets, default=default, processes=(exe,))


CHROMIUM_BLOCK_CACHES = ('GPUCache', 'DawnCache', 'DawnGraphiteCache', 'DawnWebGPUCache', 'GrShaderCache',
                         'ShaderCache', 'GraphiteDawnCache')
_ELECTRON_CACHE_DIRS = ('Cache', 'Code Cache') + CHROMIUM_BLOCK_CACHES


def _electron_cache(rule_id, name, folder, exe, extra_targets=()):
    # Only Chromium's disposable rendering caches, never User/History, IndexedDB,
    # Local Storage, Service Worker, vaults or app-specific data in the same profile.
    return Rule(rule_id, name, 'app', f'{name} 的网页、代码和图形缓存，关闭程序后可清理，下次启动会重新生成。',
                tuple(Target(f'%APPDATA%\\{folder}\\{d}') for d in _ELECTRON_CACHE_DIRS) + tuple(extra_targets),
                processes=(exe,))


def _code_editor(rule_id, title, folder, exe):
    root = f'%APPDATA%\\{folder}'
    return Rule(rule_id, title, 'app',
                f'{title} 的界面和字节码缓存、超过 7 天的扩展下载缓存与日志。保留扩展、设置、对话及手动保存的 .vsix 文件。',
                tuple(Target(f'{root}\\{d}') for d in _ELECTRON_CACHE_DIRS)
                + (Target(f'{root}\\CachedData'),
                   Target(f'{root}\\CachedExtensionVSIXs', min_age_hours=7 * 24, recursive=False, layout='vsix'),
                   Target(f'{root}\\logs', min_age_hours=7 * 24)), processes=(exe,))


BLOCKFILE_PATTERN = 'index|data_?|f_??????'
_CODE_CACHE_STORES = ('js', 'wasm', 'webui_js')
_PROFILE_FILES = {'local state', 'preferences'}
_PROFILE_DIRS = {'network', 'local storage', 'session storage'}
# never entered while looking for profiles: stores of their own, and places with rules or protection of their own
_NO_DESCENT = {'cache', 'code cache', 'indexeddb', 'local storage', 'session storage', 'service worker',
               'blob_storage', 'extensions', 'crashpad', 'network', 'node_modules', '.git', 'temp', 'tmp',
               'logs', 'databases', 'file system', 'shared_proto_db'} | {n.lower() for n in CHROMIUM_BLOCK_CACHES}
_VENDOR_FOLDERS = {'microsoft', 'google', 'tencent', 'netease', 'baidu', 'alibaba', 'bytedance', 'adobe',
                   'jetbrains', 'mozilla', 'yodao', 'kingsoft'}
FINDER_DEPTH = 5          # below the app-data folder: App \ [Vendor \] [User Data | EBWebView | Partitions] \ profile
FINDER_MAX_DIRS = 30000


def _listing(path: str) -> tuple[dict, set] | None:
    """({lower-case sub-folder name: path}, {lower-case file names}) of a folder, links left out."""
    dirs, files = {}, set()
    try:
        with os.scandir(fsops.long_path(path)) as entries:
            for e in entries:
                try:
                    if fsops.is_link(e) or fsops.entry_attrs(e) & winapi.CLOUD_ATTRIBUTES:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        dirs[e.name.lower()] = os.path.join(path, e.name)
                    else:
                        files.add(e.name.lower())
                except OSError:
                    continue
    except OSError:
        return None
    return dirs, files


def _is_blockfile(files: set) -> bool:
    return 'index' in files and 'data_0' in files and 'data_1' in files


def _chromium_cache_targets(profile_dirs: dict) -> list[tuple[Target, str]]:
    """The caches of one Chromium profile that have their own layout: (what to take, where)."""
    found = []
    cache = profile_dirs.get('cache')
    if cache:
        inner = _listing(cache)
        if inner:
            data = inner[0].get('cache_data')
            data_inner = _listing(data) if data else None
            if data_inner and (_is_blockfile(data_inner[1]) or 'index' in data_inner[1] or 'index-dir' in data_inner[0]):
                found.append((Target(''), data))                       # the HTTP cache proper
            elif not data and _is_blockfile(inner[1]):
                found.append((Target('', pattern=BLOCKFILE_PATTERN, recursive=False), cache))   # older layout
    code = profile_dirs.get('code cache')
    if code:
        inner = _listing(code)
        for store in _CODE_CACHE_STORES:
            path = inner[0].get(store) if inner else None
            store_inner = _listing(path) if path else None
            if store_inner and ('index' in store_inner[1] or 'index-dir' in store_inner[0]):
                found.append((Target(''), path))
    for name in CHROMIUM_BLOCK_CACHES:
        path = profile_dirs.get(name.lower())
        inner = _listing(path) if path else None
        if inner and _is_blockfile(inner[1]):
            found.append((Target('', pattern=BLOCKFILE_PATTERN, recursive=False), path))
    return found


def find_chromium_caches(env: dict) -> list[tuple[Target, str, str]]:
    """(what to take, where, the app it belongs to) for every Chromium profile in the user's app data."""
    out = []
    budget = FINDER_MAX_DIRS
    for var in ('APPDATA', 'LOCALAPPDATA'):
        base = env.get(var)
        if not base:
            continue
        base = native(base)
        if fsops.has_reparse_ancestor(base):
            continue
        protected = {paths.key(os.path.join(base, *rel)) for rel in (
            ('Packages',), ('Temp',), ('Programs',), ('Microsoft', 'Windows'), ('Microsoft', 'WindowsApps'),
            ('Microsoft', 'Credentials'), ('Microsoft', 'Vault'), ('Microsoft', 'Protect'), ('Microsoft', 'Crypto'))}
        stack = [(base, 0)]
        while stack and budget > 0:
            folder, depth = stack.pop()
            budget -= 1
            listing = _listing(folder)
            if listing is None:
                continue
            dirs, files = listing
            if depth >= 1 and (files & _PROFILE_FILES or len(_PROFILE_DIRS & set(dirs)) >= 2):
                parts = os.path.relpath(folder, base).split(os.sep)
                vendor = parts[0].lower() in _VENDOR_FOLDERS or parts[0].startswith('@')
                app = '\\'.join(parts[:2]) if vendor and len(parts) > 1 else parts[0]
                out.extend((target, root, app) for target, root in _chromium_cache_targets(dirs))
            if depth < FINDER_DEPTH:
                for name, path in dirs.items():
                    if name not in _NO_DESCENT and paths.key(path) not in protected:
                        stack.append((path, depth + 1))
    return out


FINDERS = {'chromium': find_chromium_caches}


_DATABASE = ('.db', '.sqlite', '.sqlite3', '.db-wal', '.db-shm', '.db-journal', '.sqlite-wal',
             '.sqlite-shm', '.sqlite-journal', '.sqlite3-wal', '.sqlite3-shm', '.sqlite3-journal',
             '.sqlitedb', '.mdb', '.mdf', '.sql')
_TEMP_KEEP = _DATABASE + (
    '.key', '.pem', '.pfx', '.p12', '.kdbx', '.bak', '.ovpn', '.env', '.rdp', '.reg',
    '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.pdf', '.csv', '.rtf', '.odt', '.ods',
    '.psd', '.ai', '.dwg', '.blend', '.aep', '.max', '.sln', '.csproj', '.unity', '.md',
    '.png', '.jpg', '.jpeg', '.webp', '.heic', '.tiff', '.mp4', '.mov', '.mkv', '.wav', '.mp3',
    '.zip', '.rar', '.7z', '.tar', '.gz', '.gho', '.vhd', '.vhdx', '.wim', '.iso', '.dmp',
    '.py', '.cs', '.rs', '.ps1', '.bat', '.cmd', '.cpp', '.h', '.java', '.kt', '.swift',
    '.txt', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.json', '.toml', '.yaml', '.yml', '.ini', '.xml',
    '.html', '.css', '.go', '.sh', '.ipynb', '.tib', '.tibx', '.ghs', '.vmdk', '.avhdx',
    '.mrimg', '.vdi', '.qcow2', '.mdmp', '.hdmp', '.vsix', '.odg', '.odp', '.eml', '.pst', '.ost',
    '.exe', '.dll', '.msi', '.msix', '.msu', '.sys', '.pdb', '.apk', '.tgz', '.bz2', '.xz', '.zst',
    '.crdownload', '.partial', '.part', '.download', '.ort', '.onnx', '.gguf', '.safetensors', '.pt', '.pth',
    '.lock', '.lck', '.pid', '.node', '.pak', '.svg', '.gif', '.ico', '.url', '.cpuprofile',
    '.map', '.rsp', '.dat',
)


def _temp_keep(name: str) -> bool:
    return (name.endswith(_TEMP_KEEP) or name.startswith(('.env.', 'id_rsa', 'id_ed25519'))
            or name in ('credentials', 'login data', 'cookies', 'bookmarks', 'preferences', 'local state'))


def _workspace(names: set[str], top: bool = False, directory: str = '') -> bool:
    """Temp can host a project, test browser, tool cache or live database."""
    # During fixture construction/teardown the marker may not exist yet/any more.
    if directory.lower().startswith(('panxu-test-', 'panxu-e2e-', 'panxu-check-', 'panxu-package-')):
        return True
    return bool(names & {paths.SANDBOX_MARKER, '.git', '.hg', '.svn', 'cargo.toml', '.rustc_info.json', '.cargo-lock',
                         'cachedir.tag', 'pyvenv.cfg', 'pyproject.toml', 'go.mod', 'pom.xml',
                         'package.json', 'project.godot', 'settings.gradle', 'settings.gradle.kts',
                         'local state', 'login data', 'key4.db', '.ssh', '.gnupg', '.env'}
                or {'assets', 'projectsettings'} <= names
                or ('preferences' in names and names.intersection(_PROFILE_DIRS))
                or (not top and any(n.endswith(_DATABASE + ('.exe',)) for n in names)))


RULES: list[Rule] = [
    # -- system --------------------------------------------------------------
    Rule('user_temp', '用户临时文件', 'system',
         '只清理超过 24 小时的临时文件，日志至少保留 7 天。跳过识别出的工程、编译目录、虚拟环境、浏览器配置和数据库目录，保留常见文档、密钥、程序及备份。',
         (Target('%TEMP%', min_age_hours=24, guard_workspaces=True),)),
    Rule('windows_temp', 'Windows 临时文件', 'system',
         '只清理超过 24 小时的系统临时文件。跳过识别出的工程、浏览器配置和数据库目录，保留常见文档、密钥及备份。',
         (Target('%SystemRoot%\\Temp', min_age_hours=24, admin=True, guard_workspaces=True),), admin=True),
    Rule('delivery_opt', '传递优化缓存', 'system',
         'Windows 用于分发更新的缓存。仅在检测到缓存时提供系统清理命令。',
         (Target('%SystemRoot%\\ServiceProfiles\\NetworkService\\AppData\\Local\\Microsoft\\Windows\\DeliveryOptimization\\Cache', admin=True),),
         admin=True, mode='command', default=False,
         note='系统命令会清除未固定的缓存和相关记录，不能逐个选择。实际释放可能与估算不同。',
         command=('%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe', '-NoProfile', '-NonInteractive',
                  '-Command', 'Delete-DeliveryOptimizationCache -Force')),
    Rule('wer', '已归档的 Windows 错误报告', 'system',
         '只匹配归档目录中超过 7 天的 .wer 报告。保留待处理的报告、临时目录和转储附件。',
         (Target('%LOCALAPPDATA%\\Microsoft\\Windows\\WER\\ReportArchive', pattern='*.wer', min_age_hours=7 * 24),
          Target('%ProgramData%\\Microsoft\\Windows\\WER\\ReportArchive', pattern='*.wer', min_age_hours=7 * 24, admin=True)),
         default=False, note='删除后无法查看这些故障记录。正在排查应用崩溃时请保留。'),
    Rule('crash_dumps', '崩溃转储文件', 'system',
         '程序或系统崩溃时保存的内存快照，只在排查故障时有用。',
         (Target('%LOCALAPPDATA%\\CrashDumps', pattern='*.dmp|*.mdmp|*.hdmp', recursive=False),
          Target('%SystemRoot%\\Minidump', pattern='*.dmp', recursive=False, admin=True),
          Target('%SystemRoot%\\LiveKernelReports', pattern='*.dmp', admin=True),
          Target('%SystemRoot%\\MEMORY.DMP', admin=True, single_file=True)),
         default=False, note='转储文件可能是排查故障的唯一记录，删除后无法重建。'),
    Rule('cbs_logs', '系统组件旧日志', 'system',
         'Windows 组件服务轮换下来的旧日志（CbsPersist），只删除 7 天前的。',
         (Target('%SystemRoot%\\Logs\\CBS',
                 pattern='|'.join('CbsPersist_' + '[0-9]' * 14 + ext for ext in ('.log', '.cab')),
                 min_age_hours=7 * 24, recursive=False, admin=True),),
         admin=True, default=False, processes=('TiWorker.exe', 'TrustedInstaller.exe'),
         note='这些日志可用于排查更新失败和系统修复问题。仍有异常时请保留。'),
    Rule('dism_logs', 'DISM 旧维护日志', 'system',
         '系统映像维护工具轮换下来的旧日志，只列出 7 天前的 dism.log.bak。当前日志保留。',
         (Target('%SystemRoot%\\Logs\\DISM', pattern='dism.log.bak', min_age_hours=7 * 24, recursive=False, admin=True),),
         admin=True, default=False, processes=('dism.exe', 'dismhost.exe'),
         note='删除后不能再用这份旧日志排查系统维护或更新故障'),
    Rule('inetcache', 'Windows 网页缓存', 'system',
         '系统网络组件和部分旧程序使用的网页缓存。只删除 24 小时前的文件；Outlook 附件和 Office 的临时副本不会动。',
         (Target('%LOCALAPPDATA%\\Microsoft\\Windows\\INetCache', min_age_hours=24,
                 skip_dirs=('content.outlook', 'content.word', 'content.mso', 'content.excel', 'content.powerpoint')),)),
    Rule('thumbcache', '缩略图缓存', 'system',
         '资源管理器的图片缩略图缓存，删除后会重新生成。资源管理器正在使用的部分会跳过。',
         (Target('%LOCALAPPDATA%\\Microsoft\\Windows\\Explorer', pattern='thumbcache_*.db', recursive=False),),
         default=False),
    Rule('rdp_cache', '远程桌面缓存', 'system',
         '远程桌面连接保存的屏幕图像缓存，下次连接时会重新生成。',
         (Target('%LOCALAPPDATA%\\Microsoft\\Terminal Server Client\\Cache'),), processes=('mstsc.exe',)),
    Rule('recycle_bin', '回收站', 'system',
         '清空所有磁盘的回收站。清空后无法再从回收站恢复。',
         mode='recycle_bin', default=False, note='清空后无法从回收站恢复文件'),

    # -- browsers -------------------------------------------------------------
    _chromium('chrome', 'Google Chrome', '%LOCALAPPDATA%\\Google\\Chrome\\User Data', 'chrome.exe'),
    _chromium('chrome_beta', 'Google Chrome Beta', '%LOCALAPPDATA%\\Google\\Chrome Beta\\User Data', 'chrome.exe'),
    _chromium('chrome_dev', 'Google Chrome Dev', '%LOCALAPPDATA%\\Google\\Chrome Dev\\User Data', 'chrome.exe'),
    _chromium('chrome_canary', 'Google Chrome Canary', '%LOCALAPPDATA%\\Google\\Chrome SxS\\User Data', 'chrome.exe'),
    _chromium('edge', 'Microsoft Edge', '%LOCALAPPDATA%\\Microsoft\\Edge\\User Data', 'msedge.exe'),
    _chromium('brave', 'Brave', '%LOCALAPPDATA%\\BraveSoftware\\Brave-Browser\\User Data', 'brave.exe'),
    _chromium('vivaldi', 'Vivaldi', '%LOCALAPPDATA%\\Vivaldi\\User Data', 'vivaldi.exe'),
    _chromium('chrome360', '360 极速浏览器', '%LOCALAPPDATA%\\360Chrome\\Chrome\\User Data', '360chrome.exe'),
    _chromium('se360', '360 安全浏览器', '%APPDATA%\\360se6\\User Data', '360se.exe'),
    _chromium('qqbrowser', 'QQ 浏览器', '%LOCALAPPDATA%\\Tencent\\QQBrowser\\User Data', 'qqbrowser.exe'),
    Rule('opera', 'Opera / Opera GX', 'browser',
         'Opera 与 Opera GX 的网页、代码和图形缓存。不影响书签、密码、历史记录和登录状态。',
         (Target('%LOCALAPPDATA%\\Opera Software\\Opera Stable\\Cache'),
          Target('%LOCALAPPDATA%\\Opera Software\\Opera Stable\\System Cache'),
          Target('%LOCALAPPDATA%\\Opera Software\\Opera GX Stable\\Cache'),
          Target('%LOCALAPPDATA%\\Opera Software\\Opera GX Stable\\System Cache'))
         + tuple(Target(f'%APPDATA%\\Opera Software\\{ed}\\{d}')
                 for ed in ('Opera Stable', 'Opera GX Stable') for d in ('Code Cache',) + CHROMIUM_BLOCK_CACHES),
         processes=('opera.exe',)),
    Rule('firefox', 'Firefox', 'browser', 'Firefox 的网页与图形缓存。不影响书签、密码和历史记录。',
         (Target('%LOCALAPPDATA%\\Mozilla\\Firefox\\Profiles\\*\\cache2'),
          Target('%LOCALAPPDATA%\\Mozilla\\Firefox\\Profiles\\*\\startupCache'),
          Target('%LOCALAPPDATA%\\Mozilla\\Firefox\\Profiles\\*\\shader-cache'),
          Target('%LOCALAPPDATA%\\Mozilla\\Firefox\\Profiles\\*\\thumbnails')),
         processes=('firefox.exe',)),

    # -- apps -----------------------------------------------------------------
    _electron_cache('vscode_insiders', 'VS Code Insiders', 'Code - Insiders', 'code - insiders.exe'),
    _electron_cache('obsidian', 'Obsidian 界面缓存', 'obsidian', 'obsidian.exe'),
    _electron_cache('notion', 'Notion 界面缓存', 'Notion', 'notion.exe'),
    _code_editor('vscode', 'Visual Studio Code', 'Code', 'code.exe'),
    _code_editor('cursor', 'Cursor', 'Cursor', 'cursor.exe'),
    _code_editor('windsurf', 'Windsurf', 'Windsurf', 'windsurf.exe'),
    _code_editor('trae', 'Trae', 'Trae', 'trae.exe'),
    Rule('discord', 'Discord', 'app', 'Discord 的图片和网页缓存。',
         tuple(Target(f'%APPDATA%\\discord\\{d}') for d in _ELECTRON_CACHE_DIRS), processes=('discord.exe',)),
    Rule('teams_classic', 'Microsoft Teams（经典版）', 'app', '经典版 Teams 的缓存。',
         tuple(Target(f'%APPDATA%\\Microsoft\\Teams\\{d}') for d in _ELECTRON_CACHE_DIRS)
         + (Target('%APPDATA%\\Microsoft\\Teams\\tmp'),),
         processes=('teams.exe',)),
    Rule('slack', 'Slack', 'app', 'Slack 的图片和网页缓存。不影响聊天记录和登录状态。',
         tuple(Target(f'%APPDATA%\\Slack\\{d}') for d in _ELECTRON_CACHE_DIRS), processes=('slack.exe',)),
    Rule('teams_new', 'Microsoft Teams（新版）界面缓存', 'app',
         '新版 Teams 内嵌浏览器的网页、代码和图形缓存。下次启动会重新生成，不清空应用设置或账号资料。',
         tuple(Target('%LOCALAPPDATA%\\Packages\\MSTeams_8wekyb3d8bbwe\\LocalCache\\Microsoft\\MSTeams\\EBWebView\\Default\\' + name)
               for name in _ELECTRON_CACHE_DIRS), processes=('ms-teams.exe',)),
    Rule('app_web_cache', '应用界面缓存（Electron / 内嵌浏览器）', 'app',
         '哔哩哔哩、Cursor、Unity Hub、Steam 等用 Chromium 内核做界面的程序的网页、代码和图形缓存，下次启动会重新生成。只取缓存本身，登录状态和设置不动；正在运行的程序整个跳过。',
         finder='chromium'),
    Rule('adobe_media_cache', 'Adobe 媒体缓存', 'app',
         'Premiere Pro、After Effects 等为导入的音视频生成的缓存（.cfa/.pek 等）。删除后打开工程时会重新生成，期间较慢。',
         (Target('%APPDATA%\\Adobe\\Common\\Media Cache Files'), Target('%APPDATA%\\Adobe\\Common\\Media Cache')),
         default=False, processes=('adobe premiere pro.exe', 'afterfx.exe', 'adobe media encoder.exe')),
    Rule('shader_cache', '显卡着色器缓存', 'app',
         'DirectX 和显卡驱动编译的着色器缓存。删除后游戏首次运行会重新编译，可能短暂卡顿。',
         (Target('%LOCALAPPDATA%\\D3DSCache'), Target('%LOCALAPPDATA%\\NVIDIA\\DXCache'),
          Target('%LOCALAPPDATA%\\NVIDIA\\GLCache'), Target('%LOCALAPPDATA%\\NVIDIA\\OptiXCache'),
          Target('%LOCALAPPDATA%\\NVIDIA Corporation\\NV_Cache'), Target('%LOCALAPPDATA%\\AMD\\DxCache'),
          Target('%LOCALAPPDATA%\\AMD\\DxcCache'), Target('%LOCALAPPDATA%\\AMD\\GLCache'),
          Target('%LOCALAPPDATA%\\AMD\\VkCache'), Target('%LOCALLOW%\\Intel\\ShaderCache')),
         default=False),
    Rule('gpu_installer', '显卡驱动安装残留', 'app',
         '显卡驱动安装时解压和下载的安装包，驱动装好后不再需要。',
         (Target('%SystemDrive%\\NVIDIA', admin=True), Target('%SystemDrive%\\AMD', admin=True),
          Target('%ProgramData%\\NVIDIA Corporation\\Downloader', admin=True)),
         default=False),

    # -- developer caches -----------------------------------------------------
    Rule('npm', 'npm 下载缓存', 'dev', '只清理超过 24 小时的 _cacache 下载内容和索引，保留 npx 工具、日志和其他文件。再次安装时可能需要联网。',
         (Target('%LOCALAPPDATA%\\npm-cache\\_cacache', layout='npm', min_age_hours=24),),
         default=False, processes=('npm.exe', 'npx.exe')),
    Rule('yarn', 'Yarn 缓存', 'dev', 'Yarn 包下载缓存。', (Target('%LOCALAPPDATA%\\Yarn\\Cache'),), default=False),
    Rule('pnpm', 'pnpm 元数据缓存', 'dev', 'pnpm 查询包信息时的缓存（不含已安装包共用的 store）。删除后再次安装时重新获取。',
         (Target('%LOCALAPPDATA%\\pnpm-cache'),), default=False),
    Rule('bun', 'Bun 包下载缓存', 'dev', 'Bun 下载的包归档缓存（不含全局安装的包与命令）。删除后安装依赖时会重新下载。',
         (Target('%USERPROFILE%\\.bun\\install\\cache'),), default=False, processes=('bun.exe',)),
    Rule('deno', 'Deno 缓存', 'dev', 'Deno 下载的远程模块与编译生成缓存。删除后运行脚本时会按需重新获取与编译。',
         (Target('%LOCALAPPDATA%\\deno\\deps'), Target('%LOCALAPPDATA%\\deno\\gen')), default=False, processes=('deno.exe',)),
    Rule('browser_downloads', '自动化测试下载的浏览器', 'dev',
         'Puppeteer 和 Playwright 为自动化测试下载的整套浏览器，常有几百 MB 到几 GB。删除后，下次运行相应的安装命令会重新下载。',
         (Target('%USERPROFILE%\\.cache\\puppeteer'), Target('%LOCALAPPDATA%\\ms-playwright')), default=False),
    Rule('cpptools_ipch', 'VS Code C/C++ 智能感知缓存', 'dev',
         'C/C++ 扩展为加快代码提示生成的预编译头缓存（ipch）。删除后打开工程时会重新生成。',
         (Target('%LOCALAPPDATA%\\Microsoft\\vscode-cpptools\\ipch'),), default=False, processes=('code.exe',)),
    Rule('pip', 'pip 下载缓存', 'dev', '只清理超过 24 小时的 HTTP 响应缓存，保留本地构建的 wheel、配置和已安装的包。再次安装时可能需要联网。',
         (Target('%LOCALAPPDATA%\\pip\\cache\\http-v2', layout='pip', min_age_hours=24),
          Target('%LOCALAPPDATA%\\pip\\cache\\http', layout='pip', min_age_hours=24)),
         processes=('pip.exe', 'pip3.exe'), default=False),
    Rule('poetry', 'Poetry 缓存', 'dev',
         'Python Poetry 下载的包索引与 wheel 缓存（不含虚拟环境目录 virtualenvs）。删除后安装依赖时会重新下载。',
         (Target('%LOCALAPPDATA%\\pypoetry\\Cache\\cache'), Target('%LOCALAPPDATA%\\pypoetry\\Cache\\artifacts')),
         default=False, processes=('poetry.exe',)),
    Rule('conda_pkgs', 'Conda 包压缩包缓存', 'dev',
         'Conda 下载的 .conda / .tar.bz2 压缩包归档（不含已解压并链接到环境中的包目录），效果同 conda clean --tarballs。',
         (Target('%USERPROFILE%\\.conda\\pkgs', pattern='*.conda|*.tar.bz2', recursive=False),
          Target('%LOCALAPPDATA%\\conda\\conda\\pkgs', pattern='*.conda|*.tar.bz2', recursive=False)),
         default=False, processes=('conda.exe',)),
    Rule('composer', 'Composer 缓存', 'dev', 'PHP Composer 包与元数据下载缓存。删除后安装依赖时会重新下载。',
         (Target('%LOCALAPPDATA%\\Composer\\files'), Target('%LOCALAPPDATA%\\Composer\\repo')), default=False),
    Rule('unity_gi_cache', 'Unity 全局光照缓存', 'dev',
         'Unity 编辑器生成的全局光照（GI）烘焙缓存。删除后打开对应三维场景时会重新计算光照。',
         (Target('%LOCALLOW%\\Unity\\Caches\\GiCache'),), default=False, processes=('unity.exe',)),
    Rule('unreal_ddc', 'Unreal Engine 派生数据缓存', 'dev',
         '虚幻引擎编译生成的着色器与纹理派生数据缓存（DerivedDataCache）。删除后打开工程时会重新构建，耗时较长。',
         (Target('%LOCALAPPDATA%\\UnrealEngine\\Common\\DerivedDataCache'),), default=False,
         processes=('unrealeditor.exe', 'ue4editor.exe')),
    Rule('electron_dl', 'Electron 下载缓存', 'dev', 'electron 与 electron-builder 下载的运行时压缩包，重新打包时会再下载。',
         (Target('%LOCALAPPDATA%\\electron\\Cache'), Target('%LOCALAPPDATA%\\electron-builder\\Cache')), default=False),
    Rule('jetbrains_logs', 'JetBrains IDE 日志', 'dev', 'IntelliJ IDEA、PyCharm 等 IDE 的旧日志，只删除 7 天前的。',
         (Target('%LOCALAPPDATA%\\JetBrains\\*\\log', min_age_hours=7 * 24),), default=False),
    Rule('nuget', 'NuGet 下载缓存', 'dev', '只清理超过 24 小时的 NuGet HTTP 缓存文件，保留全局包、插件和配置。再次还原时可能需要联网。',
         (Target('%LOCALAPPDATA%\\NuGet\\v3-cache', layout='nuget', min_age_hours=24),),
         processes=('nuget.exe', 'dotnet.exe', 'msbuild.exe'), default=False),
    Rule('gradle', 'Gradle 缓存', 'dev', 'Gradle 构建与依赖缓存。删除后下次构建会重新下载，耗时较长。',
         (Target('%USERPROFILE%\\.gradle\\caches'),), default=False, processes=('java.exe',)),
    Rule('maven', 'Maven 本地仓库', 'dev', 'Maven 依赖下载缓存。删除后构建时会重新下载。',
         (Target('%USERPROFILE%\\.m2\\repository'),), default=False),
    Rule('go_build', 'Go 编译缓存', 'dev', 'Go 的编译缓存。', (Target('%LOCALAPPDATA%\\go-build'),), default=False),
    Rule('cargo', 'Cargo 下载缓存', 'dev', 'Rust crate 压缩包与解压源码缓存，构建时会按需重新生成。',
         (Target('%USERPROFILE%\\.cargo\\registry\\cache'), Target('%USERPROFILE%\\.cargo\\registry\\src')),
         default=False, processes=('cargo.exe', 'rustc.exe', 'rust-analyzer.exe')),

    # -- advanced -------------------------------------------------------------
    Rule('windows_old', '旧版 Windows 安装', 'advanced',
         '大版本升级后保留的旧系统（Windows.old），用于回退。通过系统「磁盘清理」组件删除。',
         (Target('%SystemDrive%\\Windows.old', admin=True),), default=False, admin=True, mode='cleanmgr',
         handlers=('Previous Installations',), note='删除后无法回退到之前的 Windows 版本', slow=True),
    Rule('upgrade_leftovers', '系统升级临时文件', 'advanced',
         'Windows 升级过程留下的临时安装文件和升级日志。通过系统「磁盘清理」组件删除。',
         (Target('%SystemDrive%\\$WINDOWS.~BT', admin=True), Target('%SystemDrive%\\$WINDOWS.~WS', admin=True)),
         default=False, admin=True, mode='cleanmgr',
         handlers=('Temporary Setup Files', 'Windows Upgrade Log Files', 'Setup Log Files'), slow=True),
    Rule('component_store', '组件存储清理（WinSxS）', 'advanced',
         '用系统自带的 DISM 删除已被新版本取代的系统组件。可能需要几分钟到半小时，无法预估可释放空间。',
         (), default=False, admin=True, mode='command',
         command=('%SystemRoot%\\System32\\Dism.exe', '/Online', '/Cleanup-Image', '/StartComponentCleanup'),
         note='耗时较长，期间请勿关机', slow=True),
]
RULES_BY_ID = {r.id: r for r in RULES}
GROUP_NAMES = dict(GROUPS)


native = paths.native


_BASE_KEYS = ('USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'LOCALLOW', 'ProgramData', 'SystemRoot',
              'ProgramFiles', 'ProgramFiles(x86)', 'PUBLIC')


def unsafe_root_reason(root: str, env: dict, temp_like: bool = False) -> str | None:
    """Runtime guard against a misconfigured environment (e.g. TEMP=C:\\).

    A cleanup root must not be a drive root and must be neither a base folder
    (profile, Windows, Program Files, ...) nor an ancestor of one, nor contain
    a personal folder. ``temp_like`` roots (from %TEMP%) must also actually
    look like a temp folder, so TEMP=D:\\Data never gets wiped.
    """
    win = root.replace(os.sep, '\\') if os.sep != '\\' else root
    parts = [p for p in ntpath.splitdrive(ntpath.normpath(win))[1].split('\\') if p]
    if paths.is_drive_root(win) or len(parts) < 1:
        return 'too shallow'
    for k in _BASE_KEYS:
        base = env.get(k)
        if base and paths.is_within(base, win):
            return f'contains {k}'
    for folder in winapi.KNOWN_FOLDERS:
        try:
            known = winapi.known_folder(folder)
        except OSError:
            continue
        if known and (paths.is_within(known, win) or paths.is_within(win, known)):
            return f'overlaps {folder}'
    if temp_like:
        # ...\Temp, ...\tmp, or a numbered session folder such as ...\Temp\2
        names = [p.lower() for p in parts]
        if not (names[-1] in ('temp', 'tmp') or (names[-1].isdigit() and len(names) > 1 and names[-2] in ('temp', 'tmp'))):
            return 'TEMP does not look like a temp folder'
    return None


def _profile_directories(pattern: str) -> list[str]:
    """Expand profile components without glob following directory links."""
    if '*' not in pattern and '?' not in pattern:
        return [pattern] if not fsops.has_reparse_ancestor(pattern) and os.path.isdir(pattern) else []
    parent, part = os.path.split(pattern)
    if not part or parent == pattern:
        return []
    found = []
    for base in _profile_directories(parent):
        if '*' not in part and '?' not in part:
            child = os.path.join(base, part)
            if not fsops.has_reparse_ancestor(child) and os.path.isdir(child):
                found.append(child)
            continue
        listing = _listing(base)
        if listing:
            found.extend(p for name, p in listing[0].items()
                         if not name.startswith('.') and fnmatch.fnmatchcase(name, part.lower()))
    return sorted(found)


def _real_env(env: dict) -> dict:
    if not winapi.IS_WINDOWS:
        return env
    out = {}
    for k, v in env.items():
        if k in paths.CACHE_ENV_KEYS:
            out[k] = v  # untrusted, do not resolve before checking the volume
            continue
        if v and not fsops.has_reparse_ancestor(v):
            try:
                out[k] = paths.strip_extended(os.path.realpath(v))
                continue
            except OSError:
                pass
        out[k] = v
    return out


def resolve_target(target: Target, env: dict, _renv: dict | None = None) -> list[str]:
    expanded = paths.expand(target.path, env)
    if expanded is None:
        return []
    local = native(expanded)
    if '*' in local or '?' in local:
        if any(local.count(c) != target.path.count(c) for c in '*?'):
            return []  # wildcards must come from the built-in template, never an environment value
        found = _profile_directories(local)
    elif target.single_file:
        found = [local] if not fsops.has_reparse_ancestor(local) and os.path.isfile(local) else []
    else:
        found = [local] if not fsops.has_reparse_ancestor(local) and os.path.isdir(local) else []
    if target.layout:
        relocated = devcache.relocated(target.layout, target.path, env)
        if relocated and devcache.local_directory(relocated, env):
            found.append(relocated)
        found = list({paths.key(p): p for p in found}.values())
    if not found:
        return []
    temp_like = target.path.upper().startswith('%TEMP%')
    renv = _renv if _renv is not None else _real_env(env)
    out = []
    for p in found:
        real = paths.strip_extended(os.path.realpath(p)) if winapi.IS_WINDOWS else p
        if unsafe_root_reason(real, renv, temp_like) is None:
            out.append(real if paths.key(real) != paths.key(p) else p)
    return out


def rule_entries(rule: Rule, env: dict, _renv: dict | None = None, _fixed_keys: set[str] | None = None) -> list[tuple[Target, str, str]]:
    """Everything a rule covers right now: (what to take, where, app name for found locations or '').

    Found locations go through the same runtime guard as fixed ones, must lie at least two levels inside the
    user's app data, and never overlap a location a rule with a fixed path already covers (browsers, VS Code)."""
    renv = _renv if _renv is not None else _real_env(env)
    entries = [(target, root, '') for target in rule.targets for root in resolve_target(target, env, renv)]
    finder = FINDERS.get(rule.finder)
    if finder is None:
        return entries
    if _fixed_keys is not None:
        fixed = _fixed_keys
    else:
        fixed = set()
        for other in RULES:
            if other is not rule:
                for target in other.targets:
                    fixed.update(paths.key(root) for root in resolve_target(target, env, renv))
    bases = [native(renv[k]) for k in ('APPDATA', 'LOCALAPPDATA') if renv.get(k)]
    for target, root, app in finder(env):
        if fsops.has_reparse_ancestor(root):
            continue
        real = paths.strip_extended(os.path.realpath(root)) if winapi.IS_WINDOWS else root
        base = next((b for b in bases if paths.is_within(real, b)), None)
        if base is None or len(os.path.relpath(real, base).split(os.sep)) < 2:
            continue
        if paths.within_any(real, fixed) or any(k.startswith(paths.key(real) + '\\') for k in fixed):
            continue
        if unsafe_root_reason(real, renv) is None:
            entries.append((target, real if paths.key(real) != paths.key(root) else root, app))
    return entries


def running_process_names() -> set[str]:
    sim = winapi.simulation()
    if sim is not None:
        return sim.processes()
    try:
        import psutil
    except ImportError:
        return set()
    names = set()
    for proc in psutil.process_iter(['name']):
        name = proc.info.get('name')
        if not name:
            continue
        name = name.lower()
        names.add(name)
        # npm and pip often run without a corresponding .exe. Only inspect the
        # launcher arguments of candidate interpreters. Never retain command lines.
        if name not in ('node.exe', 'python.exe', 'pythonw.exe', 'python3.exe'):
            continue
        try:
            args = [ntpath.basename(a).lower() for a in proc.cmdline()[:6]]
        except (psutil.Error, OSError):
            continue
        if name == 'node.exe' and len(args) > 1:
            if args[1] == 'npm-cli.js':
                names.add('npm.exe')
            elif args[1] == 'npx-cli.js':
                names.add('npx.exe')
        elif name != 'node.exe' and any(a == '-m' and b in ('pip', 'pip.__main__') for a, b in zip(args, args[1:])):
            names.add('pip.exe')
    return names


@dataclass
class RuleScan:
    id: str
    size: int | None = 0
    count: int = 0
    locations: list = field(default_factory=list)
    needs_admin: bool = False      # rule (or part of it) skipped for lack of elevation
    running: list = field(default_factory=list)
    error: str = ''
    logical_size: int | None = 0
    size_note: str = ''
    apps: dict = field(default_factory=dict)   # found locations: app name -> [bytes, files]
    held: dict = field(default_factory=dict)   # busy app -> programs, excluded from estimate
    busy_files: int = 0
    review: dict = field(default_factory=dict)  # upper bound, never an additional source of paths
    recent_bytes: int = 0  # occupied bytes changed/created within 7 days
    stale_bytes: int = 0   # occupied bytes unchanged for at least 90 days
    unreadable: int = 0
    vanished: int = 0  # subset of unreadable that disappeared during enumeration
    scope_blocked: bool = False


class CleanupCommandError(RuntimeError):
    """A tool started but did not complete. Keep the exit code separate from localized text."""

    def __init__(self, rule_id, returncode, message):
        code = returncode & 0xFFFFFFFF
        self.code = f'0x{code:08X}' if code > 0xFFFF else str(code)
        self.advice = ''
        if rule_id == 'component_store':
            if code in (5, 0x80070005):
                message = 'Windows 拒绝访问，组件清理未完成'
                self.advice = '请先完成 Windows 更新并重启，再重新扫描。若仍失败，请查看 DISM.log 和 CBS.log。不要手动删除 WinSxS 文件。'
            elif code in (740, 0x800702E4):
                message = 'Windows 要求提升权限才能执行此操作'
                self.advice = '请以管理员身份重新打开盘序，再重新扫描。'
            else:
                self.advice = '请查看 Windows 的 DISM.log 和 CBS.log，确认系统维护状态。不要手动删除 WinSxS 文件。'
        super().__init__(message)


class JunkEngine:
    def __init__(self, env: dict | None = None, admin: bool | None = None, processes=None, oplog=None, excluded=None):
        self.env = env or paths.environment()
        self.admin = winapi.is_admin() if admin is None else admin
        self._processes = processes  # injectable for tests
        self.oplog = oplog
        self._excluded = excluded  # list or supplier: fresh settings are rechecked before cleaning
        self.last_scan: dict[str, RuleScan] = {}
        self._lock = threading.Lock()

    def _skip(self):
        values = self._excluded() if callable(self._excluded) else self._excluded
        roots = {paths.key(form) for p in values or [] for form in (p, os.path.realpath(p))}
        if not roots:
            return lambda p: False
        return lambda p: paths.within_any(p, roots)

    def _command_excluded(self, rule):
        if rule.mode not in ('command', 'cleanmgr'):
            return False
        values = self._excluded() if callable(self._excluded) else self._excluded
        targets = rule.targets or ((Target('%SystemRoot%\\WinSxS'),) if rule.id == 'component_store' else ())
        for target in targets:
            for root in resolve_target(target, self.env):
                if any(paths.is_within(p, root) or paths.is_within(root, p) for p in values or []):
                    return True
        return False

    def processes(self) -> set[str]:
        return set(self._processes) if self._processes is not None else running_process_names()

    def running_now(self) -> dict[str, list[str]]:
        """{rule id: its programs that are running right now} for every rule that waits for programs.

        Cheap (one process listing, no file access): lets the UI unlock 「请先关闭」 after the user
        closed the program, without scanning again. The last scan results are updated too."""
        running = self.processes()
        out = {r.id: [p for p in r.processes if p.lower() in running] for r in RULES if r.processes}
        with self._lock:
            for rule_id, procs in out.items():
                if rule_id in self.last_scan:
                    self.last_scan[rule_id].running = procs
        return out

    def running_apps(self, entries, cancel=None) -> dict[str, list[str]]:
        """Of the apps whose caches were found by structure, the ones that are running: {app: program names}.

        Two independent signs, either is enough:
        * Windows says a program has the cache's own bookkeeping files open (index / data_0: Chromium keeps
          them open for as long as it runs). Only those few files are asked about -- asking about every cached
          file took minutes on a real PC, because each open file makes the answer slower.
        * a process matches the app folder or a known companion executable suffix."""
        by_app: dict[str, list[str]] = {}
        for _, root, app in entries:
            by_app.setdefault(app, []).append(root)
        running = {''.join(c for c in os.path.splitext(name)[0].lower() if c.isalnum()): name for name in self.processes()}
        busy: dict[str, list[str]] = {}
        for app, roots in by_app.items():
            fsops.check_cancel(cancel)
            sentinels = []
            seen_profiles = set()
            for root in roots:
                for rel in ('index', 'data_0', os.path.join('index-dir', 'the-real-index')):
                    path = os.path.join(root, rel)
                    if not fsops.has_reparse_ancestor(path) and os.path.isfile(path):
                        sentinels.append(path)
                base_name = os.path.basename(root).lower()
                profile = os.path.dirname(os.path.dirname(root)) if base_name in ('cache_data', *_CODE_CACHE_STORES) else os.path.dirname(root)
                pkey = paths.key(profile)
                if pkey not in seen_profiles:
                    seen_profiles.add(pkey)
                    for rel in (os.path.join('Network', 'Cookies'), os.path.join('Local Storage', 'leveldb', 'LOCK'),
                                os.path.join('Session Storage', 'LOCK')):
                        p = os.path.join(profile, rel)
                        if not fsops.has_reparse_ancestor(p) and os.path.isfile(p):
                            sentinels.append(p)
            plain = ''.join(c for c in app.split('\\')[-1].lower() if c.isalnum())
            names = []
            if len(plain) >= 4:
                variants = {plain + s for s in ('', 'host', 'service', 'helper', 'guard', 'desktop', 'webhelper')}
                names = sorted(name for key, name in running.items() if key in variants)
            if not names and sentinels:
                owners = winapi.programs_using(sentinels)
                if owners is None and winapi.IS_WINDOWS:
                    names = ['无法确认文件占用状态']
                elif owners:
                    names = list(owners)
            if names:
                busy[app] = names
        return busy

    def catalogue(self) -> list[dict]:
        return [{'id': r.id, 'name': r.name, 'group': r.group, 'group_name': GROUP_NAMES[r.group],
                 'description': r.description, 'default': r.default, 'admin': r.admin, 'mode': r.mode,
                 'note': r.note, 'slow': r.slow, 'processes': list(r.processes)} for r in RULES]

    # -- scanning ------------------------------------------------------------
    def snapshot(self):
        with self._lock:
            return dict(self.last_scan)

    def restore(self, previous):
        with self._lock:
            self.last_scan = previous

    def scan(self, rule_ids=None, cancel=None, progress=None, preview=None) -> list[dict]:
        rules = [RULES_BY_ID[i] for i in rule_ids] if rule_ids else RULES
        running = self.processes()
        renv = _real_env(self.env)
        skip = self._skip()
        fixed_keys = None
        if any(r.finder for r in rules):
            fixed_keys = set()
            for other in RULES:
                if not other.finder:
                    for target in other.targets:
                        fixed_keys.update(paths.key(root) for root in resolve_target(target, self.env, renv))
        results = []
        for index, rule in enumerate(rules):
            fsops.check_cancel(cancel)
            if progress:
                progress(index, len(rules), rule.name)
            result = self._scan_rule(rule, cancel, _renv=renv, _fixed_keys=fixed_keys, _skip=skip)
            result.running = [p for p in rule.processes if p.lower() in running]
            results.append(result)
            if preview:
                preview.junk(rule.name, result)
        rows = [self._public(r) for r in results]
        fsops.check_cancel(cancel)
        # A preview or a cancelled scan must not change the scope a cleanup would use.
        with self._lock:
            self.last_scan.update((r.id, r) for r in results)
        if preview:
            preview.flush('junk')
        return rows

    def _public(self, result: RuleScan) -> dict:
        rule = RULES_BY_ID[result.id]
        return {'id': rule.id, 'size': result.size, 'logical_size': result.logical_size,
                'size_note': result.size_note,
                'count': result.count, 'locations': result.locations[:20],
                'recent_bytes': result.recent_bytes, 'stale_bytes': result.stale_bytes, 'unreadable': result.unreadable,
                'needs_admin': result.needs_admin, 'running': result.running, 'error': result.error,
                'scope_blocked': result.scope_blocked,
                'held': [{'app': app, 'by': procs} for app, procs in sorted(result.held.items())],
                'busy_files': result.busy_files, 'vanished': result.vanished,
                'review': result.review,
                # the apps a found-by-structure rule covers, biggest first: [{'name', 'size', 'count'}]
                'apps': [{'name': name, 'size': size, 'count': count} for name, (size, count)
                         in sorted(result.apps.items(), key=lambda kv: -kv[1][0])[:40]],
                'available': not result.scope_blocked and (
                    bool(result.review.get('delivery')) if rule.id == 'delivery_opt' else
                    result.size is None or result.size > 0 or result.count > 0)}

    def _scan_rule(self, rule: Rule, cancel, _renv=None, _fixed_keys=None, _skip=None) -> RuleScan:
        result = RuleScan(rule.id)
        if self._command_excluded(rule):
            result.error = '系统清理工具不能只跳过部分文件，本项与排除目录重叠，已跳过'
            result.scope_blocked = True
            return result
        if rule.mode == 'recycle_bin':
            estimate = winapi.recycle_bin_info(None)
            if estimate is None:
                result.error = '无法读取回收站，请稍后重新扫描'
                result.scope_blocked = True
                return result
            result.size, result.count = estimate
            result.review = {'bin': list(estimate)}
            result.logical_size = result.size
            result.size_note = ('Windows 提供的估算大小，可能包含稀疏或压缩文件的标称大小；'
                                '清空后的已释放按磁盘可用空间变化计算。')
            return result
        if rule.admin and not self.admin:
            result.needs_admin = True
        now = time.time()
        skip = _skip or self._skip()

        omitted = set()

        def reserve(path):
            if rule.mode == 'files' and len(omitted) <= MAX_OMISSIONS:
                omitted.add(_omission_key(path))

        def unreadable(path, exc):
            reserve(path)
            result.unreadable += 1
            # A folder can disappear between reading its parent and opening it.
            # Do not suppress a missing root, access denial, or system command failure.
            if (rule.mode == 'files' and (isinstance(exc, FileNotFoundError)
                                          or getattr(exc, 'winerror', None) in (2, 3))
                    and paths.key(path) != paths.key(root)):
                result.vanished += 1
                return
            result.error = '部分位置无法读取，显示的是已检查到的大小'

        seen = set()
        versions = Inventory() if rule.mode == 'files' else None

        def include(path, st):
            if versions is not None:
                added = versions.add(path, st)
                if added is None:
                    unreadable(path, None)
                return added
            key = paths.key(path)
            if key in seen:
                return False
            seen.add(key)
            return True

        delivery_files = []
        for target in rule.targets:
            if target.admin and not self.admin:
                result.needs_admin = True
        entries = rule_entries(rule, self.env, _renv=_renv, _fixed_keys=_fixed_keys)
        if rule.mode == 'files':
            result.review = {'roots': []}
        if rule.finder:
            result.held = self.running_apps([e for e in entries if not skip(e[1])], cancel)
            if result.held:
                examples = '、'.join(sorted(result.held)[:5])
                result.size_note = (f'{len(result.held)} 个程序正在运行或无法确认占用，已从预计释放中扣除'
                                    f'（{examples}）。关闭后可重新扫描。')
        for target, root, app in entries:
            if target.admin and not self.admin:
                result.needs_admin = True
                continue
            if skip(root):
                continue
            result.locations.append(root)
            if app in result.held:
                continue
            if 'roots' in result.review:
                result.review['roots'].append(paths.key(root))
            before = (result.size, result.count)
            min_age = target.min_age_hours * HOUR
            if target.single_file:
                try:
                    st = os.lstat(fsops.long_path(root))
                    if fsops.st_is_link(st) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        continue
                    age = now - fsops.age_time(st)
                    if min_age and age < min_age:
                        continue
                    if not include(root, st):
                        continue
                    used = fsops.file_size(root, st)
                    result.size += used
                    result.logical_size += st.st_size
                    result.count += 1
                    if age < 7 * DAY:
                        result.recent_bytes += used
                    elif age >= 90 * DAY:
                        result.stale_bytes += used
                except OSError as exc:
                    unreadable(root, exc)
                continue
            try:
                for dirpath, files, _ in fsops.walk_files(root, cancel, recursive=target.recursive,
                                                          skip_dirs=frozenset(target.skip_dirs), skip=skip, on_error=unreadable,
                                                          prune=_workspace if target.guard_workspaces else None):
                    for entry in files:
                        if not target.accepts(entry.name):
                            continue
                        file_path = os.path.join(dirpath, entry.name)
                        try:
                            # An uncached identity is required when this file can later be unlinked.
                            st = os.lstat(fsops.long_path(file_path)) if versions is not None else entry.stat(follow_symlinks=False)
                        except OSError as exc:
                            unreadable(file_path, exc)
                            continue
                        if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                            continue
                        age = now - fsops.age_time(st)
                        if age < min_age or not target.accepts_path(root, dirpath, entry.name, age):
                            continue
                        if fsops.st_is_link(st):
                            continue
                        if target.guard_workspaces:
                            idle = winapi.can_open_exclusive(fsops.long_path(file_path))
                            if idle is not True:
                                if idle is False:
                                    reserve(file_path)
                                    result.busy_files += 1
                                else:
                                    unreadable(file_path, None)
                                continue
                        if not include(file_path, st):
                            continue
                        used = fsops.file_size(file_path, st)
                        if rule.id == 'delivery_opt':
                            delivery_files.append((paths.key(file_path), used, st.st_size, st.st_mtime_ns, st.st_ino))
                        result.size += used
                        result.logical_size += st.st_size
                        result.count += 1
                        if age < 7 * DAY:
                            result.recent_bytes += used
                        elif age >= 90 * DAY:
                            result.stale_bytes += used
            except PermissionError:
                result.needs_admin = True
            if app:
                known = result.apps.setdefault(app, [0, 0])
                known[0] += result.size - before[0]
                known[1] += result.count - before[1]
        if versions is not None and versions.overflow:
            result.review = {'roots': []}
            result.scope_blocked = True
            result.error = '文件过多，无法完整记录本次范围。已保留整项，请缩小范围后重新扫描。'
        elif len(omitted) > MAX_OMISSIONS:
            result.review = {'roots': []}
            result.scope_blocked = True
            result.error = '本次跳过的位置较多，无法完整记录范围。请在相关程序空闲后重新扫描。'
        elif omitted:
            result.review['omitted'] = sorted(omitted)
        if versions is not None and not result.scope_blocked:
            result.review = versions.finish(result.review)
        if result.busy_files:
            result.size_note += f'{result.busy_files} 个临时文件仍在使用，本次保留。'
        if result.vanished:
            result.size_note += f'{result.vanished} 处内容在扫描时已不存在，未计入大小。本次清理会跳过这些位置。'
        if rule.id == 'delivery_opt':
            if result.error or result.needs_admin or result.unreadable:
                result.scope_blocked = True
            elif result.size and delivery_files:
                # The OS command cannot be narrowed to the entries we saw. Fail
                # closed if their names/metadata have changed, even at equal size.
                signature = hashlib.sha256()
                for record in sorted(delivery_files):
                    signature.update(repr(record).encode('utf8', 'surrogatepass'))
                result.review = {'delivery': [result.size, result.count, signature.hexdigest()]}
        if rule.id == 'component_store':
            result.size = None  # cannot be estimated cheaply
            result.logical_size = None
        return result

    # -- cleaning ------------------------------------------------------------
    def clean(self, rule_ids: list[str], cancel=None, progress=None, *, reviews=None, estimates=None, meter=None,
              keep_partial=False) -> dict:
        """UI jobs keep the partial result so both pages retire the touched reviews."""
        rule_ids = list(dict.fromkeys(rule_ids))
        scope = [RULES_BY_ID[k] for k in rule_ids if k in RULES_BY_ID and k in (reviews or {})]
        system = any(r.mode != 'files' for r in scope)
        stopped = False
        watch = single = None
        planned = [(estimates or {}).get(r.id) for r in scope]
        if scope and meter and not (len(scope) == 1 and system):
            targets = [root for r in scope for root in (reviews[r.id] or {}).get('roots', ())]
            if any(r.mode in ('cleanmgr', 'command') for r in scope):
                targets.append(self.env.get('SystemDrive', 'C:') + os.sep)
            watch = meter(targets, all_drives=any(r.mode == 'recycle_bin' for r in scope))
        outcome = []
        total_freed = 0
        # on record before anything goes (see OperationLog.begin): a PanXu killed half way still left a trace
        pending = self.oplog.begin('junk', '垃圾清理', items=[RULES_BY_ID[r].name for r in rule_ids if r in RULES_BY_ID]) \
            if self.oplog is not None else None

        def step(i, name, freed):
            if progress:
                progress(i, len(rule_ids), name, freed)
            if self.oplog is not None:
                self.oplog.progress(pending, freed=freed, done=i)
        try:
            for index, rule_id in enumerate(rule_ids):
                fsops.check_cancel(cancel)
                rule = RULES_BY_ID.get(rule_id)
                if rule is None:
                    continue
                step(index, rule.name, total_freed)
                row = {'id': rule.id, 'name': rule.name, 'freed': 0, 'files': 0, 'failed': 0, 'in_use': 0,
                       'skipped': '', 'failures': [], 'held': []}
                outcome.append(row)
                # A long cleanup gives new processes time to start between rules.
                running = self.processes() if rule.processes else set()
                blocking = [p for p in rule.processes if p.lower() in running]
                if reviews is not None:
                    review = reviews.get(rule_id) or {}
                else:
                    with self._lock:
                        last = self.last_scan.get(rule_id)
                    review = last.review if last else None
                needs_review = (rule.finder or rule.mode == 'recycle_bin' or rule.id == 'delivery_opt'
                                or any(t.layout for t in rule.targets))
                if (reviews is not None and rule_id not in reviews) or (needs_review and not review) or (
                        rule.mode == 'files' and review is not None and (
                            not isinstance(review, FileReview) or not review.get('roots'))):
                    row['skipped'] = '缺少有效的扫描范围，请重新扫描并确认'
                    row['rescan'] = True
                elif blocking:
                    row['skipped'] = '请先关闭 ' + rule.name
                elif rule.admin and not self.admin:
                    row['skipped'] = '需要管理员权限'
                else:
                    base = total_freed
                    try:
                        measured = self._clean_rule(rule, row, cancel, lambda freed: step(index, rule.name, base + freed),
                                                    review, meter, (estimates or {}).get(rule_id))
                        if measured and len(scope) == 1:
                            single = measured
                    except fsops.Cancelled:
                        row['partial_reason'] = '已停止，未处理的文件已保留，请重新扫描'
                        raise
                    except CleanupCommandError as exc:
                        row.update(error=str(exc), error_code=exc.code, advice=exc.advice)
                    except Exception as exc:  # noqa: BLE001 - report per rule, keep going
                        row['error'] = str(exc) or '清理工具执行失败'
                if row.get('error'):
                    # A failed command is not a failed *file*, nor a rule skipped before execution.
                    row['rescan'] = True
                    row['failures'].append({'rule': rule.id, 'title': rule.name, 'reason': row['error'],
                                            'error_code': row.get('error_code', '')})
                if row.get('held') or row.get('failed') or row.get('partial_admin'):
                    row['partial_reason'] = ('系统目录需管理员权限' if row.get('partial_admin')
                                             else '部分文件或程序缓存已保留，请重新扫描')
                if row.get('outside_review'):
                    note = f"已保留 {row['outside_review']} 个扫描后新增或变化的文件，请重新扫描"
                    row['partial_reason'] = '。'.join(filter(None, (row.get('partial_reason'), note)))
                total_freed += row['freed']
        except fsops.Cancelled:
            stopped = True
            if not keep_partial:
                raise
        finally:
            stopped = stopped or (cancel is not None and cancel.is_set())
            readings = {}
            if single:
                readings['space_change'] = single
            elif watch and any(not r['skipped'] and not r.get('error') for r in outcome):
                readings['space_change'] = watch.finish(planned, system=system)
            # log even when cancelled: whatever was deleted must be on record
            if self.oplog is not None and outcome:
                failures = [f for r in outcome for f in r['failures']]
                self.oplog.add('junk', '垃圾清理' + ('（已停止）' if stopped else ''),
                               freed=sum(r['freed'] for r in outcome),
                               items=[{'id': r['id'], 'name': r['name'], 'freed': r['freed'], 'files': r['files'],
                                       'failed': r['failed'], 'skipped': r['skipped'], 'in_use': r.get('in_use', 0),
                                       **{k: r[k] for k in ('error', 'error_code', 'advice', 'restart_required', 'unmeasured') if r.get(k)},
                                       'held': [h['app'] for h in r.get('held', [])],
                                       'partial_reason': r.get('partial_reason', ''), 'outside_review': r.get('outside_review', 0),
                                       **({'recycle': r['recycle']} if 'recycle' in r else {})} for r in outcome],
                               failures=failures, details={'mode': 'permanent', 'cancelled': stopped, **readings}, replaces=pending)
            elif self.oplog is not None:
                self.oplog.drop(pending)
            with self._lock:
                for rule_id in rule_ids:
                    self.last_scan.pop(rule_id, None)
        return {'rules': outcome, 'freed': sum(r['freed'] for r in outcome), 'cancelled': stopped, **readings}

    def _clean_rule(self, rule: Rule, row: dict, cancel, progress, review, meter, estimate):
        def system_result(watch):
            # Use the same volume identities and readings for command totals and
            # the details panel. A lost or swapped drive invalidates the total.
            change = watch.finish([estimate], system=True) if watch else None
            if not change or change['delta'] is None:
                row['unmeasured'] = True
            else:
                row['freed'] = max(0, change['delta'])
            return change

        if self._command_excluded(rule):
            row['skipped'] = '与排除目录重叠，未运行系统清理工具'
            return
        if rule.mode == 'recycle_bin':
            current = winapi.recycle_bin_info(None)
            if current is None:
                row['skipped'] = '无法核对回收站，已保留。请重新扫描'
                row['rescan'] = True
                return
            if not review or list(current) != review.get('bin'):
                row['skipped'] = '回收站的大小或项目数已变化，请重新扫描并确认'
                row['rescan'] = True
                return
            if current == (0, 0):
                return
            watch = meter([], all_drives=True) if meter else None
            fsops.check_cancel(cancel)
            if winapi.empty_recycle_bin(None):
                change = system_result(watch)
                remaining = winapi.recycle_bin_info(None)
                changes = {r['drive']: r['delta'] for r in (change or {}).get('drives', []) if r['delta'] is not None}
                row['recycle'] = {'estimate': current[0], 'items': current[1], 'remaining': remaining,
                                  'free_delta': changes, 'measured': not row.get('unmeasured')}
                if remaining is None:
                    row['partial_reason'] = '已执行清空，但无法确认结果，请重新扫描'
                elif remaining != (0, 0):
                    row['partial_reason'] = f'回收站中仍有 {remaining[1]} 项，请重新扫描'
                else:
                    row['files'] = current[1]
                return change
            else:
                row['error'] = '回收站未能清空'
            return
        if rule.mode in ('cleanmgr', 'command'):
            if rule.id == 'delivery_opt':
                current = self._scan_rule(rule, cancel).review.get('delivery')
                if not current or not review or current != review.get('delivery'):
                    row['skipped'] = '传递优化缓存已变化或无法完整核对，请重新扫描'
                    row['rescan'] = True
                    return
                fsops.check_cancel(cancel)
            watch = meter([self.env.get('SystemDrive', 'C:') + os.sep]) if meter else None
            fsops.check_cancel(cancel)
            if rule.mode == 'cleanmgr':
                self._run_cleanmgr(rule)
            elif self._run_command(rule) == 3010:
                row['restart_required'] = True
            return system_result(watch)
        # The UI always supplies an explicit review. Internal direct callers
        # also take a fresh snapshot rather than using an unrestricted walk.
        if review is None:
            review = self._scan_rule(rule, cancel).review
        if not isinstance(review, FileReview):
            row.update(skipped='无法核对扫描时的文件，请重新扫描', rescan=True)
            return
        stats = fsops.DeleteStats()
        skip = self._skip()
        if review and review.get('omitted'):
            # An unscanned folder can reappear, or a busy file become idle before
            # confirmation. Omitted items stay out until a fresh scan includes them.
            omitted = frozenset(review['omitted'])
            excluded = skip

            def skip(path):
                return excluded(path) or _omission_key(path) in omitted

        entries = [e for e in rule_entries(rule, self.env) if not skip(e[1])]
        has_admin_only = any(t.admin and not self.admin for t in rule.targets)
        runnable = [e for e in entries if not (e[0].admin and not self.admin)]
        # The reviewed roots may come from a previous process (UAC handoff).
        # Resolve the live catalogue first. A review can only shrink its scope.
        if review is not None:
            roots = set(review.get('roots', ()))
            runnable = [e for e in runnable if paths.key(e[1]) in roots]
            if roots and not runnable:
                row['skipped'] = '扫描过的位置已变化或被排除，请重新扫描'
                row['rescan'] = True
                return
        if not runnable and has_admin_only:
            row['skipped'] = '需要管理员权限'
            return
        if has_admin_only:
            row['partial_admin'] = True
        # Locations found by structure have no program list to wait for: Windows is asked who has their files
        # open, and an app that is running keeps all of its caches (never half of them).
        busy_apps = self.running_apps(runnable, cancel) if rule.finder else {}
        if rule.finder:
            row['held'] = [{'app': app, 'by': names} for app, names in sorted(busy_apps.items())]
        try:
            for target, root, app in runnable:
                if app in busy_apps:
                    continue
                if target.single_file:
                    try:
                        st = os.lstat(fsops.long_path(root))
                        if fsops.st_is_link(st) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                            continue
                        if target.min_age_hours and time.time() - fsops.age_time(st) < target.min_age_hours * HOUR:
                            continue
                        size = fsops.file_size(root, st)
                    except OSError:
                        continue
                    fsops.check_cancel(cancel)
                    fsops.remove_file(root, stats, size, reviewed=review.allows)
                    continue
                fsops.delete_matching(root, target.accepts, min_age_seconds=target.min_age_hours * HOUR,
                                      recursive=target.recursive, skip_dirs=frozenset(target.skip_dirs),
                                      cancel=cancel, stats=stats, progress=lambda s: progress(s.bytes), skip=skip,
                                      prune=_workspace if target.guard_workspaces else None,
                                      check_busy=target.guard_workspaces, reviewed=review.allows,
                                      remove_empty_dirs=not target.layout,
                                      accept_path=target.accepts_path if target.layout or target.guard_workspaces else None)
                progress(stats.bytes)
        finally:  # partial results survive a cancel
            row.update(freed=stats.bytes, files=stats.files, failed=stats.failed, in_use=stats.in_use,
                       outside_review=stats.outside_review, failures=stats.failures)

    def _run_command(self, rule: Rule):
        sim = winapi.simulation()
        if sim is not None:
            sim.run_cleanup_command(rule.id)
            return
        argv = [paths.expand(a, self.env) if '%' in a else a for a in rule.command]
        if any(a is None for a in argv):
            raise RuntimeError('找不到系统命令')
        proc = winapi.run_hidden(argv, timeout=4 * 3600)  # DISM can take very long; never kill it early
        if proc.returncode == 3010:
            return 3010  # success, restart required to finish
        if proc.returncode != 0:
            lines = [ln.strip() for ln in winapi.decode_console(proc.stdout + proc.stderr).splitlines() if ln.strip()]
            meaningful = [ln for ln in lines if 'dism.log' not in ln.lower() and 'the dism log file' not in ln.lower()]
            msg = (meaningful[-1] if meaningful else lines[-1] if lines else f'返回代码 {proc.returncode}')
            raise CleanupCommandError(rule.id, proc.returncode, msg[:200])

    def _run_cleanmgr(self, rule: Rule, slot: int = 6547):
        """Run Disk Cleanup unattended for the given handlers only.

        Uses the documented /sagerun mechanism: mark each handler with
        StateFlagsNNNN=2, run cleanmgr, then remove the marks again.
        """
        sim = winapi.simulation()
        if sim is not None:
            sim.run_cleanup_command(rule.id)
            return
        import winreg  # Windows only
        base = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches'
        value = f'StateFlags{slot:04d}'
        access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY

        def clear_slot():
            # remove our marker from *every* handler, so a stale mark left by an earlier
            # run or another tool can never make cleanmgr empty the Recycle Bin etc.
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as root:
                    i = 0
                    while True:
                        try:
                            name = winreg.EnumKey(root, i)
                        except OSError:
                            break
                        i += 1
                        try:
                            with winreg.OpenKey(root, name, 0, access) as key:
                                winreg.DeleteValue(key, value)
                        except OSError:
                            pass
            except OSError:
                pass

        clear_slot()
        marked = []
        try:
            for handler in rule.handlers:
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base + '\\' + handler, 0, access) as key:
                        winreg.SetValueEx(key, value, 0, winreg.REG_DWORD, 2)
                        marked.append(handler)
                except FileNotFoundError:
                    continue
            if not marked:
                raise RuntimeError('此系统上没有对应的磁盘清理组件')
            exe = paths.expand('%SystemRoot%\\System32\\cleanmgr.exe', self.env)
            winapi.run_hidden([exe, f'/sagerun:{slot}'], timeout=4 * 3600)
        finally:
            clear_slot()


def known_rule_paths(env: dict, include_finders: bool = True) -> list[tuple[str, Rule]]:
    """Expanded (template) target paths for annotating the space view."""
    out = []
    for rule in RULES:
        for target in rule.targets:
            expanded = paths.expand(target.path, env)
            if target.layout:
                out.extend((p, rule) for p in resolve_target(target, env))
                continue
            if expanded and (target.pattern == '*' or target.single_file):
                out.append((expanded, rule))
        if include_finders and rule.finder:
            # found locations are real paths already (no wildcard left in them)
            out.extend((root, rule) for _, root, _ in rule_entries(rule, env))
    return out


def validate_catalogue(env: dict) -> list[str]:
    """Static safety checks for the rule catalogue (used by tests)."""
    problems = []
    bases = [env[k] for k in ('TEMP', 'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'SystemRoot', 'ProgramData',
                              'SystemDrive', 'LOCALLOW') if k in env]
    for rule in RULES:
        for target in rule.targets:
            expanded = paths.expand(target.path, env)
            if expanded is None:
                problems.append(f'{rule.id}: unknown variable in {target.path}')
                continue
            depth = len([p for p in ntpath.splitdrive(expanded)[1].split('\\') if p])
            if paths.is_drive_root(expanded) or depth < 1:
                problems.append(f'{rule.id}: target too shallow: {expanded}')
            if not any(paths.is_within(expanded, b) for b in bases):
                problems.append(f'{rule.id}: target outside known bases: {expanded}')
            for k in ('USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'SystemRoot', 'ProgramData'):
                if k in env and paths.key(expanded) == paths.key(env[k]):
                    problems.append(f'{rule.id}: target is a base folder itself: {expanded}')
    return problems
