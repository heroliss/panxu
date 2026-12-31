"""演练环境 (simulation): a fake Windows installation for safe end-to-end testing.

``python run.py --sandbox`` (or ``PanXu.exe --sandbox``) builds a folder that
looks like a lived-in Windows PC — a C:\\ and a D:\\ with Windows, Program
Files, a user profile full of caches, downloads, duplicates and old document
versions — plus a fake registry (startup items, installed programs), fake
services and a Recycle Bin. Every base folder (%SystemRoot%, %USERPROFILE%,
...) points inside it, the protection policy refuses anything outside it, and
system changes (registry, services, DISM, cleanmgr, uninstallers) are applied
to the fake state only.

The desktop sample contains only bounded, ordinary data files. Tests that need
realistic sparse sizes or executable-shaped placeholders opt into FullSandbox
from tools.sandbox_fixtures, which is never imported by the shipped program.
"""
from __future__ import annotations

import io
import json
import os
import random
import shutil
import threading
import time
import uuid
import zipfile

from . import paths, winapi

MARKER = paths.SANDBOX_MARKER  # also how the scans recognise a kept 演练环境
MARKER_TEXT = 'PanXu simulation. Safe to delete.'
USER = 'demo'
OTHER_USER = '家人'   # a second account: its files show up only with 「检查其他账户的个人文件」
KB, MB, GB = 1024, 1024 ** 2, 1024 ** 3
DAY = 86400.0

HKCU, HKLM = 'HKCU', 'HKLM'
RUN = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN32 = r'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'
APPROVED = r'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved'
UNINSTALL = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
UNINSTALL32 = r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'

DRIVES = {'C': ('演练系统盘', 256 * GB, 168 * GB), 'D': ('演练数据盘', 1024 * GB, 410 * GB)}  # label, total, base used


# ---------------------------------------------------------------------------
# small document builders (real content, so content previews can be tested)
# ---------------------------------------------------------------------------

def _sample_invoice(size):
    """A real, self-contained one-page receipt for the Windows PDF preview."""
    content = b'\n'.join((
        b'0.945 0.962 0.99 rg 0 0 360 480 re f 1 1 1 rg 22 24 316 432 re f',
        b'0.14 0.34 0.75 rg 22 372 316 84 re f',
        b'1 1 1 rg BT /F1 22 Tf 44 412 Td (INVOICE) Tj ET',
        b'BT /F1 9 Tf 44 391 Td (PANXU    /    LOCAL DEMO) Tj ET',
        b'0.12 0.20 0.31 rg BT /F1 12 Tf 44 322 Td (STUDIO) Tj 189 0 Td (2026) Tj ET',
        b'0.84 0.89 0.96 rg 44 298 272 2 re f 44 148 272 2 re f',
        *(b'44 %d %d 7 re f 260 %d 56 7 re f' % (270 - i * 26, 118 - 13 * i, 270 - i * 26) for i in range(4)),
        b'0.05 0.50 0.46 rg BT /F1 16 Tf 44 112 Td (TOTAL) Tj 180 0 Td (168.00) Tj ET',
        b'0.30 0.38 0.54 rg BT /F1 9 Tf 44 56 Td (SAMPLE  /  NOT FOR PAYMENT) Tj ET\n'))
    parts = [
        b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 360 480] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
        b'<< /Length %d >>\nstream\n' % len(content) + content + b'endstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, refs = io.BytesIO(), []
    out.write(b'%PDF-1.4\n')
    for number, part in enumerate(parts, 1):
        refs.append(out.tell())
        out.write(b'%d 0 obj\n' % number + part + b'\nendobj\n')
    table = (b'xref\n0 6\n0000000000 65535 f \n' + b''.join(b'%010d 00000 n \n' % p for p in refs)
             + b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n')
    trailer = b'0000000000\n%%EOF\n'
    xref = size - len(table) - len(trailer)
    return out.getvalue() + b' ' * (xref - out.tell()) + table + b'%010d\n%%%%EOF\n' % xref


def _sample_screen(size, *, landscape=False):
    """A small, real PNG so the duplicate preview exercises the platform codec even offline."""
    import struct
    import zlib
    from .icons import encode_png
    w, h = 720, 420
    bg, paper = b'\xee\xf3\xfb\xff', b'\xff\xff\xff\xff'
    cobalt, teal, rail = b'\x42\x77\xea\xff', b'\x22\xb3\x9d\xff', b'\x20\x35\x66\xff'
    image = bytearray(bg * w * h)

    def box(x, y, width, height, color):
        for row in range(y, y + height):
            pos = (row * w + x) * 4
            image[pos:pos + width * 4] = color * width

    box(0, 0, 115, h, rail)
    box(18, 28, 49, 15, paper)
    for n in range(5):
        box(18, 91 + n * 39, 73, 8, cobalt if n == 0 else bg)
    box(152, 31, 136, 17, rail)
    for i, color in enumerate((cobalt, teal, rail)):
        box(152 + i * 183, 80, 166, 73, color)
        box(170 + i * 183, 113, 67 + i * 15, 10, paper)
    box(152, 178, 532, 207, paper)
    for i, height in enumerate((50, 75, 55, 88, 114, 80, 100, 132, 96, 120, 152, 142)):
        box(181 + i * 40, 357 - height, 24, height, cobalt if i < 8 else teal)
    if landscape:
        # Horizontal runs keep this offline camera-roll fixture deterministic and compact.
        for y in range(h):
            box(0, y, w, 1, bytes((95 + y // 3, 162 + y // 5, 233, 255)))
            if abs(y - 128) <= 47:
                d = int((47 ** 2 - (y - 128) ** 2) ** 0.5)
                box(491 - d, y, 2 * d, 1, b'\xff\xed\xb7\xff')
            for peak, center, slope, color in ((154, 210, .44, b'\x66\xa8\xb3\xff'),
                                               (237, 575, .24, b'\x28\x6c\x84\xff'),
                                               (285, 0, .15, b'\x1b\x43\x68\xff')):
                if y >= peak:
                    radius = int((y - peak) / slope)
                    left = max(0, center - radius)
                    box(left, y, min(w, center + radius) - left, 1, color)
    png = encode_png(w, h, image)
    # Keep the existing simulated size with a private ancillary chunk before IEND.
    padding = b'paDd' + bytes(size - len(png) - 12)
    return png[:-12] + struct.pack('>I', len(padding) - 4) + padding + struct.pack('>I', zlib.crc32(padding)) + png[-12:]


def _xml_escape(text: str) -> str:
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            # fixed timestamps: identical inputs must give identical files (duplicates)
            info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED if name.endswith(('.png', '.jpg', '.bin')) else zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


def docx(paragraphs: list[str], pad: int = 0, seed: int = 0) -> bytes:
    body = ''.join(f'<w:p><w:r><w:t>{_xml_escape(p)}</w:t></w:r></w:p>' for p in paragraphs)
    members = {
        '[Content_Types].xml': b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               b'<Default Extension="xml" ContentType="application/xml"/></Types>',
        'word/document.xml': ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
                              f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>').encode('utf-8'),
    }
    if pad:
        members['word/media/image1.png'] = random.Random(seed).randbytes(pad)
    return _zip_bytes(members)


def pptx(slides: list[str], pad: int = 0, seed: int = 0) -> bytes:
    members = {'[Content_Types].xml': b'<?xml version="1.0"?><Types/>'}
    for i, text in enumerate(slides, 1):
        members[f'ppt/slides/slide{i}.xml'] = (
            '<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>'
            f'<a:p><a:r><a:t>{_xml_escape(text)}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>').encode('utf-8')
    if pad:
        members['ppt/media/image1.png'] = random.Random(seed).randbytes(pad)
    return _zip_bytes(members)


def xlsx(cells: list[str]) -> bytes:
    strings = ''.join(f'<si><t>{_xml_escape(c)}</t></si>' for c in cells)
    return _zip_bytes({
        '[Content_Types].xml': b'<?xml version="1.0"?><Types/>',
        'xl/sharedStrings.xml': ('<?xml version="1.0" encoding="UTF-8"?><sst xmlns="http://schemas.openxmlformats.org/'
                                 f'spreadsheetml/2006/main">{strings}</sst>').encode('utf-8'),
    })


# ---------------------------------------------------------------------------
# the layout
# ---------------------------------------------------------------------------

class _Spec:
    __slots__ = ('rel', 'size', 'data', 'age', 'atime_age', 'sparse')

    def __init__(self, rel, size=0, data=None, age=0.0, atime_age=None):
        self.rel = rel
        self.data = data
        self.size = len(data) if data is not None else size
        self.sparse = data is None and size >= 256 * KB
        self.age = age
        self.atime_age = age if atime_age is None else atime_age


def _layout() -> tuple[list[_Spec], list[tuple[str, float]]]:
    """Small data-only examples for a new desktop demo. Never materialize mock programs."""
    home = f'C/Users/{USER}'
    local = f'{home}/AppData/Local'
    files = []

    def sample(path, data, age):
        files.append(_Spec(path, data=data if isinstance(data, bytes) else data.encode('utf-8'), age=age))

    # These are the same real file readers and safety checks as the rest of the application.
    # Two copies have different names, one is needed by both a stylesheet and a Unity scene.
    album = 'D/资料/旅行画册'
    picture = _sample_screen(round(8.4 * MB), landscape=True)
    sample(f'{home}/Pictures/旅行/旅程.png', picture, 340)
    sample('D/下载/旅程.png', picture, 10)
    sample(f'{album}/Assets/封面.png', picture, 20)
    sample(f'{album}/package.json', '{"name":"travel-album","private":true}', 60)
    sample(f'{album}/界面.css', '.cover { background-image: url("Assets/封面.png"); }', 10)
    guid = '1234567890abcdef' * 2
    sample(f'{album}/Assets/封面.png.meta', f'fileFormatVersion: 2\nguid: {guid}\n', 10)
    sample(f'{album}/展台.unity', 'scene: {fileID: 45, guid: ' + guid + ', type: 3}', 10)
    sample(f'{album}/.github/workflows/export.yml', 'name: "封面.png"\n', 10)
    shot = _sample_screen(MB + 123)
    for folder in ('Desktop', 'Pictures'):
        sample(f'{home}/{folder}/季度汇报截图.png', shot, 265)
    receipt = _sample_invoice(MB + 555)
    sample(f'{home}/Downloads/发票.pdf', receipt, 200)
    sample(f'{home}/Downloads/发票(1).pdf', receipt, 190)
    pack = _zip_bytes({'季度汇报截图.png': shot, '说明.txt': '内部演练样例'.encode()})
    sample(f'{home}/Downloads/汇报材料.zip', pack, 110)
    sample('D/资料/归档/汇报材料.zip', pack, 100)
    draft = docx(['春季旅行手册', '露营地、火车站和集合时间。'], pad=1150 * KB, seed=8)
    sample(f'{home}/Documents/旅行手册.docx', draft, 240)
    sample(f'{home}/Documents/旅行手册(1).docx', draft, 239)
    sample(f'{home}/Documents/旅行手册_最终版.docx', docx(['春季旅行手册', '定稿，集合时间改为九点。']), 170)
    sample(f'{home}/Documents/项目A/需求文档_v1.docx', docx(['初版']), 450)
    sample(f'{home}/Documents/项目A/需求文档_v2.docx', docx(['新版']), 310)
    sample(f'{home}/Documents/行程.xlsx', xlsx(['日期', '地点', '备注']), 40)
    sample(f'{home}/Desktop/项目汇报.pptx', pptx(['第一季度项目汇报', '进度与计划']), 60)
    sample(f'{home}/Desktop/待办.txt', '1. 交报销单\n2. 备份照片\n', 10)
    sample(f'C/Users/{OTHER_USER}/Documents/作业/作文.docx', docx(['我的暑假']), 100)
    sample(f'{home}/Downloads/年度报告.pdf.part', b'incomplete' * 8192, 90)
    sample(f'{home}/Downloads/今日资料.zip.part', b'partial', 0)
    sample(f'{local}/Microsoft/Terminal Server Client/Cache/Cache0001.bin', b'frame' * (64 * KB), 35)
    sample(f'{local}/Temp/旧缓存.tmp', b'cache' * (100 * KB), 14)
    sample(f'{local}/Temp/正在编辑.tmp', b'in use', 0)
    sample(f'{local}/Temp/工程/package.json', '{}', 14)
    sample(f'{local}/Temp/工程/设计稿.txt', '演练中也应保护工程。', 14)
    sample(f'{local}/QuickView/Cache/preview.bin', b'picture' * (50 * KB), 30)
    sample(f'{local}/QuickView/config.ini', '[ui]\nskin=dark\n', 30)
    sample(f'{local}/Google/Chrome/User Data/Default/Cache/Cache_Data/data_1', b'web' * (200 * KB), 21)
    sample('C/Windows/Temp/日志.tmp', b'log\n' * (50 * KB), 28)
    sample('C/Windows/WinSxS/Temp/PendingDeletes/旧组件.bin', b'example' * (80 * KB), 90)
    sample('C/Windows/Logs/CBS/CbsPersist_20250101123000.log', b'example log\n' * 4096, 70)
    sample('C/Windows.old/Users/demo/Documents/升级前的笔记.txt', '先检查旧资料，再决定是否清理。', 180)
    sample('C/$WINDOWS.~BT/Sources/升级缓存.bin', b'data' * (60 * KB), 150)
    sample('D/Temp/渲染缓存/预览.tmp', b'frames' * (96 * KB), 20)

    # Application presence comes from the simulated registry and descriptions,
    # not files with executable, driver or installer extensions.
    for folder in ('Google/Chrome/Application', 'Tencent/WeChat', 'FooSoft', 'QuickView',
                   'Adobe/Acrobat DC', 'NVIDIA Corporation'):
        sample(f'C/Program Files/{folder}/演练说明.txt', '此处只保存演练说明。', 200)
    for folder in ('C/Program Files (x86)/Steam/steamapps/common/Hollow Knight',
                   f'{local}/Programs/Microsoft VS Code'):
        sample(f'{folder}/演练说明.txt', '此处只保存演练说明。', 80)
    empty_dirs = [(f'{home}/Desktop/新建文件夹', 300), (f'{home}/Documents/项目A/旧草稿', 180),
                  (f'{home}/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup', 300),
                  ('C/$Recycle.Bin', 400), ('C/Windows/System32', 1), ('C/ProgramData', 1),
                  ('C/System Volume Information', 1), ('C/Windows/CSC', 1)]
    if sum(f.size for f in files) > 48 * MB:
        raise RuntimeError('演练样例超出大小限制。')
    return files, empty_dirs


def _write_sample(path: str, spec: _Spec, now: float):
    if spec.data is None or spec.size > 9 * MB or os.path.splitext(path)[1].lower() not in {
            '', '.png', '.pdf', '.css', '.json', '.meta', '.unity', '.yml', '.zip', '.docx', '.xlsx', '.pptx',
            '.txt', '.part', '.tmp', '.bin', '.ini', '.log'}:
        raise RuntimeError('演练样例类型或大小无效。')
    with open(path, 'xb') as fh:
        fh.write(spec.data)
    # Preserve the real creation time. Only sample age is relevant to the cleaning rules.
    ts = now - spec.age * DAY
    os.utime(path, (ts, ts))


# ---------------------------------------------------------------------------
# fake system state (registry, services, version info)
# ---------------------------------------------------------------------------

def _state(native) -> dict:
    """``native(rel)`` turns 'C/Program Files/x' into an absolute path inside the sandbox."""
    u = f'C/Users/{USER}'
    L = f'{u}/AppData/Local'
    PF, PF86 = 'C/Program Files', 'C/Program Files (x86)'
    q = lambda rel: '"' + native(rel) + '"'  # noqa: E731

    reg = {HKCU: {}, HKLM: {}}

    def put(hive, key, name, value):
        reg[hive].setdefault(key, {})[name] = value

    put(HKCU, RUN, 'OneDrive', q(f'{L}/Microsoft/OneDrive/OneDrive.exe') + ' /background')
    put(HKCU, RUN, 'WeChat', q(f'{PF}/Tencent/WeChat/WeChat.exe') + ' -autorun')
    put(HKCU, RUN, 'Steam', q(f'{PF86}/Steam/steam.exe') + ' -silent')
    put(HKCU, RUN, 'FooSoftUpdater', q(f'{PF}/FooSoft/FooUpdate.exe') + ' --tray')
    put(HKCU, RUN, 'QuickViewHelper', q(f'{PF}/QuickView/QVHelper.exe') + ' /startup')
    put(HKCU, RUN, 'com.squirrel.slack.slack', q(f'{L}/slack/slack.exe') + ' --process-start-args --startup')
    put(HKLM, RUN, 'SecurityHealth', '%windir%\\system32\\SecurityHealthSystray.exe')
    put(HKLM, RUN, 'RtkAudUService', q('C/Windows/System32/RtkAudUService64.exe') + ' -background')
    put(HKLM, RUN32, 'Adobe ARM', q(f'{PF86}/Common Files/Adobe/ARM/1.0/AdobeARM.exe'))
    put(HKCU, APPROVED + '\\Run', 'Steam', {'__bin__': '03000000' + '00' * 8})

    apps = [
        (HKCU, UNINSTALL, 'OldPhotoDemo', '旧相册工具（失效登记示例）', '1.0', 'Demo Studio', '20200101',
         f'{PF}/OldPhotoDemo', q(f'{PF}/OldPhotoDemo/uninstall.exe')),
        (HKLM, UNINSTALL, 'Google Chrome', 'Google Chrome', '130.0.6723.92', 'Google LLC', '20240105',
         f'{PF}/Google/Chrome/Application', q(f'{PF}/Google/Chrome/Application/130.0.6723.92/Installer/setup.exe') +
         ' --uninstall --channel=stable --system-level'),
        (HKLM, UNINSTALL32, 'WeChat', '微信', '3.9.12.17', '腾讯科技(深圳)有限公司', '20240310', f'{PF}/Tencent/WeChat',
         q(f'{PF}/Tencent/WeChat/Uninstall.exe')),
        (HKLM, UNINSTALL, '{A1B2C3D4-1111-4222-8333-0123456789AB}', 'FooSoft 设计工具 2.3', '2.3.0', 'FooSoft Inc.',
         '20250508', f'{PF}/FooSoft', 'MsiExec.exe /I{A1B2C3D4-1111-4222-8333-0123456789AB}'),
        (HKLM, UNINSTALL32, 'QuickView', '快看图大师', '5.2.0.1180', 'Fastview Network Technology Co., Ltd.', '20250918',
         f'{PF}/QuickView', q(f'{PF}/QuickView/uninst.exe')),
        (HKLM, UNINSTALL32, 'Steam', 'Steam', '2.10.91.91', 'Valve Corporation', '20230601', f'{PF86}/Steam',
         q(f'{PF86}/Steam/uninstall.exe')),
        (HKLM, UNINSTALL, 'Steam App 367520', 'Hollow Knight', '', 'Team Cherry', '20230915',
         f'{PF86}/Steam/steamapps/common/Hollow Knight', '"steam://uninstall/367520"'),
        (HKLM, UNINSTALL, '{AC76BA86-1033-1033-7760-BC15014EA700}', 'Adobe Acrobat (64-bit)', '24.004.20219',
         'Adobe', '20250701', f'{PF}/Adobe/Acrobat DC', 'MsiExec.exe /I{AC76BA86-1033-1033-7760-BC15014EA700}'),
        (HKLM, UNINSTALL, 'PPRO_23_0', 'Adobe Premiere Pro 2023', '23.0', 'Adobe Inc.', '20230501', f'{PF}/Adobe',
         q(f'{PF86}/Common Files/Adobe/Adobe Desktop Common/HDBox/Uninstaller.exe') + ' --uninstall=1 --sapCode=PPRO'),
        (HKLM, UNINSTALL, 'AME_23_0', 'Adobe Media Encoder 2023', '23.0', 'Adobe Inc.', '20230501', f'{PF}/Adobe',
         q(f'{PF86}/Common Files/Adobe/Adobe Desktop Common/HDBox/Uninstaller.exe') + ' --uninstall=1 --sapCode=AME'),
        (HKLM, UNINSTALL32, 'cloudmusic', '网易云音乐', '3.0.1', 'NetEase', '20250301', '',
         q(f'{PF86}/Netease/CloudMusic/uninst.exe')),
        (HKCU, UNINSTALL, '{771FD6B0-FA20-440A-A002-3B3BAC16DC50}_is1', 'Microsoft Visual Studio Code (User)', '1.95.3',
         'Microsoft Corporation', '20251010', f'{L}/Programs/Microsoft VS Code',
         q(f'{L}/Programs/Microsoft VS Code/unins000.exe')),
        (HKLM, UNINSTALL, '{5af95fd8-a22e-458f-acee-c61bd787178e}',
         'Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.40.33810', '14.40.33810.0', 'Microsoft Corporation',
         '20240105', '', q('C/ProgramData/Package Cache/{9C1A2B3C-0000-4D2E-8F11-1234567890AB}/VC_redist.x64.exe') +
         ' /uninstall'),
        (HKLM, UNINSTALL, '{B2FE1952-0186-46C3-BAEC-A80AA35AC5B8}_Display.Driver', 'NVIDIA 图形驱动程序 566.36', '566.36',
         'NVIDIA Corporation', '20250920', f'{PF}/NVIDIA Corporation', q('C/Windows/System32/RunDll32.EXE') +
         ' "C:\\Program Files\\NVIDIA Corporation\\Installer2\\InstallerCore\\NVI2.DLL",UninstallPackage Display.Driver'),
    ]
    for hive, base, key, name, version, publisher, date, location, uninstall in apps:
        k = base + '\\' + key
        put(hive, k, 'DisplayName', name)
        if version:
            put(hive, k, 'DisplayVersion', version)
        put(hive, k, 'Publisher', publisher)
        put(hive, k, 'InstallDate', date)
        if location:
            put(hive, k, 'InstallLocation', native(location))
        put(hive, k, 'UninstallString', uninstall)
        if key.startswith('{') and 'MsiExec' in uninstall:
            put(hive, k, 'WindowsInstaller', 1)
    # entries real tools hide: system components and update packages
    put(HKLM, UNINSTALL + '\\{90160000-008C-0000-1000-0000000FF1CE}', 'DisplayName', 'Office 16 Click-to-Run Licensing Component')
    put(HKLM, UNINSTALL + '\\{90160000-008C-0000-1000-0000000FF1CE}', 'SystemComponent', 1)
    put(HKLM, UNINSTALL + '\\KB5044284', 'DisplayName', 'Update for Windows (KB5044284)')
    put(HKLM, UNINSTALL + '\\KB5044284', 'ParentKeyName', 'OperatingSystem')

    svc = lambda name, display, rel, args, start, status, desc, delayed=False: {  # noqa: E731
        'name': name, 'display_name': display, 'binpath': q(rel) + (' ' + args if args else ''),
        'start_type': start, 'status': status, 'description': desc, 'delayed': delayed}
    services = [
        svc('wuauserv', 'Windows Update', 'C/Windows/System32/svchost.exe', '-k netsvcs -p', 'manual', 'running',
            '启用检测、下载和安装 Windows 和其他程序的更新。'),
        svc('Spooler', 'Print Spooler', 'C/Windows/System32/spoolsv.exe', '', 'automatic', 'running', '后台处理打印作业。'),
        svc('WSearch', 'Windows Search', 'C/Windows/System32/SearchIndexer.exe', '/Embedding', 'automatic', 'running',
            '为文件、电子邮件和其他内容提供内容索引和搜索。', True),
        svc('DiagTrack', 'Connected User Experiences and Telemetry', 'C/Windows/System32/svchost.exe', '-k utcsvc -p',
            'automatic', 'running', '诊断和使用情况数据收集。'),
        svc('RtkAudioUniversalService', 'Realtek Audio Universal Service', 'C/Windows/System32/RtkAudUService64.exe', '',
            'automatic', 'running', 'Realtek Audio Universal Service'),
        svc('edgeupdate', 'Microsoft Edge Update Service (edgeupdate)', f'{PF86}/Microsoft/EdgeUpdate/MicrosoftEdgeUpdate.exe',
            '/svc', 'automatic', 'stopped', '使你的 Microsoft 软件保持最新状态。', True),
        svc('FooSoftLicense', 'FooSoft Licensing Service', f'{PF}/FooSoft/FooSoftSvc.exe', '', 'automatic', 'running',
            'FooSoft license validation'),
        svc('QVUpdateSvc', '快看图大师 更新服务', f'{PF}/QuickView/QVUpdateSvc.exe', '-service', 'automatic', 'running', ''),
        svc('Steam Client Service', 'Steam Client Service', f'{PF86}/Common Files/Steam/steamservice.exe', '/RunAsService',
            'manual', 'stopped', 'Steam Client Service'),
        svc('AdobeARMservice', 'Adobe Acrobat Update Service', f'{PF86}/Common Files/Adobe/ARM/1.0/armsvc.exe', '',
            'automatic', 'running', 'Adobe Acrobat Updater keeps your Adobe software up to date.'),
        svc('NVDisplay.ContainerLocalSystem', 'NVIDIA Display Container LS',
            f'{PF}/NVIDIA Corporation/Display.NvContainer/NVDisplay.Container.exe', '-s NVDisplay.ContainerLocalSystem',
            'automatic', 'running', 'Container service for NVIDIA root features'),
        svc('GoogleUpdaterService', 'Google Updater Service', f'{PF86}/Google/GoogleUpdater/updater.exe',
            '--system --windows-service', 'automatic', 'stopped', 'Keeps your Google software up to date.', True),
        svc('CoworkVMService', 'Claude', f'{PF}/WindowsApps/Claude_1.2.0.0_x64__pzs8sxrjxfjjc/app/resources/cowork-svc.exe',
            '', 'automatic', 'running', ''),
    ]

    info = {
        'chrome.exe': ('Google LLC', 'Google Chrome'), 'wechat.exe': ('Tencent', '微信'),
        'foosoft.exe': ('FooSoft Inc.', 'FooSoft 设计工具'), 'fooupdate.exe': ('FooSoft Inc.', 'FooSoft Update Helper'),
        'foosoftsvc.exe': ('FooSoft Inc.', 'FooSoft Licensing Service'),
        'quickview.exe': ('Fastview Network Technology Co., Ltd.', '快看图大师'),
        'qvhelper.exe': ('Fastview Network Technology Co., Ltd.', '快看图大师 资讯助手'),
        'qvupdatesvc.exe': ('Fastview Network Technology Co., Ltd.', '快看图大师 升级服务'),
        'steam.exe': ('Valve Corporation', 'Steam'), 'steamservice.exe': ('Valve Corporation', 'Steam Client Service'),
        'acrord32.exe': ('Adobe Inc.', 'Adobe Acrobat'), 'adobearm.exe': ('Adobe Inc.', 'Adobe Reader and Acrobat Manager'),
        'armsvc.exe': ('Adobe Inc.', 'Adobe Acrobat Update Service'), 'code.exe': ('Microsoft Corporation', 'Visual Studio Code'),
        'onedrive.exe': ('Microsoft Corporation', 'Microsoft OneDrive'),
        'securityhealthsystray.exe': ('Microsoft Corporation', 'Windows Security notification icon'),
        'rtkauduservice64.exe': ('Realtek Semiconductor', 'Realtek HD Audio Universal Service'),
        'nvdisplay.container.exe': ('NVIDIA Corporation', 'NVIDIA Container'),
        'svchost.exe': ('Microsoft Corporation', 'Host Process for Windows Services'),
        'spoolsv.exe': ('Microsoft Corporation', 'Spooler SubSystem App'),
        'searchindexer.exe': ('Microsoft Corporation', 'Microsoft Windows Search Indexer'),
        'updater.exe': ('Google LLC', 'Google Updater'), 'microsoftedgeupdate.exe': ('Microsoft Corporation', 'Microsoft Edge Update'),
    }
    return {
        'registry': reg,
        'services': services,
        'exe_info': {k: {'CompanyName': c, 'FileDescription': d, 'ProductName': d} for k, (c, d) in info.items()},
        'processes': ['msedge.exe', 'explorer.exe', 'claude.exe'],
        'process_paths': [native(f'{PF}/WindowsApps/Claude_1.2.0.0_x64__pzs8sxrjxfjjc/app/Claude.exe'),
                          native(f'{PF}/WindowsApps/Claude_1.2.0.0_x64__pzs8sxrjxfjjc/app/resources/cowork-svc.exe')],
        'admin': True,
        'recycle': [],
        'created': time.time(),
    }


# ---------------------------------------------------------------------------

class SandboxRegistry:
    """Same interface as startup.WinRegistry, backed by the sandbox state."""

    def __init__(self, sandbox: 'Sandbox'):
        self.sb = sandbox

    def _key(self, hive, path):
        keys = self.sb.state['registry'].get(hive, {})
        low = path.lower()
        for k in keys:
            if k.lower() == low:
                return k
        return None

    def values(self, hive, path):
        with self.sb.lock:
            k = self._key(hive, path)
            if k is None:
                return []
            return [(n, _decode(v)) for n, v in self.sb.state['registry'][hive][k].items()]

    def get(self, hive, path, name):
        for n, v in self.values(hive, path):
            if n.lower() == name.lower():
                return v
        return None

    def set_binary(self, hive, path, name, data: bytes):
        with self.sb.lock:
            k = self._key(hive, path) or path
            self.sb.state['registry'].setdefault(hive, {}).setdefault(k, {})[name] = {'__bin__': bytes(data).hex()}
            self.sb.save()

    def subkeys(self, hive, path):
        prefix = path.lower().rstrip('\\') + '\\'
        with self.sb.lock:
            out = []
            for k in self.sb.state['registry'].get(hive, {}):
                if k.lower().startswith(prefix):
                    rest = k[len(prefix):]
                    if rest and '\\' not in rest and rest not in out:
                        out.append(rest)
            return out

    def delete_key(self, hive, path):
        with self.sb.lock:
            k = self._key(hive, path)
            if k is not None:
                del self.sb.state['registry'][hive][k]
                self.sb.save()

    def delete_value(self, hive, path, name):
        with self.sb.lock:
            k = self._key(hive, path)
            if k is not None:
                self.sb.state['registry'][hive][k].pop(name, None)
                self.sb.save()


def _decode(value):
    if isinstance(value, dict) and '__bin__' in value:
        return bytes.fromhex(value['__bin__'])
    return value


class DemoAccounts:
    """Models the account chooser in memory. Never launches a browser or opens a real account vault."""
    def __init__(self):
        self.accounts = []
        self.welcomed = False

    def status(self):
        return {'accounts': [dict(row) for row in self.accounts]}

    def marker(self, ident):
        return next((row['id'] for row in self.accounts if row['id'] == ident and row['enabled']), '')

    def connection_state(self, ident):
        return self.marker(ident), 0

    def login(self, ident, cancel):
        if not ident:
            ident = f'demo-{len(self.accounts) + 1}'
            self.accounts.append({'id': ident, 'label': '演练账号 ' + str(len(self.accounts) + 1)})
        for row in self.accounts:
            if row['id'] == ident:
                row.update(enabled=True, signed_in=True, paused=False)
        first, self.welcomed = not self.welcomed, True
        return {**self.status(), 'selected': ident, 'welcome': first}

    def logout(self, ident):
        for row in self.accounts:
            if row['id'] == ident:
                row.update(enabled=False, signed_in=False)
        return {**self.status(), 'revoked': True}


class DemoModel:
    """Scripted answers for the desktop simulation and offline developer tests."""

    def __init__(self, ai):
        from .ai_client import Usage
        self.usage = Usage()
        self.model = ai.get('model') or '演练内置模型'
        self.preset = ai.get('preset')

    def list_models(self):
        if self.preset == 'chatgpt':
            return [{'id': 'demo-text', 'name': '示例文字模型'}, {'id': 'demo-fast', 'name': '示例快速模型'}]
        if self.preset in ('ollama', 'lmstudio', 'local'):
            return ['demo-local', 'demo-local-small']
        return ['demo-api', 'demo-api-small']

    def complete_json(self, system, user):
        self.usage.add({})
        out = []
        if '\n' not in user:
            return {'ok': True}
        for row in json.loads(user.split('\n', 1)[1]):
            if 'subdirs' in row:
                low = row['path'].lower()
                cache = any(w in low for w in ('unity', 'playwright', 'cache'))
                out.append({
                    'id': row['id'],
                    'verdict': 'clean' if cache else 'review',
                    'app': 'Unity' if 'unity' in low else '',
                    'reason': '程序自动生成的缓存目录，清理后下次使用时会重新生成' if cache else '目录中可能包含个人或配置数据，建议先打开确认',
                    'effect': '首次重新打开相关程序或工程时会稍慢' if cache else '',
                    'confidence': 0.85 if cache else 0.5,
                })
            elif 'group' in row:
                out.append({'id': row['id'], 'verdict': 'review', 'what': '个人文档或下载文件',
                            'reason': '属于个人文件，请确认不再需要后再移到回收站'})
            elif 'copies' in row:  # duplicates: keep the first copy, the loose ones may go
                out.append({'id': row['id'], 'copies': [
                    {'n': c['n'],
                     'verdict': 'keep' if c['n'] == 1 else 'careful' if c.get('place') else 'delete',
                     'reason': ('保留这一份副本' if c['n'] == 1
                                else '位于程序或工程目录内，删除前请确认是否仍被引用' if c.get('place')
                                else '零散重复副本，另一处已有内容相同的文件')}
                    for c in row['copies']]})
            elif row.get('type') == '系统服务':  # updaters need not start at boot
                is_updater = 'update' in row['name'].lower() or '更新' in row['name']
                out.append({'id': row['id'],
                            'what': '软件后台自动更新服务' if is_updater else '程序运行所需服务',
                            'reason': '改为手动启动后，仍可在对应软件内正常检查更新' if is_updater else '相关程序功能可能依赖此服务，建议保持当前设置',
                            'suggestion': 'disable' if is_updater else 'keep'})
            elif row.get('type') == '已安装的程序':  # the ad-ridden viewer may go
                is_adware = row['name'] == '快看图大师'
                out.append({'id': row['id'],
                            'what': '第三方看图软件' if is_adware else '常用软件或运行组件',
                            'reason': '带有常驻更新服务与资讯组件，平时不用可以考虑卸载' if is_adware else '日常使用或被其他程序依赖，建议保留',
                            'suggestion': 'uninstall' if is_adware else 'keep'})
            else:
                out.append({'id': row['id'], 'what': '随系统登录自启的程序', 'suggestion': 'optional',
                            'reason': '关闭开机自启后开机更快，需要时手动打开即可'})
        return {'results': out}

    def chat(self, system, messages):
        self.usage.add({})
        q = (messages[-1].get('content') if messages else '') or ''
        raw = system.partition('\n<context>\n')[2].partition('\n</context>')[0]
        if raw:
            try:
                about = json.loads(raw).get('about', {})
            except (ValueError, AttributeError):
                about = {}
            if isinstance(about, dict) and about.get('type') == '进程快照':
                return ('（演练模拟回答）本地推测它属于「' + about.get('本地推测类别', '待核实的桌面应用') +
                        '」。占用较高不一定是异常。先检查正在编辑的内容和传输任务，保存后再按需正常退出。')
            if isinstance(about, dict) and about.get('type') == '性能快照':
                focus = about.get('本次关注')
                if focus in ('CPU', 'GPU'):
                    cpu = focus == 'CPU'
                    label = 'CPU 使用率' if cpu else '最忙 GPU 引擎'
                    temp = 'CPU 封装温度' if cpu else '可读 GPU 最高主温度'
                    answer = '（演练模拟回答）' + label + '为 ' + about.get(label, '未知') + '。'
                    if focus + ' 样本均值' in about:
                        answer += '有效样本平均 ' + about[focus + ' 样本均值'] + '，峰值 ' + about[focus + ' 观测峰值'] + '。'
                    if temp in about:
                        answer += temp + '为 ' + about[temp] + '。单次温度不足以判断过热，请比较任务开始和结束后的变化。'
                        if not cpu:
                            answer += '多张显卡时，最忙引擎和最高温度可能来自不同显卡。'
                    elif '温度' in q or '散热' in q:
                        answer += '这份快照没有对应的温度，无法据此判断散热。可以在监控选项中添加温度指标，等待读数后重新查看。'
                    else:
                        answer += ('可在应用列表按 CPU 排序，核对正在进行的工作。' if cpu else
                                   '最忙引擎可能在处理视频或渲染，短暂升高可以先观察。')
                    return answer
                if focus in ('磁盘读写', '网络收发'):
                    disk = focus == '磁盘读写'
                    value = about.get('磁盘读写合计' if disk else '网络传输合计')
                    return ('（演练模拟回答）' + focus + ('合计为 ' + value if value else '暂时没有有效读数') +
                            '。' + ('单看速度不能判断排队时间，请核对复制和同步任务。' if disk else
                                    '局域网和虚拟网卡也可能计入，速度无法反映延迟。'))
                return ('（演练模拟回答）当前可用内存为 ' + about.get('可用内存', '未知') +
                        '。Windows 会按需复用待机缓存。观察内存趋势，只有持续紧张时才需要考虑整理已允许的空闲应用。'
                        '缩减工作集不会降低已提交量，重新切换到应用时可能稍慢。')
            if isinstance(about, dict) and about.get('type') == '垃圾清理规则':
                return '（演练模拟回答）' + '\n'.join(about[k] for k in ('name', 'description', 'note')
                                               if isinstance(about.get(k), str) and about[k])
        if '卸载' in q:
            return '（演练模拟回答）这是一个示例程序。如果平时不用，可以点击「卸载…」运行它自带的卸载程序。'
        if '禁用' in q or '服务' in q:
            return '（演练模拟回答）禁用或改为手动启动后不会随开机自动运行，需要用到对应软件时仍可正常使用，且随时可在「操作记录」中撤销。'
        return '（演练模拟回答）程序和工程文件请先保留。个人文件请确认有备份且不再需要，优先移入回收站。'

    def complete(self, system, user, want_json=False):
        if want_json:
            return json.dumps(self.complete_json(system, user), ensure_ascii=False)
        return self.chat(system, [{'role': 'user', 'content': user}])


class DemoResources:
    """A repeatable, completely local desktop. Even the working-set operation is simulated."""
    cores = 8

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.metrics = self.desktop = self
        self.started = clock()
        self.working = {1104: 2360, 2096: 1480, 3312: 910, 4008: 442, 5712: 196, 6232: 138}
        self.trimmed = 0
        self.exited = set()

    def own_memory(self):
        return dict(host=70 * MB, views=125 * MB, count=6, partial=False)

    def memory(self):
        return dict(total=16 * GB, available=(3680 + self.trimmed) * MB,
                    commit=19 * GB, limit=32 * GB, cache=3 * GB, nonpaged=530 * MB,
                    processes=217, threads=3280)

    def sample(self, at=None):
        import math
        t = (at if at is not None else self.clock()) - self.started
        def wave(period):
            return (1 + math.sin(t / period)) / 2
        m = self.memory()
        m['available'] += int((wave(7) * 1180 + wave(1.8) * 420 - 600) * MB)
        return dict(m, cpu=round(9 + 28 * wave(4) + 8 * wave(0.65), 1), gpu=round(12 + 20 * wave(8), 1),
                    dedicated=2640 * MB, shared=248 * MB,
                    read=int((3 + wave(1.5) * 16) * MB), write=int(wave(2) * 4 * MB),
                    send=int(wave(3) * 240 * KB), receive=int(wave(2.6) * 6 * MB))

    def extras(self, keys):
        values = {'cpu_temp': 61.5, 'gpu_temp': 54.2, 'battery': 86}
        return {key: values[key] for key in keys.intersection(values)}

    def apps(self, restrict=None, at=None):
        from .resource_policy import App
        t = (at if at is not None else self.clock()) - self.started + 400
        apps = [(1104, '创作工作台.exe', False, 'foreground'), (2096, '示例浏览器.exe', True, ''),
                (3312, '渲染助手.exe', True, 'busy'), (4008, '素材查看器.exe', True, ''),
                (5712, 'PanXu.exe', False, 'panxu'), (6232, '系统桌面.exe', False, 'system')]
        return [App(pid, pid * 100, 'C:\\Demo\\' + name, self.working[pid] * MB, (self.working[pid] + 315) * MB,
                    t * {'busy': 1.2, 'foreground': 0.8}.get(state, 0.001), 10 * KB, mini,
                    state == 'foreground', state if state in ('panxu', 'system') else '')
                for pid, name, mini, state in apps if pid not in self.exited and (restrict is None or pid in restrict)]

    def inspect_desktop(self, app, operation='', expected=None):
        # No native APIs even for a deliberately unresponsive test app.
        current = next((a for a in self.apps() if a.identity == app.identity), None)
        if not current:
            raise OSError('Demo window changed')
        window = (app.pid, 1)
        if not operation:
            children = ([dict(name='网页渲染.exe', pid=9712, working=251 * MB)] if app.pid == 2096 else [])
            return dict(window=window, windows=1, block='演练中的前台应用，请先保存工作。' if current.foreground else '',
                        children=children, omitted=0, handles=222, threads=17, started=int(time.time() - 3900),
                        product='盘序演练应用', company='Liss · 虚构示例', description_file='仅供演练，不操作真实进程')
        if current.protected or current.foreground or expected != window or operation not in ('close', 'force'):
            raise OSError('Demo window unavailable')
        if app.pid != 2096 or operation == 'force':
            self.exited.add(app.pid)
        return dict(exited=app.pid in self.exited)

    def seed(self, monitor, now):
        if not monitor._history:
            for dt in range(120, 0, -2):
                monitor._reading(now - dt, self.sample(now - dt))
        if not monitor._policy.entries:
            for dt in range(200, 0, -4):
                monitor._policy.observe(self.apps(at=now - dt), now - dt, True)

    def trim(self, app, sampled):
        if app.pid not in (2096, 4008):
            return 'denied', None, None
        before = self.working[app.pid]
        self.working[app.pid] = min(128, before)
        self.trimmed += (before - self.working[app.pid]) // 2
        return 'ok', before * MB, self.working[app.pid] * MB

    def close(self):
        pass


class Sandbox:
    layout = staticmethod(_layout)
    write_sample = staticmethod(_write_sample)

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.allow_live_model = False  # opt-in from the two --live developer harnesses only
        self.lock = threading.RLock()
        self.state: dict = {}
        self.registry = SandboxRegistry(self)

    # -- paths ------------------------------------------------------------------------
    def native(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split('/'))

    @property
    def drive_roots(self) -> list[str]:
        return [self.native(d) for d in DRIVES]

    def env(self) -> dict:
        home = self.native(f'C/Users/{USER}')
        local = os.path.join(home, 'AppData', 'Local')
        c = self.native('C')
        return {
            'SystemDrive': c, 'SystemRoot': os.path.join(c, 'Windows'), 'ProgramFiles': os.path.join(c, 'Program Files'),
            'ProgramFiles(x86)': os.path.join(c, 'Program Files (x86)'), 'ProgramData': os.path.join(c, 'ProgramData'),
            'USERPROFILE': home, 'LOCALAPPDATA': local, 'APPDATA': os.path.join(home, 'AppData', 'Roaming'),
            'TEMP': os.path.join(local, 'Temp'), 'PUBLIC': os.path.join(c, 'Users', 'Public'),
            'LOCALLOW': os.path.join(home, 'AppData', 'LocalLow'),
            'PIP_CACHE_DIR': self.native('D/ToolCache/pip'), 'NPM_CONFIG_CACHE': self.native('D/ToolCache/npm'),
            'NUGET_HTTP_CACHE_PATH': self.native('D/ToolCache/NuGet/http'),
            'NUGET_PACKAGES': self.native('D/ToolCache/NuGet/packages'),
            'UPM_CACHE_ROOT': self.native('D/ToolCache/Unity'),
        }

    # -- lifecycle --------------------------------------------------------------------
    def exists(self) -> bool:
        return os.path.isfile(os.path.join(self.root, MARKER))

    def _check_layout(self, *, fresh=False):
        """Only claim a new empty directory, or reopen a complete PanXu simulation."""
        from . import fsops
        parent = self.root
        while not os.path.lexists(parent):
            above = os.path.dirname(parent)
            if above == parent:
                raise RuntimeError('演练位置不可访问，请另选本机空文件夹。')
            parent = above
        if (not os.path.isdir(parent) or fsops.has_reparse_ancestor(parent)
                or self.root == os.path.dirname(self.root)):
            raise RuntimeError('请在普通本机空文件夹中演练，避开磁盘根目录、链接和云端占位目录。')
        if fresh:
            if os.path.isdir(self.root):
                with os.scandir(self.root) as entries:
                    if next(entries, None) is not None:
                        raise RuntimeError('该目录已有文件，未对它做任何更改。请另选空文件夹。')
            return
        # Validate all drives and the simulation profile before touching the first one.
        for child in [*DRIVES, 'data', MARKER, 'state.json', 'state.json.tmp']:
            target = self.native(child)
            if os.path.lexists(target) and fsops.has_reparse_ancestor(target):
                raise RuntimeError('演练目录中存在链接或无法核对的位置，请另选空文件夹。')
        if (not self.exists() or not os.path.isfile(self.native('state.json'))
                or not all(os.path.isdir(d) for d in self.drive_roots)):
            raise RuntimeError('演练标记或模拟磁盘不完整，原文件夹已保留。请另选空文件夹。')
        with open(self.native(MARKER), encoding='utf-8') as fh:
            if fh.read(100).strip() != MARKER_TEXT:
                raise RuntimeError('无法确认这个演练目录的用途，原文件夹已保留。')

    def ensure(self) -> 'Sandbox':
        if not self.exists():
            self.build()
        else:
            self._check_layout()
            self.load()
        return self

    def load(self):
        with self.lock:
            with open(os.path.join(self.root, 'state.json'), encoding='utf-8') as fh:
                state = json.load(fh)
            if (not isinstance(state, dict) or not isinstance(state.get('registry'), dict)
                    or not isinstance(state.get('services'), list) or not isinstance(state.get('recycle'), list)):
                raise RuntimeError('演练状态不完整，原文件夹已保留。')
            self.state = state

    def save(self):
        with self.lock:
            tmp = os.path.join(self.root, 'state.json.tmp')
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump(self.state, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, os.path.join(self.root, 'state.json'))

    def reset(self):
        """Delete the simulated drives and build them again (settings and history are kept)."""
        with self.lock:
            self._check_layout()
            self.load()
            for d in list(DRIVES) + ['state.json']:
                target = os.path.join(self.root, d)
                if os.path.isdir(target):
                    shutil.rmtree(target, onerror=_force_remove)
                elif os.path.exists(target):
                    os.remove(target)
            if any(os.path.lexists(path) for path in self.drive_roots):
                raise RuntimeError('模拟磁盘仍被占用，未写入新的演练文件。')
            self._populate()

    def build(self):
        with self.lock:
            self._check_layout(fresh=True)
            os.makedirs(self.root, exist_ok=True)
            with open(os.path.join(self.root, MARKER), 'x', encoding='utf-8') as fh:
                fh.write(MARKER_TEXT + '\n')
            self._populate()

    def _populate(self):
        with self.lock:
            now = time.time()
            files, empty_dirs = self.layout()
            dir_ages: dict[str, float] = {}
            for spec in files:
                path = self.native(spec.rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                self.write_sample(path, spec, now)
                parent = os.path.dirname(path)
                while parent.startswith(self.root) and parent != self.root:
                    dir_ages[parent] = min(dir_ages.get(parent, spec.age), spec.age)
                    parent = os.path.dirname(parent)
            for rel, age in empty_dirs:
                path = self.native(rel)
                os.makedirs(path, exist_ok=True)
                dir_ages[path] = age
            for d in self.drive_roots:
                os.makedirs(d, exist_ok=True)
            # folders carry the age of their newest content, deepest first
            for path in sorted(dir_ages, key=len, reverse=True):
                ts = now - dir_ages[path] * DAY
                os.utime(path, (ts, ts))
            self.state = _state(lambda rel: self.native(rel))
            self.save()

    # -- winapi hooks -----------------------------------------------------------------
    @staticmethod
    def resources():
        return DemoResources()

    @staticmethod
    def chatgpt_accounts():
        return DemoAccounts()

    @staticmethod
    def simulated_model(ai, key, purpose):
        from .ai_client import AIError, PRESET_BY_ID
        preset = PRESET_BY_ID.get(ai.get('preset'), {})
        if preset.get('requires_login') and not key:
            raise AIError('请先在演练环境中模拟登录')
        if preset.get('needs_key', True) and not key:
            raise AIError('请在演练中填写模拟 API Key，无需真实密钥')
        if purpose != 'models' and not ai.get('model'):
            raise AIError('请选择演练模型')
        return DemoModel(ai)

    def ai_probe(self, ai, key):
        """Fixed fake connectivity response; the simulation never calls a model endpoint."""
        if self.state.get('ai_connection_error'):
            from .ai_client import AIError
            raise AIError('演练模型连接失败')
        return {'reply': {'ok': True}, 'usage': {'requests': 1}, 'model': ai.get('model') or '演练内置模型'}

    def unrestricted_network(self):
        return not self.state.get('metered_network', False)

    def simulate_download(self, package, job):
        """No network, executable file, host cache or filesystem side effect."""
        for step in range(1, 7):
            if job.cancel.wait(.25):
                from .fsops import Cancelled
                raise Cancelled()
            job.update(stage='transfer', received=package['size'] * step // 6, total=package['size'])
        return {**package, 'simulated': True}

    def update_probe(self, current_version: str) -> dict:
        """Simulated GitHub release payload; the simulation never contacts GitHub."""
        if self.state.get('update_error'):
            from .updater import UpdateError
            raise UpdateError('演练网络未连接')
        custom = self.state.get('update_payload')
        if isinstance(custom, dict):
            return custom
        tag = f'v{current_version}'
        name = f'PanXu-{current_version}-win-x64.zip'
        return {
            'draft': False,
            'prerelease': False,
            'tag_name': tag,
            'published_at': '2026-11-18T00:00:00Z',
            'body': '- 当前已是最新正式版',
            'assets': [{
                'name': name,
                'state': 'uploaded',
                'size': 16_254_835,
                'browser_download_url': f'https://github.com/heroliss/panxu/releases/download/{tag}/{name}',
            }],
        }

    def create_shortcut(self, lnk_path: str, target: str, working_dir: str = '', arguments: str = '',
                        icon: str = '', description: str = '') -> None:
        if not paths.is_within(lnk_path, self.root):
            raise PermissionError('演练环境只能创建演练目录内的快捷方式')
        os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
        with open(lnk_path, 'x', encoding='utf-8') as fh:
            json.dump({'target': target, 'working_dir': working_dir, 'arguments': arguments,
                       'icon': icon, 'description': description}, fh, ensure_ascii=False)

    def is_admin(self) -> bool:
        return bool(self.state.get('admin', True))

    def known_folder(self, name: str) -> str:
        names = {'desktop': 'Desktop', 'documents': 'Documents', 'downloads': 'Downloads', 'pictures': 'Pictures',
                 'videos': 'Videos', 'music': 'Music'}
        return self.native(f'C/Users/{USER}/{names[name]}')

    def file_version_info(self, path: str) -> dict:
        if not path:
            return {}
        name = path.replace('\\', '/').rsplit('/', 1)[-1].strip('"').lower()
        return dict(self.state.get('exe_info', {}).get(name, {}))

    def has_program(self, path: str) -> bool:
        """Virtual metadata for the desktop only, never permission to execute a file."""
        return bool(path and any(paths.is_within(path, root) for root in self.drive_roots)
                    and self.file_version_info(path))

    def processes(self) -> set[str]:
        return {p.lower() for p in self.state.get('processes', [])}

    def process_paths(self) -> list[str]:
        """Full paths of the simulated running programs (itemfacts.running_programs)."""
        return list(self.state.get('process_paths', []))

    def recycle_dir(self, drive: str = 'C') -> str:
        if drive not in DRIVES:
            raise ValueError('不是演练磁盘')
        return self.native(f'{drive}/$Recycle.Bin/S-1-5-21-1000')

    # like a real Recycle Bin that is too small for an item, and a user who answers Windows' 「直接删除?」 with yes:
    # anything larger than this many bytes is deleted for good (None: everything fits)
    recycle_limit: int | None = None

    def recycle_paths(self, items: list[str]) -> tuple[int, bool]:
        with self.lock:
            for path in items:
                if not os.path.lexists(path):
                    continue
                drive = next((d for d in DRIVES if paths.is_within(path, self.native(d))), None)
                if drive is None:
                    continue  # never move anything from outside the simulation
                bin_dir = self.recycle_dir(drive)
                os.makedirs(bin_dir, exist_ok=True)
                size = _tree_size(path)
                if self.recycle_limit is not None and size > self.recycle_limit:
                    shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)
                    continue
                ident = uuid.uuid4().hex[:8].upper()
                stored = os.path.join(bin_dir, '$R' + ident + os.path.splitext(path)[1])
                try:
                    os.rename(path, stored)   # all or nothing, like the real Recycle Bin: a file in use stops it
                except OSError:
                    return 124, False         # and, like the shell, the rest of the batch is not touched
                self.state.setdefault('recycle', []).append({'id': ident, 'original': path, 'stored': stored,
                                                             'time': time.time(), 'size': size})
                self.save()  # after each one: stopped half way, every moved file can still be restored
        return 0, False

    def programs_using(self, files: list[str]) -> list[str]:
        """Like winapi.programs_using. ``state['in_use']``: {folder: program name} -- a simulated program that
        has the files of that folder open (none by default; tests and demos set it)."""
        held = self.state.get('in_use') or {}
        return sorted({name for folder, name in held.items() if any(paths.is_within(f, folder) for f in files)})

    def recycled_since(self, since: float) -> set[str]:
        """Like winapi.recycled_since: the original paths put into the bin since then."""
        with self.lock:
            return {r['original'] for r in self.state.get('recycle', []) if r.get('time', 0) >= since - 2}

    def _bin_location(self, row):
        ident = row['id']
        original = row['original']
        drive = next((d for d in DRIVES if paths.is_within(original, self.native(d))), None)
        if (not drive or not isinstance(ident, str) or len(ident) != 8 or not ident.isalnum()
                or os.path.abspath(original) != original or original == self.native(drive)
                or paths.is_within(original, self.native(drive + '/$Recycle.Bin'))):
            return None
        expected = os.path.join(self.recycle_dir(drive), '$R' + ident + os.path.splitext(original)[1])
        return expected if row['stored'] == expected else None

    def recovery_records(self, root, since, until, deadline):
        from . import fsops
        with self.lock:
            for row in self.state.get('recycle', []):
                if time.monotonic() >= deadline:
                    raise TimeoutError
                if not since - .005 <= row['time'] <= until or not paths.is_within(row['original'], root):
                    continue
                stored = self._bin_location(row)
                if stored and not fsops.path_issue(stored):
                    yield row['original'], row['time'], row['id']
            # In the simulator only, a receipt with no active ID means our own
            # restore succeeded. Never infer this from an absent payload.
            for original, deleted in self.state.get('restored', []):
                if time.monotonic() >= deadline:
                    raise TimeoutError
                if since - .005 <= deleted <= until and paths.is_within(original, root):
                    yield original, deleted, None

    def recycle_bin_info(self, root: str | None = None) -> tuple[int, int]:
        with self.lock:
            rows = [r for r in self.state.get('recycle', []) if os.path.lexists(r['stored'])
                    and (root is None or paths.is_within(r['original'], root))]
            return sum(r['size'] for r in rows), len(rows)

    def recycle_items(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.state.get('recycle', []) if os.path.lexists(r['stored'])][::-1]

    def restore(self, ident: str) -> str:
        with self.lock:
            row = next((r for r in self.state.get('recycle', []) if r['id'] == ident), None)
            from . import fsops
            if row is None:
                raise FileNotFoundError('回收站里没有这一项')
            stored = self._bin_location(row)
            if not stored or fsops.path_issue(stored):
                raise PermissionError('无法核对演练回收站中的这一项，已保留现状')
            parent = os.path.dirname(row['original'])
            if fsops.path_issue(parent, directory=True) not in (None, 'missing'):
                raise PermissionError('无法核对原目录，已保留现状')
            os.makedirs(parent, exist_ok=True)
            if fsops.path_issue(parent, directory=True) or os.path.lexists(row['original']):
                raise FileExistsError('原位置已经有同名文件或目录，未覆盖')
            os.rename(stored, row['original'])
            self.state['recycle'].remove(row)
            restored = self.state.setdefault('restored', [])
            restored.append([row['original'], row['time']])
            del restored[:-2000]
            self.save()
            return row['original']

    def empty_recycle_bin(self, root: str | None = None) -> bool:
        from . import fsops
        with self.lock:
            for drive in DRIVES:
                if root is not None and not paths.is_within(root, self.native(drive)):
                    continue
                bin_dir = self.recycle_dir(drive)
                if os.path.isdir(bin_dir):
                    fsops.delete_path(bin_dir)
            if root is None:
                self.state['recycle'] = []
            else:
                self.state['recycle'] = [r for r in self.state.get('recycle', []) if not paths.is_within(r['original'], root)]
            self.save()
            return True

    def disk_usage(self, root: str):
        import collections
        usage = collections.namedtuple('usage', 'total used free')
        for letter, (_, total, base) in DRIVES.items():
            drive = self.native(letter)
            if paths.is_within(root, drive):
                used = min(total, base + _tree_size(drive))
                return usage(total, used, total - used)
        raise OSError('磁盘不存在')

    def local_preview_drive(self, path: str) -> bool:
        return any(paths.is_within(path, root) for root in self.drive_roots)

    def drives(self) -> list[dict]:
        out = []
        for letter, (label, _, _) in DRIVES.items():
            root = self.native(letter)
            u = self.disk_usage(root)
            out.append({'root': root + os.sep, 'label': label, 'fstype': 'NTFS', 'total': u.total, 'used': u.used,
                        'free': u.free, 'system': letter == 'C', 'removable': False, 'fixed': True, 'letter': letter + ':'})
        return out

    def file_allocation_size(self, path: str) -> int:
        """Pretend sparse fixtures occupy their logical size on the fake PC.

        Never query a path outside the simulation, including a link's target.
        """
        def comparison_path(value):
            if value.startswith('\\\\?\\UNC\\'):
                return '\\\\' + value[8:]
            return value[4:] if value.startswith('\\\\?\\') else value

        if not paths.is_within(comparison_path(path), self.root) \
                or not paths.is_within(comparison_path(os.path.realpath(path)), self.root):
            return 0
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0

    # -- system changes ---------------------------------------------------------------
    def services(self) -> list[dict]:
        with self.lock:
            return [dict(s) for s in self.state['services']]

    def sc(self, argv: list[str]) -> tuple[int, str]:
        """Pretend to be sc.exe: ``config <name> start= <type>`` and ``stop <name>``."""
        with self.lock:
            if len(argv) >= 3:
                svc = next((s for s in self.state['services'] if s['name'] == argv[2]), None)
                if svc is None:
                    return 1060, '[SC] OpenService 失败 1060：指定的服务未安装。'
                if argv[1] == 'config' and len(argv) >= 5:
                    mode = argv[4]
                    svc['start_type'] = {'auto': 'automatic', 'delayed-auto': 'automatic', 'demand': 'manual',
                                         'disabled': 'disabled'}.get(mode, svc['start_type'])
                    svc['delayed'] = mode == 'delayed-auto'
                    self.save()
                    return 0, '[SC] ChangeServiceConfig 成功'
                if argv[1] == 'stop':
                    svc['status'] = 'stopped'
                    self.save()
                    return 0, '[SC] ControlService 成功'
            return 87, '参数错误'

    def set_hibernate(self, enabled: bool) -> None:
        raise RuntimeError('轻量演练不创建休眠文件。')

    def run_cleanup_command(self, rule_id: str) -> None:
        """Stand-ins for DISM, Delete-DeliveryOptimizationCache and Disk Cleanup handlers."""
        targets = {
            'delivery_opt': ['C/Windows/ServiceProfiles/NetworkService/AppData/Local/Microsoft/Windows/DeliveryOptimization/Cache'],
            'component_store': ['C/Windows/WinSxS/Temp/PendingDeletes'],
            'windows_old': ['C/Windows.old'],
            'upgrade_leftovers': ['C/$WINDOWS.~BT', 'C/$WINDOWS.~WS'],
        }.get(rule_id, [])
        for rel in targets:
            path = self.native(rel)
            if not os.path.isdir(path):
                continue
            if rule_id in ('windows_old', 'upgrade_leftovers'):
                shutil.rmtree(path, onerror=_force_remove)
            else:
                for name in os.listdir(path):
                    full = os.path.join(path, name)
                    shutil.rmtree(full, onerror=_force_remove) if os.path.isdir(full) else os.remove(full)

    def uninstall(self, hive: str, key: str, location: str | None = None) -> dict:
        """Act like a typical uninstaller: remove the program folder, its registry entry, Run entries and
        services — and leave its AppData behind, as most uninstallers do."""
        with self.lock:
            values = dict(self.registry.values(hive, key))
            if not values:
                raise FileNotFoundError('这个程序已经不在了')
            # the program's own folder (its InstallLocation may be a parent shared with other programs)
            location = (values.get('InstallLocation') or '') if location is None else location
            removed = 0
            if location and any(paths.is_within(location, r) for r in self.drive_roots) and os.path.isdir(location):
                removed = _tree_size(location)
                shutil.rmtree(location, onerror=_force_remove)
            self.registry.delete_key(hive, key)
            if location:
                for h in (HKCU, HKLM):
                    for run in (RUN, RUN32):
                        for name, cmd in self.registry.values(h, run):
                            if isinstance(cmd, str) and paths.key(location) in paths.key(cmd.strip('"')):
                                self.registry.delete_value(h, run, name)
                self.state['services'] = [s for s in self.state['services']
                                          if paths.key(location) not in paths.key(s['binpath'].replace('"', ''))]
            self.save()
            return {'removed_bytes': removed, 'location': location}


def _tree_size(path: str) -> int:
    if os.path.isfile(path) or os.path.islink(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0
    total = 0
    for dirpath, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def _force_remove(func, path, _exc):
    try:
        os.chmod(path, 0o700)
        func(path)
    except OSError:
        pass


def default_root(data_dir: str) -> str:
    return os.path.join(data_dir, 'sandbox')


def activate(sandbox: Sandbox) -> None:
    """Route every system access of this process into the simulation."""
    sandbox.ensure()
    paths.set_simulated_environment(sandbox.env(), {sandbox.native(d): d + ':' for d in DRIVES})
    winapi.set_simulation(sandbox)


def deactivate() -> None:
    paths.set_simulated_environment(None)
    winapi.set_simulation(None)
