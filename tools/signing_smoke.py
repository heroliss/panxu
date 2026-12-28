"""Exercise the NSIS uninstaller signing hook without certificates or installation.

Run on Windows: python -m tools.signing_smoke --compiler .../makensis.exe
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import os
import subprocess
import tempfile

from .release_audit import MANIFEST, digest
from .release_files import inventory


ROOT = Path(__file__).resolve().parents[1]


def check(compiler: Path, work: Path):
    expected = json.loads((ROOT / MANIFEST).read_text('utf-8'))['installer']['makensis_sha256']
    if digest(compiler) != expected:
        raise ValueError('Unexpected NSIS compiler. Review the release inventory.')
    payload = work / 'PanXu'
    payload.mkdir()
    for name in ('PanXu.exe', 'PanXu.exe.config', 'QuickStart.html', 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md'):
        (payload / name).write_bytes(b'Not an executable. Test fixture.')
    allowlist, banner = work / 'payload.nsh', work / 'banner.bmp'
    inventory(payload, allowlist)
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                    str(ROOT / 'tools/installer_banner.ps1'), '-Destination', str(banner)], check=True, timeout=30)
    log = work / 'calls.txt'
    mock = work / 'test signer.cmd'
    mock.write_text('@echo off\n>>"%~dp0calls.txt" echo %*\n'
                    'if "%1"=="sign" exit /b %TEST_SIGN%\n'
                    'if "%1"=="verify" exit /b %TEST_VERIFY%\nexit /b 135\n', encoding='ascii')
    for mode, count, success in [('unsigned', 0, True), ('mock', 2, True), ('deny-sign', 1, False),
                                 ('deny-verify', 2, False), ('forbid-smoke', 0, False)]:
        log.unlink(missing_ok=True)
        setup = work / (mode + '.exe')
        args = [str(compiler), '/V2', '/INPUTCHARSET', 'UTF8', '/DPX_VERSION=0.0.1',
                f'/DPX_ICON={ROOT / "assets/panxu.ico"}', f'/DPX_BANNER={banner}', f'/DPX_PAYLOAD={payload}',
                f'/DPX_INVENTORY={allowlist}', f'/DPX_OUT={setup}']
        if mode != 'unsigned':
            args.extend([f'/DPX_SIGN_TOOL={mock}', '/DPX_SIGN_CERT=' + '0' * 40,
                         '/DPX_TSA=https://time.example.invalid/tsa'])
        if mode == 'forbid-smoke':
            args.append('/DPX_TEST=isolated')
        env = dict(os.environ, TEST_SIGN='1' if mode == 'deny-sign' else '0',
                   TEST_VERIFY='2' if mode == 'deny-verify' else '0')
        result = subprocess.run([*args, str(ROOT / 'installer/PanXu.nsi')], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45)
        calls = log.read_bytes().splitlines() if log.exists() else []
        if len(calls) != count or (result.returncode == 0) != success or (success and not setup.is_file()):
            raise RuntimeError(f'{mode}: {len(calls)} signer calls, NSIS returned {result.returncode}. '
                               + result.stdout.decode('utf-8', errors='replace')[-800:])
        if calls and not (calls[0].startswith(b'sign /s My /sha1 ' + b'0' * 40)
                          and b'/fd SHA256 /tr "https://time.example.invalid/tsa" /td SHA256 "' in calls[0]):
            raise RuntimeError('Missing explicit certificate, digest or timestamp.')
        if len(calls) == 2 and not (calls[1].startswith(b'verify /pa /all /tw "')
                                    and calls[1].split(b'"')[-2] == calls[0].split(b'"')[-2]):
            raise RuntimeError('The signed and verified file must be the same.')
        print(mode, 'ok')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--compiler', type=Path, required=True)
    options = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix='PanXu signing test ') as directory:
        check(options.compiler.resolve(strict=True), Path(directory).resolve())
