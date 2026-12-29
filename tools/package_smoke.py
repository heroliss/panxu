"""Start a built package the way a user gets it: extracted from a zip that was downloaded.

    python tools/package_smoke.py dist/PanXu-<version>-win-x64.zip

A browser marks a downloaded zip as coming from the internet (the Zone.Identifier stream) and Windows passes
the mark on to every extracted file. A package that starts fine from the build folder can fail with it (2.2.0
did: .NET refused to load Python.Runtime.dll). This extracts the zip into a temporary folder, marks every file,
starts PanXu.exe in a temporary 演练环境 (no UAC, nothing real is touched) and checks that its window opens.
Windows only; exit code 0 when the window opened.
"""
import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

MARK = '[ZoneTransfer]\r\nZoneId=3\r\n'
WINDOW_TITLE = '盘序（演练环境）'
BLOCKED = 'Windows 拒绝了这份程序或程序文件已消失。请暂停发布，核对 Windows 安全中心的保护历史记录。'


def digest(path: Path) -> str:
    with path.open('rb') as fh:
        return hashlib.file_digest(fh, 'sha256').hexdigest()


def ready(titles: list[str], folder: Path, expected: dict[str, str]) -> bool:
    """A dialog or a window whose files were altered after launch is not a pass."""
    if WINDOW_TITLE not in titles or 'PanXu.exe' not in expected or any(t.startswith('dialog: ') for t in titles):
        return False
    return all(digest(folder / name) == before for name, before in expected.items())


def mark_downloaded(folder: str) -> int:
    count = 0
    for base, _, files in os.walk(folder):
        for name in files:
            with open(os.path.join(base, name) + ':Zone.Identifier', 'w', encoding='ascii', newline='') as fh:
                fh.write(MARK)
            count += 1
    return count


def window_titles(pid: int) -> list[str]:
    user32 = ctypes.windll.user32
    titles = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            text = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(ctypes.c_void_p(hwnd), text, 256)
            if text.value:
                klass = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(ctypes.c_void_p(hwnd), klass, 256)
                titles.append(('dialog: ' if klass.value == '#32770' else '') + text.value)
        return True
    user32.EnumWindows(visit, None)
    return titles


def main() -> int:
    if os.name != 'nt' or len(sys.argv) != 2:
        print(__doc__)
        return 2
    # The downloaded package runs only in simulation. Do not disturb a real check-up or another demo.
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    running = kernel32.OpenMutexW(0x00100000, False, 'Local\\PanXu-SandboxInstance')   # SYNCHRONIZE
    err = ctypes.get_last_error()
    if running or err == 5:       # 5: an elevated instance
        if running:
            kernel32.CloseHandle(running)
        print('盘序演练环境正在运行，请先关闭演练窗口。真实体检窗口可以保留。')
        return 3
    work = tempfile.mkdtemp(prefix='panxu-package-')
    proc = None
    try:
        with zipfile.ZipFile(sys.argv[1]) as zf:
            zf.extractall(work)
        exe = os.path.join(work, 'PanXu', 'PanXu.exe')
        if not os.path.isfile(exe):
            print('PanXu\\PanXu.exe is not in the zip')
            return 1
        folder = Path(exe).parent
        expected = {str(p.relative_to(folder)): digest(p) for p in folder.rglob('*') if p.is_file()}
        print('PanXu.exe SHA-256', expected['PanXu.exe'], flush=True)
        print(f'marked {mark_downloaded(work)} files as downloaded', flush=True)
        proc = subprocess.Popen([exe, '--sandbox', os.path.join(work, 'sandbox'),
                                 '--data-dir', os.path.join(work, 'data')])
        titles: list[str] = []
        end = time.monotonic() + 60
        while time.monotonic() < end and proc.poll() is None:
            titles = window_titles(proc.pid)
            if titles:
                time.sleep(6)   # wait for initialization and check the same process and files again
                titles = window_titles(proc.pid)
                break
            time.sleep(0.5)
        if proc.poll() is None and ready(titles, folder, expected):
            print('ok: the window opened:', titles)
            return 0
        if not os.path.isfile(exe):
            print(BLOCKED)
        print('FAILED: expected a stable demo window and unmodified package. Windows:', titles or 'none',
              '(exit code %s)' % proc.poll() if proc.poll() is not None else '')
        return 1
    except OSError as exc:
        if getattr(exc, 'winerror', None) in (225, 226) or isinstance(exc, FileNotFoundError):
            print(BLOCKED)
        print('FAILED:', exc)
        return 1
    finally:
        if proc is not None and proc.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.kill()
            proc.wait(10)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
