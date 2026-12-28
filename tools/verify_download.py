"""Verify PanXu downloads offline using the pinned release key. Never execute the packages."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from panxu import fsops, updater  # noqa: E402


def _local_file(path: Path):
    if fsops.has_reparse_ancestor(str(path)):
        raise ValueError('Missing file, link or cloud placeholder. Choose a regular local file.')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Expected a regular local file.')
    return info


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def check_package(path: Path, asset: dict) -> None:
    """Used both before signing and after downloading. The descriptor comes from stable_fields."""
    before = _local_file(path)
    if path.name != asset['name'] or before.st_size != asset['size']:
        raise ValueError('Package name or size does not match the release.')
    digest = hashlib.sha256()
    with path.open('rb') as src:
        if _identity(os.fstat(src.fileno())) != _identity(before):
            raise ValueError('Package changed before verification.')
        remaining = before.st_size
        while remaining:
            chunk = src.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError('Unexpected end of package.')
            digest.update(chunk)
            remaining -= len(chunk)
        if src.read(1) or _identity(os.fstat(src.fileno())) != _identity(before):
            raise ValueError('Package changed during verification.')
    if _identity(_local_file(path)) != _identity(before):
        raise ValueError('Package was replaced during verification.')
    if 'sha256:' + digest.hexdigest() != asset['digest']:
        raise ValueError('SHA-256 mismatch. Do not run or extract this download.')


def verify_files(manifest: Path, version: str, downloads: list[Path]) -> list[dict]:
    if not downloads or len(downloads) > 2:
        raise ValueError('Select the installer, the ZIP or both.')
    limit = 65536
    if _local_file(manifest).st_size > limit:
        raise ValueError('Manifest is too large.')
    with manifest.open('rb') as src:
        raw = src.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Manifest is too large.')
    fields = updater.verify_stable(json.loads(raw.decode('utf-8-sig')))
    if fields['tag_name'] != 'v' + version.removeprefix('v'):
        raise ValueError('The signed release is not the requested version.')
    pending = {asset['name']: asset for asset in fields['assets']}
    checked = []
    for path in downloads:
        asset = pending.pop(path.name, None)
        if asset is None:
            raise ValueError('Unexpected or duplicate file. Use the original release filenames.')
        check_package(path, asset)
        checked.append(asset)
    return checked


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--manifest', type=Path, required=True, help='Local signed stable.json')
    cli.add_argument('--version', required=True, help='Expected version, e.g. 2.6.1')
    cli.add_argument('downloads', type=Path, nargs='+', help='Original setup EXE, ZIP or both')
    args = cli.parse_args()
    try:
        checked = verify_files(args.manifest, args.version, args.downloads)
    except (updater.UpdateError, OSError, ValueError, RecursionError, ImportError) as exc:
        print('NOT verified:', exc, file=sys.stderr)
        return 1
    print('Ed25519 manifest and file hashes match. This does not verify Windows Authenticode or safety.')
    for asset in checked:
        print(asset['name'], asset['digest'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
