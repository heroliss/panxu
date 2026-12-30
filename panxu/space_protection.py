"""Recognise exact service locations before a space scan touches their contents.

These boundaries grant no permission to remove anything. They are independent
of the Hidden and System attributes, which are common on ordinary user data.
"""
from __future__ import annotations

import ntpath
from typing import NamedTuple

from . import paths


class Boundary(NamedTuple):
    path: str
    title: str
    note: str


# Match only anchored paths. In particular don't prune all of ProgramData,
# Windows, Defender, the Recycle Bin, or any folder just called 'Cache'.
_DEFENDER = ('Defender 高级威胁防护', '防护服务管理的配置或运行数据。请在 Windows 安全中心查看防护状态。')
_BOOT = ('Windows 启动文件', '供系统启动使用，保留原文件和权限。')
_LOCATIONS = (
    (r'%SystemDrive%\bootmgr', *_BOOT),
    (r'%SystemDrive%\BOOTNXT', *_BOOT),
    (r'%SystemRoot%\CSC', 'Windows 脱机文件', '可能有尚未同步的工作文件。请在同步中心管理。'),
    (r'%SystemRoot%\ServiceProfiles\LocalService\AppData\Local\Microsoft\Ngc',
     'Windows Hello 登录数据', '涉及设备登录，请在 Windows 的“登录选项”中管理。'),
    (r'%SystemRoot%\System32\config\BFS', 'Windows 系统配置', '系统配置目录中的专用数据，保留给 Windows 管理。'),
    (r'%SystemRoot%\System32\WebThreatDefSvc', 'Web 威胁防护服务', '由防护服务管理，保留原有目录和权限。'),
    (r'%ProgramFiles%\Windows Defender Advanced Threat Protection\Classification\Configuration', *_DEFENDER),
    (r'%ProgramData%\Microsoft\Windows Defender Advanced Threat Protection', *_DEFENDER),
    (r'%ProgramData%\Microsoft\UOPProviders\Microsoft.Windows.Update.AutomaticAppUpdater',
     '应用自动更新', '由 Windows 的更新组件维护，请在系统更新设置中管理。'),
    (r'%ProgramData%\Microsoft\Windows\CapabilityAccessManager',
     '应用权限管理', '涉及应用访问权限，请在 Windows 的“隐私和安全性”中管理。'),
    (r'%ProgramData%\Microsoft\Windows\SystemData',
     'Windows 系统数据', '包含由 Windows 管理的账户相关数据，请保留。'),
)
_VOLUMES = {
    'system volume information': ('System Volume Information', '卷系统信息',
                                  '可能包含还原点、卷影副本等卷数据。请在“系统保护”中管理还原点。'),
    '$mfedeeprem': ('$MfeDeepRem', *paths.MANAGED_DRIVE_FOLDERS['$mfedeeprem'][1:]),
}

# These names do not establish a protected system location on every PC.
# Offer guidance only for a real access failure. Never filter by these hints.
_NOTES = (
    (r'%ProgramData%\Windows Master Store\ServiceData',
     '这里是程序数据下的服务目录。仅凭目录名无法确认由谁管理，请保留原权限。'),
    (r'%SystemRoot%\SystemTemp\PresentMonServiceEtl',
     '这个位置在系统临时目录内，可能有服务正在使用的跟踪日志。临时目录中的内容也需要逐项判断。'),
)


def denied_note(folder, env):
    for template, note in _NOTES:
        location = paths.expand(template, env)
        if location and paths.is_within(folder, location):
            return note
    return ''


def matcher(env, drive_roots):
    """Build once per scan. Return the public boundary, never a private child name."""
    known = {}
    for template, title, note in _LOCATIONS:
        location = paths.expand(template, env)
        if location and ntpath.isabs(location) and not location.startswith('\\\\'):
            known[paths.key(location)] = Boundary(paths.native(location), title, note)
    for root in drive_roots:
        for name, title, note in _VOLUMES.values():
            location = ntpath.join(root, name)
            known[paths.key(location)] = Boundary(paths.native(location), title, note)
    prefixes = tuple(k + '\\' for k in known)
    volumes = tuple(_VOLUMES)

    def match(k):
        if not drive_roots and k[1:3] == ':\\' and k.startswith(volumes, 3):
            info = _VOLUMES.get(k[3:].partition('\\')[0])
            if info:
                name, title, note = info
                return Boundary(k[:2].upper() + '\\' + name, title, note)
        if k in known:
            return known[k]
        # Necessary for a scan or review beginning underneath a boundary.
        if k.startswith(prefixes):
            return next(item for base, item in known.items() if k.startswith(base + '\\'))
        return False

    return match
