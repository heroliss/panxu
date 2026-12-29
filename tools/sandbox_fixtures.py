"""Developer-only stress fixtures. Never imported by the desktop application.

These tests need exact logical sizes, protected look-alikes, installation paths and
sparse files on a dedicated temporary disk. Use panxu.sandbox.Sandbox for a demo.
"""
from __future__ import annotations

import os
import random
import time

from panxu import winapi
from panxu.sandbox import (DAY, KB, MB, OTHER_USER, USER, Sandbox, _Spec, _sample_invoice,
                           _sample_screen, _zip_bytes, docx, pptx, xlsx)


def _blob(seed: int, size: int, header: bytes = b'') -> bytes:
    rng = random.Random(seed)
    return header + rng.randbytes(max(0, size - len(header)))


JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00'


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


class FullSandbox(Sandbox):
    """Use the original developer fixture set with the normal isolation boundaries."""
    layout = staticmethod(_layout)
    write_sample = staticmethod(_write)

    def has_program(self, path: str) -> bool:
        return bool(path and os.path.isfile(path))

    def set_hibernate(self, enabled: bool) -> None:
        """Stand-in for powercfg /hibernate on|off: hiberfil.sys appears or disappears."""
        path = self.native('C/hiberfil.sys')
        if enabled and not os.path.exists(path):
            _write(path, _Spec('C/hiberfil.sys', 3270 * MB, age=0), time.time())
        elif not enabled and os.path.exists(path):
            os.remove(path)
