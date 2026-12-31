"""Build an exact per-file installer inventory from the frozen Windows package."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat


# Match the desktop preflight without relying on machine-wide long-path settings.
SWAP_DIR_UNITS = 173


_OTHER_PLATFORMS = {
    '_internal/webview/lib/pywebview-android.jar',
    '_internal/webview/lib/webbrowserinterop.x86.dll',
    '_internal/clr_loader/ffi/dlls/x86/clrloader.dll',
}


def system_runtime(relative: Path) -> bool:
    """Use Windows 10/11 UCRT and the installed .NET Framework facades.

    Keep pythonnet itself, the Python-distributed Visual C++ runtime and the
    WebView2 SDK loader. Do not filter matching names elsewhere in the tree.
    """
    name = relative.name.lower()
    parent = relative.parent.as_posix().lower()
    if parent == '_internal':
        return name == 'ucrtbase.dll' or name.startswith('api-ms-win-') and name.endswith('.dll')
    if parent == '_internal/pythonnet/runtime':
        return name in ('netstandard.dll', 'microsoft.win32.primitives.dll') or (
            name.startswith('system.') and name.endswith('.dll'))
    return False


def omit(relative: Path) -> bool:
    # pywebview's Edge backend resolves *all* WebView2 runtime directories
    # at startup, even in an x64 process. Retain those exact SDK files.
    return system_runtime(relative) or relative.as_posix().lower() in _OTHER_PLATFORMS


def _inspect(path: Path, folder: bool):
    st = path.lstat()
    if (not (stat.S_ISDIR if folder else stat.S_ISREG)(st.st_mode)
            or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not folder and st.st_nlink != 1):
        raise ValueError(f'Unexpected file type, alias or link in package: {path.name}')


def files(root: Path):
    _inspect(root, True)
    if root.resolve(strict=True) != root.absolute():
        raise ValueError('The package must be a local folder without links.')
    def fail(error):
        raise error
    for base, dirs, names in os.walk(root, onerror=fail):
        dirs.sort()
        for name in sorted(dirs + names):
            if (not re.fullmatch(r'[A-Za-z0-9_.@+() -]+', name) or name.endswith(('.', ' '))
                    or name.casefold().startswith(('duplicate-index-', 'px-dup-'))
                    or name.casefold() in {'settings.json', 'secrets.json', 'chatgpt.dpapi', 'history.jsonl',
                                          'ai_cache.json', 'panxu.log', 'uninstall.exe', 'panxu.install', '.env',
                                          '.git', '__pycache__', 'dev', 'sandbox'}):
                raise ValueError(f'Unexpected package file name: {name}')
            path = Path(base) / name
            _inspect(path, name in dirs)
            if name in names:
                yield path.relative_to(root)


def stage(source: Path, target: Path):
    if target.exists() or target.resolve().is_relative_to(source.resolve()):
        raise ValueError('Stage in a fresh directory outside the frozen build.')
    paths = list(files(source))
    if not {Path('PanXu.exe'), Path('_internal/pythonnet/runtime/Python.Runtime.dll')} <= set(paths):
        raise ValueError('Frozen application missing or incomplete.')
    target.mkdir(parents=True)
    omitted = []
    for rel in paths:
        if omit(rel):
            omitted.append(rel)
            continue
        (target / rel.parent).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, target / rel)
    print(f'Staged {len(paths) - len(omitted)} files, omitted {len(omitted)} platform files.')


def manifest(root: Path, version: str):
    """Index the final, signed payload for local change detection, never as a deletion list."""
    if not re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){2}', version):
        raise ValueError('Invalid release version.')
    rows = {}
    for rel in files(root):
        with (root / rel).open('rb') as src:
            digest = hashlib.file_digest(src, 'sha256').hexdigest()
        rows[rel.as_posix()] = {'size': (root / rel).stat().st_size, 'sha256': digest}
    doc = {'schema': 1, 'product': 'heroliss.panxu.1', 'version': version, 'files': rows}
    with (root / 'PanXu.files.json').open('x', encoding='utf-8', newline='\n') as dest:
        json.dump(doc, dest, sort_keys=True, separators=(',', ':'))


def check_upgrade_layout(previous: Path, paths):
    """Reject a payload that would leave old files outside NSIS's compiled allowlist.

    Compare a separately verified official ZIP extraction. Never add names from
    this input to an installer, a deletion list or the current manifest.
    """
    old = {p.as_posix() for p in files(previous)}
    index = 'PanXu.files.json'
    if index not in old or (previous / index).stat().st_size > 256 * 1024:
        raise ValueError('Use the PanXu folder extracted from the previous official ZIP.')
    doc = json.loads((previous / index).read_text(encoding='utf-8'))
    if (not isinstance(doc, dict) or doc.get('product') != 'heroliss.panxu.1'
            or doc.get('schema') != 1 or not isinstance(doc.get('files'), dict)
            or old != set(doc['files']) | {index} or 'PanXu.exe' not in old):
        raise ValueError('Previous payload is not a complete indexed portable release.')
    removed = sorted(old.difference(p.as_posix() for p in paths))
    if removed:
        raise ValueError(f'Automatic update would reject {len(removed)} previous file(s) outside the new '
                         f'installer inventory: {", ".join(removed[:10])}. Review the packaging change.')
    print(f'Upgrade layout covers all {len(old)} previous files.')


def inventory(root: Path, out: Path, previous: Path | None = None):
    paths = list(files(root))
    required = {Path(n) for n in ('PanXu.exe', 'PanXu.exe.config', 'QuickStart.html',
                                 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md')}
    if not required <= set(paths) or any(omit(p) for p in paths):
        raise ValueError('Incomplete application or unexpected system runtime files.')
    if previous is not None:
        if root.resolve() == previous.resolve():
            raise ValueError('Use separate previous and current package folders.')
        check_upgrade_layout(previous, paths)
    dirs = sorted({d for p in paths for d in p.parents if d.parts}, key=lambda d: (len(d.parts), d.as_posix()))
    kb = (sum((root / p).stat().st_size for p in paths) + 1023) // 1024
    # All payload names have already been checked for ASCII. Include the separator.
    if (any(SWAP_DIR_UNITS + 1 + len(p.as_posix()) >= 260 for p in paths)
            or any(SWAP_DIR_UNITS + 1 + len(d.as_posix()) >= 248 for d in dirs)):
        raise ValueError('Payload path too long for the Windows update and rollback directories.')
    lines = [f'!define PX_SIZE {kb}', f'!define PX_SWAP_LIMIT {SWAP_DIR_UNITS}', '!macro PXExtract']
    for d in [Path('.'), *dirs]:
        path = '' if not d.parts else '\\' + str(d.as_posix()).replace('/', '\\')
        lines.append(f'  SetOutPath "$Stage{path}"')
        # Put the signed index first, so even an interrupted extraction is identifiable.
        children = sorted((p for p in paths if p.parent == d), key=lambda p: p.name != 'PanXu.files.json')
        for p in children:
            lines.append(f'  File "${{PX_PAYLOAD}}{path}\\{p.name}"')
    lines.extend(['!macroend', '', '!macro PXCheckStage'])
    # Reject incomplete or skipped files while the old version is still active.
    for p in paths:
        size = (root / p).stat().st_size
        if size > 0x7fffffff:
            raise ValueError('Installer file exceeds the seek limit.')
        lines.append('  !insertmacro PXCheckLength "$Stage\\' + p.as_posix().replace('/', '\\') + f'" {size}')
    lines.extend(['!macroend', '', '!macro PXVerify'])
    # Guard each known directory before touching any of its children.
    # Never consume a list of deletion targets from an existing installation.
    for d in dirs:
        lines.append('  !insertmacro PXCheckDir "$Work\\' + d.as_posix().replace('/', '\\') + '"')
    for p in paths:
        lines.append('  !insertmacro PXGuardFile "$Work\\' + p.as_posix().replace('/', '\\') + '"')
    # An unattended replacement may only retire files known to this build.
    lines.extend(['!macroend', '', '!macro PXCountKnown', '  StrCpy $R5 0', '  StrCpy $R6 0',
                  '  StrCpy $R7 -1', '  !insertmacro PXCountFolder "$Work"'])
    for d in dirs:
        lines.append('  !insertmacro PXCountFolder "$Work\\' + d.as_posix().replace('/', '\\') + '"')
    for p in paths:
        lines.append('  !insertmacro PXOwnedFile "$Work\\' + p.as_posix().replace('/', '\\') + '"')
    lines.extend(['!macroend', '', '!macro PXRemove'])
    for p in paths:
        lines.append('  Delete "$Work\\' + p.as_posix().replace('/', '\\') + '"')
    for d in reversed(dirs):
        lines.append('  RMDir "$Work\\' + d.as_posix().replace('/', '\\') + '"')
    lines.append('!macroend')
    with out.open('x', encoding='utf-8-sig', newline='\n') as fh:
        fh.write('\n'.join(lines) + '\n')
    print(f'Installer allowlist: {len(paths)} files and {len(dirs)} folders.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('stage', 'inventory', 'manifest'))
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--upgrade-from', type=Path, help='Previous verified ZIP extraction, for inventory only')
    args = parser.parse_args()
    if args.upgrade_from is not None and args.action != 'inventory':
        parser.error('--upgrade-from applies to inventory only')
    if args.action == 'manifest':
        manifest(args.source, str(args.target))
    elif args.action == 'inventory':
        inventory(args.source, args.target, args.upgrade_from)
    else:
        stage(args.source, args.target)


if __name__ == '__main__':
    main()
