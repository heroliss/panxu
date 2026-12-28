"""Create a separate, local DPAPI signing identity and publishable PanXu stable feed.

No credentials are accepted on the command line. The encrypted key stays outside
the project and is never needed to build a reader or verify a public release.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from panxu import fsops, winapi  # noqa: E402
from tools.verify_download import check_package  # noqa: E402


def signing_key(create=False):
    if os.name != 'nt':
        raise RuntimeError('Release signing requires Windows DPAPI')
    home = Path(os.environ['LOCALAPPDATA']) / 'PanXuRelease'
    key_file = home / 'stable-ed25519.dpapi'
    if create:
        home.mkdir(exist_ok=True)
    if fsops.has_reparse_ancestor(str(home)) or not home.is_dir():
        raise RuntimeError('Missing or redirected PanXuRelease directory')
    if create:
        private = Ed25519PrivateKey.generate()
        sealed, scheme = winapi.protect_secret(private.private_bytes_raw())
        if scheme != 'dpapi':
            raise RuntimeError('Current-user encryption is unavailable')
        with key_file.open('xb') as dest:
            dest.write(sealed)
    if fsops.has_reparse_ancestor(str(key_file)) or not key_file.is_file() or key_file.stat().st_nlink != 1:
        raise RuntimeError('Refusing a linked or missing release key')
    return Ed25519PrivateKey.from_private_bytes(winapi.unprotect_secret(key_file.read_bytes(), 'dpapi'))


def sign(release, folder, private):
    from panxu import updater

    body = updater.stable_fields(release)
    for asset in body['assets']:
        check_package(folder / asset['name'], asset)
    if 'panxu-refresh-' in body['body']:
        import hashlib
        import zipfile
        markers = [updater.REFRESH_MARKER.fullmatch(line) for line in body['body'].splitlines()
                   if 'panxu-refresh-' in line]
        with zipfile.ZipFile(folder / body['assets'][1]['name']) as archive:
            index = archive.read('PanXu/PanXu.files.json')
        if (len(markers) != 1 or not markers[0] or markers[0].group(1) != hashlib.sha256(index).hexdigest()
                or json.loads(index).get('version') != body['tag_name'][1:]):
            raise ValueError('Automatic update marker and packaged file index do not match.')
    body['signature'] = private.sign(updater.stable_bytes(body)).hex()
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--init', action='store_true', help='One-time setup. Will not overwrite an existing key.')
    parser.add_argument('--release', type=Path, help='The official /repos/heroliss/panxu/releases/latest JSON')
    parser.add_argument('--packages', type=Path, help='Directory of verified local release packages')
    parser.add_argument('--out', type=Path, help='A new stable.json in the release staging directory')
    args = parser.parse_args()
    if args.init:
        if args.release or args.packages or args.out:
            parser.error('--init is a separate operation')
        print(signing_key(True).public_key().public_bytes_raw().hex())
        return
    if not (args.release and args.packages and args.out):
        parser.error('specify --release, --packages and --out')

    from panxu import updater

    private = signing_key()
    if private.public_key().public_bytes_raw().hex() != updater.STABLE_PUBLIC_KEY:
        raise RuntimeError('This signing identity does not match the pinned public key')
    release = json.loads(args.release.read_text(encoding='utf-8-sig'))
    if release.get('url') != f'https://api.github.com/repos/{updater.REPO}/releases/{release.get("id")}':
        raise ValueError('Unexpected GitHub release origin')
    feed = sign(release, args.packages, private)
    updater.verify_stable(feed)
    with args.out.open('x', encoding='utf-8', newline='\n') as dest:
        json.dump(feed, dest, separators=(',', ':'), ensure_ascii=False, sort_keys=True)
        dest.write('\n')
    print('Verified and signed', feed['tag_name'], 'with', len(feed['assets']), 'packages')


if __name__ == '__main__':
    main()
