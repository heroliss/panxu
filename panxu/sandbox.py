"""演练环境 (simulation): a fake Windows installation for safe end-to-end testing.

``python run.py --sandbox`` (or ``PanXu.exe --sandbox``) builds a folder that
looks like a lived-in Windows PC — a C:\\ and a D:\\ with Windows, Program
Files, a user profile full of caches, downloads, duplicates and old document
versions — plus a fake registry (startup items, installed programs), fake
services and a Recycle Bin. Every base folder (%SystemRoot%, %USERPROFILE%,
...) points inside it, the protection policy refuses anything outside it, and
system changes (registry, services, DISM, cleanmgr, uninstallers) are applied
to the fake state only.

Large files are *sparse*: they report their full size (so the numbers look
real) but use almost no disk space. While this simulation is active, allocation
queries also return their simulated size; leftover files scanned outside the
simulation are measured by their real allocation.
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


def _blob(seed: int, size: int, header: bytes = b'') -> bytes:
    rng = random.Random(seed)
    return header + rng.randbytes(max(0, size - len(header)))


JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00'
PNG = b'\x89PNG\r\n\x1a\n'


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
    """(files, empty folders). Paths use '/' and start with the drive letter."""
    F = _Spec
    u = f'C/Users/{USER}'
    L, R = f'{u}/AppData/Local', f'{u}/AppData/Roaming'
    PF, PF86 = 'C/Program Files', 'C/Program Files (x86)'
    files: list[_Spec] = []
    add = files.append

    # -- Windows -----------------------------------------------------------------
    for name in ('ntoskrnl.exe', 'svchost.exe', 'spoolsv.exe', 'SearchIndexer.exe', 'SecurityHealthSystray.exe',
                 'RtkAudUService64.exe', 'sc.exe', 'cleanmgr.exe', 'Dism.exe'):
        add(F(f'C/Windows/System32/{name}', 2 * MB, age=400))
    add(F('C/Windows/System32/DriverStore/FileRepository/nv_dispi.inf_amd64/nvlddmkm.sys', 1200 * MB, age=60))
    add(F('C/Windows/WinSxS/amd64_microsoft-windows-shell32_31bf3856ad364e35/shell32.dll', 2300 * MB, age=300))
    add(F('C/Windows/WinSxS/Temp/PendingDeletes/superseded_01.bin', 640 * MB, age=40))
    add(F('C/Windows/Installer/1a2b3c.msi', 720 * MB, age=500))
    add(F('C/Windows/Temp/MSI3f2a.tmp', 46 * MB, age=12))
    add(F('C/Windows/Temp/dd_vcredist_amd64.log', 1 * MB, age=40))
    add(F('C/Windows/Temp/fresh_setup.tmp', 6 * MB, age=0.1))
    add(F('C/Windows/SoftwareDistribution/Download/8f1a2c/windows11.0-kb5044284-x64.msu', 830 * MB, age=15))
    add(F('C/Windows/SoftwareDistribution/Download/8f1a2c/express.cab', 160 * MB, age=15))
    add(F('C/Windows/Logs/CBS/CbsPersist_20260901093011.log', 62 * MB, age=60))
    add(F('C/Windows/Logs/CBS/CBS.log', 8 * MB, age=0.2))
    add(F('C/Windows/Logs/CBS/CbsPersist_notes.bak', 1024, age=60))
    add(F('C/Windows/Minidump/100126-15625-01.dmp', 2 * MB, age=33))
    add(F('C/Windows/MEMORY.DMP', 950 * MB, age=33))
    add(F('C/Windows/LiveKernelReports/WATCHDOG-20260801-1200.dmp', 310 * MB, age=90))
    add(F('C/Windows/ServiceProfiles/NetworkService/AppData/Local/Microsoft/Windows/DeliveryOptimization/Cache/a1b2/c3d4',
          390 * MB, age=20))
    for exe, age in (('CHROME.EXE', 0.2), ('WECHAT.EXE', 1), ('CODE.EXE', 2), ('FOOSOFT.EXE', 5), ('ACRORD32.EXE', 30),
                     ('STEAM.EXE', 210), ('HOLLOW_KNIGHT.EXE', 420), ('QUICKVIEW.EXE', 400),
                     ('ADOBECOLLABSYNC.EXE', 0.1), ('ADOBE PREMIERE PRO.EXE', 400), ('ADOBE MEDIA ENCODER.EXE', 300),
                     ('CLOUDMUSIC.EXE', 0.5)):
        add(F(f'C/Windows/Prefetch/{exe}-{abs(hash(exe)) % 0xFFFFFFFF:08X}.pf', 40 * KB, age=age))
    add(F('C/Windows.old/Windows/System32/ntoskrnl.exe', 3600 * MB, age=200))
    add(F('C/Windows.old/Users/demo/Documents/旧电脑上的笔记.txt', data='升级前的备忘'.encode('utf-8'), age=200))
    add(F('C/$WINDOWS.~BT/Sources/install.esd', 1150 * MB, age=150))
    add(F('C/pagefile.sys', 4096 * MB, age=0.1))
    add(F('C/hiberfil.sys', 3270 * MB, age=0.1))
    add(F('C/NVIDIA/DisplayDriver/566.36/Win11_64/International/setup.exe', 910 * MB, age=50))

    # -- ProgramData ---------------------------------------------------------------
    add(F('C/ProgramData/Microsoft/Windows/WER/ReportArchive/AppCrash_FooSoft.exe_7a1b/Report.wer', 1 * MB, age=10))
    add(F('C/ProgramData/Microsoft/Windows/WER/ReportArchive/AppCrash_New/Report.wer', 4096, age=1))
    add(F('C/ProgramData/Microsoft/Windows/WER/ReportQueue/AppCrash_Pending/Report.wer', 4096, age=30))
    add(F('C/ProgramData/Microsoft/Windows/WER/Temp/collect.wer', 4096, age=30))
    add(F('C/ProgramData/Package Cache/{9C1A2B3C-0000-4D2E-8F11-1234567890AB}/VC_redist.x64.exe', 25 * MB, age=300))
    add(F('C/ProgramData/NVIDIA Corporation/Downloader/latest/566.36-desktop-win10-win11-64bit.exe', 690 * MB, age=50))
    add(F('C/ProgramData/FooSoft/UpdateCache/FooSoft_2.4.0_full.pkg', 1320 * MB, age=25))
    add(F('C/ProgramData/FooSoft/UpdateCache/FooSoft_2.3.5_delta.pkg', 410 * MB, age=80))
    add(F('C/ProgramData/FooSoft/license.dat', data=b'FOOSOFT-LICENSE-DEMO', age=300))
    add(F('C/ProgramData/QuickView/AdCache/banner_pack_2026.dat', 640 * MB, age=8))
    add(F('C/ProgramData/QuickView/AdCache/news_feed.db', 22 * MB, age=1))

    # -- Program Files -------------------------------------------------------------
    add(F(f'{PF}/Google/Chrome/Application/chrome.exe', 3 * MB, age=20))
    add(F(f'{PF}/Google/Chrome/Application/130.0.6723.92/chrome.dll', 420 * MB, age=20))
    add(F(f'{PF}/Tencent/WeChat/WeChat.exe', 2 * MB, age=60))
    add(F(f'{PF}/Tencent/WeChat/[3.9.12.17]/WeChatWin.dll', 230 * MB, age=60))
    add(F(f'{PF}/FooSoft/FooSoft.exe', 5 * MB, age=200))
    add(F(f'{PF}/FooSoft/FooUpdate.exe', 1 * MB, age=200))
    add(F(f'{PF}/FooSoft/FooSoftSvc.exe', 1 * MB, age=200))
    add(F(f'{PF}/FooSoft/resources/core.pak', 610 * MB, age=200))
    # a Store (MSIX) app with a service in its own package, open right now (CoworkVMService of the Claude app)
    add(F(f'{PF}/WindowsApps/Claude_1.2.0.0_x64__pzs8sxrjxfjjc/app/Claude.exe', 180 * MB, age=3))
    add(F(f'{PF}/WindowsApps/Claude_1.2.0.0_x64__pzs8sxrjxfjjc/app/resources/cowork-svc.exe', 12 * MB, age=3))
    add(F(f'{PF}/WindowsApps/Claude_1.2.0.0_x64__pzs8sxrjxfjjc/AppxManifest.xml', age=3, data=(
        '<Package><Properties><DisplayName>Claude</DisplayName><PublisherDisplayName>Anthropic, PBC</PublisherDisplayName>'
        '</Properties></Package>').encode('utf-8')))
    add(F(f'{PF}/QuickView/QuickView.exe', 4 * MB, age=410))
    add(F(f'{PF}/QuickView/QVHelper.exe', 2 * MB, age=410))
    add(F(f'{PF}/QuickView/QVUpdateSvc.exe', 1 * MB, age=410))
    add(F(f'{PF}/QuickView/plugins/ads.dll', 118 * MB, age=410))
    add(F(f'{PF}/Adobe/Acrobat DC/Acrobat/AcroRd32.exe', 410 * MB, age=120))
    add(F(f'{PF}/Adobe/Acrobat DC/Acrobat/AdobeCollabSync.exe', 2 * MB, age=120))  # starts with Windows, every day
    # Creative Cloud registers C:\Program Files\Adobe for each of its programs: each one is a folder below it
    add(F(f'{PF}/Adobe/Adobe Premiere Pro 2023/Adobe Premiere Pro.exe', 6 * MB, age=400))
    add(F(f'{PF}/Adobe/Adobe Premiere Pro 2023/Plug-ins/Common/ImporterQuickTime.prm', 300 * MB, age=400))
    add(F(f'{PF}/Adobe/Adobe Media Encoder 2023/Adobe Media Encoder.exe', 5 * MB, age=300))
    # no InstallLocation in the registry: found through its uninstaller
    add(F(f'{PF86}/Netease/CloudMusic/cloudmusic.exe', 3 * MB, age=60))
    add(F(f'{PF86}/Netease/CloudMusic/uninst.exe', 1 * MB, age=60))
    add(F(f'{PF}/NVIDIA Corporation/Display.NvContainer/NVDisplay.Container.exe', 3 * MB, age=50))
    add(F(f'{PF86}/Common Files/Adobe/ARM/1.0/AdobeARM.exe', 3 * MB, age=120))
    add(F(f'{PF86}/Common Files/Adobe/ARM/1.0/armsvc.exe', 1 * MB, age=120))
    add(F(f'{PF86}/Common Files/Steam/steamservice.exe', 2 * MB, age=210))
    add(F(f'{PF86}/Google/GoogleUpdater/updater.exe', 4 * MB, age=20))
    add(F(f'{PF86}/Microsoft/EdgeUpdate/MicrosoftEdgeUpdate.exe', 1 * MB, age=30))
    add(F(f'{PF86}/Steam/steam.exe', 4 * MB, age=210))
    add(F(f'{PF86}/Steam/steamapps/common/Hollow Knight/hollow_knight_Data/data.unity3d', 9100 * MB, age=420))
    add(F(f'{PF86}/Steam/steamapps/common/Hollow Knight/hollow_knight.exe', 1 * MB, age=420))

    # -- user profile: caches (junk rules) ---------------------------------------------
    add(F(f'{L}/Temp/wct8A2B.tmp', 120 * MB, age=3))
    add(F(f'{L}/Temp/{{5D1E2C3B-AAAA-4BBB-8CCC-1234567890AB}}/setup.exe', 62 * MB, age=9))
    add(F(f'{L}/Temp/chrome_installer.log', 1 * MB, age=20))
    add(F(f'{L}/Temp/VSCodeSetup-x64-1.95.3/payload.bin', 84 * MB, age=5))
    add(F(f'{L}/Temp/still_in_use.tmp', 31 * MB, age=0.05))
    add(F(f'{L}/Temp/build-session/.rustc_info.json', data=b'{}', age=12))
    add(F(f'{L}/Temp/build-session/debug/.cargo-lock', data=b'', age=12))
    add(F(f'{L}/Temp/build-session/debug/incremental/editor/dep-graph.bin', 355 * MB, age=12))
    add(F(f'{L}/Temp/build-session/debug/build/editor/out/editor.pdb', 1100 * MB, age=12))
    add(F(f'{L}/Temp/work/pyproject.toml', data=b'[project]', age=30))
    add(F(f'{L}/Temp/work/main.py', data=b'print(1)', age=30))
    add(F(f'{L}/Temp/test-browser/Local State', data=b'{}', age=12))
    add(F(f'{L}/Temp/test-browser/Default/Cache/Cache_Data/data_1', 85 * MB, age=12))
    add(F(f'{L}/Temp/qa/session.sqlite', 4 * MB, age=30))
    add(F(f'{L}/Temp/qa/session.sqlite-wal', 2 * MB, age=30))
    add(F(f'{L}/Temp/qa/screenshots/report.png', 2 * MB, age=30))
    for i in range(1, 41):
        add(F(f'{L}/Google/Chrome/User Data/Default/Cache/Cache_Data/f_{i:06x}', 6 * MB + i * 997, age=1 + i % 9))
    add(F(f'{L}/Google/Chrome/User Data/Default/Code Cache/js/index-dir/the-real-index', 52 * MB, age=2))
    add(F(f'{L}/Google/Chrome/User Data/Default/GPUCache/data_1', 21 * MB, age=2))
    add(F(f'{L}/Google/Chrome/User Data/Profile 1/Cache/Cache_Data/f_000001', 64 * MB, age=6))
    add(F(f'{L}/Google/Chrome/User Data/ShaderCache/data_0', 31 * MB, age=4))
    add(F(f'{L}/Google/Chrome/User Data/Default/Bookmarks', data=b'{"roots": {}}', age=1))
    add(F(f'{L}/Google/Chrome/User Data/Default/History', 6 * MB, age=0.1))
    for i in range(1, 16):
        add(F(f'{L}/Microsoft/Edge/User Data/Default/Cache/Cache_Data/f_{i:06x}', 12 * MB + i * 991, age=2))
    add(F(f'{L}/Microsoft/Windows/INetCache/IE/AB12CD34/banner.dat', 41 * MB, age=30))
    add(F(f'{L}/Microsoft/Windows/WER/ReportArchive/AppCrash_QuickView.exe_c1/Report.wer', 3 * MB, age=15))
    add(F(f'{L}/Microsoft/Windows/Explorer/thumbcache_256.db', 142 * MB, age=1))
    add(F(f'{L}/Microsoft/Windows/Explorer/thumbcache_1280.db', 61 * MB, age=1))
    add(F(f'{L}/Microsoft/OneDrive/OneDrive.exe', 3 * MB, age=40))
    add(F(f'{L}/CrashDumps/FooSoft.exe.13456.dmp', 212 * MB, age=40))
    add(F(f'{L}/D3DSCache/a1b2c3/shader.idx', 93 * MB, age=7))
    add(F(f'{L}/NVIDIA/DXCache/dx_0001.bin', 151 * MB, age=7))
    add(F(f'{L}/NVIDIA Corporation/NV_Cache/old-shader.bin', 68 * MB, age=45))
    add(F('C/Windows/Logs/DISM/dism.log.bak', 12 * MB, age=60))
    add(F('C/Windows/Logs/DISM/dism.log', 1 * MB, age=1))
    teams = f'{L}/Packages/MSTeams_8wekyb3d8bbwe/LocalCache/Microsoft/MSTeams/EBWebView/Default'
    add(F(f'{teams}/Cache/Cache_Data/data_0', 45 * MB, age=30))
    add(F(f'{teams}/Code Cache/js/index', 12 * MB, age=30))
    add(F(f'{teams}/GPUCache/data_1', 4 * MB, age=30))
    add(F(f'{teams}/Cookies', data=b'fake account data to preserve', age=1))
    add(F(f'{teams}/Local Storage/leveldb/000001.log', data=b'fake settings to preserve', age=1))
    add(F(f'{L}/OldSmallEditor/settings.bin', 18 * MB, age=300))
    add(F(f'{L}/npm-cache/_cacache/content-v2/sha512/ab/cd/' + 'e' * 124, 655 * MB, age=30))
    add(F(f'{L}/pip/cache/http-v2/a/b/c/d/e/abcde' + 'f' * 51 + '.body', 233 * MB, age=60))
    add(F('D/ToolCache/pip/http-v2/a/b/c/d/e/abcde' + '0' * 51 + '.body', 180 * MB, age=10))
    add(F('D/ToolCache/pip/wheels/local-1.0-py3-none-any.whl', 40 * MB, age=10))
    add(F('D/ToolCache/npm/_cacache/index-v5/ca/01/' + '8' * 60, 940, age=10))
    add(F('D/ToolCache/npm/_npx/tool/main.js', data=b'// installed', age=40))
    add(F('D/ToolCache/NuGet/http/' + '0' * 40 + '$api.example.org/nupkg_example.1.0.dat', 65 * MB, age=14))
    add(F('D/ToolCache/NuGet/packages/example/1.0/example.dll', 36 * MB, age=22))
    add(F('D/ToolCache/NuGet/packages/example/1.0/.nupkg.metadata', data=b'{}', age=22))
    add(F('D/ToolCache/Unity/db/packages.bin', 203 * MB, age=31))
    add(F('D/Projects/ExampleRust/Cargo.toml', data=b'[workspace]', age=60))
    add(F('D/Projects/ExampleRust/target/.rustc_info.json', data=b'{}', age=30))
    add(F('D/Projects/ExampleRust/target/CACHEDIR.TAG', data=b'cache', age=30))
    add(F('D/Projects/ExampleRust/target/debug/.cargo-lock', data=b'', age=30))
    add(F('D/Projects/ExampleRust/target/debug/deps/example.pdb', 350 * MB, age=30))
    add(F('D/Projects/ExampleRust/target/release/app.exe', 12 * MB, age=30))
    add(F('D/Projects/ExampleGame/Assets/sample.unity', data=b'scene', age=62))
    add(F('D/Projects/ExampleGame/ProjectSettings/ProjectVersion.txt', data=b'2022', age=61))
    add(F('D/Projects/ExampleGame/Assets/Ship.prefab', data=b'game-source' * 98500, age=32))
    add(F('D/Projects/ExampleGame/build/Ship.prefab', data=b'game-source' * 98500, age=8))
    add(F('D/Projects/ExampleGame/Assets/Ship.prefab.meta', data=b'guid: example', age=32))
    add(F('D/Projects/ExampleGame/Library/Artifacts/part', 190 * MB, age=35))
    add(F('D/Projects/BeeGame/Assets/Level.unity', data=b'source', age=62))
    add(F('D/Projects/BeeGame/ProjectSettings/ProjectVersion.txt', data=b'example', age=61))
    add(F('D/Projects/BeeGame/Library/ArtifactDB', 128 * MB, age=3))
    add(F('D/Projects/BeeGame/Library/SourceAssetDB', 16 * MB, age=3))
    add(F('D/Projects/BeeGame/Library/DataStore/state.db', 32 * MB, age=3))
    add(F('D/Projects/BeeGame/Library/Bee/artifacts/generated.dll', 18 * MB, age=3))
    add(F(f'{L}/uv/cache/archive-v0/torch-2.5.1/torch_cpu.dll', 305 * MB, age=45))
    add(F(f'{L}/uv/cache/CACHEDIR.TAG', data=b'cache', age=45))
    add(F(f'{R}/Code/Cache/Cache_Data/data_1', 41 * MB, age=3))
    add(F(f'{R}/Code/CachedData/a1b2c3/chrome/js/index.js', 122 * MB, age=3))
    add(F(f'{R}/Code/logs/20260801T101010/main.log', 11 * MB, age=90))
    add(F(f'{R}/Code/User/settings.json', data=b'{"editor.fontSize": 14}', age=30))
    for channel in ('Chrome Beta', 'Chrome Dev', 'Chrome SxS'):
        add(F(f'{L}/Google/{channel}/User Data/Default/Cache/Cache_Data/demo', 1 * MB, age=40))
        add(F(f'{L}/Google/{channel}/User Data/Default/Bookmarks', data=b'{"roots": {}}', age=40))
    for app in ('Code - Insiders', 'obsidian'):
        add(F(f'{R}/{app}/Code Cache/js/demo', 1 * MB, age=40))
        add(F(f'{R}/{app}/IndexedDB/keep-data', data=b'KEEP USER DATA', age=40))
    add(F(f'{R}/Windsurf/Cache/Cache_Data/data_1', 28 * MB, age=15))
    add(F(f'{R}/Windsurf/User/settings.json', data=b'{"editor.tabSize": 2}', age=15))
    add(F(f'{L}/pypoetry/Cache/artifacts/a1/demo-1.0-py3-none-any.whl', 19 * MB, age=60))
    add(F(f'{L}/pypoetry/Cache/virtualenvs/demo-app-py3.12/pyvenv.cfg', data=b'KEEP VIRTUALENV', age=10))
    add(F(f'{u}/.conda/pkgs/pytorch-2.5.1-py312.conda', 95 * MB, age=80))
    add(F(f'{u}/.conda/pkgs/pytorch-2.5.1-py312/info/index.json', data=b'{"name": "pytorch"}', age=80))
    # programs with a Chromium inside (Electron, WebView2): their caches are found by structure
    # (junk.find_chromium_caches), not by a rule per product. The caches go; everything next to them stays.
    for app, mb in (('NoteFlow', 96), ('MusicBox', 210)):
        prof = f'{R}/{app}'
        add(F(f'{prof}/Local State', data=b'{"os_crypt": {}}', age=3))
        add(F(f'{prof}/Preferences', data=b'{"theme": "dark"}', age=3))
        add(F(f'{prof}/Network/Cookies', data=b'KEEP: signed in', age=3))
        add(F(f'{prof}/Local Storage/leveldb/000003.log', data=b'KEEP: app data', age=3))
        add(F(f'{prof}/IndexedDB/app.leveldb/000005.ldb', data=b'KEEP: offline data', age=3))
        add(F(f'{prof}/config.json', data=b'{"window": [1280, 800]}', age=30))
        for name in ('index', 'data_0', 'data_1'):
            add(F(f'{prof}/Cache/Cache_Data/{name}', 256 * KB, age=20))
            add(F(f'{prof}/GPUCache/{name}', 256 * KB, age=20))
        add(F(f'{prof}/Cache/Cache_Data/f_000001', mb * MB, age=20))
        add(F(f'{prof}/Code Cache/js/index', 64 * KB, age=20))
        add(F(f'{prof}/Code Cache/js/9f2c1a_0', 12 * MB, age=20))
    web = f'{L}/DeskWidget/EBWebView'
    add(F(f'{web}/Local State', data=b'{}', age=5))
    add(F(f'{web}/Default/Preferences', data=b'{}', age=5))
    add(F(f'{web}/Default/Network/Cookies', data=b'KEEP: signed in', age=5))
    add(F(f'{web}/Default/Cache/Cache_Data/index', 256 * KB, age=30))
    add(F(f'{web}/Default/Cache/Cache_Data/f_00000a', 38 * MB, age=30))
    for name in ('index', 'data_0', 'data_1', 'f_000001'):
        add(F(f'{web}/GrShaderCache/{name}', 512 * KB, age=30))
    # a folder that is only NAMED Cache, in a program without a Chromium profile: its name proves nothing
    add(F(f'{R}/PhotoTool/Cache/projects.db', 40 * MB, age=20))
    add(F(f'{R}/PhotoTool/settings.ini', data=b'[ui]\nlang=zh\n', age=20))
    add(F(f'{L}/pnpm-cache/metadata/registry.npmjs.org/react.json', 18 * MB, age=70))
    add(F(f'{u}/.cache/puppeteer/chrome/win64-130.0.6723.58/chrome-win64/chrome.dll', 310 * MB, age=120))
    add(F(f'{R}/Adobe/Common/Media Cache Files/clip_0001.cfa', 705 * MB, age=60))
    add(F(f'{R}/Slack/Cache/Cache_Data/data_3', 124 * MB, age=12))
    add(F(f'{u}/AppData/LocalLow/Intel/ShaderCache/cache.bin', 21 * MB, age=12))
    add(F(f'{u}/.gradle/caches/modules-2/files-2.1/com.android.tools/gradle.jar', 1210 * MB, age=150))

    # -- user profile: unknown application data (for AI analysis) ----------------------------
    add(F(f'{L}/JetBrains/IntelliJIdea2021.1/caches/content.dat', 1640 * MB, age=1100))
    add(F(f'{L}/JetBrains/IntelliJIdea2021.1/log/idea.log', 33 * MB, age=1100))
    add(F(f'{L}/JetBrains/IntelliJIdea2025.2/caches/content.dat', 905 * MB, age=1))
    add(F(f'{L}/JetBrains/IntelliJIdea2025.2/log/idea.log', 12 * MB, age=0.5))
    add(F(f'{L}/FooSoft/cache/thumbs/thumbs_0001.db', 1930 * MB, age=2))
    add(F(f'{L}/FooSoft/User/config.json', data=b'{"recent": ["poster.foo"]}', age=2))
    add(F(f'{L}/FooSoft/User/templates/poster.foo', 18 * MB, age=40))
    add(F(f'{L}/OldGameStudio/StarVoyage/Saved/SaveGames/slot1.sav', 2 * MB, age=700))
    add(F(f'{L}/OldGameStudio/StarVoyage/Saved/Logs/StarVoyage.log', 21 * MB, age=700))
    add(F(f'{L}/OldGameStudio/StarVoyage/Cache/shaders.bin', 1120 * MB, age=700))
    # two versions of a per-user program side by side: the old one is a program, not data it left behind
    add(F(f'{L}/SimTool/SimTool-1.0/SimTool.exe', 310 * MB, age=800))
    add(F(f'{L}/SimTool/SimTool-2.0/SimTool.exe', 330 * MB, age=10))
    add(F(f'{L}/Docker/wsl/disk/docker_data.vhdx', 8200 * MB, age=20))
    add(F(f'{L}/Unity/cache/packages/packages.unity.com/com.unity.render-pipelines/pkg.tgz', 760 * MB, age=120))
    add(F(f'{L}/ms-playwright/chromium-1140/chrome-win/chrome.exe', 520 * MB, age=200))
    add(F(f'{L}/Programs/Microsoft VS Code/Code.exe', 155 * MB, age=25))
    add(F(f'{L}/Packages/Microsoft.WindowsStore_8wekyb3d8bbwe/LocalCache/store.db', 205 * MB, age=3))
    add(F(f'{L}/QuickView/Cache/ad_0001.jpg', 183 * MB, age=2))
    add(F(f'{u}/AppData/Roaming/QuickView/config.ini', data=b'[ui]\nskin=dark\n', age=30))
    add(F(f'{u}/AppData/LocalLow/Team Cherry/Hollow Knight/user1.dat', 1 * MB, age=420))  # the saves
    add(F(f'{R}/Tencent/WeChat/All Users/config/global_config', data=b'demo', age=10))
    add(F(f'{u}/.cache/huggingface/hub/models--bert-base-chinese/blobs/9b1a2c', 412 * MB, age=300))

    # -- personal files ---------------------------------------------------------------------
    thesis_v1 = docx(['基于深度学习的图像分割研究', '第一章 绪论（初稿）', '本文研究……'], pad=1400 * KB, seed=11)
    thesis_v2 = docx(['基于深度学习的图像分割研究', '第一章 绪论（根据导师意见修改）', '本文研究……',
                      '第二章 相关工作'], pad=1500 * KB, seed=12)
    thesis_v3 = docx(['基于深度学习的图像分割研究', '摘要', '第一章 绪论', '第二章 相关工作', '第三章 方法',
                      '第四章 实验', '第五章 总结（定稿，已提交学院）'], pad=1700 * KB, seed=13)
    add(F(f'{u}/Documents/毕业论文.docx', data=thesis_v1, age=900))
    add(F(f'{u}/Documents/毕业论文(1).docx', data=thesis_v1, age=899))
    add(F(f'{u}/Documents/毕业论文_修改版.docx', data=thesis_v2, age=870))
    add(F(f'{u}/Documents/毕业论文_最终版.docx', data=thesis_v3, age=860))
    add(F(f'{u}/Documents/毕业论文_最终版 - 副本.docx', data=thesis_v3, age=860))
    add(F(f'{u}/Documents/简历_2024.docx', data=docx(['张三 简历', '求职意向：算法工程师', '2024 年版']), age=700))
    add(F(f'{u}/Documents/简历_2025.docx', data=docx(['张三 简历', '求职意向：高级算法工程师', '2025 年版']), age=330))
    add(F(f'{u}/Documents/项目A/需求文档_v1.docx', data=docx(['项目 A 需求文档 v1', '功能列表（初版）']), age=400))
    add(F(f'{u}/Documents/项目A/需求文档_v2.docx', data=docx(['项目 A 需求文档 v2', '功能列表（评审后）']), age=390))
    add(F(f'{u}/Documents/项目A/需求文档_v3.docx', data=docx(['项目 A 需求文档 v3', '功能列表（最终确认）']), age=380))
    add(F(f'{u}/Documents/财务/2023年报销汇总.xlsx', data=xlsx(['日期', '项目', '金额', '2023-03-02', '差旅', '1280']), age=600))
    add(F(f'{u}/Documents/Notes/读书笔记.md', data='# 读书笔记\n\n《人类简史》读后感：……\n'.encode('utf-8'), age=200))
    # a code project: docs named after the project's versions are separate documents, never offered as old versions
    add(F(f'{u}/Documents/engine_film/package.json', data=b'{"name": "engine-film"}', age=20))
    add(F(f'{u}/Documents/engine_film/docs/delivery_notes.md', data='# 交付说明\n\n第一版的交付清单。\n'.encode('utf-8'), age=21))
    add(F(f'{u}/Documents/engine_film/docs/delivery_notes_v9.md', data='# 交付说明 v9\n\n成片与字幕。\n'.encode('utf-8'), age=20))
    # the same font in two projects: one loads it from its CSS, the other never mentions it (duplicates)
    font = bytes(range(256)) * 6000
    add(F(f'{u}/Documents/动画/瑜伽故事/代码工程/package.json', data=b'{"name": "yoga"}', age=30))
    add(F(f'{u}/Documents/动画/瑜伽故事/代码工程/src/style.css',
          data=b"@font-face { src: url('../lib/fonts/NotoSerifJP-600.woff'); }", age=30))
    add(F(f'{u}/Documents/动画/瑜伽故事/代码工程/lib/fonts/NotoSerifJP-600.woff', data=font, age=30))
    add(F(f'{u}/Documents/动画/旧短片/代码工程/package.json', data=b'{"name": "film"}', age=200))
    add(F(f'{u}/Documents/动画/旧短片/代码工程/lib/fonts/NotoSerifJP-600.woff', data=font, age=200))
    add(F(f'{u}/Documents/WeChat Files/wxid_demo/FileStorage/File/2025-05/合同扫描件.pdf', 15 * MB, age=180))
    add(F(f'{u}/Desktop/项目汇报.pptx', data=pptx(['2026 年第三季度项目汇报', '进度：已完成 80%', '下一步计划'],
                                                   pad=900 * KB, seed=21), age=40))
    shot = _sample_screen(3 * MB + 123)
    add(F(f'{u}/Desktop/截图 2026-03-01 101530.png', data=shot, age=245))
    add(F(f'{u}/Pictures/截图 2026-03-01 101530.png', data=shot, age=245))
    add(F(f'{u}/Desktop/待办.txt', data='1. 交报销单\n2. 备份照片\n'.encode('utf-8'), age=10))
    add(F(f'{u}/Desktop/WeChatSetup.exe', 182 * MB, age=400))
    # Downloads: installers for installed programs, incomplete downloads, extracted archives, big old images
    add(F(f'{u}/Downloads/ChromeSetup.exe', 1 * MB + 4321, age=300))
    add(F(f'{u}/Downloads/VSCodeUserSetup-x64-1.95.3.exe', 98 * MB, age=250))
    add(F(f'{u}/Downloads/WeChatSetup_3.9.12.17.exe', 186 * MB, age=200))
    add(F(f'{u}/Downloads/FooSoft_Setup_2.3.0.msi', 141 * MB, age=180))
    add(F(f'{u}/Downloads/SteamSetup.exe', 2 * MB + 77, age=500))
    add(F(f'{u}/Downloads/QuickView_Setup_v5.2.exe', 61 * MB, age=410))
    add(F(f'{u}/Downloads/python-3.12.4-amd64.exe', 26 * MB, age=420))
    photos = {f'IMG_{i:04d}.jpg': _blob(100 + i, 600 * KB + i * 101, JPEG) for i in range(1, 11)}
    add(F(f'{u}/Downloads/旅行照片.zip', data=_zip_bytes(photos), age=150))
    for name, data in photos.items():
        add(F(f'{u}/Downloads/旅行照片/{name}', data=data, age=150))
    add(F(f'{u}/Downloads/数据集.rar', 402 * MB, age=260))
    add(F(f'{u}/Downloads/数据集/train.csv', 310 * MB, age=260))
    add(F(f'{u}/Downloads/电影.mkv.crdownload', 702 * MB, age=30))
    add(F(f'{u}/Downloads/年度报告.pdf.part', 12 * MB, age=45))
    add(F(f'{u}/Downloads/Ubuntu-24.04.1-desktop-amd64.iso', 5900 * MB, age=700))
    # a portable program unpacked in Downloads and used from there: its .exe is no installer, its
    # DLLs are no old downloads (我的文件 must leave the whole folder alone)
    add(F(f'{u}/Downloads/Snipaste-2.11.3-x64/Snipaste.exe', 7 * MB, age=200))
    add(F(f'{u}/Downloads/Snipaste-2.11.3-x64/Qt6Core.dll', 5 * MB, age=200))
    add(F(f'{u}/Downloads/Snipaste-2.11.3-x64/platforms/qwindows.dll', 1 * MB, age=200))
    add(F(f'{u}/Downloads/Snipaste-2.11.3-x64/config.ini', data=b'[General]\nlanguage=zh\n', age=5))
    invoice = _sample_invoice(2 * MB + 555)
    add(F(f'{u}/Downloads/发票.pdf', data=invoice, age=100))
    add(F(f'{u}/Downloads/发票(1).pdf', data=invoice, age=99))
    camera_shot = _sample_screen(2 * MB + 333, landscape=True)
    add(F(f'{u}/Pictures/Camera Roll/IMG_20230101.png', data=camera_shot, age=1000))
    for i in range(2, 6):
        add(F(f'{u}/Pictures/Camera Roll/IMG_2023010{i}.jpg', data=_blob(200 + i, 2 * MB + i * 333, JPEG), age=1000))
    add(F(f'{u}/Pictures/2024 旅行/IMG_0001.jpg', data=photos['IMG_0001.jpg'], age=150))
    add(F(f'{u}/Videos/2019 家庭聚会.mp4', 2460 * MB, age=2400, atime_age=2400))
    add(F(f'{u}/Videos/录屏 2025-11-02.mp4', 1310 * MB, age=366))
    add(F(f'{u}/Videos/剪辑工程/Render/temp_render_001.mp4', 905 * MB, age=300))
    add(F(f'{u}/Music/歌单/夜曲.mp3', data=_blob(51, 4 * MB + 9, b'ID3'), age=900))

    # Identical transaction logs from the current account must not become duplicate suggestions.
    for number in (1, 2):
        add(F(f'{u}/NTUSER.DAT{{demo}}.TxR.{number}.regtrans-ms', data=b'x' * MB, age=3))

    # -- another account on this PC (looked through only when an administrator asks for it) --
    o = f'C/Users/{OTHER_USER}'
    add(F(f'{o}/Downloads/游戏大厅_Setup_3.1.exe', 240 * MB, age=640))
    add(F(f'{o}/Downloads/动画片合集.mp4.crdownload', 880 * MB, age=75))
    add(F(f'{o}/Videos/网课录像 2023 春季.mp4', 3100 * MB, age=900, atime_age=900))
    add(F(f'{o}/Documents/作业/作文.docx', data=docx(['我的暑假', '今年暑假我们去了海边。']), age=400))
    add(F(f'{o}/Documents/作业/作文 - 副本.docx', data=docx(['我的暑假', '今年暑假我们去了海边。']), age=399))
    add(F(f'{o}/AppData/Local/Temp/setup_cache.tmp', 60 * MB, age=300))
    add(F(f'{o}/NTUSER.DAT', 3 * MB, age=1))

    # -- D: drive --------------------------------------------------------------------------
    # a Temp folder at the top of a drive (recognised by the knowledge base, not by a rule)
    add(F('C/Temp/build-20260301/obj.zip', 120 * MB, age=200))
    add(F('D/Temp/render-cache/frames.bin', 300 * MB, age=90))
    add(F('D/资料/旧电脑备份/backup_2020.zip', 3500 * MB, age=2000))
    add(F('D/资料/照片备份/IMG_20230101.png', data=camera_shot, age=1000))
    add(F('D/Games/Genshin Impact/GenshinImpact_Data/blocks.pak', 64000 * MB, age=60))
    add(F('D/下载/navicat_x64.exe', 120 * MB, age=500))

    empty_dirs = [(f'{u}/Desktop/新建文件夹', 300), (f'{u}/Desktop/新建文件夹 (2)', 120),
                  (f'{u}/Documents/项目A/旧草稿', 500), (f'{R}/Microsoft/Windows/Start Menu/Programs/Startup', 300),
                  ('C/$Recycle.Bin', 400)]
    return files, empty_dirs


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


class Sandbox:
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
            files, empty_dirs = _layout()
            dir_ages: dict[str, float] = {}
            for spec in files:
                path = self.native(spec.rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                _write(path, spec, now)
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
                winapi.set_file_times(path, created=ts, modified=ts, accessed=ts)
            self.state = _state(lambda rel: self.native(rel))
            self.save()

    # -- winapi hooks -----------------------------------------------------------------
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
            if row is None or not os.path.lexists(row['stored']):
                raise FileNotFoundError('回收站里没有这一项')
            if not paths.is_within(row['original'], self.root) or not paths.is_within(row['stored'], self.root):
                raise PermissionError('演练环境中只能还原演练目录里的文件')
            if os.path.lexists(row['original']):
                raise FileExistsError('原位置已经有同名文件')
            os.makedirs(os.path.dirname(row['original']), exist_ok=True)
            shutil.move(row['stored'], row['original'])
            self.state['recycle'].remove(row)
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
        """Stand-in for powercfg /hibernate on|off: hiberfil.sys appears or disappears."""
        path = self.native('C/hiberfil.sys')
        if enabled and not os.path.exists(path):
            _write(path, _Spec('C/hiberfil.sys', 3270 * MB, age=0), time.time())
        elif not enabled and os.path.exists(path):
            os.remove(path)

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


def _write(path: str, spec: _Spec, now: float):
    with open(path, 'wb') as fh:
        if spec.data is not None:
            fh.write(spec.data)
        else:
            header = f'PANXU-SIM {spec.rel}\n'.encode('utf-8')[:min(spec.size, 512)]
            if spec.sparse and not winapi.make_sparse(fh):
                raise OSError('这个磁盘不支持稀疏文件（需要 NTFS），无法创建演练环境')
            fh.write(header)
            if spec.size > len(header):
                # Seek past the end and write the last byte: the gap stays a hole. (truncate() would
                # not do: on Windows the C runtime extends files by writing zeros, sparse or not.)
                fh.seek(spec.size - 1)
                fh.write(b'\0')
    created = modified = now - spec.age * DAY
    winapi.set_file_times(path, created=created, modified=modified, accessed=now - spec.atime_age * DAY)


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
