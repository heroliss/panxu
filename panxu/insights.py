"""「我的文件」: findings about the user's own files that ordinary tools miss.

People know their own downloads and documents, but after a while they forget
them too. This module walks the personal folders (never system folders, never
links, never cloud placeholders) and points out, with a reason for each:

* installers for programs that are already installed (or very old installers),
* downloads that never finished (.crdownload, .part, ...),
* archives that were already extracted next to themselves (verified for .zip),
* several versions of the same document ("论文(1)", "论文_最终版 - 副本"),
* large files nobody has touched for a long time,
* old files lingering in the Downloads folder,
* empty folders.

Nothing here deletes anything; findings feed the cleanup plan and the
「我的文件」 page, where the user decides (Recycle Bin by default).
"""
from __future__ import annotations

import hashlib
import ntpath
import os
import re
import stat
import time
import zipfile
import zlib
from dataclasses import dataclass, field

from . import folder_review, fsops, paths, winapi

DAY = 86400.0
INSTALLER_EXTS = {'.exe', '.msi', '.msix', '.msixbundle', '.appx', '.appxbundle'}
INCOMPLETE_EXTS = {'.crdownload', '.part', '.partial', '.download', '.opdownload', '.td', '.!qb', '.bc!', '.xltd', '.!ut'}
ARCHIVE_EXTS = {'.zip', '.rar', '.7z', '.tar', '.gz', '.tgz', '.bz2', '.xz', '.zst'}
IGNORED_FILES = {'desktop.ini', 'thumbs.db', '.ds_store'}
DISK_IMAGES = ('.gho', '.ghs', '.tib', '.tibx', '.mrimg', '.vhd', '.vhdx', '.avhdx', '.vmdk', '.vdi', '.qcow2')
IMAGE_ADVICE = '可能是系统备份或虚拟磁盘。请先核实恢复用途、关联分卷和快照，避免单独删除。'
DATABASE_SUFFIXES = ('.vscdb', '.db', '.db3', '.sqlite', '.sqlite3', '.mdb', '.accdb', '.mdf', '.ldf')
SIDECAR_SUFFIXES = tuple(db + suffix for db in ('.vscdb', '.db', '.db3', '.sqlite', '.sqlite3')
                         for suffix in ('-wal', '-shm', '-journal'))
SOURCE_FORMATS = ('.prefab', '.unity', '.unitypackage', '.asset', '.uasset', '.umap', '.tscn', '.tres', '.blend',
                  '.psd', '.psb', '.kra', '.xcf', '.aep', '.prproj', '.fbx', '.tga', '.indd')
SKIP_DIRS = {'.git', '.svn', '.hg', 'node_modules', '__pycache__', '.venv', 'venv', 'site-packages', '$recycle.bin',
             'system volume information', '.idea', '.vs'}
# Folders that programs fill and manage themselves, even inside Documents: caches, logs, chat
# storage, game data, application profiles. Their files are not the user's to sort out here, and
# removing them (even "identical copies" or empty folders) can break the program.
CACHE_DIRS = {'cache', 'caches', 'cache_data', 'code cache', 'cachestorage', 'service worker', 'logs', 'log', 'logfiles',
              'crashes', 'crashpad', 'crashdumps', 'temp', 'tmp', 'thumbnails'}
APP_DIRS = {'wechat files', 'xwechat_files', 'wxwork', 'tencent files', 'my games', 'adobe', 'zoom',
            'jianyingpro', 'jianyingpro drafts', 'capcut', 'larkshell', 'feishu', 'dingtalk',
            'cloudmusic', 'qqmusic', 'virtual machines', 'virtualbox vms'}
DATASET_DIR_EXTS = ('.parquet', '.zarr', '.lance', '.arrow', '.feather')
DATASET_MARKERS = {'_metadata', '_common_metadata', '_success', 'dataset_info.json', 'dataset_dict.json'}
_PART_SHARD_STEM = re.compile(r'^(?:part[-_.]?)?\d+$', re.I)
MEDIA = {'image', 'video', 'audio'}
# kinds of files people keep several versions of; numbered app data (data_0, data_1...) is never one
VERSION_CATEGORIES = {'document', 'image', 'video', 'audio', 'archive'}
MAX_FILES = 400_000
# sub-folders programs bring along (Qt, Chromium / Electron, Java): next to an .exe they mark a program's folder
RUNTIME_DIRS = {'platforms', 'plugins', 'imageformats', 'locales', 'swiftshader', 'jre', 'runtime'}
# Even a bad installer registration must not hide a general storage container.
# Only AppManager's resolved app-owned folder is considered, never InstallLocation.
GENERIC_PROGRAM_ROOTS = {'app', 'apps', 'application', 'applications', 'programs', 'program files',
                         'program files (x86)', 'common files', 'programdata', 'appdata', 'windows',
                         'system32', 'syswow64', 'data', 'users', 'user', 'public', 'shared', 'storage',
                         'files', 'documents', 'downloads', 'desktop', 'pictures', 'videos', 'music',
                         'tools', 'software', 'games', 'projects', '资料', '文件', '文档', '下载', '桌面',
                         '图片', '视频', '音乐', '用户', '公共', '共享', '应用', '应用程序', '软件', '工具', '游戏', '项目'}

KIND_INFO = {
    # kind: (label, what to do, removable by default rule)
    'installer_installed': ('已安装程序的安装包', '程序已经装好，安装包一般用不到了。需要重装时可以去官网下载最新版。'),
    'installer_old': ('很久以前下载的安装包', '这些安装包下载很久了，对应的程序没有安装或已卸载。需要时可以重新下载最新版。'),
    'incomplete_download': ('没有下载完的文件', '浏览器或下载工具中断后留下的半成品，无法直接打开。确认不再继续下载后可以删除。'),
    'archive_extracted': ('已经解压过的压缩包', '旁边已经有解压出来的文件夹。确认文件夹里的内容完整后，压缩包可以删除。'),
    'name_versions': ('同一文件的多个版本', '名字相近、像是同一份文件的不同版本或副本。通常只需要保留最新、最完整的一份。'),
    'stale_large': ('很久没动过的大文件', '这些大文件很久没有修改过。不需要的可以删除；珍贵的照片视频建议移到移动硬盘或网盘。'),
    'old_downloads': ('下载文件夹里的旧文件', '下载文件夹常被当作临时中转站，这些文件放了很久。看看哪些还需要，需要的移到合适的文件夹。'),
    'empty_folders': ('空文件夹', '扫描时没有发现文件。软件也可能需要空目录，请先确认用途。'),
}
KIND_ORDER = list(KIND_INFO)

# 建议清理度 (0-100): how strongly PanXu suggests removing a file, shown on every row so the decision can
# be read at a glance. It only explains and sorts; personal files are never pre-selected, whatever the score.
KIND_SCORE = {'incomplete_download': 90, 'installer_installed': 85, 'installer_old': 55, 'archive_extracted': 50,
              'name_versions': 35, 'stale_large': 30, 'old_downloads': 25, 'empty_folders': 30}


_STEAM_CONTENT = re.compile(
    r'(?:^|[\\/])steamapps[\\/](?:common[\\/][^\\/]+|workshop[\\/]content[\\/]\d+[\\/]\d+'
    r'|(?:downloading|shadercache)[\\/]\d+)(?=[\\/]|$)', re.I)


def steam_content_root(directory: str) -> str:
    """Independent of the library's name, scan root and the presence of a game executable."""
    if 'steamapps' in directory.lower():
        match = _STEAM_CONTENT.search(directory)
        if match:
            return directory[:match.end()]
    return ''


def file_caution(path: str, *, loose: bool = True) -> str:
    """A duplicate may be a separate recovery point, app state or a source asset.

    Check a precise installation layout, otherwise only the filename. A folder called "backup" is insufficient.
    """
    if loose and steam_content_root(ntpath.dirname(path)):
        return 'Steam 管理的游戏或创意工坊资源，可能按路径加载。请通过 Steam 管理，保留各位置的副本。'
    name = ntpath.basename(path).lower().rstrip(' .')
    if name.endswith(DISK_IMAGES):
        return IMAGE_ADVICE
    if name.endswith(('.backup', '.bak')):
        return '可能是恢复用的备份。即使与当前文件相同，也请先确认是否还需要回退。'
    if name.endswith(DATABASE_SUFFIXES + SIDECAR_SUFFIXES):
        return '可能是数据库或配套文件。请保留整套数据，先在所属应用中确认用途和备份。'
    if name.endswith('.obj'):
        return 'OBJ 可能是三维模型或编译产物。请先核对配套材质和工程用途。'
    if name.endswith(SOURCE_FORMATS):
        return '可能是工程素材或可编辑的源文件。请核对工程引用和原始路径，保留需要的副本。'
    if loose and name and not ntpath.splitext(name)[1]:
        return '没有扩展名，无法从名称判断用途。请先确认来源及使用它的程序。'
    return ''


def file_score(kind: str, f: dict) -> int:
    if f.get('disk_image') or f.get('manual_reason'):
        return 10
    if kind == 'incomplete_download':
        return 70 if f.get('age_days', 30) < 30 else 90
    if kind == 'installer_installed':
        version = f.get('installed_version_comparison')
        score = 45 if version == 'newer' else 70 if version == 'unknown' else 85
        return min(score, 50) if f.get('age_days', 7) < 7 else score
    if kind == 'name_versions':
        if f['note'].startswith('最新') or f['note'].startswith('与其他副本内容相同'):
            return 5   # the copy to keep
        if f.get('remove'):
            return 85
        return 20 if f.get('dated') else 35  # names that differ only by a date are often separate files
    if kind == 'archive_extracted' and f.get('remove'):
        return 85   # every file verified in the extracted folder
    return KIND_SCORE[kind]


def review_note(kind: str, f: dict) -> str:
    """Give the model evidence without naming sibling files, extracted folders or installed programs."""
    if f.get('disk_image'):
        return IMAGE_ADVICE
    if f.get('manual_reason'):
        return f['manual_reason']
    if kind == 'name_versions':
        if f.get('remove'):
            return '与另一份内容完全相同，处理前须确认另一份仍保留'
        if f.get('note', '').startswith('最新'):
            return '最新的一份，建议保留'
        if f.get('note', '').startswith('与其他副本内容相同'):
            return '与其他副本内容相同，保留这一份'
        return '日期较早，可能是独立记录' if f.get('dated') else '较旧的版本，不能确定内容是否被替代'
    if kind == 'archive_extracted':
        return '已核对解压文件的大小和 CRC' if f.get('remove') else '旁边有同名文件夹，尚未完整核对内容'
    if kind == 'installer_installed':
        relation = {'newer': '安装包比已装版本新', 'older': '已装版本较新', 'same': '与已装版本相同'}
        return relation.get(f.get('installed_version_comparison'), '已安装，版本关系未确认')
    if kind in ('incomplete_download', 'installer_old', 'stale_large', 'old_downloads'):
        return f"{f.get('age_days', 0)} 天未修改"
    return ''


def content_question(kind: str, f: dict) -> str | None:
    """What only a file's content can tell, when an offer rests on it. The model sees names (and 盘序's own
    note), so without the content its 「可以删除」 would only repeat 盘序's guess (see with_ai)."""
    if f.get('disk_image'):
        return '需要先确认备份链和虚拟机是否仍在使用'
    if f.get('manual_reason'):
        return f['manual_reason']
    if kind == 'name_versions' and not f.get('remove'):
        return '旧版本里有没有新版本缺少的东西，要看内容才知道'
    if kind == 'archive_extracted' and not f.get('remove'):
        return '同名文件夹不能证明压缩包已完整解压，需要核对内容'
    if kind in ('stale_large', 'old_downloads'):
        return '很久没有修改不代表不再需要，文件名不能证明内容没有保留价值'
    if kind == 'installer_installed' and f.get('installed_version_comparison') in ('newer', 'unknown'):
        return '未确认安装包已被当前版本替代，不能仅凭程序已安装建议丢弃'
    return None


def with_ai(score: int, ai: dict | None, needs_content: bool = False) -> int:
    """The model's verdict on a file moves the score; it can lower it freely but raise it only so far.

    ``needs_content``: only the file's content tells whether it may go (content_question). A model that saw
    nothing but names would only repeat 盘序's own 「较旧的版本」, so its 「可以删除」 raises nothing then."""
    if not ai:
        return score
    verdict = ai.get('verdict')
    if verdict == 'delete':
        if needs_content and not ai.get('with_content'):
            return score
        return max(score, min(75, score + (20 if ai.get('with_content') else 10)))
    if verdict == 'keep':
        return min(score, 15)
    if verdict == 'archive':
        return min(score, 40)
    return score

_CAMEL = re.compile(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')
_VERSION = re.compile(r'\d+(?:[._]\d+)+')
_INSTALLER_NOISE = {
    'setup', 'installer', 'install', 'x64', 'x86', 'amd64', 'arm64', 'win64', 'win32', 'win', 'windows', 'full',
    'offline', 'online', 'user', 'system', 'latest', 'stable', 'release', 'portable', 'cn', 'zh', 'en', 'us', 'web',
    'bit', '64bit', '32bit', 'desktop', 'client', 'beta', 'x', 'v', 'msi', 'exe', 'pc', 'official', 'chs', 'sc',
    '安装包', '安装程序', '安装', '官方版', '正式版', '中文版', '电脑版', '客户端', '最新版', '专业版',
}
_COMPANY_NOISE = {'inc', 'ltd', 'llc', 'corp', 'corporation', 'co', 'company', 'gmbh', 'technology', 'technologies',
                  'software', 'network', 'the', '有限公司', '科技', 'microsoft'}
# common Chinese product names whose installers use the English name
ALIASES = {'微信': 'wechat', '腾讯qq': 'qq', '钉钉': 'dingtalk', '企业微信': 'wxwork', '网易云音乐': 'cloudmusic',
           '百度网盘': 'baidunetdisk', '飞书': 'feishu', '搜狗输入法': 'sogou', '有道云笔记': 'youdaonote',
           '剪映': 'jianyingpro', 'jianying': 'jianyingpro', '腾讯会议': 'tencentmeeting', 'voovmeeting': 'tencentmeeting',
           'qq音乐': 'qqmusic', '哔哩哔哩': 'bilibili', '夸克': 'quark', '夸克网盘': 'quark',
           '阿里云盘': 'adrive', 'wpsoffice': 'wps', '火绒安全软件': 'huorong', 'sysdiag': 'huorong',
           'mozillafirefox': 'firefox',
           'visualstudiocode': 'vscode', 'microsoftvisualstudiocode': 'vscode', 'googlechrome': 'chrome'}


_CN_NOISE_SUFFIX = re.compile(r'(?:安装包|安装程序|官方版|正式版|中文版|电脑版|客户端|最新版|专业版)+$')


def tokens(text: str) -> list[str]:
    """Lower-case word tokens of a file or program name, without versions and packaging noise."""
    text = _CAMEL.sub(' ', text)
    text = _VERSION.sub(' ', text)
    text = re.sub(r'[\s\-_.,+()\[\]{}（）【】]+', ' ', text.lower())
    out = []
    for t in text.split():
        if t.isdigit() or t in _INSTALLER_NOISE or t in _COMPANY_NOISE:
            continue
        t = re.sub(r'^v\d+$', '', t)
        if len(t) > 3:
            stripped = _CN_NOISE_SUFFIX.sub('', t)
            if stripped:
                t = stripped
        if t and t not in _INSTALLER_NOISE and t not in _COMPANY_NOISE:
            out.append(t)
    return out


def compact(text: str) -> str:
    joined = ''.join(tokens(text))
    return ALIASES.get(joined, joined)


def version_of(text: str) -> tuple[int, ...] | None:
    m = _VERSION.search(text)
    if not m:
        return None
    try:
        return tuple(int(p) for p in re.split(r'[._]', m.group(0)) if p.isdigit())
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# names that look like versions or copies of the same file
# ---------------------------------------------------------------------------

_COPY_MARK = re.compile(r'(\s*[\(（]\d{1,3}[\)）]|\s*-\s*(副本|copy)(\s*[\(（]?\d{1,3}[\)）]?)?|\s*的副本|\s*副本\d*|^copy of\s+)',
                        re.I)
_TAIL = [
    re.compile(r'(\s*[\(（]\d{1,3}[\)）])$'),
    re.compile(r'\s*-\s*(副本|copy)(\s*[\(（]?\d{1,3}[\)）]?)?$', re.I),
    re.compile(r'\s*(的)?副本\d*$'),
    re.compile(r'^copy of\s+', re.I),
    # explicit version words, v2 / ver2 / 版本2, dates and years -- but not bare numbers ("data_1", "Font-900")
    # and never inside a Latin word ("ipv4", "armv8", "csv1", "threshold", "renew")
    re.compile(r'[\s_\-.]*(?:(?<![a-zA-Z])(?:final|new|old|bak|backup|draft|v\d+(?:\.\d+)*|ver\d+)|'
               r'最终版?|终稿|定稿|修改版?|修订版?|改|新版?|旧版?|备份|草稿|初稿|'
               r'第[一二三四五六七八九十\d]+版|版本\d+|\d{6,8}|(?:19|20)\d{2})$', re.I),
]
_FAMILY = {'.doc': '.docx', '.xls': '.xlsx', '.ppt': '.pptx', '.jpeg': '.jpg', '.htm': '.html', '.tif': '.tiff'}


def base_name(stem: str) -> str:
    """'毕业论文_最终版 - 副本' -> '毕业论文'; '需求文档_v3' -> '需求文档'."""
    s = stem.strip()
    for _ in range(6):
        before = s
        for pattern in _TAIL:
            s = pattern.sub('', s).strip()
        if s == before:
            break
    return s.lower().strip(' _-.')


def is_copy_name(stem: str) -> bool:
    return bool(_COPY_MARK.search(stem))


_CN_NUM = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
_ORDER_MARK = re.compile(r'(?<![a-zA-Z])(?:v|ver)\s*(\d+(?:\.\d+)*)$|版本\s*(\d+(?:\.\d+)*)$|'
                         r'((?:19|20)\d{2})$|(\d{6,8})$|第([一二三四五六七八九十]|\d+)版$', re.I)
_DATE_MARK = re.compile(r'((?:19|20)\d{2}|\d{6,8})$')


def dated_name(stem: str) -> bool:
    """'账单_202401', '年报_2023': the name ends in a year or a date (copy marks aside)."""
    return bool(_DATE_MARK.search(_COPY_MARK.sub('', stem).strip(' _-.')))


def name_version(stem: str) -> tuple[int, ...] | None:
    """The version a name states ('需求文档_v3' -> (3,), 'release-v0.4.0' -> (0, 4, 0), '简历_2025' -> (2025,))."""
    m = _ORDER_MARK.search(_COPY_MARK.sub('', stem).strip(' _-.'))
    if not m:
        return None
    text = next(g for g in m.groups() if g)
    if text in _CN_NUM:
        return (_CN_NUM[text],)
    return tuple(int(x) for x in text.split('.'))


def managed_dir(name: str) -> bool:
    """True for a folder a program manages itself (see CACHE_DIRS / APP_DIRS), a dataset directory, or a dot-folder."""
    low = name.lower().strip()
    return (low in SKIP_DIRS or low in CACHE_DIRS or low in APP_DIRS or low.startswith('.')
            or low.endswith(('cache', 'cache_data')) or low.endswith(DATASET_DIR_EXTS))


# ---------------------------------------------------------------------------
# content previews (only ever sent to a model when the user allows it)
# ---------------------------------------------------------------------------

TEXT_EXTS = {'.txt', '.md', '.csv', '.json', '.log', '.ini', '.xml', '.html', '.htm', '.py', '.js', '.ts', '.java',
             '.c', '.cpp', '.h', '.go', '.rs', '.sql', '.yaml', '.yml', '.toml', '.bat', '.ps1', '.sh', '.tex'}
OFFICE = {'.docx': ('word/document.xml', 'w:t', 'w:p'), '.pptx': ('ppt/slides/', 'a:t', 'a:p'),
          '.xlsx': ('xl/sharedStrings.xml', 't', 'si')}
_TAG = re.compile(r'<[^>]+>')


def content_excerpt(path: str, limit: int = 1200) -> str | None:
    """The first ``limit`` characters of a document's text, or None if unsupported.

    Cloud placeholders are never read (that would download them)."""
    if fsops.has_reparse_ancestor(path):
        return None
    try:
        st = os.stat(fsops.long_path(path))
    except OSError:
        return None
    if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
        return None
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in TEXT_EXTS:
            with open(fsops.long_path(path), 'rb') as fh:
                raw = fh.read(64 * 1024)
            for enc in ('utf-8-sig', 'utf-16', 'gb18030'):
                try:
                    if enc == 'utf-16' and not raw.startswith((b'\xff\xfe', b'\xfe\xff')):
                        continue
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                text = raw.decode('utf-8', 'replace')
            return _squash(text)[:limit]
        if ext in OFFICE and st.st_size < 200 * 1024 * 1024:
            member, text_tag, para_tag = OFFICE[ext]
            with zipfile.ZipFile(fsops.long_path(path)) as zf:
                names = sorted((n for n in zf.namelist() if n.startswith(member) and n.endswith('.xml')),
                               key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', n)])
                parts = []
                for name in names[:30]:
                    xml = zf.read(name)[:2 * 1024 * 1024].decode('utf-8', 'replace')
                    xml = xml.replace(f'</{para_tag}>', '\n')
                    parts.append(_TAG.sub('', xml))
                    if sum(len(p) for p in parts) > limit * 2:
                        break
            text = '\n'.join(parts).replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')
            return _squash(text)[:limit] or None
    except (OSError, zipfile.BadZipFile, KeyError, ValueError, RuntimeError):
        return None
    return None


def _squash(text: str) -> str:
    lines = [re.sub(r'[ \t　]+', ' ', ln).strip() for ln in text.splitlines()]
    return '\n'.join(ln for ln in lines if ln)


# ---------------------------------------------------------------------------

@dataclass
class FileRec:
    path: str
    name: str
    folder: str
    size: int
    mtime: float
    changed: float      # max(mtime, creation) on Windows: when it last appeared/changed here
    atime: float
    category: str
    root: str           # which personal folder it was found under
    allocated_size: int | None = None

    @property
    def disk_size(self) -> int:
        return self.size if self.allocated_size is None else self.allocated_size


@dataclass
class Finding:
    id: str
    kind: str
    title: str
    files: list = field(default_factory=list)   # [{'path','size','mtime','note','remove'}]
    size: int = 0
    reason: str = ''
    confidence: float = 0.5
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        label, advice = KIND_INFO[self.kind]
        removable = [f for f in self.files if f.get('remove')]
        return {'id': self.id, 'kind': self.kind, 'kind_label': label, 'advice': advice, 'title': self.title,
                'files': self.files, 'count': len(self.files), 'size': self.size,
                'logical_size': sum(f.get('logical_size', f['size']) for f in self.files),
                'removable_size': sum(f['size'] for f in removable), 'removable_count': len(removable),
                'reason': self.reason, 'confidence': round(self.confidence, 2), **self.extra}


def _hash(path: str, limit: int = 64 * 1024 * 1024, cancel=None) -> str | None:
    h = hashlib.blake2b(digest_size=16)
    try:
        with open(fsops.long_path(path), 'rb') as fh:
            read = 0
            while read < limit:
                fsops.check_cancel(cancel)
                block = fh.read(min(1024 * 1024, limit - read))
                if not block:
                    break
                h.update(block)
                read += len(block)
            if read >= limit and fh.read(1):
                return None  # a prefix match must never be described as identical content
    except OSError:
        return None
    return h.hexdigest()


PROJECT_FILES = {'package.json', 'pnpm-workspace.yaml', 'deno.json', 'deno.jsonc', 'bun.lockb', 'bun.lock',
                 'pyproject.toml', 'setup.py', 'requirements.txt', 'cargo.toml', 'go.mod', 'pom.xml',
                 'build.gradle', 'build.gradle.kts', 'cmakelists.txt', 'makefile', 'meson.build',
                 'composer.json', 'gemfile', 'pubspec.yaml', 'project.godot'}
PROJECT_EXTS = ('.sln', '.slnx', '.csproj', '.vcxproj', '.uproject', '.xcodeproj')
PROJECT_DOT_DIRS = {'.git', '.svn', '.hg', '.obsidian', '.godot'}


def is_project_dir(files, dirs) -> bool:
    """A code project's root: version control or a build file. Its documents are named on purpose
    (treatment.md and cinematic_treatment_v9.md), and its empty folders are often there on purpose too."""
    # Unity's generated solution can be missing in a clean checkout. A lone
    # folder called Assets (common also in document exports) is not enough.
    subdirs = {d.name.lower() for d in dirs}
    return ({'assets', 'projectsettings'} <= subdirs or
            any(d in PROJECT_DOT_DIRS or d.endswith(PROJECT_EXTS) for d in subdirs)
            or any(e.name.lower() in PROJECT_FILES or e.name.lower().endswith(PROJECT_EXTS) for e in files))


def is_program_dir(files, dirs) -> bool:
    """A program's own folder: DLLs, or an .exe together with the sub-folders programs bring along."""
    names = [e.name.lower() for e in files]
    if any(n.endswith('.dll') for n in names):
        return True
    return any(n.endswith('.exe') for n in names) and any(d.name.lower() in RUNTIME_DIRS for d in dirs)


class Insights:
    def __init__(self, env: dict | None = None, settings: dict | None = None, apps=None, now: float | None = None):
        self.env = env or paths.environment()
        self.settings = (settings or {}).get('insights', {}) if settings else {}
        self.apps = apps            # apps.AppManager (installed programs) or None
        self.now = now or time.time()
        self.files: list[FileRec] = []
        self.empty_dirs: list[str] = []
        self._empty_marks: dict[str, str] = {}
        self.roots: list[str] = []
        # folders whose files came together as one package (a program's folder, an extracted archive):
        # 「release-v0.3.1.md」 and 「release-v0.4.0.md」 there are two documents, not two versions of one
        self.bundle_dirs: list[str] = []
        # folders that are a program (a portable app unpacked in Downloads: its .exe, DLLs, plugins, its own
        # config and history): nothing inside is the user's loose file, and its .exe is no installer
        self.program_dirs: list[str] = []
        # code projects (see is_project_dir): no versions are guessed and no empty folders offered inside
        self.project_dirs: list[str] = []
        self.stats: dict = {}
        self.cancel = None
        # other accounts' profile folders that were asked for (checkup.other_account_roots): their files are marked
        self.accounts: list[tuple[str, str]] = []   # (folder, account name)

    # -- collection ------------------------------------------------------------------
    def collect(self, roots: list[str], skip=None, cancel=None, progress=None,
                container_roots: list[str] | tuple = (), accounts: list[str] | tuple = (), preview=None) -> 'Insights':
        started = time.time()
        self.cancel = cancel
        self.accounts = [(a, os.path.basename(a.rstrip('\\/'))) for a in accounts if a]
        self.files = []
        self.bundle_dirs = []
        self.program_dirs = []
        self.roots = []
        requested, root_details, requested_keys = [], [], set()
        for root in roots:
            if not isinstance(root, str) or not root:
                continue
            root = os.path.abspath(root)
            k = paths.key(root)
            if k in requested_keys:
                continue
            requested_keys.add(k)
            requested.append(root)
            root_details.append({'path': root, 'status': 'not_started'})
        # A Desktop/home/drive may hold a stray executable next to personal
        # files. An explicitly chosen ordinary program folder gets no exemption.
        containers = {paths.key(p) for p in container_roots if p}
        containers.update(paths.key(self.env[n]) for n in ('USERPROFILE', 'PUBLIC', 'SystemDrive') if self.env.get(n))
        home = self.env.get('USERPROFILE')
        if home:
            containers.update(paths.key(os.path.join(home, n))
                              for n in ('Desktop', 'Documents', 'Downloads', 'Pictures', 'Videos', 'Music'))

        def container(path):
            return paths.key(path) in containers or os.path.dirname(path) == path

        program_keys = set()
        installed_program_dirs = 0
        app_list = getattr(self.apps, 'list', None)
        if callable(app_list):
            try:
                app_rows = list(app_list())
            except Exception:  # noqa: BLE001 - unavailable app registration leaves the existing heuristics in place
                app_rows = []
            for app in app_rows:
                if not isinstance(app, dict):
                    continue
                own = app.get('own_location')
                if not isinstance(own, str) or not own or not os.path.isabs(own):
                    continue
                own = os.path.abspath(own)
                k = paths.key(own)
                if k in program_keys or container(own) or any(paths.is_within(c, own) for c in containers):
                    continue
                if os.path.basename(own).casefold() in GENERIC_PROGRAM_ROOTS:
                    continue
                try:
                    st = os.lstat(fsops.long_path(own))
                except OSError:
                    continue
                if not stat.S_ISDIR(st.st_mode) or fsops.st_is_link(st):
                    continue
                self.program_dirs.append(own)
                program_keys.add(k)
            installed_program_dirs = len(self.program_dirs)

        visited = set()
        dir_children: dict[str, list[str]] = {}
        dir_has_files: dict[str, bool] = {}
        self.project_dirs = projects = []
        cloud = directories = sandboxes = 0
        truncated = False
        last_report = float('-inf')
        current = ''

        def report(path, force=False):
            nonlocal last_report, current
            current = path
            now = time.monotonic()
            if progress and (force or now - last_report >= 0.2):
                if preview:
                    preview.personal(self.files, force=force)
                progress({'files': len(self.files), 'dirs': directories, 'current': path,
                          'truncated': truncated, 'limit': MAX_FILES, 'program_dirs': len(self.program_dirs)})
                last_report = now

        for detail in root_details:
            root = detail['path']
            fsops.check_cancel(cancel)
            if not os.path.isdir(root):
                detail['status'] = 'missing'
                continue
            self.roots.append(root)
        for detail in root_details:
            root = detail['path']
            if detail['status'] == 'missing':
                continue
            fsops.check_cancel(cancel)
            report(root)
            if fsops.path_is_link(root):
                detail['status'] = 'link'
                continue
            if skip and skip(root):
                detail['status'] = 'excluded'
                continue
            if paths.within_any(root, program_keys):
                detail['status'] = 'program'
                continue
            if paths.key(root) in visited:
                detail['status'] = 'covered'
                continue
            detail['status'] = 'scanned'
            if paths.key(root) in {paths.key(a) for a, _ in self.accounts}:
                try:   # another account's folder: say so when it cannot be read (not an administrator after all)
                    with os.scandir(fsops.long_path(root)):
                        pass
                except OSError:
                    detail['status'] = 'denied'
                    continue
            for dirpath, files, dirs in fsops.walk_files(root, cancel):
                k = paths.key(dirpath)
                if k in visited:
                    dirs.clear()
                    continue
                visited.add(k)
                directories += 1
                report(dirpath)
                if skip and skip(dirpath):
                    dir_has_files[dirpath] = True
                    dirs.clear()
                    continue
                if paths.within_any(dirpath, program_keys):
                    dir_has_files[dirpath] = True
                    dirs.clear()
                    continue
                if paths.sandbox_layout([e.name for e in files], [d.name for d in dirs]):
                    # a 演练环境: 盘序's own made-up files, not the user's (not walked, not offered, not empty)
                    sandboxes += 1
                    dir_has_files[dirpath] = True
                    dirs.clear()
                    continue
                if steam_content_root(dirpath) or (not container(dirpath) and is_program_dir(files, dirs)):
                    self.program_dirs.append(dirpath)
                    program_keys.add(k)
                    if any(paths.key(r) != k and paths.key(r) in visited and paths.is_within(r, dirpath)
                           for r in self.roots):
                        # A narrow extra root may have been read before its
                        # parent was discovered to be a portable application.
                        self.files[:] = [f for f in self.files if not paths.is_within(f.path, dirpath)]
                        if preview:
                            preview.personal(self.files, reset=True, force=True)
                        for prior in root_details:
                            if prior['status'] in ('scanned', 'covered') and paths.is_within(prior['path'], dirpath):
                                prior['status'] = 'program'
                    if dirpath == root:
                        detail['status'] = 'program'
                    dir_has_files[dirpath] = True  # not walked further: not empty, nothing inside is offered
                    dirs.clear()
                    continue
                kept = [d for d in dirs if not managed_dir(d.name)
                        and paths.key(os.path.join(dirpath, d.name)) not in visited
                        and not paths.within_any(os.path.join(dirpath, d.name), program_keys)
                        and not (skip and skip(os.path.join(dirpath, d.name)))]
                # A pruned branch is not empty: it may have been scanned through
                # an earlier personal root, or may be a protected/managed folder.
                has = len(kept) != len(dirs)
                if not container(dirpath) and is_project_dir(files, dirs):
                    projects.append(dirpath)
                dirs[:] = kept
                dir_children[dirpath] = [os.path.join(dirpath, d.name) for d in dirs]
                program = False
                for index, entry in enumerate(files):
                    fsops.check_cancel(cancel)
                    if index % 256 == 0:
                        report(dirpath)
                    has = True
                    if entry.name.lower() in IGNORED_FILES:
                        continue
                    file_path = os.path.join(dirpath, entry.name)
                    if skip and skip(file_path):
                        continue
                    program = program or entry.name.lower().endswith(('.exe', '.dll'))
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    if getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        cloud += 1
                        continue
                    if len(self.files) >= MAX_FILES:
                        truncated = True
                        dirs.clear()
                        break
                    self.files.append(FileRec(file_path, entry.name, dirpath, st.st_size,
                                              st.st_mtime, fsops.age_time(st), st.st_atime,
                                              paths.category_of(entry.name), root, fsops.file_size(file_path, st)))
                    if len(self.files) >= MAX_FILES:
                        truncated = True
                        dirs.clear()
                        break
                dir_has_files[dirpath] = has
                if program and not container(dirpath):
                    # a program's folder (portable tool, unpacked package): its documents belong to the program
                    self.bundle_dirs.append(dirpath)
                if truncated:
                    break
            if truncated:
                break
        # topmost folders with nothing in them at any depth
        empty: dict[str, bool] = {}
        marks: dict[str, bytes] = {}

        def is_empty(d):
            if d in empty:
                return empty[d]
            value = not dir_has_files.get(d, True) and all(is_empty(c) for c in dir_children.get(d, []))
            if value:
                # walk_files omits links, and an inaccessible/new entry must not
                # turn a folder into an "empty folder" recommendation.
                known = {os.path.basename(c): marks.get(c) for c in dir_children.get(d, [])}
                try:
                    current = os.lstat(fsops.long_path(d))
                    if fsops.st_is_link(current) or getattr(current, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        empty[d] = False
                        return False
                    with os.scandir(fsops.long_path(d)) as entries:
                        names = set()
                        for entry in entries:
                            if fsops.is_link(entry) or not entry.is_dir(follow_symlinks=False) or not known.get(entry.name):
                                value = False
                                break
                            names.add(entry.name)
                    value = value and names == known.keys()
                    if value:
                        marks[d] = folder_review.tree_mark(folder_review.local_mark(current, []), known.items())
                except OSError:
                    value = False
            empty[d] = value
            return value
        for d in sorted(dir_children, key=len, reverse=True):
            fsops.check_cancel(cancel)
            is_empty(d)
        root_keys = {paths.key(r) for r in self.roots}

        def topmost(d):
            parent = os.path.dirname(d)
            return paths.key(parent) in root_keys or not empty.get(parent, False)
        self.empty_dirs = sorted(d for d, e in empty.items() if e and paths.key(d) not in root_keys and topmost(d)
                                 and not any(paths.is_within(d, p) for p in projects + self.program_dirs))
        self._empty_marks = {d: marks[d].hex() for d in self.empty_dirs[:500]}
        self.stats = {'files': len(self.files), 'cloud_skipped': cloud, 'bytes': sum(f.disk_size for f in self.files),
                      'seconds': round(time.time() - started, 1), 'roots': self.roots,
                      'root_details': root_details, 'requested_roots': requested, 'dirs': directories,
                      'program_dirs': len(self.program_dirs), 'installed_program_dirs': installed_program_dirs,
                      'sandbox_dirs': sandboxes,
                      'accounts': [name for folder, name in self.accounts
                                   if any(d['status'] in ('scanned', 'covered') and paths.key(d['path']) == paths.key(folder)
                                          for d in root_details)],
                      'accounts_denied': [name for folder, name in self.accounts
                                          if any(d['status'] == 'denied' and paths.key(d['path']) == paths.key(folder)
                                                 for d in root_details)],
                      'truncated': truncated, 'limit': MAX_FILES}
        report(current, force=True)
        return self

    # -- analysis --------------------------------------------------------------------
    def findings(self) -> list[dict]:
        claimed: set[str] = set()
        out: list[Finding] = []
        for fn in (self._incomplete, self._installers, self._archives, self._versions, self._stale, self._downloads):
            fsops.check_cancel(self.cancel)
            for f in fn(claimed):
                out.append(f)
                claimed.update(paths.key(x['path']) for x in f.files)
        out.extend(self._empty())
        out.sort(key=lambda f: (KIND_ORDER.index(f.kind), -f.size))
        for f in out:
            for x in f.files:
                x['score'] = file_score(f.kind, x)
        return [f.as_dict() for f in out]

    def account_of(self, path: str) -> str | None:
        """The other account whose folder ``path`` is in (None: the current user's, or nobody's)."""
        for folder, name in self.accounts:
            if paths.is_within(path, folder):
                return name
        return None

    def _age_days(self, rec: FileRec) -> float:
        return (self.now - rec.changed) / DAY

    def _file(self, rec: FileRec, note: str = '', remove: bool = False) -> dict:
        out = {'path': rec.path, 'name': rec.name, 'size': rec.disk_size, 'logical_size': rec.size,
               'mtime': rec.mtime, 'note': note, 'remove': remove,
               'age_days': max(0, self._age_days(rec)),
               'category': rec.category}
        account = self.account_of(rec.path)
        if account:
            out['account'] = account
        warning = file_caution(rec.name)
        if warning:
            out.update(manual_reason=warning, note=warning, remove=False)
        if rec.name.lower().endswith(DISK_IMAGES):
            out['disk_image'] = True
        return out

    def _incomplete(self, claimed):
        # Dask / Arrow / Spark datasets name partition shards 0.part, 1.part, part-00000.part
        # (where ".part" means partition, not a partial browser download).
        shard_counts: dict[str, int] = {}
        marker_folders: set[str] = set()
        for r in self.files:
            fk = paths.key(r.folder)
            low = r.name.lower()
            if low in DATASET_MARKERS:
                marker_folders.add(fk)
            stem, ext = os.path.splitext(r.name)
            if ext.lower() == '.part' and _PART_SHARD_STEM.match(stem):
                shard_counts[fk] = shard_counts.get(fk, 0) + 1
        shard_folders = marker_folders | {fk for fk, n in shard_counts.items() if n >= 2}

        rows = []
        for r in self.files:
            stem, ext = os.path.splitext(r.name)
            ext = ext.lower()
            if ext not in INCOMPLETE_EXTS or self._age_days(r) < 3 or paths.key(r.path) in claimed:
                continue
            if ext == '.part' and _PART_SHARD_STEM.match(stem) and paths.key(r.folder) in shard_folders:
                continue
            rows.append(r)
        if not rows:
            return []
        files = [self._file(r, f'{int(self._age_days(r))} 天前中断', remove=True) for r in rows]
        return [Finding('incomplete', 'incomplete_download', f'{len(rows)} 个没有下载完的文件', files,
                        sum(r.disk_size for r in rows), '扩展名表明下载没有完成，而且已经超过 3 天没有继续。', 0.9)]

    def _installed_index(self):
        if self.apps is None:
            return []
        try:
            return self.apps.match_index()
        except Exception:  # noqa: BLE001 - registry trouble must not break the scan
            return []

    def _installers(self, claimed):
        index = self._installed_index()
        installed, old = [], []
        for r in self.files:
            ext = os.path.splitext(r.name)[1].lower()
            if ext not in INSTALLER_EXTS or r.size < 400 * 1024 or paths.key(r.path) in claimed:
                continue
            depth = len(paths.key(r.path)[len(paths.key(r.root)):].strip('\\').split('\\'))
            # A disk root is now a default scan root: depth alone cannot hide
            # packages in a user's nested archive/download folders. For .exe,
            # require an installer name when it is far from a personal root.
            named_installer = re.search(r'setup|install|安装', r.name, re.I) \
                and not re.search(r'uninstall|卸载', r.name, re.I)
            if depth > 2 and ext == '.exe' and not named_installer:
                continue
            name = compact(os.path.splitext(r.name)[0])
            app = _best_app(name, index) if len(name) >= 2 else None
            age = self._age_days(r)
            if app:
                note = f'已安装：{app["name"]}'
                iv, av = version_of(r.name), version_of(app.get('version') or '')
                if iv and av and iv < av:
                    note += f'（已装 {app["version"]}，比这个安装包新）'
                elif iv and av and iv > av:
                    note += '（这个安装包更新，可能正准备升级，请先保留）'
                elif not (iv and av):
                    note += '（尚未确认安装包与已装程序的版本关系）'
                if age < 7:
                    note += '；最近 7 天内刚下载或修改'
                item = self._file(r, note, remove=not (iv and av and iv > av))
                item['installed_version_comparison'] = ('newer' if iv > av else 'older' if iv < av else 'same') \
                    if iv and av else 'unknown'
                installed.append(item)
            elif age >= 90:
                old.append(self._file(r, f'{int(age)} 天前下载，没有找到对应的已安装程序', remove=False))
        out = []
        if installed:
            out.append(Finding('installers', 'installer_installed', f'{len(installed)} 个已安装程序的安装包', installed,
                               sum(f['size'] for f in installed), '安装包对应的程序在「已安装的应用」中能找到。', 0.85))
        if old:
            out.append(Finding('old_installers', 'installer_old', f'{len(old)} 个很久以前下载的安装包', old,
                               sum(f['size'] for f in old), '下载超过 3 个月，而且对应的程序没有安装（或已卸载）。', 0.6))
        return out

    def _archives(self, claimed):
        by_folder: dict[str, dict[str, str]] = {}
        out_files = []
        for r in self.files:
            ext = os.path.splitext(r.name)[1].lower()
            if ext not in ARCHIVE_EXTS or paths.key(r.path) in claimed:
                continue
            stem = r.name[:-len(ext)]
            if stem.lower().endswith('.tar'):
                stem = stem[:-4]
            siblings = by_folder.get(r.folder)
            if siblings is None:
                try:
                    siblings = {e.name.strip().lower(): os.path.join(r.folder, e.name)
                                for e in os.scandir(fsops.long_path(r.folder))
                                if not fsops.is_link(e) and e.is_dir(follow_symlinks=False)}
                except OSError:
                    siblings = {}
                by_folder[r.folder] = siblings
            clean_stem = _COPY_MARK.sub('', stem).strip().lower()
            folder = siblings.get(stem.strip().lower()) or siblings.get(clean_stem)
            if not folder:
                continue
            verified, total = _verify_zip(r.path, folder, self.cancel) if ext == '.zip' else (None, 0)
            if verified is False:
                continue
            self.bundle_dirs.append(folder)
            note = (f'其中全部 {total} 个文件都已在「{os.path.basename(folder)}」文件夹里，大小和 CRC 校验一致' if verified
                    else f'旁边有同名文件夹「{os.path.basename(folder)}」，可能已经解压过（尚未完整核对内容）')
            out_files.append((self._file(r, note, remove=bool(verified)), verified))
        if not out_files:
            return []
        files = [f for f, _ in out_files]
        conf = 0.9 if all(v for _, v in out_files) else 0.6
        return [Finding('archives', 'archive_extracted', f'{len(files)} 个已经解压过的压缩包', files,
                        sum(f['size'] for f in files), '压缩包旁边已有同名的解压文件夹。', conf)]

    def _versions(self, claimed):
        groups: dict[tuple, list[FileRec]] = {}
        packaged = {paths.key(d) for d in self.bundle_dirs + self.project_dirs}
        for r in self.files:
            if paths.key(r.path) in claimed or r.size == 0:
                continue
            if paths.within_any(r.folder, packaged):
                continue  # documents that came with a program or an archive, or belong to a code project
            stem, ext = os.path.splitext(r.name)
            ext = _FAMILY.get(ext.lower(), ext.lower())
            if ext in INCOMPLETE_EXTS or ext in INSTALLER_EXTS:
                continue
            base = base_name(stem)
            if len(base) < 2:
                continue
            if r.category not in VERSION_CATEGORIES:
                continue  # fonts, databases, replays, extension-less app files
            if r.category in MEDIA and not is_copy_name(stem):
                continue  # IMG_0001 / IMG_0002 are different photos, not versions
            groups.setdefault((paths.key(r.folder), base, ext), []).append(r)
        out = []
        for (_, base, _), members in groups.items():
            if len(members) < 2 or len(members) > 40:
                continue
            # oldest first: by the version the name states (v0.4.0 after v0.3.1, even when copying or
            # unpacking gave both the same time), then by time; with equal times the name without a
            # copy marker counts as the newer one
            by_version = any(name_version(os.path.splitext(m.name)[0]) for m in members)
            members.sort(key=lambda m: (name_version(os.path.splitext(m.name)[0]) or (), m.mtime,
                                        not is_copy_name(os.path.splitext(m.name)[0])))
            digests = {}
            for m in members:
                if m.size <= 64 * 1024 * 1024:
                    digests[m.path] = _hash(m.path, cancel=self.cancel)
            by_digest: dict[str, list[FileRec]] = {}
            for m in members:
                d = digests.get(m.path)
                if d:
                    by_digest.setdefault(f'{m.size}:{d}', []).append(m)
            newest = members[-1]
            if is_copy_name(os.path.splitext(newest.name)[0]):
                # "论文 - 副本" saved last but identical to "论文": keep the original name
                twins = by_digest.get(f'{newest.size}:{digests.get(newest.path)}', []) if digests.get(newest.path) else []
                plain = [t for t in twins if not is_copy_name(os.path.splitext(t.name)[0])]
                if plain:
                    newest = max(plain, key=lambda t: t.mtime)
            # 账单_202401 / 账单_202402: names that differ only by a date are as often separate files of their own
            # period (statements, yearly reports) as versions of one file
            dated = all(dated_name(os.path.splitext(m.name)[0]) for m in members)
            files = []
            for m in members:
                same = [o for o in by_digest.get(f'{m.size}:{digests.get(m.path)}', []) if o is not m]
                if m is newest:
                    note = ('最新的一份（名字里的日期最晚）' if dated else '最新的一份（版本号最大）' if by_version
                            else '最新的一份（修改时间最晚）')
                    remove = False
                elif same:
                    # keep exactly one of each identical set: the one without a copy marker, else the oldest
                    keeper = min([m] + same, key=lambda x: (is_copy_name(os.path.splitext(x.name)[0]), x.mtime))
                    if newest in same:
                        keeper = newest
                    remove = m is not keeper
                    note = (f'和「{keeper.name}」内容完全相同' if remove else '与其他副本内容相同，保留这一份')
                else:
                    note, remove = ('日期较早的一份' if dated else '较旧的版本'), False
                files.append(self._file(m, note, remove))
                if dated and not remove and m is not newest:
                    files[-1]['dated'] = True
            files.reverse()  # newest first
            files.sort(key=lambda f: f['path'] != newest.path)  # the one to keep always heads the group
            ident = 'ver-' + hashlib.md5((members[0].folder + '|' + base).encode('utf-8')).hexdigest()[:10]
            identical = sum(1 for f in files if f['remove'])
            if dated:
                reason = (f'{len(members)} 个文件名字只差日期：可能是「{base}」的不同版本，也可能是不同时期各自的文件'
                          '（例如每月的账单），看过内容再决定')
            else:
                reason = f'{len(members)} 个文件名字相近，像是「{base}」的不同版本'
            reason += (f'，其中 {identical} 个与另一份内容完全相同' if identical else '') + '。'
            title = f'「{os.path.splitext(newest.name)[0]}」等 {len(members)} 个版本'
            out.append(Finding(ident, 'name_versions', title, files, sum(m.disk_size for m in members), reason,
                               0.85 if identical else 0.45,
                               {'group_base': base, 'folder': members[0].folder}))
        return out

    def _stale(self, claimed):
        min_size = float(self.settings.get('large_mb', 100)) * 1024 * 1024
        days = float(self.settings.get('stale_days', 365))
        rows = []
        for r in self.files:
            if r.disk_size < min_size or paths.key(r.path) in claimed:
                continue
            age = self._age_days(r)
            opened = (self.now - r.atime) / DAY
            # Windows only keeps last-access times on small volumes (≤128 GB by default), so a
            # recent access time counts only when it is clearly later than the last change
            recently_opened = opened < days * 0.5 and age - opened > 30
            if age < days or recently_opened:
                continue
            rows.append(r)
        if not rows:
            return []
        files = [self._file(r, f'{_years(self._age_days(r))}没有修改过' + _category_hint(r.category)) for r in rows]
        files.sort(key=lambda f: -f['size'])
        return [Finding('stale', 'stale_large', f'{len(rows)} 个很久没动过的大文件', files, sum(r.disk_size for r in rows),
                        f'大于 {int(min_size / 1024 / 1024)} MB，且超过 {int(days)} 天没有修改。', 0.4)]

    def _downloads(self, claimed):
        folders = [os.path.join(folder, 'Downloads') for folder, _ in self.accounts]
        try:
            folders.insert(0, winapi.known_folder('downloads'))
        except OSError:
            pass
        if not folders:
            return []
        days = float(self.settings.get('download_days', 180))
        rows = [r for r in self.files if any(paths.is_within(r.path, d) for d in folders) and paths.key(r.path) not in claimed
                and self._age_days(r) >= days and r.disk_size >= 1024 * 1024]
        if not rows:
            return []
        files = [self._file(r, f'{int(self._age_days(r))} 天前下载') for r in sorted(rows, key=lambda r: -r.disk_size)]
        return [Finding('downloads', 'old_downloads', f'下载文件夹里 {len(rows)} 个放了很久的文件', files,
                        sum(r.disk_size for r in rows), f'在下载文件夹里超过 {int(days)} 天。', 0.3)]

    def _empty(self):
        if not self.empty_dirs:
            return []
        files = [{'path': d, 'name': os.path.basename(d), 'size': 0, 'mtime': 0, 'note': '空文件夹', 'remove': True,
                  'category': 'folder', 'folder_mark': self._empty_marks.get(d), **({'account': self.account_of(d)} if self.account_of(d) else {})}
                 for d in self.empty_dirs[:500]]
        return [Finding('empty', 'empty_folders', f'{len(files)} 个空文件夹', files, 0, '里面没有任何文件（包括子文件夹）。', 0.95)]


def _verify_zip(path: str, folder: str, cancel=None) -> tuple[bool | None, int]:
    """True only if every entry's size AND CRC match; bounded, no extraction or cloud reads."""
    try:
        with zipfile.ZipFile(fsops.long_path(path)) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError):
        return None, 0
    if not infos or len(infos) > 5000 or sum(i.file_size for i in infos) > 128 * 1024 * 1024:
        return None, 0
    if any(i.flag_bits & 0x1 for i in infos):
        return None, 0  # encrypted entries cannot be verified without a password

    def _decoded_name(info) -> list[str]:
        raw_name = info.filename.replace('\\', '/')
        out = [raw_name]
        if not (info.flag_bits & 0x800):
            try:
                gbk = info.filename.encode('cp437').decode('gb18030').replace('\\', '/')
                if gbk not in out:
                    out.append(gbk)
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
        return out

    names = [_decoded_name(i)[-1] for i in infos]
    prefixes = {n.split('/', 1)[0] for n in names}
    strip = len(prefixes) == 1 and all('/' in n for n in names)

    def found(info):
        candidates = []
        for rel in _decoded_name(info):
            if rel.startswith('/') or ntpath.splitdrive(rel)[0] or any(p in ('', '.', '..') or ':' in p for p in rel.split('/')):
                return False
            candidates.append(rel)
            if strip and '/' in rel:
                candidates.append(rel.split('/', 1)[1])
        for c in candidates:
            p = os.path.join(folder, *c.split('/'))
            try:
                # Check every ancestor: a directory junction inside the extracted folder
                # must not make this verification read outside the chosen scope.
                ancestor = p
                safe = True
                while paths.is_within(ancestor, folder):
                    st = os.lstat(fsops.long_path(ancestor))
                    if fsops.st_is_link(st) or getattr(st, 'st_file_attributes', 0) & winapi.CLOUD_ATTRIBUTES:
                        safe = False
                        break
                    if paths.key(ancestor) == paths.key(folder):
                        break
                    ancestor = os.path.dirname(ancestor)
                if not safe:
                    return None
                before = os.lstat(fsops.long_path(p))
                if not stat.S_ISREG(before.st_mode) or before.st_size != info.file_size:
                    continue
                crc, size = 0, 0
                with open(fsops.long_path(p), 'rb') as fh:
                    while block := fh.read(min(1024 * 1024, info.file_size - size + 1)):
                        fsops.check_cancel(cancel)
                        size += len(block)
                        if size > info.file_size:
                            return False
                        crc = zlib.crc32(block, crc)
                after = os.lstat(fsops.long_path(p))
                if size == info.file_size and crc == info.CRC and before.st_mtime_ns == after.st_mtime_ns:
                    return True
            except OSError:
                continue
        return False
    for info in infos:
        fsops.check_cancel(cancel)
        verified = found(info)
        if verified is not True:
            return verified, len(infos)
    return True, len(infos)


def _best_app(name: str, index: list[dict]) -> dict | None:
    best, score = None, 0
    for app in index:
        for k in app.get('product_keys') or app['keys']:
            if not k or len(k) < 2:
                continue
            if name == k:
                s = 3
            elif len(name) >= 4 and len(k) >= 4 and (k.startswith(name) or name.startswith(k)):
                s = 2
            else:
                continue
            if s > score:
                best, score = app, s
    return best


def _years(days: float) -> str:
    if days >= 365:
        return f'{days / 365:.1f} 年'.replace('.0 年', ' 年')
    return f'{int(days)} 天'


def _category_hint(cat: str) -> str:
    return {'video': '，如果是珍贵的视频可以移到移动硬盘', 'disk': '，系统镜像可以随时重新下载',
            'archive': '，旧压缩包', 'installer': '，旧安装包', 'image': ''}.get(cat, '')
