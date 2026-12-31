"""Application entry: single instance, elevation hand-off, pywebview window."""
from __future__ import annotations

import argparse
import base64
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import time
import traceback

from . import APP_NAME, __version__, paths, ui_bundle, winapi

log = logging.getLogger('panxu')
SANDBOX_MUTEX = r'Local\PanXu-SandboxInstance'


def default_data_dir() -> str:
    base = paths.environment().get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'PanXu')


def prepare_sandbox(root: str):
    """A fresh demo works offline. Never import credentials or identifiers from the real profile."""
    from . import sandbox
    from .settings import Settings
    sb = sandbox.Sandbox(root)
    sandbox.activate(sb)
    data_dir = os.path.join(sb.root, 'data')
    if not os.path.isdir(data_dir):
        from .ai_client import PRESET_BY_ID
        Settings(data_dir).update({
            'extra_personal_paths': [sb.native('D/资料'), sb.native('D/下载')],
            'ai': {'preset': 'ollama', 'base_url': PRESET_BY_ID['ollama']['base_url'], 'model': 'demo-local'}})
    return sb, data_dir


def setup_logging(data_dir: str, debug: bool):
    os.makedirs(data_dir, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(os.path.join(data_dir, 'panxu.log'), maxBytes=2_000_000,
                                                   backupCount=2, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s'))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.DEBUG if debug else logging.INFO)


def report_crash(data_dir: str | None = None, *, create_log: bool = True) -> None:
    """Call from an except block. Without a console (pythonw, the packaged exe) an error would vanish:
    write it to panxu.log and tell the user in a message box where to find it."""
    data_dir = data_dir or default_data_dir()
    def log_path():
        return next((h.baseFilename for h in logging.getLogger().handlers
                     if isinstance(h, logging.FileHandler) and os.path.basename(h.baseFilename) == 'panxu.log'), None)

    if create_log and not log_path():
        try:
            setup_logging(data_dir, False)
        except OSError:
            pass
    log.exception('PanXu stopped with an error')
    if sys.stderr is not None:
        traceback.print_exc()
    error = sys.exc_info()[1]
    filename = log_path()
    details = f'详细信息记在 {filename}' if filename else '无法写入日志，请检查数据文件夹的写入权限和可用空间。'
    hint = ''
    if getattr(sys, 'frozen', False):
        hint = ('\n\n若窗口无法打开，请检查 Microsoft Edge WebView2 运行时，'
                '然后按程序旁的 QuickStart.html 指引修复或重新解压。')
    winapi.message_box(f'盘序遇到问题，没能继续运行。\n{error}{hint}\n\n{details}', APP_NAME)


def _self_command() -> tuple[str, list[str]]:
    """How to start this program again (frozen exe or python + run.py)."""
    if getattr(sys, 'frozen', False):
        return sys.executable, []
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'run.py')
    return sys.executable, [script]


def launch_elevated(data_dir, sandbox=None, debug=False, ticket=None):
    """Keep the original user's paths/data directory, including credential-based UAC."""
    if sandbox is not None:
        return False  # simulation must never display a real UAC prompt, even through a direct call
    exe, prefix = _self_command()
    user_env = {k: os.environ.get(k, '') for k in paths.USER_ENV_KEYS}
    user_env.update({k: v for k, v in paths.environment().items() if k in paths.USER_ENV_KEYS})
    token = base64.b64encode(json.dumps(user_env).encode('utf-8')).decode('ascii')
    extra = ['--elevated', '--user-env', token, '--data-dir', os.path.abspath(data_dir)]
    if debug:
        extra.append('--debug')
    if ticket:
        extra += ['--resume', ticket]
    return winapi.relaunch_as_admin(exe, subprocess.list2cmdline(prefix + extra), os.getcwd())


def auto_elevate(data_dir, *, attempted=False, sandbox=None, debug=False):
    from .settings import Settings
    if sandbox is not None or attempted or not winapi.IS_WINDOWS or winapi.is_admin():
        return False
    if not Settings(data_dir).get().get('admin_on_start', True):
        return False
    return launch_elevated(data_dir, debug=debug)


def _initial_dark(backend) -> bool:
    theme = backend.settings.get().get('theme', 'system')
    if theme == 'dark':
        return True
    if theme == 'light':
        return False
    try:
        vals = dict(backend.apps._reg().values('HKCU', r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'))
        if 'AppsUseLightTheme' in vals:
            return int(vals['AppsUseLightTheme']) == 0
    except Exception:  # noqa: BLE001
        pass
    return False


def create_app_window(backend, title):
    """Shared by the desktop app and the isolated native UI harness."""
    from .api import Bridge
    import webview
    dark = _initial_dark(backend)
    window = webview.create_window(title, html=ui_bundle.build(theme='dark' if dark else 'light'), js_api=Bridge(backend),
                                   width=1320, height=860, min_size=(1040, 700), text_select=True,
                                   background_color='#141819' if dark else '#ECEEEB',
                                   frameless=True, easy_drag=False, shadow=True)
    backend.window_controls.bind(window)
    window.events.shown += backend.meter.attach
    window.events.closed += backend.meter.close
    window.events.closing += backend.window_controls.closing
    return window


def _resident_launcher(sandbox, ticket):
    """Restart only our own desktop executable. Never pass a target, PID or an arbitrary profile."""
    if paths.is_foreign_user() or (winapi.simulation() is not None and sandbox is None):
        raise OSError('Different user environment')
    exe, prefix = _self_command()
    args = [*prefix, '--monitor', '--after-window', ticket]
    if sandbox is not None:
        args.extend(['--sandbox', sandbox.root])
    if sandbox is None and winapi.is_admin():
        from pathlib import Path
        from .update_restart import _desktop_start
        _desktop_start(Path(exe), subprocess.list2cmdline(args))
    elif not winapi.shell_execute(exe, subprocess.list2cmdline(args)):
        raise OSError('Could not start the performance meter')


def _light_mode(settings, sandbox, trend):
    """Only native Windows UI. No AI, WebView, startup entries or desktop app sampling."""
    from .resource_monitor import ResourceMonitor, WindowsSource
    from .resource_meter import NativeMeter
    factory = sandbox.resources if sandbox is not None else lambda: WindowsSource(paths.environment())
    resources = ResourceMonitor(settings, factory)
    resources.restore_trend(trend)
    trend.clear()
    meter = NativeMeter(resources, demo=sandbox is not None)
    try:
        opened = meter.run()
        trend.extend(meter.trend)
        return meter.target if opened else None
    finally:
        resources.stop()


def main(argv=None):
    parser = argparse.ArgumentParser(description='盘序：Windows 磁盘清理助手')
    parser.add_argument('--data-dir')
    parser.add_argument('--debug', action='store_true', help='enable WebView developer tools')
    parser.add_argument('--monitor', action='store_true', help='在系统托盘启动，沿用悬浮窗设置')
    parser.add_argument('--after-window', nargs='?', const='', help=argparse.SUPPRESS)
    parser.add_argument('--elevated', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--apply-update', help=argparse.SUPPRESS)
    parser.add_argument('--finish-update', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--resume', help=argparse.SUPPRESS)
    parser.add_argument('--user-env', help=argparse.SUPPRESS)
    parser.add_argument('--sandbox', nargs='?', const='', metavar='DIR',
                        help=r'演练环境: run against a simulated PC (default %%LOCALAPPDATA%%\PanXu\sandbox)')
    args = parser.parse_args(argv)

    if args.after_window is not None and (not args.monitor or not args.after_window or not winapi.IS_WINDOWS):
        return 1
    if args.monitor and (args.elevated or args.apply_update is not None or args.finish_update
                         or args.user_env or args.resume or args.debug or args.data_dir):
        return 1

    args.resident = None
    if args.after_window:
        from . import resident
        args.resident = resident.receive(args.after_window)
        if args.resident is None:
            return 1

    if args.apply_update is not None:
        if (args.finish_update or args.sandbox is not None or args.data_dir or args.debug
                or args.elevated or args.user_env or args.resume):
            return 1
        from .installation import Installation
        from .refresh import RefreshStore
        from .update_restart import accept
        profile = default_data_dir()
        install = Installation.detect(profile)
        args.apply_update = accept(RefreshStore(profile, install, __version__) if install else None,
                                   args.apply_update)
        if not args.apply_update:
            return 1
    if args.user_env:
        try:
            paths.set_env_override(json.loads(base64.b64decode(args.user_env).decode('utf-8')))
        except (ValueError, UnicodeDecodeError):
            pass
    data_dir = args.data_dir or default_data_dir()
    demo = args.sandbox is not None
    if args.finish_update and (demo or args.data_dir or args.debug or args.elevated or args.user_env or args.resume):
        return 1
    title = APP_NAME + ('（演练环境）' if demo else '')
    # One real window (including its UAC hand-off), plus one isolated practice window.
    # Check first: a second launch must not initialize another simulation on disk.
    instance = winapi.SingleInstance(SANDBOX_MUTEX) if demo else winapi.SingleInstance()
    deadline = time.time() + (15 if args.elevated or args.apply_update or args.after_window else 0)
    while not instance.acquire():
        if time.time() >= deadline:
            if args.finish_update or args.apply_update or args.after_window:
                return 0
            if args.resume and not demo:
                from . import handoff
                handoff.discard(data_dir, args.resume)
            if not winapi.focus_window(title):
                from .resource_meter import activate_light
                if not activate_light(demo):
                    winapi.message_box(title + '已经在运行。', title)
            return 0
        time.sleep(0.3)  # the previous (non-elevated) instance is still closing

    try:
        return _run_window(args, data_dir, title)
    except Exception:
        # Report to the active profile. Never put a failed simulation in the normal log.
        report_crash(data_dir, create_log=not demo)
        return 1
    finally:
        instance.release()


def _run_window(args, data_dir, title):
    sb = None
    if args.sandbox is not None:
        try:
            sb, data_dir = prepare_sandbox(args.sandbox or os.path.join(default_data_dir(), 'sandbox'))
        except (RuntimeError, OSError, ValueError) as exc:
            winapi.message_box(f'无法打开演练环境。{exc}', title)
            return 1

    from .settings import Settings
    from_light = False
    page, trend = getattr(args, 'resident', None) or ('home', [])
    normal_launch = not (args.apply_update or args.finish_update or args.elevated or args.user_env or args.resume
                         or args.debug or args.data_dir)
    continuing = bool(getattr(args, 'resident', None))
    service = store = None

    def find_store():
        from .installation import Installation
        from .refresh import RefreshStore
        if sb is None:
            installation = Installation.detect(data_dir, debug=args.debug)
            if installation:
                return RefreshStore(data_dir, installation, __version__)
        return None

    if normal_launch and winapi.IS_WINDOWS:
        settings = Settings(data_dir, session_secrets=sb is not None)
        if args.monitor or settings.get()['monitor']['start_light']:
            if continuing and sb is None:
                # Continue the existing schedule, don't turn every tray restore
                # into a fresh startup check or abandon a verified download.
                from .auto_update import AutoUpdate
                from .updater import UpdateChecker
                store = find_store()
                service = AutoUpdate(UpdateChecker(settings, __version__, continuing=True),
                                     store=store, admin=winapi.is_admin())
                service.start()
            target = _light_mode(settings, sb, trend)
            if not target:
                if service and service.stop() and store:
                    from .auto_update import apply_ready
                    apply_ready(settings, store, reopen=False, confirm=lambda _: service.checker.signed_release())
                return 0
            if target in ('resources', 'options', 'advice'):
                page = target
            from_light = True

    from .auto_update import apply_ready
    if not service:
        store = find_store()
    if args.finish_update:
        return 0 if store and store.finish() else 1
    if store and not from_light and not args.elevated and not args.resume and not args.user_env and not winapi.is_admin():
        from .updater import reconfirm_cached
        if os.path.lexists(store.root.parent) and apply_ready(Settings(data_dir), store, reopen=True,
                                                              confirm=reconfirm_cached,
                                                              ticket=getattr(args, 'apply_update', None)):
            return 0
        if getattr(args, 'apply_update', None):
            winapi.message_box('未能切换版本，将重新打开当前版本。请到「设置 → 关于」检查更新状态。', title)

    if not from_light and auto_elevate(data_dir, attempted=args.elevated, sandbox=sb, debug=args.debug):
        return 0

    setup_logging(data_dir, args.debug)
    log.info('PanXu %s starting (admin=%s, sandbox=%s)', __version__, winapi.is_admin(), sb.root if sb else None)

    try:
        import webview
    except ImportError:
        if getattr(sys, 'frozen', False):
            report_crash(data_dir)
        else:
            winapi.message_box('缺少 pywebview 组件。请运行 python -m pip install -r requirements.txt。', APP_NAME)
        return 1

    window_ref = {}

    def relaunch() -> bool:
        from . import handoff
        ticket = handoff.save(backend)
        try:
            accepted = launch_elevated(data_dir, sb, args.debug, ticket)
        except Exception:
            handoff.discard(data_dir, ticket)
            raise
        if not accepted:
            handoff.discard(data_dir, ticket)
            return False
        # The mutex is released only after the window has closed (main's finally);
        # the elevated instance waits for it.
        window = window_ref.get('w')
        if window is not None:
            window.destroy()
        return True

    from .api import Backend
    launcher = None if (paths.is_foreign_user() or args.debug or
                        (args.data_dir and sb is None and os.path.normcase(os.path.abspath(data_dir))
                         != os.path.normcase(os.path.abspath(default_data_dir())))) else (
        lambda ticket: _resident_launcher(sb, ticket))
    backend = Backend(data_dir, window_provider=lambda: window_ref.get('w'), relaunch=relaunch, sandbox=sb,
                      refresh_store=store, resident_launcher=launcher, resident_service=service)
    backend.open_page = page
    backend.from_resident = from_light
    if trend:
        backend.resources.restore_trend(trend)
        trend.clear()
    if sb is None:
        from . import handoff
        handoff.sweep_stale(data_dir)
    if args.resume and sb is None:
        try:
            handoff.consume(backend, args.resume)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            log.exception('could not restore elevated restart results')
            backend.resume = {'restored': False, 'message': '上次检查结果未能恢复，请重新检查。'}
    window = create_app_window(backend, title)
    window_ref['w'] = window
    from .view_cache import private_storage
    options = dict(gui='edgechromium' if winapi.IS_WINDOWS else None, debug=args.debug, private_mode=True)
    # The packaged exe carries the icon itself; from source the window would show Python's.
    icon = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets', 'panxu.ico')
    if not getattr(sys, 'frozen', False) and os.path.isfile(icon):
        options['icon'] = icon
    backend.update_service.start()
    try:
        with private_storage(data_dir, winapi.is_admin()) as storage:
            webview.start(storage_path=storage, **options)
    finally:
        backend.meter.close()
        stopped = backend.update_service.stop()
    if backend.transfer:
        backend.transfer.finish(True)
        return 0
    if backend.update_service.finish_restart(commit=stopped and not backend.jobs.running()):
        return 0
    if (store and stopped and not backend.restart_ui and not backend.jobs.running()
            and not args.resume and not args.elevated):
        apply_ready(backend.settings, store, reopen=False, confirm=lambda _: backend.updater.signed_release())
    return 0
