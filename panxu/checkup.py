"""一键体检 and the cleanup plan (清理方案).

The check-up runs the existing tools one after another — junk rules, a scan of
the local fixed drives, 「我的文件」, duplicates and (when a model is configured) the
AI — and turns everything into one plan of three groups:

* ``safe``   放心清理: rule-covered caches that are on by default, and folders the
             model is sure about inside application data. Pre-selected.
* ``review`` 建议你看看: everything else that could be removed. Never pre-selected;
             personal files always land here.
* ``info``   仅供了解: big things that can't (or shouldn't) be deleted from here,
             with what to do instead (hiberfil.sys, WSL disks, Steam games...).

The program decides what goes into the plan and what each action does; the
model only adds verdicts and explanations, and its verdicts never widen what
is allowed (every path still goes through ``ProtectionPolicy``).
"""
from __future__ import annotations

import collections
import glob
import hashlib
import json
import ntpath
import os
import re
import stat
import time
import uuid

from . import APP_NAME, devcache, file_review, folder_review, fsops, itemfacts, paths, space_protection, winapi
from .analyst import DUP_BATCH, newer_sibling
from .duplicates import (AI_RANK, IN_USE, PLACE_RANK, DuplicateBacklog, find_duplicates, must_stay, place_label, removal_score,
                         verify_group)
from .live_scan import LiveScan
from .insights import KIND_SCORE, Insights, content_question, file_score, is_copy_name, managed_dir, with_ai
from .junk import RULES_BY_ID, resolve_target, rule_entries
from .review_budget import ReviewBudget, request_limit
from .scanner import (FLAG_CLOUD, FLAG_CONTENT_DAT, FLAG_DENIED, FLAG_EXCLUDED, FLAG_LINKS, FLAG_OTHER_DATA,
                      FLAG_PROGRAM, SpaceScan)
from .settings import DEFAULTS, merge_settings

GROUPS = {'safe': '放心清理', 'review': '建议你看看', 'info': '仅供了解'}
ACTIONS = {'delete': '永久删除', 'recycle': '移到回收站', 'disable': '禁用开机启动', 'service': '改为手动启动',
           'uninstall': '运行它自己的卸载程序', 'none': '不需要操作'}
SOURCES = {'rule': '规则', 'ai': 'AI', 'insight': '我的文件', 'dup': '重复文件', 'heuristic': '盘序判断',
           'knowledge': '说明'}

STAGES = [('junk', '扫描垃圾文件'), ('space', '分析本机磁盘空间'), ('insights', '整理我的文件'),
          ('dups', '查找重复文件'), ('apps', '检查应用与服务'), ('ai', 'AI 复核'), ('plan', '生成清理方案')]
# the switch an AI scope needs: without it there is nothing for that scope to look at
AI_SCOPE_PARENT = {'space': 'space_scan', 'duplicates': 'duplicates', 'apps': 'apps_services', 'services': 'apps_services'}

# 勾选门槛 (0-10): eligible items whose 建议清理度 reaches it are pre-ticked. 稳妥 8, 适中 7, 积极 5.
DEFAULT_THRESHOLD = DEFAULTS['checkup']['auto_threshold']
MIN_AI_CONFIDENCE = 0.7      # below this a 「可清理」 verdict is never pre-ticked, whatever the threshold
ACTIVE_DAYS = 7             # folders changed more recently are left for the user
# rules never pre-ticked: no undo (Recycle Bin, rollback to the old Windows), very slow (DISM), or
# possibly holding the user's own builds (mvn install puts them in the local repository)
NEVER_AUTO_RULES = {'recycle_bin', 'windows_old', 'component_store', 'maven', 'dism_logs', 'crash_dumps', 'cargo',
                    'wer', 'cbs_logs', 'delivery_opt', 'upgrade_leftovers', 'gradle', 'browser_downloads'}
# names inside a folder that suggest something worth keeping although nobody "made" it: game saves,
# profiles, backups. A folder containing one is never pre-ticked.
VALUABLE_DIRS = {'save', 'saves', 'savegames', 'savedgames', 'saved games', 'savedata', 'save data', '存档',
                 'profile', 'profiles', 'user data', 'userdata', 'backup', 'backups', '备份', 'license', 'licenses',
                 'user', 'history', 'local history', 'local storage', 'indexeddb', 'databases', 'vault', 'vaults',
                 'drafts', '草稿', 'projects', '工程'}
LEFTOVER_MIN = 10 * 1024 * 1024
OLD_VERSION_MIN = 20 * 1024 * 1024
RESIDUE_CATEGORIES = {'软件残留', '旧版本数据'}
YEAR = 365 * 86400
INFO_MIN = 1024 ** 3
PERSONAL_PER_KIND = 80
# your files smaller than this stay on 我的文件: in a cleanup plan they free nothing and only add a risk
PLAN_MIN_FILE = 1024 * 1024
DUPS_FOR_AI = 36   # at most three requests for new groups, cache hits do not count
# 「需要你确认」: the model cannot tell, so its confidence in saying so is no reason to clean (5 points, held)
AI_REVIEW_SCORE = 50
# every copy of a duplicates group chosen: that is deleting the file itself, not a spare copy (2 points)
ALL_COPIES_SCORE = 15
DUP_FILE_LIMIT = 400_000
DUP_HASH_LIMIT = 16 * 1024 ** 3  # bound full-content reads of whole disks; a chosen folder is searched completely
# the same bounds for every whole-disk duplicate search (首页 and the tool page): files listed, bytes read, seconds
DUP_BOUNDS = {'max_files': DUP_FILE_LIMIT, 'max_hash_bytes': DUP_HASH_LIMIT, 'max_reference_bytes': 256 * 1024 ** 2,
              'max_hash_seconds': 180, 'max_reference_seconds': 30}
# a program that has not run for this long and takes this much room is worth a look without the model
APP_IDLE_DAYS = 365
APP_IDLE_MIN = 200 * 1024 ** 2

# big things worth explaining, in the order they are shown
UPDATE_DOWNLOAD = '%SystemRoot%\\SoftwareDistribution\\Download'
INFO_TARGETS = [
    UPDATE_DOWNLOAD, '%SystemRoot%\\Installer', '%SystemRoot%\\System32\\DriverStore',
    '%SystemDrive%\\Recovery', '%SystemDrive%\\$WinREAgent', '%ProgramData%\\Package Cache',
    '%SystemDrive%\\hiberfil.sys', '%SystemDrive%\\pagefile.sys', '%SystemDrive%\\System Volume Information',
    '%SystemRoot%\\WinSxS', '%LOCALAPPDATA%\\Docker', '%LOCALAPPDATA%\\wsl',
    '%LOCALAPPDATA%\\Packages\\CanonicalGroupLimited.*', '%ProgramFiles(x86)%\\Steam\\steamapps',
    '%USERPROFILE%\\Documents\\WeChat Files', '%USERPROFILE%\\Documents\\xwechat_files',
    '%USERPROFILE%\\Documents\\WXWork', '%USERPROFILE%\\Documents\\Tencent Files',
    '%APPDATA%\\LarkShell', '%APPDATA%\\DingTalk', '%LOCALAPPDATA%\\JianyingPro',
    '%APPDATA%\\Apple Computer\\MobileSync\\Backup', '%USERPROFILE%\\Apple\\MobileSync\\Backup',
    '%LOCALAPPDATA%\\pnpm\\store', '%USERPROFILE%\\.ollama\\models', '%USERPROFILE%\\.lmstudio\\models',
    '%USERPROFILE%\\.cache\\huggingface', '%USERPROFILE%\\VirtualBox VMs',
    '%USERPROFILE%\\Documents\\Virtual Machines',
]


_REVEAL = {'kind': 'reveal', 'label': '打开文件夹'}
# what the user can do about each 仅供了解 item (kind: hibernate / settings / page / copy / reveal)
INFO_ACTIONS = {
    'hiberfil.sys': [{'kind': 'hibernate', 'label': '关闭休眠，删除这个文件'}],
    'pagefile.sys': [{'kind': 'settings', 'arg': 'virtual_memory', 'label': '打开虚拟内存设置'}],
    'system volume information': [{'kind': 'settings', 'arg': 'system_protection', 'label': '打开系统保护（管理还原点）'}],
    'winsxs': [{'kind': 'page', 'arg': 'junk', 'label': '去垃圾清理做「组件存储清理」'}],
    'docker': [{'kind': 'copy', 'arg': 'docker system prune', 'label': '复制清理命令'}, _REVEAL],
    'steamapps': [{'kind': 'page', 'arg': 'apps', 'label': '在「应用」里卸载不玩的游戏'}, _REVEAL],
    'store': [{'kind': 'copy', 'arg': 'pnpm store prune', 'label': '复制清理命令'}, _REVEAL],
    'models': [{'kind': 'copy', 'arg': 'ollama list', 'label': '复制查看命令'}, _REVEAL],
}


def info_actions(path: str) -> list[dict]:
    name = os.path.basename(path.rstrip('\\/')).lower()
    k = paths.key(path)
    if k.endswith(r'\softwaredistribution\download'):
        return [{'kind': 'settings', 'arg': 'storage', 'label': '打开 Windows 存储设置'}]
    if k.endswith(r'\system32\driverstore') or name in ('recovery', '$winreagent'):
        return []
    if name in ('installer', 'package cache'):
        return [{'kind': 'page', 'arg': 'apps', 'label': '查看已安装的应用'}]
    if name == 'models' and 'ollama' not in k:
        return [_REVEAL] if os.path.isdir(path) else []
    if name == 'store' and 'pnpm' not in k:
        return [_REVEAL] if os.path.isdir(path) else []
    return INFO_ACTIONS.get(name, [_REVEAL] if os.path.isdir(path) else [])


def personal_roots(env: dict, settings: dict) -> list[str]:
    out = []
    for name in ('desktop', 'documents', 'downloads', 'pictures', 'videos', 'music'):
        try:
            p = winapi.known_folder(name)
        except OSError:
            continue
        if p and os.path.isdir(p) and p not in out:
            out.append(p)
    for p in settings.get('extra_personal_paths') or []:
        if isinstance(p, str) and os.path.isdir(p) and p not in out:
            out.append(p)
    return out


# profiles Windows or local sandboxes keep for themselves; nobody's personal files
SYSTEM_PROFILES = paths.SYSTEM_PROFILES
ACCOUNT_FOLDERS = ('Desktop', 'Documents', 'Downloads', 'Pictures', 'Videos', 'Music')


def other_account_roots(env: dict) -> list[str]:
    """The profile folders of the other accounts on this PC (next to the current user's), for an administrator
    who asked to look through them. Only listed here; reading them still needs the rights to."""
    home = env.get('USERPROFILE')
    if not home:
        return []
    users = os.path.dirname(home.rstrip('\\/'))
    mine = {paths.key(p) for p in (home, env.get('PUBLIC')) if p}
    out = []
    try:
        with os.scandir(fsops.long_path(users)) as entries:
            for e in entries:
                path = os.path.join(users, e.name)
                if paths.is_system_profile(e.name) or e.name.startswith('.') or paths.key(path) in mine:
                    continue
                if fsops.is_link(e) or not e.is_dir(follow_symlinks=False):
                    continue
                out.append(path)
    except OSError:
        return []
    return sorted(out, key=paths.key)


def account_containers(accounts: list[str]) -> list[str]:
    """An account's folder and its Desktop, Documents...: places that hold loose files, never 「a program's folder」."""
    return [p for a in accounts for p in [a] + [os.path.join(a, n) for n in ACCOUNT_FOLDERS]]


def selected_drives(drives: list[dict], options: dict) -> list[dict]:
    """Select fixed disks by default. An explicit list can select only enumerated drives."""
    chosen = options.get('selected_drives')
    if chosen is None:
        return [d for d in drives if d.get('fixed') is True]
    if not isinstance(chosen, list):
        return []
    keys = {paths.key(p) for p in chosen if isinstance(p, str) and p}
    return [d for d in drives if paths.key(d['root']) in keys]


def insights_roots(env: dict, settings: dict, drives: list[dict], *,
                   whole_drives: list[str] | None = None, accounts: list[str] | tuple = ()) -> list[str]:
    """Broad personal-file scope, using only an explicitly supplied drive list.

    Visit the familiar/picked folders first, then their wider containers. Only
    fixed local disks are added automatically; redirected shell folders and
    explicit extra folders remain usable on other kinds of storage even
    when their containing disks weren't selected for a whole-disk scan.
    """
    candidates = personal_roots(env, settings)
    candidates.extend(env.get(name) for name in ('USERPROFILE', 'PUBLIC'))
    candidates.extend(accounts)   # other accounts' folders (other_account_roots), only when asked for
    if whole_drives is not None:
        candidates.extend(whole_drives)
    else:
        system = env.get('SystemDrive')
        if system:
            candidates.append(paths.native(system + ('' if system.endswith(('\\', '/')) else '\\')))
        candidates.extend(d.get('root') for d in drives if d.get('fixed') is True
                          and isinstance(d.get('root'), str)
                          and not ntpath.splitdrive(d['root'])[0].startswith('\\\\'))
    out, seen = [], set()
    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate:
            continue
        key = paths.key(candidate)
        if key not in seen and os.path.isdir(candidate):
            out.append(candidate)
            seen.add(key)
    return out


def space_roots(env: dict, settings: dict, drives: list[dict], *,
                whole_drives: list[str] | None = None) -> list[str]:
    """Fixed disks plus explicitly known/added personal locations, with overlaps removed."""
    out = []
    for p in sorted(insights_roots(env, settings, drives, whole_drives=whole_drives), key=len):
        if not any(paths.is_within(p, old) for old in out):
            out.append(p)
    return out


def ordered_roots(env: dict, settings: dict, chosen: list[str]) -> list[str]:
    """``chosen`` with the user's own folders inside them put first, in the check-up's order: within a bound on
    files or reads they are searched before the rest of a disk. The walkers visit an overlap only once."""
    own = personal_roots(env, settings) + [env.get('USERPROFILE'), env.get('PUBLIC')]
    inside = [p for p in own if isinstance(p, str) and p and any(paths.is_within(p, c) for c in chosen)]
    out, seen = [], set()
    for p in inside + list(chosen):
        k = paths.key(p)
        if k not in seen and os.path.isdir(p):
            out.append(p)
            seen.add(k)
    return out


def space_skip(env: dict, policy, app_dirs=()):
    """True for private omissions, a Boundary for public rules, False for visible locations."""
    personal = [p for p in (env.get('USERPROFILE'), env.get('PUBLIC')) if p] + personal_roots(env, {})
    personal_keys = {paths.key(p) for p in personal}
    excluded = {paths.key(p) for p in list(policy.excluded) + list(app_dirs)}
    allowed = {paths.key(p) for p in policy.allowed_roots}
    native_drives = not policy.drive_roots
    protected = space_protection.matcher(env, policy.drive_roots)

    def skip(path):
        k = paths.key(path)
        if allowed and not paths.key_within_any(k, allowed):
            return True
        if paths.key_within_any(k, excluded):
            return True
        if native_drives and k[1:3] == ':\\':
            under_users = k.startswith('users\\', 3)
        else:
            _, parts = policy._split_root(path)
            under_users = len(parts) > 1 and parts[0].lower() == 'users'
        if not under_users:
            under_users = any(k.startswith(p + '\\') for p in policy.users_dirs)
        if under_users and not any(k == p or k.startswith(p + '\\') or p.startswith(k + '\\')
                                   for p in personal_keys):
            return True
        return protected(k)
    return skip


def system_skip(env: dict, policy, roots: list[str] | None = None, accounts: list[str] | tuple = ()):
    """Paths the personal-file tools skip: system folders, app data, user exclusions, and
    folders programs manage themselves (caches, node_modules, chat storage...) below the chosen roots.

    ``accounts``: other accounts' folders to look through as well (other_account_roots); without them every
    account but the current one is skipped. Their AppData is skipped like the user's own."""
    bases = [env.get(k) for k in ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'LOCALAPPDATA',
                                  'APPDATA', 'LOCALLOW')]
    home = env.get('USERPROFILE')
    if home:
        bases.append(ntpath.join(home, 'AppData'))
    excluded = {paths.key(p) for p in policy.excluded}
    bases = {paths.key(b) for b in bases if b} | {paths.key(b) for b in policy.subtrees} | excluded
    managed = {paths.key(p) for _, p in devcache.managed(env)}
    managed.update(paths.key(p) for rule in RULES_BY_ID.values() for target in rule.targets if target.layout
                   for p in resolve_target(target, env))
    bases.update(managed)
    # Shell folders can be redirected into another drive's Users tree. Trust
    # their confirmed locations and the ancestors needed to reach them, while
    # keeping sibling accounts outside the scan. Broad drive roots are not a
    # statement of profile ownership, and must never join this list.
    personal = [p for p in (home, env.get('PUBLIC')) if p] + personal_roots(env, {}) + list(accounts)
    user_parents = set(policy.users_dirs)
    # Unlike deletion, scanning may enter a container that holds protected
    # children. Block only the forbidden subtree itself, never its ancestors.
    system_trees = paths._ROOT_SYSTEM_SUBTREES | {'program files', 'program files (x86)', 'programdata',
                                                'config.msi', 'msocache', 'documents and settings'}
    chosen = {paths.key(r) for r in roots or []}
    builds = {}

    def build(path):
        kind = devcache.build_kind(path)
        if kind:
            builds[paths.key(path)] = kind
        return bool(kind)

    def skip(path, *, project_folder=False):
        if policy.allowed_roots and not any(paths.is_within(path, root) for root in policy.allowed_roots):
            return True
        if paths.within_any(path, bases):
            return True
        drive, parts = policy._split_root(path)
        parts = [p.lower().rstrip('. ') for p in parts]
        if parts:
            top = parts[0]
            if 'appdata' in parts or paths.managed_drive_folder(drive, top):
                return True
            # Skip account hives and their transaction logs before duplicate hashing.
            if parts[-1].startswith(paths.PROFILE_REGISTRY_PREFIXES) and policy._profile_reason(path):
                return True
            if top in system_trees or (len(parts) == 1 and top in paths._ROOT_SYSTEM_NAMES - {'users'}):
                return True
            if top == 'users' and len(parts) > 1 \
                    and not any(paths.is_within(path, p) or paths.is_within(p, path) for p in personal):
                return True
        key = paths.key(path)
        if any(paths.is_within(path, parent) and key != parent for parent in user_parents) \
                and not any(paths.is_within(path, p) or paths.is_within(p, path) for p in personal):
            return True
        name = ntpath.basename(key)
        if devcache.build_candidate(name) and build(path):
            return True
        if key not in chosen and managed_dir(name) and not (project_folder and name in ('.github', '.vscode')):
            return True
        # An explicit subfolder can start below the normal pruning point.
        # Only inspect ancestors of chosen roots, never every file in a drive.
        if key in chosen:
            parent = os.path.dirname(os.path.abspath(path))
            while parent and parent != os.path.dirname(parent):
                if policy.allowed_roots and not any(paths.is_within(parent, p) for p in policy.allowed_roots):
                    break
                if devcache.build_candidate(ntpath.basename(parent).lower()) and (
                        fsops.has_reparse_ancestor(parent) or build(parent)):
                    return True
                parent = os.path.dirname(parent)
        return False
    def explain_exclusion(path):
        # Classify a boundary already skipped. Do not open it, reveal a protected
        # path, or modify which locations are allowed to participate in a search.
        key = paths.key(path)
        name = ntpath.basename(key)
        if paths.key_within_any(key, excluded):
            return 'excluded_path'
        if key in builds:
            return 'managed_path'
        if name.startswith('.'):
            return 'dot_path'
        if paths.key_within_any(key, managed) or managed_dir(name):
            return 'managed_path'
        return 'protected_path'

    def reference_config(path):
        # This only admits a directory name for *listing* by an explicit reference
        # review. The walker separately allowlists individual config filenames.
        return (ntpath.basename(path).lower() in ('.github', '.vscode')
                and not skip(path, project_folder=True) and not fsops.has_reparse_ancestor(path)
                and policy.reason(path) is None)

    skip.reference_config = reference_config
    skip.explain_exclusion = explain_exclusion
    skip.managed_builds = builds
    return skip


def apply_copy_policy(file: dict, stats: dict, policy):
    """Explain a location that cannot even be offered for supplemental review."""
    file['blocked'] = policy.reason(file['path'])
    file.pop('ref_boundary', None)
    if not file.get('ref_key'):
        return
    if file.get('account'):
        file['ref_boundary'] = 'other_account'
    elif file['blocked']:
        file['ref_boundary'] = 'excluded_path' if policy.is_excluded(file['path']) else 'protected_copy'
    elif stats.get('roots') and not any(paths.is_within(file['place_root'], r) for r in stats['roots']):
        file['ref_boundary'] = 'outside_scope'


def _ident(prefix: str, text: str) -> str:
    return prefix + ':' + hashlib.md5(text.lower().encode('utf-8')).hexdigest()[:12]


def _ago(ts: float, now: float) -> str:
    days = (now - ts) / 86400
    return f'{days / 365:.0f} 年' if days >= 365 else f'{int(days)} 天'


def _size_text(n: int) -> str:
    return f'{n / 1024 ** 3:.1f} GB' if n >= 1024 ** 3 else f'{max(1, round(n / 1024 ** 2))} MB'


def valuable_inside(node, depth: int = 4) -> str | None:
    """Name of a sub-folder that looks like saves, a profile or a backup (scan nodes only, no disk access)."""
    stack = [(c, 1) for c in node.children or ()]
    while stack:
        n, d = stack.pop()
        low = n.name.lower()
        if low in VALUABLE_DIRS or low.startswith('savegame'):
            return n.name
        if d < depth:
            stack.extend((c, d + 1) for c in n.children or ())
    return None


def _managed_count(groups):
    return sum(all(f.get('place') for f in g['files']) for g in groups)


def _tool_only(group, managed):
    """Only local evidence decides which sets need the dedicated comparison tool."""
    files = group['files']
    return ((managed > 40 and all(f.get('place') for f in files))
            or all(f.get('place') == 'program' or (f.get('refs') or {}).get('count') for f in files))


def cache_like(name: str) -> bool:
    low = name.lower()
    return bool(re.search(r'(^|[^a-z])(caches?|temp|tmp|logs?|crash(?:es)?|dumps?|shaders?|thumbnails?)($|[^a-z])', low)
                or low.endswith(('cache', 'caches')))


def _cache_layout(path: str, node) -> bool:
    """Accept a cache itself or an app directory containing only cache directories."""
    name = os.path.basename(path.rstrip('\\/'))
    if not node or not node.files or name.lower() in VALUABLE_DIRS or name.lower().startswith('savegame'):
        return False
    if cache_like(name):
        return True
    children = node.children or ()
    return (bool(children) and all(cache_like(c.name) for c in children)
            and node.files == sum(c.files for c in children))


def _cache_review(node) -> list:
    """Local metadata only. Keep this JSON-safe across an elevation handoff."""
    return [node.files, node.dirs, node.size, node.logical_size, node.mtime, node.changed, node.flags]


def _idea_index(path, node, env) -> bool:
    """Only the exact index under the local versioned caches folder, never the IDE system directory."""
    base = env.get('LOCALAPPDATA')
    version, leaf = ntpath.split(path)
    vendor, product = ntpath.split(version)
    return bool(base and node.files == 1 and not node.dirs and leaf.lower() == 'caches'
                and paths.key(vendor) == paths.key(ntpath.join(base, 'JetBrains'))
                and re.fullmatch(r'intellijidea20[0-9]{2}\.[1-3]', product.lower()))


def cache_changes(backend, reviews: dict, cancel) -> dict:
    """Check selected, previously eligible directories again, without reading file contents."""
    if not reviews:
        return {}
    policy = backend.policy()
    blocked = {p: reason for p in reviews if (reason := policy.reason(p))}
    targets = [p for p in reviews if p not in blocked]
    if not targets:
        return blocked
    scan = SpaceScan(targets, threads=2, skip=space_skip(backend.env, policy, backend.app_dirs)).run(cancel)
    for p in targets:
        node = scan.find(p)
        if (not node or _cache_review(node) != reviews[p] or node.flags & ~FLAG_CONTENT_DAT
                or node.flags & FLAG_CONTENT_DAT and not _idea_index(p, node, backend.env) or not _cache_layout(p, node)
                or valuable_inside(node) or policy.reason(p)):
            blocked[p] = '目录已变化或无法完整核对，已保留整个目录。请重新扫描后确认'
    return blocked


def points(score) -> int | None:
    """建议清理度 as shown: 0-10, rounded half up (scores are kept 0-100 for sorting)."""
    return None if score is None else int(score / 10 + 0.5)


def decision_note(item: dict, threshold: int) -> list[str]:
    """Why an item was (not) ticked automatically -- the last line of its 评分依据."""
    if item['action'] == 'none':
        return []
    if item['blocked']:
        return ['没有勾选：' + item['blocked']]
    pts = points(item['score'])
    if item['selected']:
        return [f'自动勾选：{item.get("auto_reason") or "可以清理"}，{pts} 分达到勾选门槛（{threshold} 分）']
    if item.get('released'):
        return ['没有自动勾选：程序已解除占用，请核对本项后自行勾选']
    if item.get('personal'):
        return ['没有自动勾选：你的文件只由你决定']
    if item.get('eligible'):
        return [f'没有自动勾选：{pts} 分，低于勾选门槛（{threshold} 分）']
    return ['没有自动勾选：' + (item.get('hold_reason') or '留给你决定')]


def rule_assessment(row: dict) -> dict:
    """One evidence-based assessment for the home plan and the junk tool page."""
    rule = RULES_BY_ID[row['id']]
    hold = None
    if rule.id in ('recycle_bin', 'windows_old'):
        score, hold = 55, '删除后无法恢复，请你决定'
        basis = ['删除会失去回收站还原或系统回退的机会']
    elif rule.id == 'maven':
        score, hold = 30, '本地仓库可能含有你自己构建、无法重新下载的包'
        basis = [hold]
    elif rule.id == 'dism_logs':
        score, hold = 45, '旧日志可能用于排查系统维护故障，需要你确认'
        basis = ['只包含 7 天前已轮换的 DISM 日志，不包含当前日志', hold]
    elif rule.id in ('wer', 'cbs_logs'):
        score, hold = 45, rule.note
        basis = [rule.description, hold]
    elif rule.id == 'delivery_opt':
        score, hold = 55, rule.note
        basis = ['根据默认缓存目录估算，执行前会再次核对缓存清单', hold]
    elif rule.id == 'upgrade_leftovers':
        score, hold = 45, '请先完成系统升级，确认无需排查安装问题后再清理'
        basis = ['交给 Windows 磁盘清理处理安装文件和升级日志', hold]
    elif rule.id == 'component_store':
        score, hold = 60, '耗时较长，且无法预估释放空间，请你决定'
        basis = ['通过 Windows 自带工具清理已替代的组件']
    elif rule.finder:
        score = 80
        basis = ['按固定的目录结构和缓存文件格式识别出的 Chromium 界面缓存（不是凭文件夹名字），清理后会重新生成',
                 '只取缓存本身，登录状态、设置和本地数据不动；正在运行的程序会整个跳过']
    elif rule.id == 'browser_downloads':
        score, hold = 55, '自动化测试可能依赖已安装的浏览器，确认可重新安装后再清理'
        basis = [hold]
    elif rule.id == 'gradle':
        score, hold = 60, '离线构建可能依赖这些文件，确认能重新获取依赖后再清理'
        basis = [hold]
    elif rule.id in ('shader_cache', 'adobe_media_cache', 'unity_gi_cache', 'unreal_ddc'):
        score, basis = 60, ['可以重建，但重新编译、分析媒体或构建的成本较高']
    elif rule.id == 'crash_dumps':
        score, hold = 45, '崩溃快照可能是排查故障的唯一记录，确认无需诊断后再清理'
        basis = [hold]
    elif rule.id == 'cargo':
        score, hold = 55, '离线构建可能依赖本地源码与压缩包，确认可重新下载后再清理'
        basis = [hold]
    elif rule.group in ('browser', 'app') and rule.default:
        score, basis = 85, ['已知缓存位置，清理后会重新下载或生成，不是用户资料']
    elif not rule.default:
        score, basis = 70, ['已知可重建的缓存，再次用到时需要下载或生成']
    else:
        score, basis = 95, ['内置规则：符合保留期限的临时文件或可重建数据']
    size = row.get('size') or 0
    # Benefit and rebuild cost are separate from identity: large does not mean disposable.
    if size and rule.id not in NEVER_AUTO_RULES and rule.group in ('browser', 'app', 'dev'):
        if row.get('recent_bytes', 0) >= size / 2:
            score = max(40, score - 10)
            basis.append('至少一半占用来自最近 7 天新增或修改的文件，清理后可能很快重建')
        elif row.get('stale_bytes', 0) >= size * 0.8:
            score = min(90, score + 5)
            basis.append('至少八成占用已超过 90 天没有新增或修改，近期重建的可能性较低')
    if rule.id in NEVER_AUTO_RULES:
        hold = hold or '默认不自动勾选，请你决定'
    if row.get('unreadable'):
        if row.get('vanished') == row['unreadable'] and not row.get('error'):
            basis.append('部分内容在扫描时已不存在，本次跳过这些位置')
            hold = hold or '扫描期间内容有变化，请核对后决定'
        else:
            basis.append('部分位置无法读取，大小仅统计已检查的文件')
            hold = hold or '部分位置无法读取，请查看范围后自行决定'
    return {'score': score, 'basis': basis, 'eligible': hold is None,
            'auto_reason': '内置规则确认的可清理数据', 'hold_reason': hold}


class PlanBuilder:
    """Collects plan items; a path is offered at most once (first source wins)."""

    def __init__(self, policy, knowledge=None, now: float | None = None, threshold: int = DEFAULT_THRESHOLD):
        self.policy = policy
        self.knowledge = knowledge
        self.now = now or time.time()
        # Each source decides whether an item may be pre-ticked at all ('eligible': never personal
        # files, nothing without an undo, nothing held back by a guard) and its score; add() then
        # ticks eligible items whose score reaches the threshold (0-10).
        self.threshold = threshold
        self.items: list[dict] = []
        self._claimed_keys: set[str] = set()
        self._claimed_ancestors: set[str] = set()
        self._reserved_finders: set[str] = set()

    def _claim(self, paths_iter) -> None:
        for p in paths_iter:
            if not p:
                continue
            k = paths.key(p)
            if not k or k in self._claimed_keys:
                continue
            self._claimed_keys.add(k)
            up = paths.key(ntpath.dirname(k))
            while up and up != k and up not in self._claimed_ancestors:
                self._claimed_ancestors.add(up)
                k, up = up, paths.key(ntpath.dirname(up))

    def _taken(self, path: str) -> bool:
        return paths.within_any(path, self._claimed_keys) or paths.key(path) in self._claimed_ancestors

    def _unclaimed_nodes(self, scan, node):
        """Split around rule-covered children instead of losing an entire old-version cache."""
        if node is None:
            return
        stack = [node]
        while stack:
            n = stack.pop()
            path = scan.path_of(n)
            if paths.within_any(path, self._claimed_keys):
                continue
            if self._taken(path):
                stack.extend(n.children or ())
            else:
                yield n, path

    def add(self, item: dict) -> dict | None:
        base = {'id': '', 'group': 'review', 'category': '', 'title': '', 'size': 0, 'count': 0, 'what': '', 'advice': '', 'why': '',
                'effect': '', 'action': 'none', 'source': 'heuristic', 'confidence': None, 'selected': False,
                'paths': [], 'blocked': None, 'caution': None, 'ask': None, 'status': 'pending', 'ai': None,
                'score': None, 'basis': []}
        item = {**base, **item}
        if item['paths']:
            fresh = [p for p in item['paths'] if not self._taken(p)]
            if not fresh:
                return None
            item['paths'] = fresh
            reasons = [self.policy.reason(p) for p in fresh]
            blocked = next((r for r in reasons if r), None)
            if blocked:
                item['blocked'] = blocked
                item['selected'] = False
            item['caution'] = next((c for c in (self.policy.caution(p) for p in fresh) if c), None)
            self._claim(fresh)
        if item['group'] != 'info':
            item['eligible'] = bool(item.get('eligible')) and not item.get('personal')
            item['selected'] = (item['eligible'] and not item['blocked'] and item['score'] is not None
                                and points(item['score']) >= self.threshold)
            item['group'] = 'safe' if item['selected'] else 'review'
        item['basis'] = list(item['basis']) + decision_note(item, self.threshold)
        item['ask'] = item['ask'] or {'type': 'plan_item', 'id': item['id']}
        self.items.append(item)
        return item

    # -- sources ------------------------------------------------------------------
    def add_junk(self, rows: list[dict]):
        for row in rows:
            rule = RULES_BY_ID.get(row['id'])
            if rule is None:
                continue
            size = row.get('size')
            if not row.get('available') or (size is not None and size <= 0 and not row.get('count')):
                continue
            blocked = None
            if row.get('running'):
                blocked = '请先关闭 ' + '、'.join(row['running'])
            elif rule.admin and row.get('needs_admin'):
                blocked = '需要管理员权限'
            self.add({
                'id': 'rule:' + rule.id, 'kind': 'rule', 'rule': rule.id,
                'category': '垃圾文件', 'title': rule.name, 'size': size or 0,
                'logical_size': row.get('logical_size', size), 'count': row.get('count') or 0,
                'size_note': row.get('size_note', ''),
                'review': row.get('review', {}),
                'what': '', 'why': rule.description,
                'effect': rule.note or '', 'action': 'delete', 'source': 'rule',
                'confidence': 1.0 if rule.default else 0.7, 'blocked': blocked,
                'locations': row.get('locations', [])[:5], 'apps': row.get('apps', []), **rule_assessment(row)})
            # A rule may delete only old files or only one pattern inside these roots.
            # Never also offer their parent as an entire-folder AI/heuristic cleanup.
            self._claim(row.get('locations', []))
            if rule.finder and rule.id not in self._reserved_finders:
                self._reserved_finders.add(rule.id)
                self._claim(root for _, root, _ in rule_entries(rule, self.policy.env))

    def _folder_guards(self, path: str, node, owner: str | None, basis: list[str], *, old_version=False) -> str | None:
        """Reasons a folder must not be pre-ticked whatever the score (also added to the basis)."""
        if getattr(node, 'flags', 0) & (FLAG_DENIED | FLAG_LINKS | FLAG_CLOUD | FLAG_EXCLUDED):
            basis.append('目录没有完整检查：包含无权访问、排除、链接或云端内容，不能凭部分结果清理整个目录')
            return '目录没有完整检查'
        mtime = max(getattr(node, 'changed', 0), getattr(node, 'mtime', 0)) if node is not None else None
        if mtime and self.now - mtime < ACTIVE_DAYS * 86400:
            basis.append(f'最近 {ACTIVE_DAYS} 天内还有改动：可能还有程序在用')
            return '最近还有改动'
        inside = valuable_inside(node) if node is not None else None
        if inside:
            basis.append(f'里面有「{inside}」文件夹：可能是存档、个人资料或备份')
            return f'里面可能有存档或个人资料（「{inside}」）'
        if getattr(node, 'flags', 0) & FLAG_PROGRAM:
            basis.append('里面有程序文件（.exe / .dll）：可能是程序本身，删掉后它就不能运行了')
            return '里面有程序文件'
        if getattr(node, 'flags', 0) & FLAG_OTHER_DATA:
            basis.append('有文件无法从类型和位置确认是缓存、日志或临时数据，可能包含设置或个人资料')
            return '目录中可能混有需要保留的文件'
        if getattr(node, 'flags', 0) & FLAG_CONTENT_DAT:
            if not old_version or not _idea_index(path, node, self.policy.env):
                basis.append('数据文件的用途无法确认，可能包含设置或个人资料')
                return '数据文件需单独核对'
            basis.append('仅包含旧版 IntelliJ IDEA 的缓存数据，未包含本地历史或配置')
        if owner and not cache_like(os.path.basename(path.rstrip('\\/'))):
            # the whole folder of an installed program also holds its settings, licence or templates;
            # only its cache-named sub-folders may be ticked
            return f'属于仍在使用的程序「{owner}」'
        return None

    def reserve_rule_locations(self, env):
        """Residual-folder suggestions must not repackage rule caches or bypass their age filters."""
        self._claim(path for _, path in devcache.managed(env))
        for rule in RULES_BY_ID.values():
            if rule.finder and rule.id in self._reserved_finders:
                continue
            if rule.finder:
                self._reserved_finders.add(rule.id)
            self._claim(root for _, root, _ in rule_entries(rule, env))

    def add_ai_dirs(self, suggestions: list[dict], env: dict, analyst=None, scan=None):
        app_bases = [env.get(k) for k in ('LOCALAPPDATA', 'APPDATA', 'LOCALLOW', 'ProgramData') if env.get(k)]
        for s in sorted(suggestions, key=lambda r: -r['size']):
            if s.get('source') in ('none', 'knowledge') or s.get('expanded') or s['verdict'] not in ('clean', 'review'):
                continue
            if self.policy.reason(s['path']):
                continue
            in_app_data = any(paths.is_within(s['path'], b) for b in app_bases)
            confidence = float(s.get('confidence') or 0)
            # Confidence describes recognition, not how valuable a deletion is.
            score = 65 if s['verdict'] == 'clean' else AI_REVIEW_SCORE
            basis = [f'AI：{s.get("verdict_label", "")}（把握 {round(confidence * 100)}%）' + ('，来自缓存' if s.get('source') == 'cache' else '')]
            if s['verdict'] == 'clean':
                basis.append('AI 的把握用于判断结论是否可信，不直接换算成建议清理度')
                if cache_like(os.path.basename(s['path'].rstrip('\\/'))):
                    score += 10
                    basis.append('目录名称符合缓存或临时数据特征（仍需结合内容判断）')
            owner = analyst.installed_app(s['path']) if analyst is not None else None
            if owner:
                score = min(score, 70)
                basis.append(f'属于仍在使用的程序「{owner}」：里面可能还有设置或许可证')
            node = None
            if getattr(scan, 'complete', False) and s.get('node_id') is not None:
                try:
                    candidate = scan.node(s['node_id'])
                    if paths.key(scan.path_of(candidate)) == paths.key(s['path']):
                        node = candidate
                except (KeyError, IndexError):
                    node = None
            changed = max(node.changed, node.mtime) if node else s.get('mtime') or 0
            if s['verdict'] == 'clean' and changed and self.now - changed >= 180 * 86400:
                score += 5
                basis.append('至少半年没有新增或修改文件，清理后立即重建的可能性较低')
            score = min(score, 85)
            hold = self._folder_guards(s['path'], node, owner, basis)
            if not hold and (not node or not changed):
                hold = '缺少本次扫描的目录或时间记录'
                basis.append('无法用本次扫描核实目录内容和最近活动，不能只凭 AI 建议勾选')
            elif not hold and not _cache_layout(s['path'], node):
                hold = '目录结构无法确认为仅含缓存或临时数据'
                basis.append('没有找到明确的缓存目录结构，整目录移走可能影响其他资料')
            elif not hold:
                basis.append('已核对目录结构和文件类型，未发现缓存、日志或临时数据以外的文件')
            if hold:
                score = min(score, 40 if hold.startswith('最近') else 30)
            if not in_app_data:
                basis.append('不在应用数据目录：只能由你决定')
                hold = hold or '不在应用数据目录'
            if s['verdict'] != 'clean':
                hold = hold or 'AI 也拿不准'
            elif confidence < MIN_AI_CONFIDENCE:
                score = min(score, 40)
                hold = hold or f'AI 的把握不到 {round(MIN_AI_CONFIDENCE * 100)}%'
            self.add({
                'id': _ident('dir', s['path']), 'kind': 'paths',
                'category': ('其他目录' if not in_app_data else '软件残留' if owner == '' and s['verdict'] == 'review'
                             and changed and self.now - changed > 180 * 86400 else '应用数据'),
                'title': s.get('app') if s.get('app') not in (None, '', '未知') else
                os.path.basename(s['path']), 'size': s['size'],
                'logical_size': getattr(node, 'logical_size', s.get('logical_size', s['size'])),
                'count': s.get('files', 0), 'what': '',
                'why': s.get('reason') or f'AI 判断：{s.get("verdict_label", "")}', 'effect': s.get('effect') or '',
                'action': 'recycle', 'source': 'ai', 'confidence': s.get('confidence'),
                'paths': [s['path']], 'node_id': s.get('node_id'), 'score': score, 'basis': basis,
                'eligible': hold is None,
                'cache_review': _cache_review(node) if not hold else None,
                'auto_reason': f'本机检查符合缓存或临时数据特征，近期没有改动，AI 判断可清理（把握 {round(confidence * 100)}%）',
                'hold_reason': hold})

    def add_heuristics(self, scan, analyst, env: dict, analysed: set[int]):
        """Without the model: likely leftovers of uninstalled programs and old versions."""
        app_bases = [env.get(k) for k in ('LOCALAPPDATA', 'APPDATA', 'LOCALLOW', 'ProgramData') if env.get(k)]
        frontier = [n for n in analyst.frontier(scan, min(LEFTOVER_MIN, OLD_VERSION_MIN))
                    if any(paths.is_within(scan.path_of(n), b) for b in app_bases)
                    and not self.policy.reason(scan.path_of(n))]
        for node in frontier[:500]:
            path = scan.path_of(node)
            if node.id in analysed or not any(paths.is_within(path, b) for b in app_bases):
                continue
            changed = max(node.mtime or 0, node.changed or 0)
            old = changed and self.now - changed > 180 * 86400
            candidates = [(node, path)] + [(c, scan.path_of(c)) for c in node.children or () if c.size >= OLD_VERSION_MIN]
            for n, p in candidates:
                n_changed = max(n.mtime or 0, getattr(n, 'changed', 0) or 0)
                n_old = n_changed and self.now - n_changed > YEAR
                newer = newer_sibling(n) if n_old else None
                if newer:
                    for candidate, location in self._unclaimed_nodes(scan, n):
                        if self.policy.reason(location):
                            continue
                        basis = [f'旧版本「{n.name}」旁边有更新的版本「{newer}」', f'{_ago(n_changed, self.now)}没有修改过']
                        hold = self._folder_guards(location, candidate, None, basis, old_version=True)
                        if not cache_like(candidate.name):
                            hold = hold or '旧版本数据可能包含设置或本地历史，需要你确认'
                        self.add({'id': _ident('dir', location), 'kind': 'paths', 'category': '旧版本数据', 'title': candidate.name,
                              'eligible': not hold,
                              'cache_review': _cache_review(candidate) if not hold else None,
                              'size': candidate.size, 'logical_size': candidate.logical_size, 'count': candidate.files, 'what': '',
                              'why': f'可能是旧版本留下的：{_ago(n_changed, self.now)}没有修改过。',
                              'effect': '如果还在用旧版本，它的设置和缓存会丢失。', 'action': 'recycle',
                              'source': 'heuristic', 'confidence': 0.6, 'paths': [location], 'score': 30 if hold else 60, 'basis': basis,
                              'auto_reason': '旧版本留下的数据，进回收站可以还原', 'hold_reason': hold})
            if node.size >= LEFTOVER_MIN and old and analyst.installed_app(path) == '':
                basis = ['「已安装的应用」里找不到对应的程序', f'{_ago(changed, self.now)}没有新增或修改',
                         '绿色软件和未登记的程序也可能使用它，未匹配不等于已卸载', '没有经过 AI 复核']
                hold = self._folder_guards(path, node, None, basis)
                self.add({'id': _ident('dir', path), 'kind': 'paths', 'category': '软件残留', 'title': node.name,
                          'eligible': False,
                          'size': node.size, 'logical_size': node.logical_size, 'count': node.files,
                          'what': '',
                          'why': f'可能是软件残留：没有匹配到安装登记，而且 {_ago(changed, self.now)}没有新增或修改。',
                          'effect': '如果程序其实还在（例如绿色版），它的设置、存档或缓存会丢失。', 'action': 'recycle',
                          'source': 'heuristic', 'confidence': 0.5, 'paths': [path], 'score': 20 if hold else 40, 'basis': basis,
                          'hold_reason': hold or '没有安装登记不足以确认已经卸载，需要你选择'})
        return {'candidates': len(frontier), 'checked': min(len(frontier), 500), 'truncated': len(frontier) > 500}

    def add_removed_apps(self, apps, scan):
        """An actual uninstall record is stronger evidence than a failed name match; settings still need consent."""
        removed = apps.removed_apps()
        for app in removed[:100]:
            for row in apps.leftovers(app['id'], scan=scan):
                node = scan.find(row['path'])
                for candidate, path in self._unclaimed_nodes(scan, node):
                    if not candidate.size or self.policy.reason(path):
                        continue
                    basis = [f'盘序记录过「{app["name"]}」的卸载，现在已没有该程序的安装登记',
                             '目录仍然存在，未被其他已安装程序认领']
                    hold = self._folder_guards(path, candidate, None, basis) or row['caution']
                    if row['where'] == '安装文件夹':
                        hold = hold or '卸载后留下的安装目录需要你确认，不能仅凭目录名称自动清理'
                    if not cache_like(candidate.name):
                        hold = hold or '卸载后留下的设置或资料仍可能有用，需要你选择'
                    self.add({'id': _ident('dir', path), 'kind': 'paths', 'category': '软件残留',
                              'title': app['name'] + ' · ' + candidate.name, 'paths': [path],
                              'size': candidate.size, 'logical_size': candidate.logical_size, 'count': candidate.files,
                              'action': 'recycle', 'score': 30 if hold else 65, 'eligible': not hold,
                              'cache_review': _cache_review(candidate) if not hold else None,
                              'basis': basis, 'hold_reason': hold, 'source': 'heuristic',
                              'why': '有卸载记录的剩余目录，确认不再需要其中的资料后可移到回收站。',
                              'effect': '重新安装时，原有设置、离线资料或存档可能无法恢复。'})
        return {'uninstall_records': len(removed), 'history_truncated': len(removed) > 100}

    def add_known_folders(self, scan, analyst):
        for row in analyst.known_cleanable(scan):
            self.add({'id': _ident('dir', row['path']), 'kind': 'paths', 'category': '其他临时目录',
                      'title': os.path.basename(row['path']), 'size': row['size'], 'count': row['files'],
                      'logical_size': scan.node(row['node_id']).logical_size,
                      'why': '磁盘上的临时目录，可能同时存放缓存和你手工暂存的文件。',
                      'advice': '先打开确认里面的内容，再决定是否移到回收站。',
                      'action': 'recycle', 'source': 'knowledge', 'paths': [row['path']], 'personal': True,
                      'score': 40, 'basis': ['位置符合临时目录特征，但不能据此证明里面的文件都可丢弃']})

    def add_insights(self, findings: list[dict], file_ai: dict | None = None):
        file_ai = file_ai or {}
        per_kind_count: dict[str, int] = {}
        for f in findings:
            if f['kind'] == 'empty_folders':
                # nothing to free: one item for all of them instead of a row per folder (split own vs other accounts)
                by_owner: dict[str | None, list[str]] = {}
                marks = {x['path']: x.get('folder_mark') for x in f['files']}
                for x in f['files']:
                    if not self.policy.reason(x['path']):
                        by_owner.setdefault(x.get('account') or None, []).append(x['path'])
                for owner, folders in by_owner.items():
                    suffix = f':{owner}' if owner else ''
                    self.add({'id': 'empty:' + f['id'] + suffix, 'kind': 'paths', 'group': 'review', 'category': f['kind_label'],
                              'folder_marks': {p: marks.get(p) for p in folders},
                              'finding': f['id'], 'finding_kind': f['kind'], 'title': f'{len(folders)} 个空文件夹', 'size': 0,
                              'count': 0, 'what': '', 'advice': f['advice'], 'why': f['reason'],
                              'effect': '不释放空间，只是更整洁。', 'action': 'recycle',
                              'source': 'insight', 'confidence': f['confidence'], 'paths': folders, 'personal': True,
                              'account': owner,
                              'score': KIND_SCORE['empty_folders'], 'basis': ['里面没有任何文件（包括子文件夹）']})
                continue
            files = [x for x in f['files'] if x.get('remove') or f['kind'] in ('stale_large', 'old_downloads',
                                                                             'installer_old', 'name_versions')]
            if f['kind'] == 'name_versions':
                files = [x for x in files if (x.get('score') or 0) > 10]  # never the copy to keep
            files = [x for x in files if x['size'] >= PLAN_MIN_FILE]
            room = max(0, PERSONAL_PER_KIND * (2 if f['kind'] == 'name_versions' else 1) - per_kind_count.get(f['kind'], 0))
            for x in sorted(files, key=lambda x: (not x.get('remove'), -x['size']))[:min(PERSONAL_PER_KIND, room)]:
                per_kind_count[f['kind']] = per_kind_count.get(f['kind'], 0) + 1
                ai = file_ai.get(x['path'])
                why = x.get('note') or f['reason']
                base_score = x.get('score', file_score(f['kind'], x))
                basis = [f'{f["kind_label"]}：{why}']
                question = content_question(f['kind'], x)
                manual = bool(x.get('disk_image') or x.get('manual_reason'))
                if ai:
                    basis.append(f'AI：{ai.get("verdict_label", "")}' + (f'——{ai["reason"]}' if ai.get('reason') else ''))
                    if question and ai.get('verdict') == 'delete' and not ai.get('with_content'):
                        basis.append(f'AI 没有读取文件内容。{question}，因此不提高分数')
                self.add({
                    'id': _ident('file', x['path']), 'kind': 'paths', 'group': 'review', 'category': f['kind_label'],
                    'finding': f['id'], 'finding_kind': f['kind'], 'title': x['name'], 'size': x['size'],
                    'logical_size': x.get('logical_size', x['size']),
                    'count': 1 if x.get('category') != 'folder' else 0, 'what': '',
                    'advice': '' if manual else f['advice'], 'why': why,
                    'effect': '', 'action': 'recycle', 'source': 'insight',
                    'confidence': f['confidence'] if x.get('remove') else min(f['confidence'], 0.4),
                    'paths': [x['path']], 'ai': ai, 'personal': True, 'score': with_ai(base_score, ai, bool(question)),
                    'account': x.get('account'), 'manual_only': manual, 'basis': basis})

    def add_duplicates(self, dups: dict | None, dup_ai: dict | None = None):
        """One item per group of identical files: keep what is (or may be) in use, offer the rest. Each copy's
        risk comes from where it is, whether its project mentions it and the model's advice
        (duplicates.removal_score); the item scores as its riskiest copy to remove."""
        def plain_first(f):
            return is_copy_name(os.path.splitext(os.path.basename(f['path']))[0]), f['mtime']

        def ai(f):
            return (dup_ai or {}).get(f['path'])
        groups = (dups or {}).get('groups', [])

        # Large collections of matched components belong in the dedicated comparison
        # tool. Never propose hundreds of individual changes to a working installation.
        managed = _managed_count(groups)
        tool_only = sum(_tool_only(g, managed) for g in groups)
        if dups and 'stats' in dups:
            dups['stats']['review_in_tool'] = tool_only
        for g in groups:
            files = g['files']
            if _tool_only(g, managed):
                self._claim(f['path'] for f in files)
                continue
            if any(self._taken(f['path']) for f in files):
                continue  # already offered elsewhere (e.g. as a version); two "keep one" rules could remove both
            stay = [f for f in files if must_stay(f, ai(f))]
            if stay and len(stay) < len(files):
                keepers = stay
            else:  # keep the copy most likely needed: a program's, a project's source, ..., then the plain name
                keepers = [min(files, key=lambda f: (PLACE_RANK[f.get('place')], not (f.get('refs') or {}).get('count'),
                                                     AI_RANK.get((ai(f) or {}).get('verdict'), 1), *plain_first(f)))]
            # the group's copies with what is known about each: the item keeps them, so a later choice of the user
            # (api.m_plan_dup_choose) is scored by the same rules
            copies = [{**{k: f[k] for k in ('path', 'mtime', 'size', 'logical_size', 'place', 'place_root', 'refs', 'manual_reason')
                          if k in f}, 'ai': ai(f)}
                      for f in files]
            self._claim(f['path'] for f in keepers)  # what stays must not be offered by anything else
            self.add({
                'id': f'dup:{_ident("g", "|".join(sorted(f["path"] for f in files)))[2:]}', 'kind': 'dup',
                'group': 'review', 'category': '重复文件', 'what': '', 'action': 'recycle', 'source': 'dup',
                'dup_size': g['size'], 'dup_files': copies, 'content_id': g.get('content_id'), 'personal': True,
                **dup_choice(g['size'], copies, {f['path'] for f in keepers})})

    def add_startup(self, items: list[dict], explained: dict, env: dict):
        system_root = env.get('SystemRoot')
        for item in items:
            info = explained.get(item['id'])
            if not item['enabled'] or not info or info.get('suggestion') != 'disable':
                continue
            if system_root and item.get('exe') and paths.is_within(item['exe'], system_root):
                continue  # parts of Windows and drivers: the model's advice alone is not enough here
            self.add({
                'id': 'startup:' + item['id'], 'kind': 'startup', 'startup_id': item['id'], 'group': 'review',
                'category': '开机启动', 'title': item['display_name'], 'what': info.get('what', ''),
                'why': 'AI 建议禁用：' + info.get('reason', ''), 'effect': '',
                'action': 'disable', 'source': 'ai', 'confidence': 0.7,
                'blocked': '需要管理员权限' if item.get('needs_admin') else None,
                'score': 60, 'basis': ['AI 建议禁用', '随时可以重新启用'],
                'hold_reason': '开机启动项由你决定：禁用会改变程序的行为'})

    def add_services(self, services: list[dict], explained: dict, admin: bool):
        """Third-party services the model would not start at boot: offered as 「改为手动启动」 -- not started at boot
        any more, still started when a program asks for it, logged with the old start type so it can be put back.
        Never ticked: like a startup item it changes how a program behaves."""
        for svc in services:
            info = explained.get(svc['name'])
            if not svc.get('editable') or not info or info.get('suggestion') != 'disable':
                continue
            if svc.get('start_type') not in ('auto', 'delayed'):
                continue  # already manual or disabled: there is nothing at boot to save
            running = svc.get('status') == 'running'
            self.add({
                'id': 'service:' + svc['name'], 'kind': 'service', 'service_name': svc['name'], 'group': 'review',
                'category': '服务', 'title': svc['display_name'], 'what': info.get('what', ''),
                'why': 'AI 建议开机时不再自动运行：' + info.get('reason', ''),
                'effect': '这次不会停止正在运行的服务，下次开机起不再自动启动。' if running else '',
                'action': 'service', 'source': 'ai', 'confidence': 0.7, 'location': svc.get('exe') or '',
                'blocked': None if admin else '需要管理员权限',
                'score': 60, 'basis': ['AI 建议禁用：' + info.get('reason', '') if info.get('reason') else 'AI 建议禁用',
                                       f'现在是「{svc.get("start_label") or svc["start_type"]}」' + ('，正在运行' if running else ''),
                                       '改为手动后，需要它的程序仍能按需启动它',
                                       '随时可以在「开机与服务」或「操作记录」里改回'],
                'hold_reason': '服务由你决定：改为手动会改变程序的行为'})

    def add_apps(self, apps: list[dict], explained: dict, scan=None) -> int:
        """Programs worth uninstalling: the model suggests it (it knows when the program last ran and whether it is
        open now), or Windows' run history says it has not run for a year while it takes room. A program is removed
        by its own uninstaller, from its row and one at a time: never ticked, never run with the rest of the plan."""
        added = 0
        for a in apps:
            if a.get('kind') not in ('app', 'game') or not a.get('can_uninstall'):
                continue
            info = explained.get(a['id']) or {}
            ai_says = info.get('suggestion') == 'uninstall'
            idle = (self.now - a['last_used']) / 86400 if a.get('usage_known') and a.get('last_used') else None
            size = a.get('size')
            own = a.get('own_location') or ''
            node = scan.find(own) if own and scan is not None and scan.complete else None
            if node is not None and node.size:
                size = node.size  # what is on the disk, rather than what the installer once registered
            if not ai_says and not (idle is not None and idle >= APP_IDLE_DAYS and (size or 0) >= APP_IDLE_MIN):
                continue
            basis = []
            if ai_says:
                basis.append('AI 建议卸载：' + info['reason'] if info.get('reason') else 'AI 建议卸载')
            if idle is not None:
                basis.append(f'Windows 的运行记录：{_ago(a["last_used"], self.now)}没有运行过')
            elif not a.get('usage_known'):
                basis.append('没有运行记录可查（需要管理员权限），不知道最近是否用过')
            if size:
                basis.append('占用约 ' + _size_text(size))
            basis.append('卸载用它自己的卸载程序；应用数据可能留下，卸载后可以查找残留')
            score = (60 if idle is not None and idle >= 180 else 50) if ai_says else 40
            self.add({
                'id': 'app:' + a['id'], 'kind': 'app', 'app_id': a['id'], 'group': 'review', 'category': '可以卸载的程序',
                'title': a['name'], 'size': size or 0, 'what': info.get('what', ''),
                'why': ('AI 建议卸载：' + info.get('reason', '')) if ai_says
                       else f'{_ago(a["last_used"], self.now)}没有运行过，占用 {_size_text(size)}',
                'effect': '它的设置、存档或登录信息可能随卸载一起删除，或留在应用数据里。',
                'action': 'uninstall', 'source': 'ai' if ai_says else 'heuristic', 'confidence': 0.6 if ai_says else 0.4,
                'location': a['location'] if a.get('location_exists') else '', 'score': score, 'basis': basis,
                'hold_reason': '卸载要运行它自己的卸载程序，请你逐个确认'})
            added += 1
        return added

    def add_developer_info(self, scan, env: dict):
        """Keep tool-managed data out of whole-folder deletion and out of estimated savings."""
        if not scan or not scan.complete:
            return
        known = [(kind, p, scan.find(p)) for kind, p in devcache.managed(env)]
        reported = set()
        locations = known + list(devcache.from_scan(scan))
        for kind, path, node in sorted(locations, key=lambda row: len(row[1])):
            if node is None or not node.size or paths.within_any(path, reported):
                continue
            reported.add(paths.key(path))
            self._claim([path])
            if node.size < 100 * 1024 ** 2:
                continue
            label, advice = devcache.DESCRIPTIONS[kind]
            actions = [_REVEAL]
            if kind == 'cargo':
                actions = [{'kind': 'copy', 'arg': 'cargo clean --profile dev --target-dir target --dry-run --offline -v',
                            'label': '复制预览命令'}, _REVEAL]
            elif kind == 'uv':
                actions = [{'kind': 'copy', 'arg': 'uv cache dir', 'label': '复制查询命令'}, _REVEAL]
            why = '由开发工具管理，实际占用可能包含与其他位置共用的文件。未计入预计释放。'
            if node.flags & (FLAG_DENIED | FLAG_LINKS | FLAG_CLOUD | FLAG_EXCLUDED):
                why += '部分内容未统计。'
            self.add({'id': _ident('dev', path), 'kind': 'info', 'group': 'info', 'category': '开发工具',
                      'title': label, 'size': node.size, 'logical_size': node.logical_size, 'count': node.files,
                      'why': why, 'advice': advice, 'action': 'none', 'source': 'knowledge',
                      'location': path, 'actions': actions})

    def add_info(self, scan, env: dict):
        for template in INFO_TARGETS:
            expanded = paths.expand(template, env) if '%' in template else template
            if not expanded:
                continue
            matches = glob.glob(paths.native(expanded)) if '*' in expanded else [paths.native(expanded)]
            for path in matches:
                size = None
                logical_size = None
                node = scan.find(path) if scan is not None and scan.complete else None
                if node is not None:
                    size = node.size
                    logical_size = node.logical_size
                elif template in ('%SystemDrive%\\hiberfil.sys', '%SystemDrive%\\pagefile.sys') and os.path.isfile(path):
                    try:
                        st = os.lstat(fsops.long_path(path))
                        size, logical_size = fsops.file_size(path, st), st.st_size
                    except OSError:
                        size = None
                if not size or size < INFO_MIN and template != UPDATE_DOWNLOAD and not path.lower().endswith('hiberfil.sys'):
                    continue
                note = self.knowledge.annotate(path) if self.knowledge else None
                self.add({'id': _ident('info', path), 'kind': 'info', 'group': 'info', 'category': '说明',
                          'title': (note or {}).get('label') or os.path.basename(path), 'size': size,
                          'logical_size': logical_size,
                          'what': '', 'advice': (note or {}).get('advice', ''),
                          'why': '无法仅凭文件时间确认更新已经安装。' if template == UPDATE_DOWNLOAD else '占用较大，请通过对应的应用或系统设置管理。',
                          'action': 'none', 'source': 'knowledge', 'location': path, 'actions': info_actions(path)})

    # -- result ---------------------------------------------------------------------
    def plan(self, extra: dict | None = None) -> dict:
        sort_plan_items(self.items)
        return {'id': uuid.uuid4().hex[:10], 'created': time.time(), 'items': self.items, 'threshold': self.threshold,
                'groups': [{'id': g, 'name': n} for g, n in GROUPS.items()], **(extra or {})}


def sort_plan_items(items: list[dict]) -> None:
    order = {'safe': 0, 'review': 1, 'info': 2}
    items.sort(key=lambda i: (order.get(i['group'], 1), i.get('personal', False), -(i['score'] or 0), -(i['size'] or 0)))


def default_keepers(copies: list[dict]) -> set[str]:
    """Default keeper paths for a duplicate group when recomputing after partial deletions."""
    def plain_first(f):
        return is_copy_name(os.path.splitext(os.path.basename(f['path']))[0]), f.get('mtime', 0)
    stay = [f for f in copies if must_stay(f, f.get('ai'))]
    if stay and len(stay) < len(copies):
        return {f['path'] for f in stay}
    best = min(copies, key=lambda f: (PLACE_RANK[f.get('place')], not (f.get('refs') or {}).get('count'),
                                      AI_RANK.get((f.get('ai') or {}).get('verdict'), 1), *plain_first(f)))
    return {best['path']}


def dup_choice(size: int, copies: list[dict], keep: set[str]) -> dict:
    """The fields of a duplicates item that follow from which copies stay (``keep``: their paths): what goes,
    its 建议清理度 (the riskiest copy to remove, duplicates.removal_score) and the reasons. ``copies`` carry their
    place, refs and the model's advice ('ai')."""
    keepers = [f for f in copies if f['path'] in keep]
    remove = [f for f in copies if f['path'] not in keep]
    removed_size = sum(f.get('size', size) for f in remove)
    logical_size = size * len(remove)
    rated = [(f, *removal_score(f, f.get('ai'))) for f in remove]
    score = min(s for _, s, _ in rated)
    basis = ['文件长度相同，已核对完整内容的哈希值']
    if not keepers:
        # the user chose to let every copy go: the file itself goes, only the Recycle Bin still has it
        name = os.path.basename(copies[0]['path'])
        return {
            'title': f'{name} 等 {len(copies)} 份', 'size': removed_size, 'logical_size': logical_size, 'count': len(remove),
            'why': f'这 {len(copies)} 份全部移到回收站', 'effect': '一份都不保留：这个文件只能从回收站还原了。',
            'confidence': 0.2, 'paths': [f['path'] for f in remove], 'keep': None, 'keeps': [],
            'score': min(score, ALL_COPIES_SCORE), 'manual_only': True,
            'basis': basis + [f'你选了全部 {len(copies)} 份：「{name}」一份都不剩，只能从回收站还原']
                     + list(dict.fromkeys(why for _, _, why in rated if why))[:3]}
    drives = paths.simulated_drives()
    letters = {next((letter for root, letter in drives.items() if paths.is_within(f['path'], root)),
                    ntpath.splitdrive(f['path'])[0].upper()) for f in copies}
    spans_drives = len(letters - {''}) > 1
    loses_independent = (any(not f.get('place') and not f.get('manual_reason') for f in remove)
                         and all(f.get('place') or f.get('manual_reason') for f in keepers))
    if loses_independent:
        score = min(score, 40)
        basis.append('只剩程序、工程、备份或其他需要逐份核对的文件。它们可能被更新或覆盖，建议另留一份独立副本。')
    elif all(f.get('place') in IN_USE for f in copies) and any(f.get('place') != 'build' for f in copies):
        # e.g. the same font in two projects' lib folders: each project may load its own copy
        basis.append('每一份都在程序文件夹或代码工程里：它们可能各自引用自己的那一份，删掉一份可能让那个程序或工程出问题')
    elif all(why is None for _, _, why in rated):
        where = place_label(keepers[0]) if keepers[0].get('place') else ''
        basis.append(f'保留{where}里的那份，只删零散的副本，内容不会丢失' if where else '保留一份，内容不会丢失')
    if spans_drives:
        score = min(score, 40)
        basis.append('副本分布在不同磁盘，可能是特意保留的备份。请核对用途后再逐份选择。')
    mentioned = [f for f in keepers if (f.get('refs') or {}).get('count')]
    if mentioned:
        more = f'等 {len(mentioned)} 份' if len(mentioned) > 1 else ''
        basis.append(f'保留的「{os.path.basename(mentioned[0]["path"])}」{more}有文件提到：「{mentioned[0]["refs"]["found"][0]}」')
    basis += list(dict.fromkeys(why for _, _, why in rated if why))[:3]
    advice = [f'AI：「{os.path.basename(f["path"])}」{f["ai"].get("verdict_label", "")}'
              + (f'——{f["ai"]["reason"]}' if f['ai'].get('reason') else '') for f in copies if f.get('ai')]
    basis += list(dict.fromkeys(advice))[:3]
    first = keepers[0]['path']
    folder = os.path.basename(os.path.dirname(first)) or os.path.dirname(first)
    return {
        'title': f'{os.path.basename(first)} 等 {len(copies)} 份', 'size': removed_size,
        'logical_size': logical_size, 'count': len(remove),
        'why': ('建议先保留所有副本，请逐份核对用途' if all(must_stay(f, f.get('ai')) for f in copies) else
                f'保留「{folder}」里的那份' + (f'等 {len(keepers)} 份' if len(keepers) > 1 else '') + f'，其余 {len(remove)} 份移到回收站'),
        'effect': '内容还在保留的那份里，但用到被删那份的程序或工程可能会找不到它。' if score < 85 else '',
        'confidence': 0.9 if score >= 85 else 0.4, 'paths': [f['path'] for f in remove], 'keep': first,
        'keeps': [f['path'] for f in keepers], 'score': score, 'basis': basis,
        'manual_only': spans_drives or loses_independent or any(f.get('place') or f.get('manual_reason') or must_stay(f, f.get('ai'))
                                               for f in remove)}


def assess_ai_dirs(suggestions: list[dict], policy, env: dict, analyst=None, scan=None,
                   threshold: int = DEFAULT_THRESHOLD) -> None:
    """Write the check-up's judgement onto 空间分析's AI suggestions: the same 建议清理度, basis and
    auto-tick, so a folder is ticked there exactly when it would be in the plan on 首页."""
    builder = PlanBuilder(policy, threshold=threshold)
    builder.reserve_rule_locations(env)
    builder.add_ai_dirs(suggestions, env, analyst, scan)
    by_path = {paths.key(item['paths'][0]): item for item in builder.items}
    for s in suggestions:
        s.pop('cache_review', None)
        item = by_path.get(paths.key(s['path']))
        if item is not None:
            s.update(score=item['score'], basis=item['basis'], selected=item['selected'])
            if item.get('cache_review'):
                s['cache_review'] = item['cache_review']
        elif reason := policy.reason(s['path']):
            s.update(score=0, basis=['受保护的位置：' + reason, '没有自动勾选：保护规则不允许清理此位置'], selected=False)
        elif s.get('source') == 'knowledge':  # recognised without the model; may hold what someone parked there
            s.update(score=40, basis=[f'盘序认得：{s.get("app") or "已知位置"}，没有问 AI',
                                      '没有自动勾选：里面也可能有别人临时放的东西，请你看一眼再决定'], selected=False)
        elif s.get('verdict') in ('clean', 'review') and not s.get('expanded') and s.get('source') != 'none' \
                and builder._taken(s['path']):
            s.update(score=30, basis=['其中包含「垃圾清理」规则管理的缓存或日志，外层目录可能同时存有设置或登录状态',
                                      '没有自动勾选：请用「垃圾清理」安全清理其中的缓存'], selected=False)
        else:  # 建议保留, or folders the model looked inside
            pct = round(float(s.get('confidence') or 0) * 100)
            s.update(score=None, basis=[f'AI：{s.get("verdict_label", "")}（把握 {pct}%）'], selected=False)


def refresh_running(plan: dict, running: dict[str, list[str]]) -> list[str]:
    """Re-evaluate 「请先关闭」 on rule items after programs were opened or closed.

    A released rule becomes selectable again. Background polling must never enlarge
    an existing selection. Other blocks (administrator rights) are left alone."""
    changed = []
    for item in plan['items']:
        if item.get('kind') != 'rule' or item['status'] != 'pending' or item['rule'] not in running:
            continue
        was = item['blocked']
        if was and not was.startswith('请先关闭'):
            continue
        procs = running[item['rule']]
        blocked = '请先关闭 ' + '、'.join(procs) if procs else None
        if blocked == was:
            continue
        threshold = plan.get('threshold', DEFAULT_THRESHOLD)
        safe = bool(item.get('eligible')) and not blocked and points(item['score']) >= threshold
        item.update(blocked=blocked, group='safe' if safe else 'review', selected=False, released=not blocked)
        item['basis'] = [b for b in item['basis'] if not b.startswith(('自动勾选', '没有自动勾选', '没有勾选'))] \
            + decision_note(item, threshold)
        changed.append(item['id'])
    if changed:
        plan['summary'] = summarize(plan)
    return changed


def summarize(plan: dict) -> dict:
    out = {}
    for g in GROUPS:
        rows = [i for i in plan['items'] if i['group'] == g]
        out[g] = {'count': len(rows), 'size': sum(i['size'] or 0 for i in rows),
                  'selected': sum(1 for i in rows if i['selected'] and i['status'] == 'pending'),
                  'selected_size': sum(i['size'] or 0 for i in rows if i['selected'] and i['status'] == 'pending')}
    return out


# ---------------------------------------------------------------------------
# running the check-up (a background job; ``backend`` is api.Backend)
# ---------------------------------------------------------------------------

def run(backend, job, options: dict | None = None) -> dict:
    settings = backend.settings.get()
    opts = merge_settings(settings['checkup'], options)
    with_apps = opts['apps_services']
    scopes = opts['ai_scopes']
    threshold = opts['auto_threshold']
    ai_enabled = opts.get('use_ai', True) and any(on and opts.get(AI_SCOPE_PARENT.get(key, ''), True)
                                                  for key, on in scopes.items())
    client = backend.client_or_none('classify') if ai_enabled else None
    stages = [s for s in STAGES if (s[0] != 'space' or opts.get('space_scan', True))
              and (s[0] != 'dups' or opts.get('duplicates', True)) and (s[0] != 'apps' or with_apps)
              and (s[0] != 'ai' or client is not None)]
    total = len(stages)
    timings = {}
    completed = []
    preview = LiveScan(job)
    job.update(completed=[])

    def ready(*pages):
        completed.extend(p for p in pages if p not in completed)
        job.update(completed=list(completed))
    # how long each stage took here last time (seconds): the progress bar's proportions and the time estimate
    learned = load_timings(backend.data_dir)
    expected = {s: learned[s] for s, _ in stages if s in learned}

    def stage(key, **extra):
        index = [s[0] for s in stages].index(key)
        job.update(stage=key, stage_label=dict(STAGES)[key], step=index + 1, steps=total,
                   stages=[{'id': s, 'label': lbl} for s, lbl in stages], detail='', part=None, count=None,
                   expected=expected, **extra)
        timings[key] = time.time()

    def part(value, **extra):
        """How far the current stage is (0-1), when it can tell; ``count``: a number that shows it is working."""
        job.update(part=max(0.0, min(1.0, value)) if value is not None else None, **extra)

    policy = backend.policy()
    env = backend.env
    drives = backend.m_drives()
    whole_drives = [d['root'] for d in selected_drives(drives, opts)]

    stage('junk')
    junk_rows = backend.junk.scan(cancel=job.cancel, preview=preview,
                                  progress=lambda i, n, name: part(i / n if n else None, detail=name, done=i, total=n))
    backend.junk_rows = junk_rows
    ready('junk')

    scan = None  # an earlier tool-page scan must not leak into a new, space-disabled check-up
    if opts.get('space_scan', True):
        stage('space')
        roots = space_roots(env, settings, drives, whole_drives=whole_drives)
        used = sum(d.get('used', 0) for d in drives if any(paths.key(d['root']) == paths.key(r) for r in roots))
        scan = SpaceScan(roots, skip=space_skip(env, policy, getattr(backend, 'app_dirs', ())))
        scan.run(cancel=job.cancel, preview=preview, progress=lambda p: part(
            min(0.98, p.get('bytes', 0) / used) if used else None, detail='、'.join(roots),
            count=f'已统计 {p.get("files", 0):,} 个文件'))
        scan.history_packet = backend._prepare_space(scan, policy, job.cancel)
        backend.scan = scan
        backend.ai_results = {}
        backend.large_ai = {}
        ready('space', 'large')

    broad_roots = insights_roots(env, settings, drives, whole_drives=whole_drives)
    # other accounts' personal files: only for an administrator who asked; 「我的文件」 alone looks there (their
    # files are never auto-ticked, never sent to a model, and the duplicate search and space totals leave them out)
    accounts = other_account_roots(env) if opts.get('other_accounts') and backend.admin else []
    opts['other_accounts'] = bool(opts.get('other_accounts'))
    mine_roots = insights_roots(env, settings, drives, whole_drives=whole_drives, accounts=accounts)
    stage('insights')
    ins = Insights(env, settings, apps=backend.apps).collect(
        mine_roots, skip=system_skip(env, policy, mine_roots, accounts), cancel=job.cancel,
        container_roots=personal_roots(env, {}) + [d['root'] for d in drives] + account_containers(accounts),
        accounts=accounts, preview=preview,
        progress=lambda p: part(None, detail=p.get('current', ''), count=f'已看过 {p.get("files", 0):,} 个文件'))
    findings = ins.findings()
    backend.insights = {'findings': findings, 'stats': ins.stats, 'roots': ins.roots, 'time': time.time()}
    file_answers = backend.file_ai = {}
    ready('mine')

    if opts.get('duplicates', True):
        stage('dups')
        min_mb = float(settings.get('duplicates', {}).get('min_size_mb', 1))
        excl_keys = {paths.key(p) for p in policy.excluded}
        backlog = DuplicateBacklog(frozenset(excl_keys))
        memo = backend.duplicate_pass(broad_roots, int(min_mb * 1024 * 1024),
                                      opts.get('cross_drive_duplicates', True), drives)
        dups = find_duplicates(broad_roots, backlog=backlog, min_size=int(min_mb * 1024 * 1024), memo=memo,
                               cross_drives=opts.get('cross_drive_duplicates', True), drive_roots=[d['root'] for d in drives],
                               skip=system_skip(env, policy, broad_roots),
                               ref_skip=system_skip(env, policy),
                               cancel=job.cancel,
                               container_roots=personal_roots(env, {}) + [d['root'] for d in drives]
                                               + [env.get('USERPROFILE'), env.get('PUBLIC')],
                               split_managed=opts.get('split_managed_duplicates', True) is True,
                               fast_references=opts.get('fast_references') is True,
                               **DUP_BOUNDS,
                               preview=preview, progress=duplicate_reporter(part))
        for g in dups['groups']:
            for f in g['files']:
                apply_copy_policy(f, dups['stats'], policy)
        backend.preview_cache.clear()
        backend.dups = dups
        backend.dup_backlog = backlog if backlog.batches else None
        backend.dup_ai = {}  # a new scan must not reuse AI judgments when the user turned review off
        ready('dups')

    # installed programs and services: read only (a program's own uninstaller and a service change both need the user)
    apps_list, services_list = [], []
    apps_error = services_error = ''
    if with_apps:
        stage('apps')
        part(0.1, detail='已安装的应用')
        try:
            apps_list = backend.apps.list(fresh=True)
            for app in apps_list:
                if app.get('size'):
                    preview.app(app['name'], app['size'])
            preview.flush('apps')
        except OSError as exc:
            apps_error = str(exc)
        part(0.5, detail='第三方服务', count=f'{len(apps_list)} 个程序')
        try:
            services_list = backend.services.list()
        except Exception as exc:  # noqa: BLE001 - psutil reports a locked service manager with errors of its own
            services_error = str(exc) or exc.__class__.__name__
        part(1.0, count=f'{len(apps_list)} 个程序，{sum(1 for s in services_list if s["kind"] == "third_party")} 个第三方服务')

    ai_info = {'used': False, 'enabled': ai_enabled, 'scopes': [], 'errors': [], 'usage': None}
    file_ai, startup_ai, app_ai, service_ai = {}, {}, {}, {}
    startup_items = []
    startup_error = ''
    try:
        startup_items = backend.startup.list()
    except OSError as exc:
        startup_error = str(exc)
    # registrations that look broken: computed before the AI, whose facts about a program mention them
    registry_issues = backend.apps.registry_issues([d['root'] for d in drives if d.get('fixed')])
    if client is not None:
        stage('ai')
        anonymize = settings['ai'].get('anonymize_paths', True)
        # Apply limits after looking up cached answers, so later runs can reach the next batch.
        budget = request_limit(settings['ai'].get('max_requests'))
        client = ReviewBudget(client, budget, job.cancel)
        files = backend.files_for_ai([f['id'] for f in findings], include_content=False) if scopes['files'] else []
        # duplicates that need judging: a copy in a program, a project or next to one (loose copies are clear)
        groups = (backend.dups or {}).get('groups', []) if opts.get('duplicates', True) and scopes['duplicates'] else []
        managed = _managed_count(groups)
        foreign_roots = other_account_roots(env) if groups else []
        unclear = [g for g in groups if not _tool_only(g, managed) and any(f.get('place') for f in g['files'])
                   and not any(f.get('blocked') or f.get('account') or
                               any(paths.is_within(f['path'], root) for root in foreign_roots) for f in g['files'])]
        enabled = [i for i in startup_items if i['enabled']] if scopes['startup'] else []
        # programs (not runtimes or drivers: those stay) and third-party services, with what 盘序 checked about them
        app_items = []
        if with_apps and scopes['apps'] and apps_list:
            running = itemfacts.running_programs()
            app_items = [backend._app_for_ai(a, running, registry_issues) for a in apps_list if a['kind'] in ('app', 'game')]
        service_items = backend.services_for_ai(services_list) if with_apps and scopes['services'] and services_list else []
        # the AI stage in steps, each with its share of the bar: (name, will it run)
        steps = [s for s, on in (('space', scopes['space'] and scan is not None and scan.complete), ('files', bool(files)),
                                 ('dups', bool(unclear)), ('startup', bool(enabled)), ('apps', bool(app_items)),
                                 ('services', bool(service_items))) if on]
        ai_info['used'], ai_info['scopes'] = bool(steps), steps
        ai_info.update(limit=budget, breakdown=[], preset=settings['ai'].get('preset'))

        def allocate(name, cap=None):
            return client.allocate(len(steps) - steps.index(name) - 1, cap)

        def record(name, result, rows, remaining=0):
            before = sum(row['requests'] for row in ai_info['breakdown'])
            counts = collections.Counter(row.get('source') for row in rows)
            ai_info['breakdown'].append({'scope': name, 'requests': client.attempts - before,
                                         'answered': counts['ai'], 'cached': counts['cache'],
                                         'remaining': max(0, remaining), 'errors': len(result['errors'])})
            ai_info['errors'].extend(result['errors'])

        def ai_part(name, label, fraction=0.0, **extra):
            i = steps.index(name)
            part((i + min(1.0, fraction)) / len(steps), detail=label, **extra)

        def asked(p):
            return f'已问 {p.get("requests", 0)} 次'
        if 'space' in steps:
            ai_part('space', '空间分析')
            part_settings = {**settings, 'ai': {**settings['ai'], 'max_requests': allocate('space')}}
            result = backend.analyst.analyze_space(
                scan, client, part_settings, cancel=job.cancel,
                progress=lambda p: ai_part('space', '空间分析', p.get('requests', 0) / max(1, p.get('budget', 1)), count=asked(p)))
            backend.ai_results = {s['node_id']: s for s in result['suggestions']}
            for s in result['suggestions']:
                s['blocked'] = policy.reason(s['path'])
                s['caution'] = policy.caution(s['path'])
            record('space', result, result['suggestions'], result['remaining']['count'])
        if files:
            files_label = '我的文件（名称、位置、大小、日期、类别和判断依据）'
            ai_part('files', files_label)
            result = backend.analyst.review_files(
                files, client, anonymize, max_requests=allocate('files'), cancel=job.cancel,
                progress=lambda p: ai_part('files', files_label, p.get('done', 0) / max(1, p.get('total', 1)),
                                           count=f'{p.get("done", 0)} / {p.get("total", 0)} 个文件'))
            file_ai = result['files']
            file_answers.update(file_ai)
            record('files', result, file_ai.values(), len(files) - len(file_ai))
        if unclear:
            dups_label = '重复文件（路径、大小、日期、工程位置和引用统计）'
            ai_part('dups', dups_label)
            dup_budget = allocate('dups', (DUPS_FOR_AI + DUP_BATCH - 1) // DUP_BATCH)
            result = backend.analyst.review_duplicates(
                unclear, client, anonymize,
                max_requests=dup_budget, cancel=job.cancel,
                progress=lambda p: ai_part('dups', dups_label, p.get('done', 0) / max(1, p.get('total', 1))))
            backend.dup_ai.update(result['copies'])
            record('dups', result, result['copies'].values(), sum(len(g['files']) for g in unclear) - len(result['copies']))
        if enabled:
            ai_part('startup', '开机启动项')
            items = backend.startup_items_for_ai(enabled)
            result = backend.analyst.explain_items(items, client, anonymize, cancel=job.cancel, max_requests=allocate('startup'))
            startup_ai = {i['id']: result['items'].get(i['key']) for i in items if result['items'].get(i['key'])}
            record('startup', result, result['items'].values(), len(items) - len(result['items']))
        if app_items:
            ai_part('apps', '已安装的应用（名称、发布者和使用情况）')
            result = backend.analyst.explain_items(app_items, client, anonymize, cancel=job.cancel, max_requests=allocate('apps'))
            app_ai = {i['id']: result['items'][i['key']] for i in app_items if result['items'].get(i['key'])}
            record('apps', result, result['items'].values(), len(app_items) - len(result['items']))
        if service_items:
            ai_part('services', '第三方服务（名称、程序和盘序查到的情况）')
            result = backend.analyst.explain_items(service_items, client, anonymize, cancel=job.cancel, max_requests=allocate('services'))
            service_ai = {i['id']: result['items'][i['key']] for i in service_items if result['items'].get(i['key'])}
            record('services', result, result['items'].values(), len(service_items) - len(result['items']))
        ai_info['attempts'] = client.attempts
        ai_info['errors'] = list(dict.fromkeys(ai_info['errors']))
        ai_info['usage'] = client.usage.as_dict()
        ai_info['model'] = client.model
        if client.attempts:
            backend.oplog.add('ai', f'一键体检 · AI 复核（{client.attempts} 次请求）',
                              details={'usage': ai_info['usage'], 'model': client.model, 'errors': ai_info['errors'][:5]})

    fsops.check_cancel(job.cancel)  # the AI steps above may have been the last thing running
    stage('plan')
    backend.startup_ai = startup_ai
    builder = PlanBuilder(policy, backend.knowledge, threshold=threshold)
    builder.add_junk(junk_rows)
    builder.reserve_rule_locations(env)
    builder.add_developer_info(scan, env)
    assessed_junk = {i['rule']: i for i in builder.items if i.get('kind') == 'rule'}
    for row in junk_rows:
        item = assessed_junk.get(row['id'])
        if item:
            row.update({k: item[k] for k in ('score', 'basis', 'eligible', 'selected', 'blocked')})
    residue_stats = {'checked': 0, 'truncated': False}
    if scan is not None and scan.complete:
        residue_stats.update(builder.add_removed_apps(backend.apps, scan))
        builder.add_ai_dirs(list(backend.ai_results.values()), env, backend.analyst, scan)
        analysed = {nid for nid, s in backend.ai_results.items() if s.get('source') != 'none'}
        residue_stats.update(builder.add_heuristics(scan, backend.analyst, env, analysed))
    builder.add_insights(findings, file_ai)
    builder.add_duplicates(backend.dups if opts.get('duplicates', True) else None, backend.dup_ai)
    if scan is not None:
        builder.add_known_folders(scan, backend.analyst)
    builder.add_startup(startup_items, startup_ai, env)
    uninstallable = 0
    if with_apps:
        # what this check-up's AI said replaces earlier answers (none when the AI was off), as for startup items
        backend.app_ai, backend.service_ai = app_ai, service_ai
        uninstallable = builder.add_apps(apps_list, app_ai, scan)
        builder.add_services(services_list, service_ai, backend.services.admin)
    builder.add_info(scan, env)
    backend.app_residues = residue_result(builder, scan, residue_stats, registry_issues)
    third_party = [s for s in services_list if s['kind'] == 'third_party']
    plan = builder.plan({'ai': ai_info, 'options': opts,
                         'personal_scan': {'truncated': bool(ins.stats.get('truncated')),
                                           'limit': ins.stats.get('limit'), 'files': ins.stats.get('files', 0),
                                           'accounts': ins.stats.get('accounts', []),
                                           'accounts_denied': ins.stats.get('accounts_denied', [])},
                         'coverage': {'space': scan.stats if scan else None,
                                      'space_scanned_at': scan.finished_at if scan else None,
                                      'junk': {'rules': len(junk_rows), 'unavailable': sum(bool(r.get('error') or r.get('scope_blocked')) for r in junk_rows)},
                                      'startup': {'count': len(startup_items), 'error': startup_error, 'ai_count': len(startup_ai)},
                                      'apps': {'residues': scan is not None, 'folders': len(backend.app_residues['items']),
                                               'registry': len(registry_issues), 'truncated': residue_stats.get('truncated', False),
                                               'listed': len(apps_list) if with_apps else None, 'error': apps_error,
                                               'ai_count': len(app_ai), 'suggested': uninstallable},
                                      'services': {'count': len(third_party), 'all': len(services_list), 'error': services_error,
                                                   'ai_count': len(service_ai),
                                                   'suggested': sum(1 for i in builder.items if i.get('kind') == 'service')}
                                                  if with_apps else None,
                                      'whole_drives': whole_drives,
                                      'personal_roots': broad_roots,
                                      'duplicates': (backend.dups or {}).get('stats') if opts.get('duplicates', True) else None,
                                      'omitted_drives': [d['root'] for d in drives if d['root'] not in whole_drives]},
                         'stats': {'insight_files': ins.stats.get('files', 0),
                                   'scanned_bytes': scan.stats.get('bytes') if scan else None}})
    plan['summary'] = summarize(plan)
    fsops.check_cancel(job.cancel)
    backend.plan = plan
    ready('apps', 'startup')
    starts = sorted(timings.items(), key=lambda kv: kv[1]) + [('', time.time())]
    save_timings(backend.data_dir, {k: max(0.1, round(starts[i + 1][1] - t, 1)) for i, (k, t) in enumerate(starts[:-1])})
    return plan


def residue_result(builder, scan, stats, registry):
    # Preserve the original evidence even when another page later scans a
    # different root. These items are shared with the home plan.
    if scan:
        for item in builder.items:
            if (item['kind'] == 'paths' and item['source'] in ('ai', 'knowledge', 'heuristic')
                    and len(item['paths']) == 1):
                item['folder_mark'] = scan.folder_mark(scan.find(item['paths'][0]))
                if not item['folder_mark']:
                    item.update(selected=False, eligible=False, blocked=item.get('blocked') or
                                '目录未完整读取，请改选已核对的子项')
    return {'items': [item for item in builder.items if item['category'] in RESIDUE_CATEGORIES],
            'registry': registry, 'stats': {**stats, 'roots': scan.roots if scan else [],
                                          'incomplete': bool(scan and scan.stats.get('incomplete'))},
            'scanned_at': time.time()}


TIMINGS_FILE = 'checkup_timings.json'


def load_timings(data_dir: str) -> dict:
    """Seconds each stage of the last check-up took on this PC (empty the first time)."""
    try:
        with open(os.path.join(data_dir, TIMINGS_FILE), encoding='utf-8') as fh:
            data = json.load(fh)
        return {k: float(v) for k, v in data.items() if isinstance(v, (int, float)) and v >= 0}
    except (OSError, ValueError, AttributeError):
        return {}


def save_timings(data_dir: str, timings: dict) -> None:
    try:
        merged = {**load_timings(data_dir), **timings}
        tmp = os.path.join(data_dir, TIMINGS_FILE + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(merged, fh)
        os.replace(tmp, os.path.join(data_dir, TIMINGS_FILE))
    except OSError:
        pass  # only the next progress bar's proportions depend on it


DUP_PHASES = {'listing': ('列出文件', 0.0, 0.3), 'quick': ('快速比对', 0.3, 0.5), 'full': ('逐字节比对内容', 0.5, 0.95),
              'refs': ('查看工程里有没有用到', 0.95, 1.0)}


def duplicate_reporter(part):
    """Quick and full hashes alternate by size bucket. Don't move the progress bar backwards."""
    high = None

    def report(p):
        nonlocal high
        value, label, count = dup_progress(p)
        if value is not None:
            high = max(high or 0, value)
        meter = {k: p[k] for k in ('phase', 'completed_files', 'total_files', 'bytes_done', 'confirmed',
                                   'candidate_errors', 'searched', 'done', 'total') if k in p}
        part(high, detail=label, count=count, dup_meter=meter)
    return report


def dup_progress(p: dict) -> tuple[float | None, str, str]:
    """find_duplicates' progress as (part of the stage, or None while listing has no total; what it does; a count)."""
    label, start, end = DUP_PHASES.get(p.get('phase'), ('', 0.0, 0.0))
    count = f'已找到 {p.get("files", 0):,} 个文件'
    if p.get('phase') == 'full' and p.get('bytes_total'):
        f = p.get('bytes_done', 0) / p['bytes_total']
        count = f'已比对 {p.get("bytes_done", 0) / 1024**2:,.0f} MB 内容'
    elif p.get('phase') == 'refs' and p.get('total') and 'searched' in p:
        f = p.get('done', 0) / p['total']
        count = f'已查阅 {p["searched"]:,} 个文件'
    elif p.get('total'):
        f = p.get('done', 0) / p['total']
        unit = '个工程位置' if p.get('phase') == 'refs' else '个候选文件'
        count = f'已检查 {p.get("done", 0):,} / {p["total"]:,} {unit}'
    else:
        return None, label, count
    return start + (end - start) * min(1.0, f), label, count


# ---------------------------------------------------------------------------
# executing selected plan items
# ---------------------------------------------------------------------------

def execute(backend, plan: dict, item_ids: list[str], job) -> dict:
    by_id = {i['id']: i for i in plan['items']}
    chosen = []
    for item_id in dict.fromkeys(item_ids):
        item = by_id.get(item_id)
        # a program is uninstalled by its own uninstaller from its row, never together with the rest
        if item is None or item['status'] != 'pending' or item['action'] in ('none', 'uninstall') or item['blocked']:
            continue
        chosen.append(item)
    if not chosen:
        raise ValueError('没有可以执行的项目')
    report = {'deleted': {'count': 0, 'bytes': 0}, 'recycled': {'count': 0, 'bytes': 0}, 'disabled': [], 'services': [],
              'permanent': {'count': 0, 'bytes': 0, 'paths': []},
              'unconfirmed': {'count': 0, 'bytes': 0, 'paths': []},
              # failures: what went wrong. skipped: left alone because a program has it open -- expected, not an
              # error (close the program and clean again)
              'failures': [], 'skipped': [], 'outside_review': 0, 'items': {}}

    try:
        _execute_selected(backend, chosen, job, report)
    except fsops.Cancelled:
        # Validation of a later stage can stop after earlier changes were committed.
        report['cancelled'] = True
    if job.cancel.is_set():
        report['cancelled'] = True
    plan['summary'] = summarize(plan)
    report['summary'] = plan['summary']
    return report


def _execute_selected(backend, chosen, job, report):
    policy = backend.policy()

    def done(item, status, note='', freed=None):
        """``note``: a few words on how it went; ``freed``: the bytes it gave back (the page writes the unit)."""
        item['status'] = status
        item['result'] = note
        if item['kind'] == 'rule':
            item.pop('review', None)  # release the private file index once it can no longer be reused
            item['selected'] = False
        if freed is not None:
            item['freed'] = int(freed)
        report['items'][item['id']] = {'status': status, 'note': note, 'freed': item.get('freed')}

    # 1. junk rules (permanent deletion of rebuildable caches)
    rules = [i for i in chosen if i['kind'] == 'rule']
    if rules:
        job.update(stage='junk', detail='清理垃圾文件')
        result = backend.junk.clean([i['rule'] for i in rules], cancel=job.cancel,
                                    reviews={i['rule']: i.get('review') for i in rules}, meter=backend.space_meter,
                                    keep_partial=True,
                                    estimates={i['rule']: i.get('size') if i['rule'] != 'component_store' else None
                                               for i in rules},
                                    progress=lambda i, n, name, freed: job.update(detail=name, freed=freed))
        if result.get('space_change'):
            report['space_change'] = result['space_change']
        backend._update_junk_rows_after_clean(result['rules'])
        rows = {r['id']: r for r in result['rules']}
        for item in rules:
            row = rows.get(item['rule'])
            if row is None and result.get('cancelled'):
                continue  # never started, still eligible for a fresh confirmation
            if row is None:
                done(item, 'failed', '没有执行')
            elif row.get('error'):
                note = row['error'] + (f"（{row['error_code']}）" if row.get('error_code') else '')
                done(item, 'failed', note)
                report['failures'].append({'title': item['title'], 'reason': note, 'rule': row['id'],
                                           'advice': row.get('advice', '')})
            elif row['skipped']:
                done(item, 'skipped', row['skipped'])
                report['failures'].append({'title': item['title'], 'reason': row['skipped']})
            else:
                report['deleted']['count'] += row['files']
                report['deleted']['bytes'] += row['freed']
                report['outside_review'] += int(row.get('outside_review', 0))
                partial = row.get('partial_reason')
                if row.get('recycle'):
                    report['bin_result'] = row['recycle']
                if row.get('restart_required'):
                    report['restart_required'] = True
                note = '清理完成，需重启 Windows' if row.get('restart_required') else '已清理'
                if row.get('unmeasured'):
                    report['unmeasured'] = report.get('unmeasured', 0) + 1
                    note += '，未测得完整的空间变化'
                done(item, 'partial' if partial else 'done', partial or note, freed=row['freed'])
                if partial and row.get('recycle'):
                    report['failures'].append({'title': item['title'], 'reason': partial})
                in_use_n = int(row.get('in_use') or 0)
                other_failed = max(0, int(row['failed'] or 0) - in_use_n)
                if in_use_n:
                    report['skipped'].append({'title': item['title'], 'left': in_use_n,
                                              'reason': f'{in_use_n} 个文件正在使用，已跳过'})
                if other_failed:
                    report['failures'].append({'title': item['title'], 'reason': f'{other_failed} 个文件无法删除'})
                if row.get('held'):
                    names = [h['app'] for h in row['held']]
                    report['skipped'].append({
                        'title': item['title'], 'left': len(names), 'by': names,
                        'reason': f'{len(names)} 个程序正在运行或无法确认占用，已保留缓存：' + '、'.join(names[:6])
                                  + (' 等' if len(names) > 6 else '')})

        if result.get('cancelled'):
            report['cancelled'] = True
            return

    if job.cancel.is_set():
        return

    # 2. folders and personal files -> Recycle Bin (each path re-checked against the policy)
    to_recycle: list[tuple[dict, str]] = []
    for item in chosen:
        fsops.check_cancel(job.cancel)
        if item['kind'] == 'paths':
            item_ok = False
            first_reason = ''
            for p in item['paths']:
                reason = policy.reason(p)
                if reason:
                    first_reason = first_reason or reason
                    report['failures'].append({'title': item['title'], 'path': p, 'reason': reason})
                else:
                    item_ok = True
                    to_recycle.append((item, p))
            if not item_ok and first_reason:
                done(item, 'failed', first_reason)
        elif item['kind'] == 'dup':
            files = item['dup_files']
            known = {paths.key(f['path']) for f in files}
            keepers = item.get('keeps') or ([item['keep']] if item['keep'] else [])
            job.update(stage='recycle', freed=0, detail='核对副本和保留文件的内容：' + item['title'])
            if ({paths.key(p) for p in [*item['paths'], *keepers]} != known
                    or not verify_group(files, item['dup_size'], item.get('content_id'), job.cancel)):
                reason = '副本或保留文件已变化、缺失或无法读取，请重新体检'
                done(item, 'skipped', reason)
                report['failures'].append({'title': item['title'], 'reason': reason})
                continue
            item_ok = False
            first_reason = ''
            for p in item['paths']:
                reason = policy.reason(p)
                if reason:
                    first_reason = first_reason or reason
                    report['failures'].append({'title': item['title'], 'path': p, 'reason': reason})
                else:
                    item_ok = True
                    to_recycle.append((item, p))
            if not item_ok and first_reason:
                done(item, 'failed', first_reason)
    reviews = {p: item.get('cache_review') for item, p in to_recycle
               if item.get('eligible') and item['kind'] == 'paths' and item['source'] in ('ai', 'heuristic')}
    if reviews:
        job.update(stage='recycle', freed=0, detail='重新核对已选缓存目录的范围和文件类型')
        changed = cache_changes(backend, reviews, job.cancel)
        for item, p in to_recycle:
            if p in changed:
                done(item, 'skipped', changed[p])
                report['failures'].append({'title': item['title'], 'path': p, 'reason': changed[p]})
        to_recycle = [(item, p) for item, p in to_recycle if p not in changed]
    if to_recycle:
        job.update(stage='recycle', freed=0, detail='移到回收站')
        unique, taken = [], set()
        for _, p in sorted(to_recycle, key=lambda ip: len(ip[1])):
            if not paths.within_any(p, taken):
                unique.append(p)
                taken.add(paths.key(p))
        watch = backend.space_meter(unique) if backend.space_meter else None
        pending = backend.oplog.begin('recycle', f'清理方案：移到回收站 {len(unique)} 项', items=unique)

        def on_progress(s):
            job.update(freed=s.bytes, detail=s.current or '移到回收站')
            backend.oplog.progress(pending, freed=s.bytes, done=s.files)
        try:
            # a Temp folder at the top of a drive holds many programs' leftovers: what nobody uses there still
            # goes. Every other folder a running program uses is left whole (fsops.recycle).
            mixed = {p for item, p in to_recycle if item['category'] == '其他临时目录'}
            verify, versions = {}, {}
            skip = space_skip(backend.env, policy, backend.app_dirs)
            for item, path in to_recycle:
                empty = item.get('finding_kind') == 'empty_folders'
                if empty or 'folder_mark' in item:
                    verify[path] = folder_review.FolderGuard(
                        policy, path, job.cancel, empty=empty, pieces=path in mixed,
                        mark=item.get('folder_marks', {}).get(path) if empty else item.get('folder_mark'),
                        skip=policy.is_excluded if empty else skip,
                        progress=lambda n, dirs, size: job.update(
                            detail=f'复查整目录，已核对 {n:,} 个文件、{dirs:,} 个文件夹'))
                versions[path] = file_review.manual_target(path)[1]

            def guard(path):
                st, live = file_review.manual_target(path)
                if not live or live != versions.get(path) or not st or (path in verify) != stat.S_ISDIR(st.st_mode):
                    return folder_review.CHANGED if path in verify else folder_review.MISSING
                return policy.reason(path)

            for item, _ in to_recycle:
                item.pop('in_use', None)   # what an earlier run said; this run finds out again
            hwnd = backend.window_controls.hwnd() or winapi.find_window(APP_NAME)
            stats, recycled = fsops.recycle(unique, cancel=job.cancel, hwnd=hwnd,
                                            progress=on_progress, piecewise=mixed, guard=guard, verify_folders=verify)
        except fsops.Cancelled:
            backend.oplog.drop(pending)  # stopped while sizing, before anything moved
            raise
        if watch and (recycled or stats.partial):
            report['recycle_space'] = watch.finish()
        cancelled = job.cancel.is_set()
        gone = {paths.key(p) for p in recycled}
        nuked = stats.permanent
        nuked_keys = {paths.key(p) for p in nuked}
        uncertain_keys = {paths.key(p) for p in stats.unconfirmed}
        report['recycled']['count'] += len(recycled) + len(stats.partial) - len(nuked) - len(stats.unconfirmed)
        report['recycled']['bytes'] += stats.bytes - stats.permanent_bytes - stats.unconfirmed_bytes
        report['permanent'] = {'count': len(nuked), 'bytes': stats.permanent_bytes, 'paths': nuked[:50]}
        report['unconfirmed'] = {'count': len(stats.unconfirmed), 'bytes': stats.unconfirmed_bytes,
                                 'paths': stats.unconfirmed[:50]}
        for f in stats.problems():
            if f.get('reason') != '已取消':
                report['failures'].append({'path': f.get('path'), 'reason': f.get('reason')})
        titles = {paths.key(p): item['title'] for item, p in to_recycle}
        report['skipped'] += [{**s, 'title': titles.get(paths.key(s['path']))} for s in stats.skipped()]
        in_use = {paths.key(s['path']): s for s in stats.skipped()}
        cancelled_paths = {paths.key(f['path']) for f in stats.failures if f.get('reason') == '已取消' and f.get('path')}
        issues = {paths.key(p['path']): p['reason'] for p in stats.problems() if p.get('path')}
        for item in {id(i): i for i, _ in to_recycle}.values():
            ok = [p for p in item['paths'] if paths.key(p) in gone or any(paths.is_within(p, g) for g in recycled)]
            share = sum(stats.measured[p][0] for p in ok if p in stats.measured)
            # A selected parent may have covered this path; use this item's scan measure only then.
            share += sum((item['size'] or 0) // max(1, len(item['paths'])) for p in ok if p not in stats.measured)
            # folders that went except for files a program has open, and single files in use
            part = [p for p in item['paths'] if p in stats.partial]
            share += sum(stats.partial[p]['bytes'] for p in part)
            busy = sum(in_use[paths.key(p)]['left'] for p in item['paths'] if paths.key(p) in in_use)
            # In the Recycle Bin: the space comes back when it is emptied.
            if any(stats.partial[p].get('changed') for p in part):
                item['unconfirmed'] = any(paths.within_any(p, uncertain_keys) for p in ok + part)
                done(item, 'partial', '分批处理时内容发生变化，未确认的项目已保留。请检查回收站并重新扫描', freed=share)
            elif any(paths.within_any(p, uncertain_keys) for p in ok + part):
                item['unconfirmed'] = True
                done(item, 'done' if len(ok) == len(item['paths']) else 'partial',
                     '还原状态待核实，请先检查回收站' + (f'，{busy} 个文件正在使用' if busy else ''), freed=share)
            elif ok and any(paths.within_any(p, nuked_keys) for p in ok):
                item['permanent'] = True
                done(item, 'done' if len(ok) == len(item['paths']) else 'partial', '回收站放不下，按你在 Windows 提示里的选择直接删除了',
                     freed=share)
            elif len(ok) == len(item['paths']):
                done(item, 'done', '已移到回收站', freed=share)
            elif any(stats.partial[p].get('stopped') for p in part):
                done(item, 'partial', '已停止，部分内容已移到回收站，其他内容留在原位置', freed=share)
            elif part and len(ok) + len(part) == len(item['paths']):
                done(item, 'partial', f'{busy} 个文件正在使用，已跳过；其余已移到回收站', freed=share)
            elif ok or part:
                done(item, 'partial', f'{len(ok) + len(part)}/{len(item["paths"])} 项已移到回收站'
                     + (f'，{busy} 个文件正在使用' if busy else ''), freed=share)
            elif busy:
                # a running program is using it: nothing was touched. It stays in the plan as it was (still
                # ticked), so that after closing the program 「执行」 simply does it -- no new check-up needed
                names = sorted({n for p in item['paths'] for n in in_use.get(paths.key(p), {}).get('by', [])})
                item['in_use'] = '「' + '、'.join(names[:3]) + ('」等' if len(names) > 3 else '」') + '正在使用' if names \
                    else '正在被其他程序使用'
                report['items'][item['id']] = {'status': 'held', 'note': item['in_use'], 'freed': None}
            elif cancelled or any(paths.within_any(p, cancelled_paths) for p in item['paths']):
                pass  # stopped before reaching this item: keep pending so the user can resume later
            else:
                reason = next((issues[paths.key(p)] for p in item['paths'] if paths.key(p) in issues), None)
                done(item, 'failed', reason or '没有移到回收站')
        real_problems = [f for f in stats.problems() if f.get('reason') != '已取消']
        if recycled or real_problems or stats.partial or stats.held:
            title = '清理方案 · ' + stats.recycle_title(recycled) + ('（已停止）' if cancelled else '')
            entry = backend.oplog.add('recycle', title, freed=stats.bytes, items=recycled + list(stats.partial),
                                      failures=real_problems + stats.skipped(),
                                      details={'source': 'plan', 'mode': 'recycle', 'cancelled': cancelled,
                                               **stats.recycle_log(recycled),
                                               **({'space_change': report['recycle_space']} if report.get('recycle_space') else {})},
                                      replaces=pending)
            report['recycle_entry_id'] = entry['id']
        else:
            backend.oplog.drop(pending)
        backend.forget_paths(recycled, stats.measured)

    if job.cancel.is_set():
        return

    # 3. startup items
    for item in chosen:
        if job.cancel.is_set():
            break
        if item['kind'] != 'startup':
            continue
        job.update(stage='startup', freed=0, detail=item['title'])
        try:
            backend.startup.set_enabled(item['startup_id'], False)
            report['disabled'].append(item['title'])
            done(item, 'done', '已禁用开机启动')
        except (ValueError, PermissionError, OSError) as exc:
            done(item, 'failed', str(exc))
            report['failures'].append({'title': item['title'], 'reason': str(exc)})

    if job.cancel.is_set():
        return

    # 4. services: not started at boot any more (the operation log keeps the old start type, so it can be undone)
    services = [i for i in chosen if i['kind'] == 'service']
    current = {}
    if services:
        try:
            current = {s['name']: s['start_type'] for s in backend.services.list()}
        except Exception:  # noqa: BLE001 - as in run(): then set_start_type reports the problem per service
            current = {}
    for item in services:
        if job.cancel.is_set():
            break
        job.update(stage='services', freed=0, detail=item['title'])
        if current.get(item['service_name'], 'auto') not in ('auto', 'delayed'):
            # changed elsewhere since the check-up (to manual, or disabled on purpose): leave it as it is
            done(item, 'skipped', '启动方式在体检后已经改过，没有再改')
            continue
        try:
            backend.services.set_start_type(item['service_name'], 'manual')
            report['services'].append(item['title'])
            done(item, 'done', '已改为手动启动')
        except (ValueError, PermissionError, RuntimeError, OSError) as exc:
            done(item, 'failed', str(exc))
            report['failures'].append({'title': item['title'], 'reason': str(exc)})
