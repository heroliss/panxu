"""Compare the final Windows payload with the reviewed third-party inventory.

Run inside the build environment. This check reads the frozen executable,
never launches it, and does not silently bless newly collected libraries.
"""
from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import platform
import sys

from .release_files import files


MANIFEST = 'licenses/third-party/manifest.json'


def digest(file: Path):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def binary_inventory(root, paths):
    return [{'path': rel.as_posix(), 'bytes': (root / rel).stat().st_size, 'sha256': digest(root / rel)}
            for rel in sorted(paths, key=lambda p: p.as_posix()) if rel.suffix.lower() in ('.dll', '.pyd', '.jar')]


def archive_inventory(exe):
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(exe))
    bundled = archive.open_embedded_archive('PYZ.pyz').toc
    roots = {name.partition('.')[0] for name in bundled}
    if 'panxu' not in roots or 'run' not in archive.toc:
        raise ValueError('Unexpected entry point in the frozen application.')
    return {'third_party_top_level_modules': sorted(roots - set(sys.stdlib_module_names) - {'panxu'}),
            'vendored_modules': sorted(name for name in bundled if name.startswith('setuptools._vendor.')),
            'embedded_hooks': [name for name in archive.toc if name.startswith(('pyiboot', 'pyi_rth_'))]}


def verify_notices(root, paths, manifest):
    declared = {item['path']: item for item in manifest['files']}
    actual = {p.as_posix() for p in paths if p.parts[0] == 'licenses'} - {MANIFEST}
    if not actual or set(declared) != actual or len(declared) != len(manifest['files']):
        raise ValueError('License inventory mismatch. Check for missing, duplicate or extra files.')
    for rel in sorted(actual):
        f = root / rel
        if f.stat().st_size != declared[rel]['bytes'] or digest(f) != declared[rel]['sha256']:
            raise ValueError(f'Third-party notice changed: {rel}')


def verify(root, compiler=None):
    paths = list(files(root))
    manifest = json.loads((root / MANIFEST).read_text('utf-8'))
    verify_notices(root, paths, manifest)
    details = manifest['observed_bundle']
    for name, value in archive_inventory(root / 'PanXu.exe').items():
        if value != details[name]:
            raise ValueError(f'Frozen Python inventory changed: {name}')
    binaries = binary_inventory(root, paths)
    if binaries != manifest['binary_inventory']:
        raise ValueError('Native library set or bytes changed. Review the new inventory.')
    hashes = {f['path']: f['sha256'] for f in binaries}
    for match in manifest['webview2_sdk_binary_matches']:
        if hashes.get(match['path']) != match['sha256']:
            raise ValueError('WebView2 SDK does not match the reviewed NuGet payload.')
    if platform.python_version() != manifest['runtime_versions']['python']:
        raise ValueError('Review the updated Python runtime.')
    for component in manifest['components']:
        if component['name'] == 'NSIS':
            continue
        if metadata.version(component['name']) != component['version']:
            raise ValueError('Review the updated distribution: ' + component['name'])
    if compiler and digest(compiler) != manifest['installer']['makensis_sha256']:
        raise ValueError('NSIS compiler differs from the reviewed release.')
    print(f"Checked {len(manifest['files'])} notices, {len(binaries)} native libraries and Python archive.")


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    cli.add_argument('--compiler', type=Path)
    args = cli.parse_args()
    verify(args.root, args.compiler)
