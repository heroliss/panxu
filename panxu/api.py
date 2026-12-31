"""The single bridge between the web UI and the backend.

pywebview exposes exactly one method, ``Bridge.call(method, params)``. It
dispatches to ``Backend.m_<method>`` and always returns
``{'ok': True, 'data': ...}`` or ``{'ok': False, 'error': '...'}``, so the
UI never sees a raw Python exception.
"""
from __future__ import annotations

import logging
import ntpath
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from contextlib import nullcontext
from functools import lru_cache

from . import APP_NAME, __version__, ai_client, checkup, file_review, folder_review, fsops, insights, itemfacts, paths, winapi
from .analyst import FILE_BATCH, Analyst, VerdictCache
from .analyst import _fmt_date as fmt_date
from .analyst import _fmt_size as fmt_size
from .apps import KIND_LABELS as APP_KINDS
from .apps import AppManager
from .duplicate_index import DuplicateIndex
from .duplicates import DuplicateBacklog, continue_duplicates, find_duplicates, update_reference_coverage, verify_group
from .references import REF_MAX_BYTES, REF_MAX_FILES, ReferenceScan, combine_large_evidence
from .jobs import BusyError, JobManager, UserError
from .live_scan import LiveScan
from .windowing import WindowControls
from .window_exit import WindowExit
from .resource_meter import MeterController
from .resource_monitor import ResourceMonitor, WindowsSource
from .ai_health import AIHealth
from .review_budget import request_limit
from . import recovery, review_sample
from .chatgpt_accounts import Accounts, Vault
from .chatgpt_client import ChatGPTClient
from .auto_update import AutoUpdate, MODES as UPDATE_MODES
from .updater import LATEST_RELEASE_URL, UpdateChecker, UpdateError, safe_github_url
from .junk import GROUPS, RULES_BY_ID, JunkEngine
from .knowledge import Knowledge
from .oplog import OperationLog
from .space_change import SpaceWatch
from .space_history import SpaceHistory
from .space_protection import Boundary
from .scanner import FLAG_CLOUD, FLAG_DENIED, FLAG_EXCLUDED, FLAG_LINKS, SpaceScan
from .services import START_TYPES, ServiceManager
from .settings import PREVIEW_MODES, Settings
from .startup import StartupManager

log = logging.getLogger(__name__)
REF_CONTINUOUS_SLICES = 12
REF_EXTENDED_SLICES = 160
REF_PASS_SECONDS = 45

# These operations replace shared results or change the files/system described by those results.
# Keep their input reads and job registration together; viewing results and asking the adviser remain available.
SERIAL_METHODS = frozenset('''checkup junk_scan space_scan space_history_clear space_history_configure insights_scan dup_scan dup_continue dup_recover dup_cache_clear dup_cache_configure dup_references app_residues_scan
    ai_analyze large_ai_review ai_review_files dup_ai_review ai_explain apps_measure_all app_measure app_leftovers
    junk_clean review_folders delete_paths dup_delete insights_delete plan_execute plan_dup_choose app_uninstall startup_set
    service_set hibernate_set revert sandbox_reset sandbox_restore ai_clear_cache admin_refresh
    chatgpt_login chatgpt_logout ai_sample_review update_download update_discard resource_tidy resource_control'''.split())

SETTINGS_URIS = {
    'storage': 'ms-settings:storagesense',
    'apps': 'ms-settings:appsfeatures',
    'startup': 'ms-settings:startupapps',
    'recovery': 'ms-settings:recovery',
    'windows_update': 'ms-settings:windowsupdate',
    'recyclebin': 'shell:RecycleBinFolder',
}
# classic dialogs that have no ms-settings: page (System32 programs)
SETTINGS_PROGRAMS = {
    'virtual_memory': 'SystemPropertiesPerformance.exe',   # 性能选项 > 高级 > 虚拟内存
    'system_protection': 'SystemPropertiesProtection.exe',  # 系统保护（还原点）
}
# opening these runs something (programs, installers, scripts, shortcuts to them): 「打开」 refuses them
# (the same list is in web/ui.js, PX.canOpen)
RUNS_CODE = {'.exe', '.com', '.scr', '.pif', '.cpl', '.msi', '.msix', '.msixbundle', '.msp', '.appx', '.appxbundle',
             '.application', '.appref-ms', '.bat', '.cmd', '.ps1', '.psm1', '.ps2', '.msh', '.vbs', '.vbe', '.js',
             '.jse', '.wsf', '.wsh', '.hta', '.jar', '.lnk', '.url', '.reg', '.inf', '.msc', '.sys', '.dll', '.ocx',
             '.py', '.pyw', '.pyz', '.sh', '.chm', '.diagcab', '.scf', '.settingcontent-ms', '.library-ms',
             '.searchconnector-ms', '.xll', '.xbap'}


def distribution(executable: str, local: str, *, is_file=os.path.isfile) -> dict:
    """Only a UI suggestion for downloads. Never execute a marker or trust it as update metadata."""
    folder = os.path.dirname(executable)
    installed = os.path.join(local, 'Programs', 'PanXu', 'app')
    setup = (bool(local) and os.path.normcase(folder) == os.path.normcase(installed)
             and is_file(os.path.join(folder, 'PanXu.install')))
    return {'kind': 'setup' if setup else 'portable', 'guide': os.path.join(folder, 'QuickStart.html')}


class Backend:
    def __init__(self, data_dir: str, window_provider=None, relaunch=None, sandbox=None, env: dict | None = None,
                 *, refresh_store=None, resources=None, resident_launcher=None, resident_service=None):
        """``sandbox``: a sandbox.Sandbox — every system access then goes to the simulation (演练环境).
        ``env`` overrides the base folders (tests)."""
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.sandbox = sandbox
        if sandbox is not None and winapi.simulation() is not sandbox:
            from . import sandbox as sandbox_mod
            sandbox_mod.activate(sandbox)
        self.env = env or paths.environment()
        self.admin = winapi.is_admin()
        # Tests supplying an arbitrary environment must never query host disks.
        self.space_meter = SpaceWatch if sandbox is not None or env is None else None
        self._bin_review = sandbox is not None or (env is None and not paths.is_foreign_user())
        self.settings = resident_service.settings if resident_service else Settings(data_dir, session_secrets=sandbox is not None)
        self.oplog = OperationLog(os.path.join(data_dir, 'history.jsonl'))
        self.jobs = JobManager(synchronize=True)
        self.knowledge = Knowledge(self.env)
        self.junk = JunkEngine(self.env, self.admin, oplog=self.oplog,
                               excluded=lambda: self.settings.get().get('excluded_paths', []) + self.app_dirs)
        registry = sandbox.registry if sandbox is not None else None
        self.startup = StartupManager(registry=registry, env=self.env, admin=self.admin, oplog=self.oplog,
                                      hkcu_ok=sandbox is not None or not paths.is_foreign_user())
        self.services = ServiceManager(env=self.env, admin=self.admin, oplog=self.oplog,
                                       source=sandbox.services if sandbox is not None else None,
                                       runner=sandbox.sc if sandbox is not None else None)
        self.apps = AppManager(registry=registry, env=self.env, admin=self.admin, oplog=self.oplog)
        from .preview import PreviewCache
        self.preview_cache = PreviewCache()
        initial = self.settings.get()
        self._dup_exclusions = {paths.key(p) for p in initial['excluded_paths'] if isinstance(p, str)}
        self.dup_index = DuplicateIndex(data_dir, initial['duplicates']['remember_progress'],
                                        allow_disk=winapi.IS_WINDOWS and (sandbox is not None or not paths.is_foreign_user()))
        self.space_history = SpaceHistory(
            data_dir, initial['remember_space'],
            allow_disk=winapi.IS_WINDOWS and (sandbox is not None or (env is None and not paths.is_foreign_user())),
            volume=(lambda _: ('fixture', None, False)) if sandbox is None and env is not None else None)
        self.cache = VerdictCache(os.path.join(data_dir, 'ai_cache.json'))
        self.cache.select(self.settings.get()['ai'])
        self.analyst = Analyst(self.cache, self.env, self.knowledge, app_matcher=self._match_app)
        # shared state: whatever one page (or the check-up) finds, the others see
        self.scan: SpaceScan | None = None
        self._folder_approvals: dict[str, folder_review.Approval] = {}
        self._leftover_marks = {}
        self.ai_results: dict[int, dict] = {}
        self.dups: dict | None = None
        self.dup_backlog: DuplicateBacklog | None = None
        self._reference_session = None
        self._reference_bases = {}
        self.junk_rows: list[dict] | None = None
        self.startup_ai: dict = {}
        self.app_ai: dict = {}       # program id -> the model's advice (the check-up or 「AI 解释这些程序」)
        self.service_ai: dict = {}   # service name -> the model's advice
        self.app_residues: dict | None = None
        self.insights: dict | None = None
        self.file_ai: dict[str, dict] = {}
        self.large_ai: dict[str, dict] = {}  # space and personal-file scans have different evidence
        self.dup_ai: dict[str, dict] = {}   # duplicate copy -> the model's advice (Analyst.review_duplicates)
        self.plan: dict | None = None
        self._app_index: tuple[float, list] | None = None
        self._icon = lru_cache(maxsize=512)(_file_icon)
        self._type_icon = lru_cache(maxsize=256)(_type_icon)
        self._window = window_provider
        self.window_controls = WindowControls(window_provider, self.jobs.running,
                                              lambda: self.settings.get()['minimize_to_tray'])
        self.window_exit = WindowExit(self.jobs, self.window_controls)
        self.window_controls.confirm_exit = self.window_exit.closing
        self.window_controls.close_to_tray = lambda: self.settings.get()['close_to_tray']
        self.window_controls.exiting = lambda: self.jobs.exiting
        source = sandbox.resources if sandbox is not None else resources
        if source is None and winapi.IS_WINDOWS and env is None and winapi.simulation() is None:
            source = lambda: WindowsSource(self.env)
        self.resources = ResourceMonitor(self.settings, source)
        self.meter = MeterController(self.resources, self.window_controls, sandbox is not None)
        self.window_controls.on_performance = self.meter.show_details
        self.window_controls.on_meter_options = lambda: self.meter.command('options')
        self.window_controls.numeric_tray = self.meter.has_numeric_icon
        self._resident_launcher = resident_launcher
        self._parking = threading.Lock()
        self.transfer = None
        self.from_resident = False
        self.open_page = 'home'
        self._relaunch = relaunch
        self.restart_ui = {}
        self.resume = None
        self.accounts = sandbox.chatgpt_accounts() if sandbox is not None else Accounts(Vault(data_dir))
        self.ai_health = AIHealth(self.settings, self._probe_ai, accounts=self.accounts)
        self.updater = (resident_service.checker if resident_service else
                        UpdateChecker(self.settings, __version__, self._probe_update))
        self.update_service = resident_service or AutoUpdate(
            self.updater, store=refresh_store if sandbox is None else None, admin=self.admin)
        self.update_service.busy = lambda: bool(self.jobs.running())
        self.app_dirs = [os.path.dirname(os.path.abspath(__file__)), data_dir]
        if getattr(sys, 'frozen', False):
            self.app_dirs.append(os.path.dirname(sys.executable))

    # ------------------------------------------------------------------ helpers
    def policy(self) -> paths.ProtectionPolicy:
        excluded = self.settings.get().get('excluded_paths', [])
        if self.sandbox is not None:
            return paths.ProtectionPolicy(self.env, excluded, self.app_dirs, allowed_roots=[self.sandbox.root],
                                          drive_roots=self.sandbox.drive_roots)
        return paths.ProtectionPolicy(self.env, excluded, self.app_dirs)

    def _model_client(self, ai, key, purpose):
        preset = ai_client.PRESET_BY_ID.get(ai.get('preset'), {})
        if self.sandbox is not None and (preset.get('requires_login') or not self.sandbox.allow_live_model):
            return self.sandbox.simulated_model(ai, key, purpose)
        if preset.get('requires_login'):
            return ChatGPTClient(ai, self.accounts, key, purpose)
        return ai_client.client_from_settings(ai, key, purpose=purpose)

    def _client(self, purpose: str = 'classify'):
        signature, ai, key, _ = self.ai_health.configuration()
        try:
            client = self._model_client(ai, key, purpose)
            client.cache_scope = signature
            return self.ai_health.observe(client, signature)
        except ai_client.AIError as exc:
            raise UserError(str(exc)) from None

    def client_or_none(self, purpose: str = 'classify'):
        try:
            return self._client(purpose)
        except UserError:
            return None

    def _probe_ai(self, ai, key):
        if self.sandbox is not None:
            return self.sandbox.ai_probe(ai, key)
        preset = ai_client.PRESET_BY_ID.get(ai.get('preset'), {})
        timeout = 30 if preset.get('local') or preset.get('requires_login') else min(12, float(ai.get('timeout') or 12))
        purpose = 'manual_test' if ai.get('_manual_test') else 'classify'
        client = self._model_client({**ai, 'timeout': timeout}, key, purpose)
        client.max_tokens = 64
        reply = ai_client.extract_json(client.complete('你是连接测试助手。只输出 JSON。', '请回复 {"ok": true}', want_json=True))
        if reply.get('ok') is not True:
            raise ai_client.AIError('连接测试未返回确认信息')
        if preset.get('requires_login') and purpose == 'manual_test':
            self.accounts.pause(ai['chatgpt_account'], key, 0)
        return {'reply': reply, 'usage': client.usage.as_dict(), 'model': client.model}

    def _probe_update(self, current_version: str):
        if self.sandbox is not None:
            return self.sandbox.update_probe(current_version)
        from .updater import fetch_stable
        return fetch_stable(current_version)

    def _match_app(self, folder_name: str) -> str | None:
        if self._app_index is None or time.time() - self._app_index[0] > 60:
            try:
                self._app_index = (time.time(), self.apps.match_index())
            except OSError:
                self._app_index = (time.time(), [])
        app = self.apps.match_folder(folder_name, self._app_index[1])
        return app['name'] if app else None

    def forget_paths(self, removed: list[str], measured: dict | None = None):
        """Keep the shared results in step after files were deleted or recycled."""
        if not removed:
            return
        if self.scan is not None and self.scan.complete:
            self.scan.remove_paths(removed, measured)
        gone = {paths.key(p) for p in removed}

        def alive(path):
            return not paths.within_any(path, gone)

        if getattr(self, 'ai_results', None):
            updated_ai = {}
            for nid, s in self.ai_results.items():
                if not alive(s['path']):
                    continue
                if self.scan is not None and self.scan.complete:
                    try:
                        node = self.scan.node(nid)
                    except KeyError:
                        continue
                    if node.size <= 0 and node.files <= 0:
                        continue
                    s = {**s, 'size': node.size, 'logical_size': node.logical_size, 'files': node.files}
                updated_ai[nid] = s
            self.ai_results = updated_ai

        # the plan on 首页 shows what was done on the tool pages too
        policy = self.policy() if self.plan else None
        for item in (self.plan or {}).get('items', []):
            if item['status'] != 'pending':
                continue
            if item.get('kind') == 'dup' and item.get('dup_files'):
                surviving = [f for f in item['dup_files'] if alive(f['path'])]
                if len(surviving) <= 1:
                    item.update(status='done', result='已处理', selected=False, paths=[])
                elif len(surviving) != len(item['dup_files']):
                    item['dup_files'] = surviving
                    original = item.get('keeps') or ([item['keep']] if item.get('keep') else [])
                    kept_keys = {paths.key(k) for k in original}
                    keep = {f['path'] for f in surviving if paths.key(f['path']) in kept_keys}
                    if len(keep) == len(surviving):
                        item.update(status='done', result='已处理', selected=False, paths=[])
                        continue
                    if not keep and (original or not item.get('chosen')):
                        keep = checkup.default_keepers(surviving)
                        item.update(chosen=False, selected=False)
                    item.update(checkup.dup_choice(item['dup_size'], surviving, keep))
                    reasons = [policy.reason(p) for p in item['paths'] if policy.reason(p)]
                    cautions = [policy.caution(p) for p in item['paths'] if policy.caution(p)]
                    item['blocked'] = reasons[0] if reasons else None
                    item['caution'] = cautions[0] if cautions else None
                    if item['blocked']:
                        item['selected'] = False
                    item['basis'] = item['basis'] + checkup.decision_note(
                        item, self.plan.get('threshold', checkup.DEFAULT_THRESHOLD))
            elif item.get('paths'):
                left = [p for p in item['paths'] if alive(p)]
                if not left:
                    item.update(status='done', result='已处理', selected=False)
                elif len(left) != len(item['paths']):
                    item['paths'] = left
                    if item.get('id') == 'insight:empty_folders' or str(item.get('title', '')).endswith('个空文件夹'):
                        item['title'] = f'{len(left)} 个空文件夹'
        if self.plan:
            self.plan['summary'] = checkup.summarize(self.plan)
        for item in (self.app_residues or {}).get('items', []):
            if item['status'] == 'pending' and item.get('paths'):
                left = [p for p in item['paths'] if alive(p)]
                if not left:
                    item.update(status='done', result='已处理')
                elif len(left) != len(item['paths']):
                    item['paths'] = left
        if self.insights:
            kept = []
            for f in self.insights['findings']:
                f['files'] = [x for x in f['files'] if alive(x['path'])]
                if f['files']:
                    f['count'] = len(f['files'])
                    f['size'] = sum(x['size'] for x in f['files'])
                    f['logical_size'] = sum(x.get('logical_size', x['size']) for x in f['files'])
                    f['removable_count'] = sum(1 for x in f['files'] if x.get('remove'))
                    f['removable_size'] = sum(x['size'] for x in f['files'] if x.get('remove'))
                    kept.append(f)
            self.insights['findings'] = kept
        if self.dups:
            groups, changed = [], False
            for g in self.dups['groups']:
                before = len(g['files'])
                g['files'] = [f for f in g['files'] if alive(f['path'])]
                changed |= before != len(g['files'])
                if len(g['files']) > 1:
                    g['wasted'] = sum(f.get('size', g['size']) for f in g['files'][1:])
                    groups.append(g)
            self.dups['groups'] = groups
            self.dups['stats'].update(groups=len(groups), wasted=sum(g['wasted'] for g in groups))
            if changed:
                self._reference_session = None
                self._reference_bases.clear()
                update_reference_coverage(self.dups['stats'], groups)

    def files_for_ai(self, finding_ids: list, include_content: bool, file_paths: list | None = None) -> list[dict]:
        """「我的文件」 findings flattened into what analyst.review_files sends."""
        if not self.insights:
            raise UserError('请先整理一次「我的文件」')
        wanted = {str(i) for i in finding_ids or []}
        allowed = None if file_paths is None else {p for p in file_paths if isinstance(p, str)}
        policy = self.policy()
        seen = set()
        out = []
        for f in self.insights['findings']:
            if f['id'] not in wanted or f['kind'] == 'empty_folders':
                continue
            for x in f['files']:
                if x.get('account'):
                    continue  # another account's file: not even its name is ours to send to a model
                path = x['path']
                if path in seen or (allowed is not None and path not in allowed) or policy.reason(path):
                    continue
                seen.add(path)
                row = {'path': x['path'], 'name': x['name'], 'size': x['size'],
                       'logical_size': x.get('logical_size', x['size']), 'mtime': x['mtime'],
                       'category': x.get('category', 'other'), 'group': f['kind_label'],
                       'note': insights.review_note(f['kind'], x),
                       'group_id': f['id'] if f['kind'] == 'name_versions' else ''}
                if x.get('manual_reason'):
                    row['manual_reason'] = x['manual_reason']
                if include_content and not x.get('manual_reason'):
                    excerpt = insights.content_excerpt(x['path'], 800)
                    if excerpt:
                        row['excerpt'] = excerpt
                out.append(row)
        return out

    def startup_items_for_ai(self, items: list[dict]) -> list[dict]:
        running = itemfacts.running_programs()
        return [{'key': 'startup:' + i['name'] + '|' + i['command'], 'id': i['id'], 'kind': 'startup',
                 'name': i['display_name'], 'command': i['command'], 'publisher': i['publisher'],
                 'description': '', 'facts': itemfacts.startup_facts(i, running)} for i in items]

    def services_for_ai(self, services: list[dict]) -> list[dict]:
        """Third-party services with what 盘序 checked about them (running, the app they belong to, is it open)."""
        running = itemfacts.running_programs()
        out = []
        for s in services:
            if s['kind'] != 'third_party':
                continue
            facts, publisher = itemfacts.service_facts(s, running)
            out.append({'key': 'service:' + s['name'] + '|' + s['binpath'], 'id': s['name'], 'kind': 'service',
                        'name': s['display_name'], 'command': s['binpath'], 'publisher': publisher,
                        'description': s['description'], 'facts': facts})
        return out

    def _require_scan(self) -> SpaceScan:
        if self.scan is None or not self.scan.complete:
            raise UserError('请先完成一次空间扫描')
        return self.scan

    # ------------------------------------------------------------------ general
    def m_init(self):
        s = self.settings.get()
        package = (distribution(sys.executable, self.env.get('LOCALAPPDATA', ''))
                   if self.sandbox is None and getattr(sys, 'frozen', False) else None)
        return {
            'version': __version__, 'admin': self.admin, 'windows': winapi.IS_WINDOWS, 'resume': self.resume,
            'from_resident': self.from_resident, 'open_page': self.open_page,
            'package': package,
            **self._public_settings(s),
            'presets': ai_client.PRESETS, 'drives': self.m_drives(), 'rules': self.junk.catalogue(),
            'groups': [{'id': g, 'name': n} for g, n in GROUPS], 'start_types': START_TYPES,
            'home': self.env.get('USERPROFILE', ''), 'system_drive': self._system_drive(),
            'other_accounts': self.m_other_accounts()['accounts'],
            'data_dir': self.data_dir, 'sandbox': self._sandbox_info(),
            'plan_groups': [{'id': g, 'name': n} for g, n in checkup.GROUPS.items()],
            'checkup_stages': [{'id': s, 'label': lbl} for s, lbl in checkup.STAGES],
        }

    def _system_drive(self) -> str:
        drive = self.env.get('SystemDrive', 'C:')
        return paths.native(drive if drive.endswith(('\\', '/')) else drive + '\\')

    def _sandbox_info(self):
        if self.sandbox is None:
            return None
        size, count = self.sandbox.recycle_bin_info()
        return {'root': self.sandbox.root, 'recycle_count': count, 'recycle_size': size}

    def m_drives(self):
        if self.sandbox is not None:
            return self.sandbox.drives()
        rows = []
        try:
            import psutil
            parts = psutil.disk_partitions(all=False)
        except Exception:  # noqa: BLE001
            parts = []
        seen = set()
        for p in parts:
            root = p.mountpoint
            if root in seen or 'cdrom' in (p.opts or '') or not p.fstype:
                continue
            seen.add(root)
            try:
                usage = shutil.disk_usage(root)
            except OSError:
                continue
            kind = winapi.drive_type(root)
            letter = ntpath.splitdrive(root)[0]
            rows.append({'root': root, 'letter': letter, 'label': winapi.volume_label(root), 'fstype': p.fstype,
                         'total': usage.total, 'used': usage.used, 'free': usage.free,
                         'system': paths.key(root) == paths.key(self.env.get('SystemDrive', 'C:') + '\\'),
                         'removable': kind == winapi.DRIVE_REMOVABLE, 'fixed': kind == winapi.DRIVE_FIXED})
        rows.sort(key=lambda r: (not r['system'], r['root']))
        return rows

    def m_nav_summary(self):
        """What the navigation says next to each tool: present when it has results (from its own page or the
        check-up), with one figure -- what was found, never a promise of what will be freed. Cheap: it only
        adds up results that are already in memory."""
        out: dict = {}
        if self.junk_rows is not None:
            out['junk'] = {'size': sum(r.get('size') or 0 for r in self.junk_rows if r.get('selected')),
                           'found': sum(r.get('size') or 0 for r in self.junk_rows)}
        if self.scan is not None and self.scan.complete:
            out['space'] = {'size': self.scan.stats.get('bytes') or 0}
            out['large'] = {}
        if self.insights:
            files = [x for f in self.insights['findings'] for x in f['files']]
            out['mine'] = {'size': sum(x.get('size') or 0 for x in files), 'count': len(files)}
        if self.dups:
            stats = self.dups['stats']
            out['dups'] = {'size': stats.get('wasted') or 0, 'count': len(self.dups['groups']),
                           'pending': stats.get('deferred_files') or 0,
                           'internal': stats.get('deferred_managed_files') or 0,
                           'split_managed': bool(stats.get('split_managed')),
                           'can_continue': bool(self.dup_backlog and stats.get('continuation_id')),
                           'incomplete': bool(stats.get('file_limit_reached') or stats.get('read_errors'))}
        pending = [i for i in (self.plan or {}).get('items', []) if i['status'] == 'pending']
        if self.plan:
            coverage = self.plan.get('coverage') or {}
            app_cov = coverage.get('apps') or {}
            has_plan_apps = bool(app_cov.get('residues') or app_cov.get('listed') is not None)
            residues = [i for i in pending if i['category'] in checkup.RESIDUE_CATEGORIES]
            if self.app_residues and (not has_plan_apps or (self.app_residues.get('scanned_at') or 0) > (self.plan.get('created') or 0)):
                rows = [i for i in self.app_residues.get('items', []) if i['status'] == 'pending']
                out['apps'] = {'count': len(rows) + sum(1 for i in pending if i.get('kind') == 'app'),
                               'size': sum(i.get('size') or 0 for i in rows)}
            elif has_plan_apps:
                out['apps'] = {'count': len(residues) + sum(1 for i in pending if i.get('kind') == 'app'),
                               'size': sum(i.get('size') or 0 for i in residues)}
            out['startup'] = {'count': sum(1 for i in pending if i.get('kind') in ('startup', 'service'))}
        elif self.app_residues:
            rows = [i for i in self.app_residues.get('items', []) if i['status'] == 'pending']
            out['apps'] = {'count': len(rows), 'size': sum(i.get('size') or 0 for i in rows)}
        return out

    def m_job(self, job_id: str):
        return self.jobs.status(job_id)

    def m_job_received(self, job_id: str):
        return self.jobs.received(job_id)

    def m_activity(self):
        return {'jobs': [j for j in self.jobs.running() if j.get('synchronized')],
                'meter': self.meter.state(),
                'window': self.window_controls.state(), 'exit_request': self.window_exit.pending(),
                'ai_health': self.ai_health.status(heartbeat=True),
                'update': self.update_service.status()}

    def m_ai_health(self):
        return self.ai_health.status()

    def m_ai_health_check(self, manual: bool = False):
        if type(manual) is not bool:
            raise UserError('请选择启动检测或手动检测')
        return self.ai_health.check(force=manual, manual=manual, startup=not manual)

    def m_ai_health_ack(self, signature: str):
        return self.ai_health.acknowledge(signature)

    def m_update_status(self):
        return self.update_service.status()

    def m_update_check(self, force: bool = True):
        return self.update_service.check(force=bool(force))

    def m_update_ignore(self, version: str = ''):
        self.updater.ignore(str(version or ''))
        self.update_service.changed()
        return self.update_service.status()

    def m_update_resume(self, version: str):
        state = self.updater.status()
        if not state['ignored'] or state['latest_version'] != version:
            raise UserError('版本已经改变，请重新检查')
        self.settings.update({'update_state': {'ignored_version': ''}})
        self.update_service.changed()
        return self.update_service.status()

    def m_update_retry(self, version: str):
        try:
            return self.update_service.retry(version)
        except UpdateError as exc:
            raise UserError(str(exc)) from None

    def m_update_prepare(self, version: str, metered: bool = False):
        try:
            return self.update_service.prepare_now(version, metered=metered)
        except UpdateError as exc:
            raise UserError(str(exc)) from None

    def m_update_restart(self, version: str):
        from .update_restart import offer
        if self.sandbox is not None or not self._window or not self.update_service.store:
            raise UserError('此运行位置不支持重启更新')
        window = self._window()
        if not window:
            raise UserError('当前没有可重启的窗口')
        with self.jobs.submission():
            self.window_exit.reserve_restart()
        accepted = False
        try:
            self.update_service.restart(version, offer)
            self.window_exit.release_restart()
            window.destroy()
            accepted = True
            return True
        except UpdateError as exc:
            raise UserError(str(exc)) from None
        except OSError:
            raise UserError('未能验证程序目录或启动更新，已保留当前版本') from None
        finally:
            if not accepted:
                self.update_service.finish_restart(commit=False)
                self.window_exit.release_restart(cancel=True)

    def m_open_update_url(self, kind: str = 'latest'):
        # External links lead to a release page. Only the verified download flow fetches a package.
        if kind not in ('latest', 'release'):
            raise UserError('请选择官方发布页')
        url = LATEST_RELEASE_URL
        if kind == 'release':
            url = safe_github_url(self.updater.status()['release_url']) or LATEST_RELEASE_URL
        if self.sandbox is None:
            winapi.open_uri(url)
        return {'url': url, 'simulated': self.sandbox is not None}

    def m_update_download(self, version: str, kind: str, sha256: str):
        from . import downloads

        def run(job):
            job.update(stage='release', stage_label='核对正式版信息')
            try:
                package = self.updater.package(version, kind, sha256)
                fsops.check_cancel(job.cancel)
                if self.sandbox is not None:
                    return self.sandbox.simulate_download(package, job)
                return downloads.download(self.data_dir, package, job)
            except UpdateError as exc:
                raise UserError(str(exc)) from None
        return self.jobs.start('update_download', run, group='update')

    def m_update_files(self):
        from . import downloads
        return [] if self.sandbox is not None else downloads.inventory(self.data_dir)

    def m_update_discard(self, sha256: str, name: str):
        from . import downloads
        if self.sandbox is not None:
            raise UserError('演练环境没有实际更新包')
        try:
            return downloads.discard(self.data_dir, sha256, name)
        except UpdateError as exc:
            raise UserError(str(exc)) from None

    def m_create_shortcut(self, where: str = 'desktop', alternate: bool = False):
        if where not in ('desktop', 'start_menu'):
            raise UserError('未知的快捷方式位置')
        if self.sandbox is None and paths.is_foreign_user():
            raise UserError('请在自己的 Windows 账号下以普通权限创建快捷方式')
        if where == 'desktop':
            folder = winapi.known_folder('desktop')
        else:
            appdata = self.env.get('APPDATA') or os.path.join(self.env.get('USERPROFILE') or os.path.expanduser('~'), 'AppData', 'Roaming')
            folder = os.path.join(appdata, 'Microsoft', 'Windows', 'Start Menu', 'Programs')
        variant = '演练版' if self.sandbox is not None else '源码版'
        if self.sandbox is None and getattr(sys, 'frozen', False):
            kind = distribution(sys.executable, self.env.get('LOCALAPPDATA', ''))['kind']
            variant = '安装版' if kind == 'setup' else '免安装版'
        other = f'{APP_NAME}（{variant}）.lnk'
        lnk_path = paths.native(os.path.join(folder, other if alternate else f'{APP_NAME}.lnk'))
        desc = '盘序 · Windows 磁盘清理助手'
        if self.sandbox is not None:
            target = self.sandbox.native('C/Tools/PanXu/PanXu.exe')
            workdir, args, icon = os.path.dirname(target), '', f'{target},0'
        elif getattr(sys, 'frozen', False):
            target = os.path.abspath(sys.executable)
            workdir, args, icon = os.path.dirname(target), '', f'{target},0'
        else:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            cmd = os.path.join(root, '启动盘序.cmd')
            ico = os.path.join(root, 'assets', 'panxu.ico')
            icon = f'{ico},0' if os.path.isfile(ico) else ''
            if os.path.isfile(cmd):
                target, workdir, args = cmd, root, ''
            else:
                target, workdir, args = os.path.abspath(sys.executable), root, f'"{os.path.join(root, "run.py")}"'
        try:
            winapi.create_shortcut(lnk_path, target, working_dir=workdir, arguments=args, icon=icon, description=desc)
        except FileExistsError:
            return {'path': lnk_path, 'where': where, 'exists': True, 'alternate': '' if alternate else other}
        except OSError as exc:
            raise UserError(f'未能创建快捷方式：{exc}') from None
        return {'path': lnk_path, 'where': where, 'exists': False}

    def m_window_action(self, action: str):
        return self.window_controls.perform(action)

    def m_resource_status(self, previous=None):
        if self.window_controls.background():
            self.resources.leave()
            return {'background': True}
        return self.resources.status(previous)

    def m_resource_icons(self, tokens):
        if not self.meter.enabled or self.window_controls.background():
            return {}
        return self.resources.icons(tokens, self._icon)

    def m_resource_own_memory(self):
        return self.resources.own_memory()

    def m_resource_leave(self):
        self.resources.leave()
        return True

    def m_resource_layout(self, style, metrics, side, tray_count=1):
        """A mock layout from the same primitives used by the GDI renderer. No sensor reads."""
        from .meter_styles import example
        from .settings import monitor_setting
        prefs = dict(style=style, metrics=metrics, side=side, tray_count=tray_count)
        if not all(monitor_setting(k, v) for k, v in prefs.items()):
            raise UserError('请选择有效的显示方式和指标')
        return example(prefs)

    def m_resource_settings(self, changes):
        prefs = self.resources.configure(changes)
        self.meter.sync()
        return prefs

    def m_resource_allow(self, token, allowed):
        self.resources.allow(token, allowed)
        return True

    def m_resource_revoke(self):
        self.resources.revoke_all()
        return True

    def m_resource_tidy(self, grants):
        order = self.resources.order(grants)
        return self.jobs.start('resource_tidy', self.resources.tidy, order)

    def m_resource_preview(self, metric='ram', seconds=60):
        return self.resources.preview(metric, seconds)

    def m_resource_detail(self, token):
        return self.resources.detail(token)

    def m_resource_detail_preview(self, token, ticket):
        return self.resources.detail_preview(token, ticket)

    def m_resource_control(self, token, ticket, operation, confirm=False, accept_loss=False):
        if not self.meter.enabled or self.window_controls.background():
            raise UserError('只能在盘序桌面窗口中核对并操作应用。')
        return self.resources.control(token, ticket, operation, confirm, accept_loss)

    def _disposable(self):
        # This is deliberately stricter than “no jobs right now”. Finished jobs
        # can still have selections or results in the UI, including AI replies.
        return (self._resident_launcher and not self.jobs.started_work and not self.restart_ui
                and not self.resume and self.plan is self.scan is self.dups is self.junk_rows is self.insights is None
                and not self._folder_approvals and self.resources.can_release()
                and not self.settings.has_session_secrets())

    def m_window_idle(self, ticket, page, disposable=False):
        """Keep work in place or release the idle UI. A bridge call alone cannot hide or close it."""
        from . import resident
        controls = self.window_controls
        tray = controls.tray

        def hidden():
            return (self.meter.enabled and tray and type(ticket) is str and tray.owns(ticket)
                    and tray.idle_ticket == ticket and controls.background())

        if not hidden() or not self._parking.acquire(blocking=False):
            return False
        try:
            if (self.jobs.running() or self.jobs.exiting or self.window_exit.pending()
                    or self.ai_health.status(heartbeat=True)['state'] == 'checking'):
                return False
            self.resources.leave()
            if disposable is True and page in resident.PAGES and self._disposable():
                # Keep the idle ticket alive across a short update check. Suspending
                # the renderer here would prevent its final readiness check.
                state = self.update_service.status()
                if state['state'] == 'checking' or state['automatic']['phase'] == 'preparing':
                    return False
                if state['automatic']['phase'] != 'ready' and self._transfer_resident(ticket, page, hidden):
                    return True
            if hidden():
                tray.rest(ticket)
            return False
        finally:
            self._parking.release()

    def _transfer_resident(self, ticket, page, hidden):
        from .resident import prepare
        prepared = None
        reserved = paused = accepted = False
        try:
            prepared = prepare(self._resident_launcher, page, self.resources.trend(), hidden)
            if not prepared or not hidden() or not self._disposable():
                return False
            paused = self.update_service.reserve_resident()
            if not paused:
                return False
            with self.jobs.submission():
                if not hidden() or not self._disposable():
                    return False
                self.window_exit.reserve_restart()
                reserved = True
            self.transfer = prepared
            self.window_exit.release_restart()
            accepted = self.window_controls.complete_transfer(ticket)
            return accepted
        except Exception:
            log.warning('Keeping current tray and window after a cancelled hand-off', exc_info=True)
            return False
        finally:
            if not accepted:
                self.transfer = None
                if reserved:
                    self.window_exit.release_restart(cancel=True)
                if paused:
                    self.update_service.cancel_resident()
                if prepared:
                    prepared.finish(False)

    def m_window_exit(self, ticket: str, choice: str):
        return self.window_exit.reply(ticket, choice)

    def m_cancel_job(self, job_id: str):
        return self.jobs.cancel(job_id)

    def m_restart_as_admin(self, selection=None, page='home'):
        if self.admin:
            return True
        if self.sandbox is not None:
            raise UserError('演练环境不会请求真实管理员权限')
        with self.jobs.submission():
            from .handoff import ui_state
            snapshot = ui_state(selection, page)
            # Reserve an idle process before saving the snapshot. Do not hold
            # the submission lock across runas or a native window callback.
            if not self.jobs.begin_exit():
                raise UserError('请等 AI 顾问回答完成，再以管理员身份重启')
            self.restart_ui = snapshot
        accepted = False
        try:
            accepted = self._relaunch is not None and self._relaunch()
            if not accepted:
                raise UserError('没有获得管理员权限（可能在系统提示中选择了「否」）')
            return True
        finally:
            if not accepted:
                self.jobs.abort_exit()

    def m_admin_refresh(self):
        """After the one-use hand-off, supplement privileged rules without repeating disk/hash/AI work."""
        if not self.admin or not self.resume or not self.resume.get('refresh_pending'):
            raise UserError('没有需要补查的管理员项目')

        def run(job):
            if self.junk_rows is not None:
                ids = [r['id'] for r in self.junk_rows if r.get('needs_admin') or r.get('unreadable')]
            else:
                ids = [r.id for r in RULES_BY_ID.values() if r.admin or any(t.admin for t in r.targets)]
            rows = self.junk.scan(rule_ids=ids, cancel=job.cancel,
                                  progress=lambda i, n, name: job.update(current=name, index=i, total=n)) if ids else []
            threshold = (self.plan or {}).get('threshold', self.settings.get()['checkup']['auto_threshold'])
            builder = checkup.PlanBuilder(self.policy(), threshold=threshold)
            builder.add_junk(rows)
            # An existing rule may have acquired an entirely new system root.
            # A tick for the user part must never transfer to that larger scope.
            merged = {r['id']: {**r, 'reset_pick': False} for r in self.junk_rows or []}
            chosen = set((self.resume.get('selection') or {}).get('rules') or [])
            changed = set()
            for row in rows:
                previous = merged.get(row['id']) or {}
                if previous.get('blocked') or self._rule_changed(previous, row):
                    row.update(review_changed=True, reset_pick=True)
                    changed.add(row['id'])
                elif previous.get('review_changed'):
                    row.update(review_changed=True, reset_pick=False)
            chosen.difference_update(changed)
            for item in builder.items:
                item['selected'] = item['rule'] in chosen and not item['blocked']
                if item['rule'] in changed or merged.get(item['rule'], {}).get('review_changed'):
                    item.update(review_changed=True, eligible=False, group='review', hold_reason='检查范围有变化，请单独核对')
                    item['basis'] = [b for b in item['basis'] if not b.startswith(('自动勾选', '没有自动勾选', '没有勾选'))]
                    item['basis'].append('已保留你手动勾选的项目' if item['selected'] else '检查范围有变化，请重新核对并勾选')
                    continue
                if not item['selected']:
                    item['group'] = 'review'
                    item['basis'] = [b for b in item['basis'] if not b.startswith(('自动勾选', '没有自动勾选', '没有勾选'))]
                    item['basis'].append('提权补查保留了你未勾选的选择')
            assessed = {i['rule']: i for i in builder.items}
            for row in rows:
                item = assessed.get(row['id'])
                if item:
                    row.update({k: item[k] for k in ('score', 'basis', 'eligible', 'selected', 'blocked')})
            merged.update({r['id']: r for r in rows})
            if self.junk_rows is not None:
                self.junk_rows = list(merged.values())
            if self.plan:
                old = {i['rule']: i for i in self.plan['items'] if i['kind'] == 'rule'}
                for item in builder.items:
                    previous = old.get(item['rule'])
                    if previous and previous['status'] != 'pending':
                        if previous['status'] != 'done' or (not item.get('size') and not item.get('count')):
                            item.update({k: previous[k] for k in ('status', 'result', 'freed') if k in previous})
                            item['selected'] = False
                refreshed = {i['rule'] for i in builder.items}
                handled_rules = [i for rid, i in old.items() if rid in ids and rid not in refreshed and i['status'] != 'pending']
                self.plan['items'] = [i for i in self.plan['items'] if i.get('rule') not in ids] + builder.items + handled_rules
                for item in self.plan['items']:
                    if item['blocked'] == '需要管理员权限' and item['kind'] in ('service', 'startup'):
                        if item['kind'] == 'startup' and paths.is_foreign_user() and str(item.get('startup_id', '')).startswith('hkcu'):
                            continue
                        item['blocked'] = None
                        item['basis'] = [b for b in item['basis'] if not b.startswith(('自动勾选', '没有自动勾选', '没有勾选'))]
                        item['basis'].extend(checkup.decision_note(item, threshold))
                coverage = self.plan.get('coverage', {})
                coverage['junk'] = {'rules': len(merged), 'unavailable': sum(bool(r.get('error') or r.get('scope_blocked')) for r in merged.values())}
                # Only supplement an app check the user actually enabled. No new model request.
                if coverage.get('apps', {}).get('listed') is not None:
                    try:
                        apps = self.apps.list(fresh=True)
                        programs = checkup.PlanBuilder(self.policy())
                        suggested = programs.add_apps(apps, self.app_ai, self.scan)
                        old_apps = [i for i in self.plan['items'] if i['kind'] == 'app' and i['status'] != 'pending']
                        handled = {i['id'] for i in old_apps}
                        self.plan['items'] = [i for i in self.plan['items'] if i['kind'] != 'app'] + old_apps + [i for i in programs.items if i['id'] not in handled]
                        coverage['apps'].update(listed=len(apps), suggested=suggested)
                    except OSError:
                        log.exception('could not refresh application usage after elevation')
                checkup.sort_plan_items(self.plan['items'])
                self.plan['summary'] = checkup.summarize(self.plan)
            self.resume['refresh_pending'] = False
            return self.plan
        return self.jobs.start('admin_refresh', run)

    def _validate_ui_path(self, path: str, missing_msg: str):
        if not isinstance(path, str) or not os.path.isabs(path):
            raise UserError(missing_msg)
        norm = paths.strip_extended(path).replace('/', '\\')
        if ':' in ntpath.splitdrive(norm)[1]:
            raise UserError(missing_msg)
        if self.sandbox is not None and not paths.is_within(norm, self.sandbox.root):
            raise UserError('演练环境不会打开电脑上的真实文件')

    def m_reveal(self, path: str):
        """Show a path in Explorer (a file selected in its folder, a folder opened). A path that is gone --
        cleaned, moved to the Recycle Bin -- opens the nearest folder that is still there."""
        self._validate_ui_path(path, '路径不存在')
        target = path
        for _ in range(8):
            if os.path.exists(target):
                break
            parent = os.path.dirname(target.rstrip('\\/'))
            if not parent or parent == target:
                raise UserError('路径不存在')
            target = parent
        else:
            raise UserError('路径不存在')
        if self.sandbox is not None and not paths.is_within(target, self.sandbox.root):
            raise UserError('演练环境不会打开电脑上的真实文件')
        winapi.reveal_in_explorer(target)
        return {'shown': target, 'missing': target != path}

    def changes_running(self) -> list[dict]:
        """Jobs that delete or move files right now (closing PanXu would cut them off)."""
        return self.jobs.running('modify')

    def m_flash_window(self):
        """Flash PanXu's taskbar button (a slow job finished while another window was in front)."""
        return winapi.flash_window((APP_NAME + ('（演练环境）' if self.sandbox is not None else ''),))

    def m_open_path(self, path: str):
        """Open a file with its default program, or a folder, like a double-click in Explorer. Programs,
        scripts and shortcuts are refused: for them "open" means run, and an old installer or an unknown
        script lying in Downloads must never start by a click in a disk cleaner."""
        self._validate_ui_path(path, '文件不存在：可能已经被删除或移走')
        if not os.path.exists(path):
            raise UserError('文件不存在：可能已经被删除或移走')
        real = paths.strip_extended(os.path.realpath(path))
        if self.sandbox is not None and not paths.is_within(real, self.sandbox.root):
            raise UserError('演练环境不会打开电脑上的真实文件')
        if os.path.isdir(path) and os.path.isdir(real):
            winapi.reveal_in_explorer(path)
            return {'opened': path}
        for candidate in (path, real):
            ext = os.path.splitext(paths.strip_extended(candidate).rstrip('. '))[1].lower()
            if ext in RUNS_CODE:
                raise UserError('这是程序或脚本，打开就会运行它。盘序不直接运行程序；可以在资源管理器中查看后自己决定。')
        try:
            winapi.open_file(path)
        except OSError as exc:
            raise UserError('没有能打开它的程序' if getattr(exc, 'winerror', None) == 1155 else f'打不开：{exc}') from None
        return {'opened': path}

    def m_open_system_page(self, page: str):
        uri = SETTINGS_URIS.get(page)
        program = SETTINGS_PROGRAMS.get(page)
        if not uri and not program:
            raise UserError('未知页面')
        if self.sandbox is not None:
            if page != 'recyclebin':
                raise UserError('演练环境不会打开真实的系统设置：在那里做的修改会影响你的电脑')
            folder = self.sandbox.recycle_dir()
            os.makedirs(folder, exist_ok=True)
            winapi.reveal_in_explorer(folder)  # the simulated Recycle Bin, not the real one
            return True
        if program:
            exe = os.path.join(self.env.get('SystemRoot', 'C:\\Windows'), 'System32', program)
            if not winapi.shell_execute(exe):
                raise UserError('没能打开这个设置')
            return True
        winapi.open_uri(uri)
        return True

    # ------------------------------------------------------------------ hibernation (仅供了解 > 休眠文件)
    def _hiberfil(self) -> str:
        drive = self.env.get('SystemDrive', 'C:')
        return paths.native(os.path.join(drive if drive.endswith(('\\', '/')) else drive + '\\', 'hiberfil.sys'))

    def _set_hibernate(self, enabled: bool):
        sim = winapi.simulation()
        if sim is not None:
            sim.set_hibernate(enabled)
            return
        if not self.admin:
            raise PermissionError('开关休眠需要管理员权限')
        exe = os.path.join(self.env.get('SystemRoot', 'C:\\Windows'), 'System32', 'powercfg.exe')
        proc = winapi.run_hidden([exe, '/hibernate', 'on' if enabled else 'off'], timeout=60)
        if proc.returncode != 0:
            text = winapi.decode_console(proc.stdout + proc.stderr).strip()
            raise RuntimeError(text.splitlines()[-1] if text else f'powercfg 返回 {proc.returncode}')

    def _sync_hibernate_item(self, enabled: bool):
        path = self._hiberfil()
        for item in (self.plan or {}).get('items', []):
            if item.get('location') and paths.key(item['location']) == paths.key(path):
                item['status'], item['result'] = ('pending', '') if enabled else ('done', '已关闭休眠')
        if self.plan:
            self.plan['summary'] = checkup.summarize(self.plan)

    def _has_hiberfil(self) -> bool:
        try:
            os.lstat(self._hiberfil())
        except FileNotFoundError:
            return False
        except OSError:
            raise UserError('无法核对休眠文件，已保留当前设置') from None
        return True

    def m_hibernate_set(self, enabled: bool):
        """Switch hibernation (and with it hiberfil.sys and Fast Startup) off or on; logged with an undo."""
        path = self._hiberfil()
        if self._has_hiberfil() == bool(enabled):
            return {'enabled': bool(enabled), 'freed': 0}
        try:
            size = fsops.file_size(path)
        except OSError:
            size = 0
        try:
            self._set_hibernate(bool(enabled))
        except (PermissionError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise UserError(str(exc)) from None
        title = '开启休眠' if enabled else '关闭休眠（删除 hiberfil.sys，快速启动也会关闭）'
        self.oplog.add('system', title, freed=0 if enabled else size,
                       items=[{'name': 'hiberfil.sys', 'path': path, 'size': size}],
                       revert={'action': 'hibernate', 'enabled': not enabled})
        self._sync_hibernate_item(bool(enabled))
        return {'enabled': bool(enabled), 'freed': 0 if enabled else size}

    def m_open_key_page(self, preset: str):
        url = ai_client.PRESET_BY_ID.get(preset, {}).get('key_url')
        if not url:
            raise UserError('这个服务没有提供网页地址')
        winapi.open_uri(url)
        return True

    def m_pick_folder(self):
        window = self._window() if self._window else None
        if window is None:
            raise UserError('当前环境不支持选择文件夹')
        import webview
        kind = getattr(getattr(webview, 'FileDialog', None), 'FOLDER', None) or getattr(webview, 'FOLDER_DIALOG')
        picked = window.create_file_dialog(kind)
        if not picked:
            return None
        return picked[0] if isinstance(picked, (list, tuple)) else picked

    # ------------------------------------------------------------------ junk
    def m_junk_result(self):
        """Reuse the most recent tool/check-up scan without another filesystem walk."""
        return self.junk_rows

    @staticmethod
    def _rule_changed(previous: dict, row: dict) -> bool:
        """Compare the reviewed boundary as well as the displayed estimate, not just the rule id."""
        if not previous.get('available') or previous.get('scope_blocked'):
            return True
        return any(row.get(k) != previous.get(k) for k in
                   ('review', 'count', 'size', 'logical_size', 'unreadable', 'busy_files', 'held', 'needs_admin'))

    def m_junk_scan(self):
        def run(job):
            previous = self.junk.snapshot()
            try:
                return scan(job)
            except Exception:
                self.junk.restore(previous)
                raise

        def scan(job):
            def progress(i, total, name):
                job.update(index=i, total=total, current=name)
            rows = self.junk.scan(cancel=job.cancel, progress=progress, preview=LiveScan(job))
            fsops.check_cancel(job.cancel)
            threshold = (self.plan or {}).get('threshold', self.settings.get()['checkup']['auto_threshold'])
            builder = checkup.PlanBuilder(self.policy(), threshold=threshold)
            builder.add_junk(rows)
            assessed = {i['rule']: i for i in builder.items}
            previous = {r['id']: r for r in self.junk_rows or []}
            old = {i['rule']: i for i in (self.plan or {}).get('items', []) if i['kind'] == 'rule'}
            for row in rows:
                item = assessed.get(row['id'])
                if item:
                    last = previous.get(row['id'], {})
                    prior = old.get(row['id'])
                    changed = (self.junk_rows is not None and self._rule_changed(last, row)) or (
                        self.plan is not None and (not prior or prior['status'] != 'pending'))
                    if changed or last.get('review_changed'):
                        # Sticky bulk guard, but only the scan which widened the scope
                        # clears the tick. Reopening the page keeps a later manual choice.
                        row.update(review_changed=True, reset_pick=changed)
                        item.update(review_changed=True, selected=False, eligible=False, group='review',
                                    hold_reason='检查范围或数量有变化，请重新核对')
                        item['basis'] = [b for b in item['basis'] if not b.startswith(
                            ('自动勾选', '没有自动勾选', '没有勾选'))] + checkup.decision_note(item, threshold)
                    row.update({k: item[k] for k in ('score', 'basis', 'eligible', 'selected', 'blocked')})
            if self.plan is not None:
                # Both execution paths must use the boundary the user just saw.
                # Keep handled records if nothing new was found, drop stale pending rows.
                retained = [i for i in self.plan['items'] if i['kind'] != 'rule' or
                            (i['rule'] not in assessed and i['status'] != 'pending')]
                items = retained + builder.items
                checkup.sort_plan_items(items)
                self.plan['items'] = items
                self.plan.setdefault('coverage', {})['junk'] = {
                    'rules': len(rows), 'refreshed_at': time.time(),
                    'unavailable': sum(bool(r.get('error') or r.get('scope_blocked')) for r in rows)}
                self.plan['summary'] = checkup.summarize(self.plan)
            self.junk_rows = rows
            return rows
        return self.jobs.start('junk_scan', run)

    def m_running_check(self):
        """Which cleanup rules wait for a program right now (no rescan); updates the plan too."""
        running = self.junk.running_now()
        changed = checkup.refresh_running(self.plan, running) if self.plan else []
        by_rule = {i['rule']: i for i in (self.plan or {}).get('items', []) if i.get('kind') == 'rule'}
        for row in self.junk_rows or []:
            if row['id'] in running:
                row['running'] = running[row['id']]
            item = by_rule.get(row['id'])
            if item:
                row.update(blocked=item['blocked'], selected=item['selected'], basis=list(item['basis']))
            elif row['id'] in running:
                names = running[row['id']]
                if names and not row.get('blocked'):
                    row['blocked'] = '请先关闭：' + '、'.join(names)
                    row['selected'] = False
                elif not names and str(row.get('blocked') or '').startswith('请先关闭：'):
                    row['blocked'] = None
        return {'running': running, 'plan_changed': changed}

    def _update_junk_rows_after_clean(self, rule_results: list[dict]) -> None:
        if self.junk_rows is None:
            return
        by_id = {r['id']: r for r in rule_results}
        for row in self.junk_rows:
            r = by_id.get(row['id'])
            if r and r.get('error'):
                row.update(selected=False, available=False, scope_blocked=True, review={},
                           cleanup_failed=True, error='上次清理出错，请重新扫描')
                continue
            if r and r.get('rescan'):
                row.update(selected=False, available=False, scope_blocked=True, review={}, error=r['skipped'])
            if not r or r.get('skipped'):
                continue
            freed = int(r.get('freed') or 0)
            if not r.get('failed') and not r.get('held') and not r.get('partial_reason'):
                row.update(size=0 if row.get('size') is not None else None, logical_size=0,
                           count=0, available=False, selected=False, locations=[], apps=[], review={})
            else:
                remaining = (r.get('recycle') or {}).get('remaining')
                if remaining is not None:
                    row.update(size=remaining[0], logical_size=remaining[0], count=remaining[1])
                elif not r.get('recycle'):
                    if row.get('size') is not None:
                        row['size'] = max(0, row['size'] - freed)
                    row['count'] = max(0, (row.get('count') or 0) - (r.get('files') or 0))
                row.update(selected=False, available=False, scope_blocked=True, review={},
                           error=r.get('partial_reason') or '部分文件已保留，请重新扫描')

    def m_junk_clean(self, rule_ids: list):
        if not isinstance(rule_ids, list) or not rule_ids:
            raise UserError('请选择要清理的项目')

        def run(job):
            def progress(i, total, name, freed):
                job.update(index=i, total=total, current=name, freed=freed)
            available = [r for r in self.junk_rows or [] if r.get('available') and not r.get('scope_blocked')]
            result = self.junk.clean([str(r) for r in rule_ids], cancel=job.cancel, progress=progress,
                                     reviews={r['id']: r.get('review') for r in available}, meter=self.space_meter, keep_partial=True,
                                     estimates={r['id']: r.get('size') for r in available})
            self._update_junk_rows_after_clean(result['rules'])
            if result.get('freed') or any(row.get('files') for row in result['rules']):
                self.space_history.invalidate()
            if self.scan is not None and self.scan.complete:
                self.scan.top_files = [f for f in self.scan.top_files if os.path.lexists(fsops.long_path(f['path']))]
            # Mirror tool-page failures on 首页 without calling them completed.
            cleaned = {r['id']: r for r in result['rules'] if not r['skipped'] or r.get('rescan')}
            for item in (self.plan or {}).get('items', []):
                if item.get('kind') == 'rule' and item['rule'] in cleaned and item['status'] == 'pending':
                    row = cleaned[item['rule']]
                    problem = row.get('error') or row.get('skipped')
                    if problem and row.get('error_code'):
                        problem += f"（{row['error_code']}）"
                    partial = row.get('partial_reason')
                    note = '清理完成，需重启 Windows' if row.get('restart_required') else '已在「垃圾清理」清理'
                    if row.get('unmeasured'):
                        note += '，未测得完整的空间变化'
                    item.pop('review', None)
                    item.update(status='failed' if problem else 'partial' if partial else 'done',
                                result=problem or partial or note, freed=row.get('freed', 0), selected=False)
            if self.plan:
                self.plan['summary'] = checkup.summarize(self.plan)
            return result
        return self.jobs.start('junk_clean', run, group='modify')

    # ------------------------------------------------------------------ space
    def _prepare_space(self, scan, policy, cancel):
        # Capture against the same policy that built the tree, including a
        # check-up's space stage. Publish only when its parent job completes.
        return self.space_history.prepare(
            scan, admin=self.admin, exclusions=[*policy.excluded, *self.app_dirs],
            profile=self.env.get('USERPROFILE', ''), cancel=cancel)

    def m_space_history(self):
        return self.space_history.info(self.scan)

    def m_space_history_detail(self, token, baseline=None, direction='all', offset=0):
        try:
            return self.space_history.detail(self.scan, token, baseline, direction, offset)
        except ValueError as exc:
            raise UserError(str(exc)) from None

    def m_space_history_clear(self):
        try:
            self.space_history.clear()
        except ValueError as exc:
            raise UserError(str(exc)) from None
        return self.m_space_history()

    def m_space_history_configure(self, remember: bool):
        try:
            self.space_history.configure(remember, lambda on: self.settings.update({'remember_space': on}))
        except ValueError as exc:
            raise UserError(str(exc)) from None
        except OSError:
            raise UserError('未能写入设置，请检查数据目录是否可写。') from None
        return self.m_space_history()

    def m_space_result(self):
        if self.scan is None:
            return None
        return {'root': self._node_row(self.scan, self.scan.root), 'stats': self.scan.stats,
                'before_elevation': self.scan.before_elevation,
                'scanned_at': self.scan.finished_at, 'history': self.m_space_history()}

    def m_space_scan(self, root: str):
        if not isinstance(root, str) or not root:
            raise UserError('请选择一个存在的磁盘或文件夹')
        initial = checkup.space_skip(self.env, self.policy(), self.app_dirs)(root)
        if isinstance(initial, Boundary):
            raise UserError(f'已自动跳过{initial.title}。{initial.note}')
        if not os.path.isdir(root):
            raise UserError('请选择一个存在的磁盘或文件夹')
        if winapi.IS_WINDOWS:
            # canonical spelling (no 8.3 names, junctions or \\?\ prefixes) so every
            # path derived from the scan matches the protection rules
            root = paths.strip_extended(os.path.realpath(root))

        def run(job):
            policy = self.policy()
            skip = checkup.space_skip(self.env, policy, self.app_dirs)
            boundary = skip(root)
            if isinstance(boundary, Boundary):
                raise UserError(f'已自动跳过{boundary.title}。{boundary.note}')
            scan = SpaceScan(root, skip=skip)
            scan.run(cancel=job.cancel, progress=lambda p: job.update(**p), preview=LiveScan(job))
            packet = self._prepare_space(scan, policy, job.cancel)
            fsops.check_cancel(job.cancel)
            self.scan = scan
            self.ai_results = {}
            self.large_ai = {}
            self.space_history.commit(scan, packet)
            return self.m_space_result()
        return self.jobs.start('space_scan', run, group='space')

    def _node_row(self, scan: SpaceScan, node) -> dict:
        path = scan.path_of(node)
        row = {'id': node.id, 'name': node.name, 'path': path, 'type': 'dir', 'virtual': not bool(path),
               'size': node.size, 'logical_size': node.logical_size,
               'files': node.files, 'dirs': node.dirs, 'mtime': node.mtime,
               'has_children': bool(node.children), 'denied': bool(node.flags & FLAG_DENIED),
               'links': bool(node.flags & FLAG_LINKS), 'cloud': bool(node.flags & FLAG_CLOUD),
               'excluded': bool(node.flags & FLAG_EXCLUDED),
               'note': self.knowledge.annotate(path)}
        if node.id in self.ai_results:
            row['ai'] = self.ai_results[node.id]
        return row

    def m_space_node(self, node_id: int, file_limit: int = 200, history_id=None):
        scan = self._require_scan()
        if history_id is not None and not self.space_history.contains(scan, history_id, node_id):
            raise UserError('空间记录已变化，请先重新扫描')
        try:
            node = scan.node(int(node_id))
        except (KeyError, ValueError, TypeError):
            raise UserError('目录已失效，请重新扫描') from None
        policy = self.policy()
        issues = {}
        files, total_files, rest = scan.own_files(node, limit=min(1000, max(0, int(file_limit))), issues=issues)
        children = [] if issues.get('unavailable') else [self._node_row(scan, c) for c in node.children or ()]
        for f in files:
            f['type'] = 'file'
            f['category'] = paths.category_of(f['name'])
            f['blocked'] = policy.reason(f['path'])
        for c in children:
            c['blocked'] = policy.reason(c['path'])
        return {
            'node': self._node_row(scan, node),
            'crumbs': [{'id': n.id, 'name': n.name} for n in scan.ancestors(node)],
            'children': children, 'files': files, 'more_files': max(0, total_files - len(files)), 'more_bytes': rest, **issues,
        }

    def m_space_issues(self, scanned_at: float):
        scan = self._require_scan()
        if scanned_at != scan.finished_at:
            raise UserError('空间扫描结果已更新，请在「空间分析」查看最新的未读位置')
        return {'items': scan.read_samples(self.env), 'counts': scan.stats['read_issues'],
                'protected': [b._asdict() for b in scan.protected],
                'before_elevation': scan.before_elevation, 'admin': self.admin and not scan.before_elevation}

    def m_space_treemap(self, node_id: int, depth: int = 2, max_items: int = 160, history_id=None):
        scan = self._require_scan()
        if history_id is not None and not self.space_history.contains(scan, history_id, node_id):
            raise UserError('空间记录已变化，请先重新扫描')
        node = scan.node(int(node_id))

        def kind_of(n):
            ai = self.ai_results.get(n.id)
            if ai and ai['verdict'] == 'clean':
                return 'cache'
            note = self.knowledge.annotate(scan.path_of(n))
            return note['kind'] if note else 'unknown'

        return scan.treemap(node, kind_of, depth=depth, max_items=max_items)

    def m_space_find(self, path: str):
        scan = self._require_scan()
        node = scan.find(path)
        return node.id if node is not None else None

    def m_space_search(self, query: str, limit: int = 60):
        scan = self._require_scan()
        q = str(query or '').strip()
        if not q:
            return {'items': [], 'total': 0}
        if self.sandbox is not None and len(q) >= 2 and q[1] == ':' and q[0].isalpha():
            rest = q[2:].lstrip('\\/')
            cand = os.path.join(self.sandbox.root, q[0].upper(), rest) if rest else os.path.join(self.sandbox.root, q[0].upper())
            if os.path.exists(cand) or scan.find(cand) is not None:
                q = cand
        top, total = scan.search_dirs(q, limit=min(200, max(1, int(limit))))
        policy = self.policy()
        items = []
        for n in top:
            row = self._node_row(scan, n)
            row['blocked'] = policy.reason(row['path'])
            row['parent_id'] = n.parent.id if n.parent is not None else n.id
            items.append(row)
        return {'items': items, 'total': total}

    def m_space_types(self):
        return self._require_scan().ext_summary()

    def m_large_files(self, min_mb: float = 100, category: str = '', older_days: int = 0, limit: int = 500):
        scan = self._require_scan()
        policy = self.policy()
        cutoff = time.time() - older_days * 86400 if older_days else None
        rows, more = [], False
        limit = max(1, int(limit))
        for f in scan.top_files:
            if f['size'] < min_mb * 1024 * 1024:
                break
            cat = paths.category_of(f['path'])
            if category and cat != category:
                continue
            if cutoff and f['mtime'] > cutoff:
                continue
            if len(rows) >= limit:
                more = True
                break
            rows.append({**f, 'name': os.path.basename(f['path']), 'category': cat,
                         'category_label': paths.category_label(cat), 'blocked': policy.reason(f['path']),
                         'manual_reason': insights.file_caution(f['path']),
                         'note': self.knowledge.annotate(f['path']), 'ai': self.large_ai.get(f['path'])})
        return {'files': rows, 'more': more, 'scanned_root': scan.root_path or scan.root.name, 'scanned_at': scan.finished_at}

    def large_files_for_ai(self, files: list) -> list[dict]:
        """Files of the 大文件 list in what analyst.review_files sends. Only files the scan listed, and none
        that may not be deleted here: the page cannot have any other path described to the model."""
        scan = self._require_scan()
        listed = {paths.key(f['path']): f for f in scan.top_files}
        policy = self.policy()
        out, seen = [], set()
        for p in files or []:
            f = listed.get(paths.key(p)) if isinstance(p, str) else None
            if f is None or f['path'] in seen or policy.reason(f['path']):
                continue
            seen.add(f['path'])
            note = self.knowledge.annotate(f['path']) or {}
            warning = insights.file_caution(f['path'])
            out.append({'path': f['path'], 'name': os.path.basename(f['path']), 'size': f['size'],
                        'logical_size': f.get('logical_size', f['size']), 'mtime': f['mtime'],
                        'category': paths.category_of(f['path']), 'group': '大文件', 'group_id': '',
                        'manual_reason': warning, 'note': warning or note.get('advice') or ''})
        return out

    def m_large_ai_review(self, files: list):
        """「让 AI 看看这些大文件」: names, folders, sizes and dates, as many as the request budget holds."""
        s = self.settings.get()
        budget = request_limit(s['ai'].get('max_requests'))
        answers = self.large_ai  # a later scan replaces the dictionary, including while a request is in flight
        rows = self.large_files_for_ai(files)
        # answered files cost nothing; the budget bounds the ones the model has not seen yet
        known = [r for r in rows if self.analyst.cache.get(self.analyst._file_key(r))]
        seen = {r['path'] for r in known}
        rows = known + [r for r in rows if r['path'] not in seen][:budget * FILE_BATCH]
        if not rows:
            raise UserError('没有可以发送的文件')
        client = self._client()

        def run(job):
            result = self.analyst.review_files(rows, client, s['ai'].get('anonymize_paths', True), max_requests=budget,
                                               cancel=job.cancel, progress=lambda p: job.update(**p))
            answers.update(result['files'])
            if result['requests']:
                self.oplog.add('ai', f'AI 复核 {len(result["sent"])} 个大文件', details={
                    'usage': result['usage'], 'model': client.model, 'errors': result['errors'][:5]})
            return {'files': result['files'], 'usage': result['usage'], 'errors': result['errors'], 'sent': len(result['sent'])}
        return self.jobs.start('ai_review', run, group='ai')

    # ------------------------------------------------------------------ deletion of selected paths
    def m_check_paths(self, items: list):
        """Pre-flight for the confirmation dialog: sizes, blocks and warnings."""
        policy = self.policy()
        out = []
        for path in items or []:
            if not isinstance(path, str):
                continue
            blocked = policy.reason(path)
            st, token = file_review.manual_target(path) if not blocked else (None, None)
            directory = bool(st and stat.S_ISDIR(st.st_mode))
            node = self.scan.find(path) if directory and self.scan and self.scan.complete else None
            if node is not None and node is not self.scan.root:
                size, logical_size, count = node.size, node.logical_size, node.files
            elif st and token and not directory:
                size, logical_size, count = fsops.file_size(path, st), st.st_size, 1
            else:
                size, logical_size, count = None, None, None
            out.append({'path': path, 'exists': st is not None, 'size': size, 'version': token, 'directory': directory,
                        'logical_size': logical_size, 'files': count,
                        'blocked': blocked or (None if token else '无法确认当前文件或文件夹的身份，请刷新后重试'),
                        'caution': policy.caution(path),
                        'note': self.knowledge.annotate(path)})
        return out

    def _folder_generation(self):
        scan = self.scan
        return (scan.finished_at if scan else None, scan.stats.get('revision') if scan else None,
                (self.app_residues or {}).get('scanned_at'), tuple(self.settings.get().get('excluded_paths', ())))

    def _initial_mark(self, path, source):
        if source == 'uninstalled':
            return self._leftover_marks.get(paths.key(path))
        if source == 'leftovers':
            key = paths.key(path)
            for item in (self.app_residues or {}).get('items', []):
                if any(paths.key(p) == key for p in item.get('paths', ())):
                    return item.get('folder_mark')
            return None
        if source == 'plan':
            return next((item.get('folder_mark') for item in (self.plan or {}).get('items', ())
                         if item['status'] == 'pending' and path in item.get('paths', ())), None)
        if source not in ('space', 'ai') or not self.scan or not self.scan.complete:
            return None
        return self.scan.folder_mark(self.scan.find(path))

    def m_review_folders(self, items: list, versions: dict, source: str = 'space'):
        """Bind the confirmation to a scanned subtree and a fresh live inventory."""
        if (not isinstance(items, list) or not items or not isinstance(versions, dict)
                or any(not isinstance(p, str) for p in items)
                or source not in ('space', 'leftovers', 'uninstalled', 'plan', 'ai')):
            raise UserError('请重新选择需要核对的文件夹')
        folders = list(dict.fromkeys(items))
        generation = self._folder_generation()
        self._folder_approvals.clear()

        def run(job):
            policy = self.policy()
            skip = checkup.space_skip(self.env, policy, self.app_dirs)
            approvals, rows = {}, []
            for i, path in enumerate(folders):
                fsops.check_cancel(job.cancel)
                job.update(current=path, done=i, total=len(folders), files=0, dirs=0, size=0)
                row = {'path': path, 'blocked': policy.reason(path)}
                rows.append(row)
                if row['blocked']:
                    continue
                st, version = file_review.manual_target(path)
                expected = self._initial_mark(path, source)
                if not st or not stat.S_ISDIR(st.st_mode) or not version or versions.get(path) != version:
                    row['blocked'] = folder_review.CHANGED
                    continue
                if not expected:
                    row['blocked'] = '上次扫描不完整、范围已变或缺少记录。请重新扫描，或改选已核对的子项'
                    continue
                try:
                    current = folder_review.inspect(path, cancel=job.cancel, skip=skip, strong=True,
                                                    progress=lambda n, d, s: job.update(files=n, dirs=d, size=s))
                except folder_review.Unverified as exc:
                    row['blocked'] = str(exc)
                    continue
                if current.mark != expected or file_review.manual_target(path)[1] != version:
                    row['blocked'] = folder_review.CHANGED
                    continue
                risk = current.risk or policy.caution(path) or ''
                permanent = not risk and source == 'space'
                ticket = uuid.uuid4().hex
                approvals[ticket] = folder_review.Approval(path, version, current.signature(), permanent,
                                                         source, generation, time.monotonic())
                row.update(version=ticket, directory=True, size=current.size, logical_size=current.logical_size,
                           files=current.files, dirs=current.dirs, newest=current.newest, risk=current.risk,
                           permanent=permanent)
            fsops.check_cancel(job.cancel)
            if generation != self._folder_generation():
                raise UserError('检查范围已变化，请重新选择文件夹')
            self._folder_approvals = approvals
            return rows

        return self.jobs.start('review_folders', run, group='modify')

    def m_delete_paths(self, items: list, mode: str = 'recycle', source: str = 'space', versions: dict | None = None):
        if source == 'ai' and mode != 'recycle':
            raise UserError('AI 建议的文件夹只能选择移到回收站')
        if versions is not None and not isinstance(versions, dict):
            raise UserError('确认信息无效，请重新核对')
        source = source if source in ('space', 'large_files', 'ai', 'plan', 'leftovers', 'uninstalled') else 'space'
        return self._delete(items, mode, source, versions=versions)

    def _delete(self, items: list, mode: str, source: str, after=None, before=None, versions=None, empty_marks=None):
        empty = empty_marks is not None
        if mode not in ('recycle', 'permanent'):
            raise UserError('未知的删除方式')
        items = [p for p in items or [] if isinstance(p, str)]
        if not items:
            raise UserError('没有选择任何项目')
        policy = self.policy()
        blocked = [(p, policy.reason(p)) for p in items if policy.reason(p)]
        if blocked:
            raise UserError(f'「{blocked[0][0]}」不能删除：{blocked[0][1]}')
        # drop duplicates and paths nested inside another selected path
        chosen = {paths.key(p) for p in items}
        selected, seen = [], set()
        for p in sorted(items, key=len):
            k = paths.key(p)
            parent = paths.key(ntpath.dirname(k))
            if k in seen or (parent != k and paths.within_any(parent, chosen)):
                continue
            seen.add(k)
            selected.append(p)

        # Home and the space tools share selections. A change of tabs must not bypass the check.
        reviews = {paths.key(p): i['cache_review'] for i in (self.plan or {}).get('items', [])
                   if i.get('cache_review') and i['status'] == 'pending' for p in i['paths']}
        reviews.update({paths.key(s['path']): s['cache_review'] for s in self.ai_results.values()
                        if s.get('cache_review')})
        required = {p: reviews[paths.key(p)] for p in selected if paths.key(p) in reviews}
        # The UI binds the selection when showing the confirmation dialog. Internal
        # callers without a dialog still pin targets before the job goes into the queue.
        pinned, approved, invalid = {}, {}, {}
        generation = self._folder_generation()
        for p in selected:
            current, token = file_review.manual_target(p)
            value = versions.get(p) if versions is not None else token
            if current and stat.S_ISDIR(current.st_mode) and not empty:
                receipt = self._folder_approvals.pop(value, None) if isinstance(value, str) else None
                if not receipt or not receipt.valid(p, source, generation):
                    invalid[p] = folder_review.UNREVIEWED
                elif mode == 'permanent' and not receipt.permanent:
                    invalid[p] = '此目录只允许移到回收站，已保留。请重新核对'
                else:
                    approved[p] = receipt
                    value = receipt.version
            pinned[p] = value

        def guard(path):
            if path in invalid:
                return invalid[path]
            token = pinned.get(path)
            st, live = file_review.manual_target(path)
            if not token or token != live or not st or stat.S_ISDIR(st.st_mode) != (path in approved or empty):
                if path in approved or empty:
                    return folder_review.CHANGED
                return '确认后位置、类型或文件信息已变化，已保留。请重新核对'
            return policy.reason(path)

        def run(job):
            if before:
                before(job)
            stats = fsops.DeleteStats()
            changed = checkup.cache_changes(self, required, job.cancel)
            ready = []
            for path in selected:
                fsops.check_cancel(job.cancel)
                reason = changed.get(path) or guard(path)
                if reason:
                    stats.fail(path, reason)
                else:
                    ready.append(path)
            skip = checkup.space_skip(self.env, policy, self.app_dirs)
            folders = {}

            def report(n, dirs, size):
                job.update(reviewing=True, review_files=n, review_dirs=dirs, review_size=size)

            for p in ready:
                if p in approved or empty:
                    receipt = approved.get(p)
                    folders[p] = folder_review.FolderGuard(
                        policy, p, job.cancel, mark=receipt.signature[0] if receipt else empty_marks.get(p),
                        signature=receipt.signature if receipt else None, skip=skip if not empty else policy.is_excluded,
                        empty=empty, permanent=mode == 'permanent', progress=report)
            total = len(ready)
            watch = self.space_meter(ready) if ready and self.space_meter else None
            done, incomplete = [], []
            entry = None
            stopped = False
            kind, verb = ('recycle', '移到回收站') if mode == 'recycle' else ('delete', '永久删除')
            # on record before the first file goes: if PanXu is killed half way, 操作记录 still says so
            pending = self.oplog.begin(kind, f'{verb} {total} 项', items=ready)
            try:
                if mode == 'recycle':
                    def on_progress(s):
                        job.update(total=s.total_items or total, done=s.done_items, current=s.current, freed=s.bytes,
                                   failed=s.failed, reviewing=False)
                        self.oplog.progress(pending, freed=s.bytes, done=s.files)
                    hwnd = self.window_controls.hwnd() or winapi.find_window(
                        APP_NAME + ('（演练环境）' if self.sandbox is not None else ''))
                    part, recycled = fsops.recycle(ready, cancel=job.cancel, hwnd=hwnd,
                                                   progress=on_progress, guard=guard, verify_folders=folders)
                    done.extend(recycled)
                    stats.merge(part)
                else:
                    for i, p in enumerate(ready):
                        fsops.check_cancel(job.cancel)
                        job.update(done=i, total=total, current=p, freed=stats.bytes, reviewing=False)
                        self.oplog.progress(pending, freed=stats.bytes, done=len(done))
                        busy = fsops.programs_using(p, job.cancel)
                        if busy:
                            stats.hold(p, busy)   # a running program is using it: not deleted from under it
                            continue
                        folder = folders.get(p)
                        reason = guard(p) or (folder and folder(p))
                        if reason:
                            stats.fail(p, reason)
                            continue
                        if folder:
                            job.update(reviewing=False)
                        fsops.check_cancel(job.cancel)

                        def on_removed(s):
                            job.update(freed=s.bytes, removed_files=s.files)
                            self.oplog.progress(pending, freed=s.bytes, done=len(done))

                        prior = stats.files, stats.dirs
                        try:
                            fsops.delete_path(p, cancel=job.cancel, stats=stats, progress=on_removed,
                                              review=folder.review if folder else None,
                                              file_guard=None if folder else lambda name, st: not guard(name))
                        finally:
                            if not os.path.lexists(fsops.long_path(p)):
                                done.append(p)
                            elif (stats.files, stats.dirs) != prior:
                                incomplete.append(p)
            except fsops.Cancelled:
                stopped = True
            finally:
                readings = {'space_change': watch.finish()} if watch and (done or incomplete or stats.partial) else {}
                # always record what was actually removed, even when stopped midway
                cancelled = stopped or job.cancel.is_set()
                problems = [f for f in stats.problems() if f.get('reason') != '已取消']
                if done or incomplete or problems or stats.partial or stats.held or stats.skipped():
                    title = stats.recycle_title(done) if mode == 'recycle' else (
                        f'永久删除 {stats.files} 个文件，{len(incomplete)} 个文件夹仅部分处理' if incomplete
                        else f'{verb} {len(done)} 项')
                    if cancelled:
                        title += '（已停止）'
                    entry = self.oplog.add(kind, title, freed=stats.bytes, items=done + list(stats.partial) + incomplete,
                                           failures=problems + stats.skipped(),
                                           details={'source': source, 'mode': mode, 'cancelled': cancelled, **readings,
                                                    'incomplete_count': len(incomplete), 'removed_files': stats.files,
                                                    **stats.recycle_log(done)},
                                           replaces=pending)
                else:
                    self.oplog.drop(pending)
                if incomplete or stats.partial:
                    self.space_history.invalidate()
                self.forget_paths(done, stats.measured)
                if after is not None:
                    after(done)
            # Send only the current coverage, not thousands of groups, after removing copies.
            coverage = {}
            if source == 'duplicates' and done and self.dups:
                coverage['dup_coverage'] = {k: v for k, v in self.dups['stats'].items()
                                            if k.startswith('reference') or k == 'recovered_reference_keys'}
            # skipped: left because a program has it open (folders went except for those files) -- not failures
            return {**coverage, 'done': done, 'freed': stats.bytes, 'failed': len(problems), 'failures': problems,
                    'cancelled': cancelled, 'incomplete': incomplete, 'removed_files': stats.files,
                    'skipped': stats.skipped(), 'partial': list(stats.partial),
                    'entry_id': entry['id'] if entry else None,
                    'mode': mode, **stats.recycle_details(), **readings}
        return self.jobs.start('delete', run, group='modify')

    # ------------------------------------------------------------------ AI on space
    def m_ai_preview(self, use_cache: bool = True):
        return self.analyst.preview(self._require_scan(), self.settings.get(), use_cache=bool(use_cache))

    def m_ai_analyze(self, use_cache: bool = True):
        scan = self._require_scan()
        settings = self.settings.get()
        # something to ask (frontier folders, or sub-folders an earlier run's budget cut): the configured client is
        # required; otherwise every answer is cached, and a configured client is still used should one be needed
        needs = self.analyst.preview(scan, settings)['fresh'] or not use_cache
        client = self._client() if needs else self.client_or_none()

        def run(job):
            nonlocal client
            if client is None:
                client = _NoCallClient()
            result = self.analyst.analyze_space(scan, client, settings, cancel=job.cancel,
                                                progress=lambda p: job.update(**p), use_cache=use_cache)
            if result['requests']:
                self.oplog.add('ai', f'AI 分析 {len(result["suggestions"])} 个目录', details={
                    'usage': result['usage'], 'model': settings['ai']['model'], 'errors': result['errors'][:5]})
            self.ai_results = {s['node_id']: s for s in result['suggestions']}
            policy = self.policy()
            for s in result['suggestions']:
                s['blocked'] = policy.reason(s['path'])
                s['caution'] = policy.caution(s['path'])
            # folders PanXu recognises itself (a drive's Temp folder): listed too, without asking the model
            # (and not kept as AI verdicts for the check-up)
            known = [k for k in self.analyst.known_cleanable(scan)
                     if not any(paths.is_within(k['path'], s['path']) for s in result['suggestions'])]
            for s in known:
                s['blocked'] = policy.reason(s['path'])
                s['caution'] = policy.caution(s['path'])
            result['suggestions'] += known
            # the same score, reasons and auto-tick as the check-up
            checkup.assess_ai_dirs(result['suggestions'], policy, self.env, self.analyst, scan,
                                   settings.get('checkup', {}).get('auto_threshold', checkup.DEFAULT_THRESHOLD))
            return result
        return self.jobs.start('ai_analyze', run, group='ai')

    def m_ai_results(self):
        if self.scan is None:
            return []
        suggestions = [dict(s) for s in self.ai_results.values()]
        suggestions += [k for k in self.analyst.known_cleanable(self.scan)
                        if not any(paths.is_within(k['path'], s['path']) for s in suggestions)]
        policy = self.policy()
        for s in suggestions:
            s['blocked'] = policy.reason(s['path'])
            s['caution'] = policy.caution(s['path'])
        checkup.assess_ai_dirs(suggestions, policy, self.env, self.analyst, self.scan,
                              self.settings.get().get('checkup', {}).get('auto_threshold', checkup.DEFAULT_THRESHOLD))
        return sorted(suggestions, key=lambda r: r['size'], reverse=True)

    # ------------------------------------------------------------------ duplicates
    def _forget_dup_backlog(self):
        self.preview_cache.clear()
        self.dup_backlog = None
        self._reference_session = None
        self._reference_bases.clear()
        if self.dups:
            self.dups.pop('read_examples', None)
        for group in (self.dups or {}).get('groups', []):
            for f in group['files']:
                f.pop('ref_key', None)
        coverage = (self.plan or {}).get('coverage') or {}
        for stats in ((self.dups or {}).get('stats'), coverage.get('duplicates')):
            if stats:
                stats.pop('continuation_id', None)

    def m_dup_continue(self, continuation_id: str, outside_only: bool = False):
        """Use the private queue, never client-supplied paths or a new search scope."""
        previous, backlog = self.dups, self.dup_backlog
        policy = self.policy()
        excluded = frozenset(paths.key(p) for p in policy.excluded)
        if (not previous or not backlog or not backlog.batches or backlog.excluded != excluded
                or continuation_id != backlog.token or previous['stats'].get('continuation_id') != backlog.token):
            raise UserError('本次待比对清单已失效，请重新查找。')
        if type(outside_only) is not bool:
            raise UserError('请确认要继续比对的范围。')
        if outside_only and previous['stats'].get('deferred_managed_files') == previous['stats']['deferred_files']:
            raise UserError('剩余候选都在程序或工程内，请重新确认范围。')
        skip = checkup.system_skip(self.env, policy, previous['stats']['roots'])
        ref_skip = checkup.system_skip(self.env, policy)

        def run(job):
            stats = previous['stats']
            memo = self.duplicate_pass(stats['roots'], stats['min_size'], stats['cross_drives'], self.m_drives())
            if memo and memo.index.remember:
                memo.recovering_review = backlog.review_ids
            result, pending = continue_duplicates(
                previous, backlog, cancel=job.cancel, progress=lambda p: job.update(**p),
                skip=skip, ref_skip=ref_skip, memo=memo, preview=LiveScan(job), outside_only=outside_only)
            if self.dup_backlog is not backlog or previous is not self.dups:
                raise UserError('查找范围已变化，请重新查找。')
            self.preview_cache.clear()
            self.dups, self.dup_backlog = result, pending
            self._reference_session = None
            self._reference_bases.clear()
            coverage = (self.plan or {}).get('coverage') or {}
            if (coverage.get('duplicates') or {}).get('continuation_id') == continuation_id:
                # Only coverage changes. Confirmed additions stay in the tool for manual review.
                coverage['duplicates'] = result['stats']
            self.m_dup_result()
            if memo and memo.recovering_review:
                self.dup_index.mark_recovered(result, memo.recovering_review)
            return result
        return self.jobs.start('dup_continue', run, group='dups')

    def _reference_targets(self, result, keys, policy, skip):
        by_key = {key: [] for key in keys}
        for group in result['groups']:
            for f in group['files']:
                key = f.get('ref_key')
                if (key in by_key and f.get('place') in ('project', 'near')
                        and not (f.get('refs') or {}).get('complete')):
                    by_key[key].append(f)
        if not all(by_key.values()):
            raise UserError('工程位置已失效，请重新查找。')
        targets, omitted, skipped = {}, {}, {}
        excluded = {paths.key(p) for p in policy.excluded}
        for key, copies in by_key.items():
            root = next((f['place_root'] for f in copies if not f.get('account')), None)
            if not root:
                skipped[key] = 'other_account'
            elif not any(paths.is_within(root, base) for base in result['stats']['roots']):
                skipped[key] = 'outside_scope'
            elif skip(root):
                skipped[key] = skip.explain_exclusion(root)
            elif issue := fsops.path_issue(root, directory=True):
                skipped[key] = issue
            elif policy.reason(root):
                skipped[key] = 'protected_path'
            if key in skipped:
                continue
            rows = [{'path': f['path'], 'place_root': root} for f in copies
                    if not f.get('account') and paths.key(f['place_root']) == paths.key(root) and paths.is_within(f['path'], root)
                    and not skip(f['path']) and not policy.reason(f['path'])]
            if rows:
                targets[key] = rows
                omitted[key] = len(copies) - len(rows)
            elif all(f.get('account') or paths.within_any(f['path'], excluded) for f in copies):
                skipped[key] = 'excluded_path'
            else:
                skipped[key] = 'protected_copy'
        return targets, omitted, by_key, skipped

    def _large_reference_bases(self, targets, by_key, extended_size=False):
        """Use only finished, same-scan evidence. Never take a previous report from the UI."""
        bases = {}
        for key, files in targets.items():
            basis = self._reference_bases.get(key)
            if basis is None:
                basis = {f['path']: f.get('refs') or {} for f in by_key[key]}
            rows = {f['path']: basis.get(f['path']) or {} for f in files}
            gaps = {'large', 'oversized'} if extended_size else {'large'}
            if not rows or any(not gaps.intersection(row.get('issues', ())) or not row.get('inventory')
                               or set(row['issues']).intersection(('timeout', 'budget', 'stopped', 'location_limit', 'project_config'))
                               for row in rows.values()):
                raise UserError('请先查完普通文本，并确认该位置有待补查的较大文本。')
            bases[key] = rows
        return bases

    def m_dup_references(self, ref_keys: list[str], resume_id: str = '', mode: str = 'once',
                         slice_limit: int | None = None, large_only: bool = False, extended_size: bool = False):
        """Read only selected scan IDs. One location and a batch share the same result and limits."""
        result = self.dups
        keys = ref_keys
        if mode not in ('once', 'continuous', 'extended'):
            raise UserError('请选择有效的补查方式。')
        continuous = mode != 'once'
        limit = 256 if continuous else 64
        slices = {'once': 1, 'continuous': REF_CONTINUOUS_SLICES, 'extended': REF_EXTENDED_SLICES}[mode]
        if slice_limit is not None:
            if type(slice_limit) is not int or not 1 <= slice_limit <= slices:
                raise UserError('补查轮数不在允许范围内。')
            slices = slice_limit
        if (not result or not isinstance(large_only, bool)
                or not isinstance(extended_size, bool) or (extended_size and not large_only)
                or not isinstance(keys, list) or not 1 <= len(keys) <= limit
                or not all(isinstance(k, str) and k for k in keys) or len(set(keys)) != len(keys)
                or not isinstance(resume_id, str)):
            raise UserError(f'请在本次结果中选择 1 至 {limit} 个不同的工程位置。')
        saved = self._reference_session
        if resume_id and (not saved or saved['token'] != resume_id or saved['keys'] != keys
                          or saved['large_only'] != large_only or saved['extended_size'] != extended_size):
            raise UserError('这次补查的进度已失效，请重新补查。')
        policy = self.policy()
        skip = checkup.system_skip(self.env, policy)
        targets, omitted, by_key, skipped = self._reference_targets(result, keys, policy, skip)
        if resume_id and (saved['targets'] != targets or saved['excluded'] != policy.excluded):
            raise UserError('可查范围已变化，请重新补查。')
        bases = self._large_reference_bases(targets, by_key, extended_size) if large_only else {}
        # Only carry IDs obtained from this scan's own allowed metadata. The host
        # supplies neither file paths nor Unity identifiers from the UI.
        inputs = targets
        if large_only:
            inputs = {key: [dict(f, unity_token=bases[key][f['path']].get('unity_token')) for f in files]
                      for key, files in targets.items()}
        scan = saved['scan'] if resume_id else ReferenceScan(
            inputs, large_only=large_only, extended_size=extended_size,
            memo=self.dup_index.references(self._cache_volumes(self.m_drives())))
        for key, count in omitted.items():
            if count:
                scan.locations[key].exclude(kind='protected_copy')
        session = {'keys': keys, 'excluded': policy.excluded, 'targets': targets, 'scan': scan, 'token': '',
                   'large_only': large_only, 'extended_size': extended_size}

        def run(job):
            self._reference_session = session
            before, steps, start_bytes = scan.searched, scan.visited, scan.bytes
            # A running job may be interrupted by Windows logoff. A marker
            # restores the search range, never a trusted list of files.
            self.dup_index.review_checkpoint(scan, result['stats'])

            def progress(p):
                # Location coverage spans resumes. Counters next to the timer describe this run alone.
                job.update(**dict(p, searched=p['searched'] - before, bytes=p['bytes'] - start_bytes,
                                  steps=p['steps'] - steps, batch=batch, batches=slices, large_only=large_only))

            deadline = time.monotonic() + REF_PASS_SECONDS * slices
            reason = 'round_limit'
            for batch in range(1, slices + 1):
                checkpoint = scan.visited
                seconds = min(REF_PASS_SECONDS, max(0, deadline - time.monotonic()))
                stats = scan.advance(cancel=job.cancel, progress=progress,
                                     skip=skip, follow_up=True, concurrent_reads=continuous,
                                     max_seconds=seconds, max_files=REF_MAX_FILES,
                                     max_bytes=REF_MAX_BYTES)
                if self.dups is not result or self._reference_session is not session or policy.excluded != self.policy().excluded:
                    raise UserError('结果或排除范围已更改，请重新核对。')
                if not scan.pending:
                    reason = 'finished' if targets else 'unavailable'
                elif scan.paused:
                    reason = 'paused'
                elif scan.visited == checkpoint:
                    reason = 'stalled'
                elif time.monotonic() >= deadline:
                    reason = 'time_limit'
                else:
                    continue
                break
            if scan.memo:
                scan.memo.save(finish=True)
            reports = {}
            for key, files in targets.items():
                loc = scan.locations[key]
                report = {'root': loc.root, **loc.coverage(), 'omitted': omitted[key], 'large_only': large_only,
                          'extended_size': extended_size,
                          'copies': {f['path']: scan.evidence(key, f['path']) for f in files}}
                if large_only:
                    report['copies'] = {p: combine_large_evidence(bases[key][p], evidence, report['finished'], extended_size)
                                        for p, evidence in report['copies'].items()}
                    report['complete'] = report['complete'] and all(c['complete'] for c in report['copies'].values())
                else:
                    # An empty value also retires stale evidence from an earlier pass.
                    self._reference_bases[key] = report['copies'] if report['finished'] and any(
                        {'large', 'oversized'}.intersection(c.get('issues', ())) for c in report['copies'].values()) else {}
                reports[key] = report
            if large_only:
                stats['completed'] = sum(r['complete'] for r in reports.values())
                stats['complete'] = stats['completed'] == len(targets)
            saved_count = self.dup_index.review_checkpoint(scan, result['stats'])
            if self.dup_backlog:
                self.dup_backlog.review_ids = ()
            if scan.pending:
                session['token'] = uuid.uuid4().hex
            else:
                self._reference_session = None
            return {**stats, 'complete': stats['complete'] and len(targets) == len(keys),
                    'stop_reason': reason, 'resume_id': session['token'], 'remaining': scan.unfinished,
                    'saved_locations': saved_count,
                    'slices': batch, 'added_files': scan.searched - before, 'added_bytes': scan.bytes - start_bytes,
                    'shared_files': max(0, sum(r['searched'] for r in reports.values()) - scan.searched),
                    'shared_bytes': max(0, sum(r['bytes'] for r in reports.values()) - scan.bytes),
                    'reports': reports, 'skipped': list(skipped), 'skipped_reasons': skipped}
        return self.jobs.start('dup_references', run, group='dups')

    def m_dup_result(self):
        if self.dups:
            policy = self.policy()
            for g in self.dups['groups']:
                for f in g['files']:
                    checkup.apply_copy_policy(f, self.dups.get('stats', {}), policy)
                    f['ai'] = self.dup_ai.get(f['path'])
        return self.dups

    def local_preview_drive(self, path):
        if self.sandbox is not None:
            return self.sandbox.local_preview_drive(path)
        drive = ntpath.splitdrive(path)[0]
        return (len(drive) == 2 and drive[1] == ':' and
                winapi.drive_type(drive + '\\') in (winapi.DRIVE_FIXED, winapi.DRIVE_REMOVABLE, winapi.DRIVE_RAMDISK))

    def m_dup_preview(self, scan_id: str, group_id: int, content_id: str, index: int,
                      detail: bool = False, warm: bool = False):
        from .preview import preview
        return preview(self, scan_id, group_id, content_id, index, detail, warm=warm)

    def m_dup_preview_clear(self):
        self.preview_cache.clear()
        return True

    def m_dup_default_roots(self):
        """The same places as 「我的文件」 and the check-up's default: the local fixed disks, the user's folders and
        the added locations -- shown without the ones another one already covers. System, program and app-data
        folders are skipped while searching (checkup.system_skip)."""
        settings, drives = self.settings.get(), self.m_drives()
        # the disks chosen for the check-up on 首页 (by default every local fixed disk)
        whole = [d['root'] for d in checkup.selected_drives(drives, settings.get('checkup', {}))]
        return checkup.space_roots(self.env, settings, drives, whole_drives=whole)

    @staticmethod
    def _cache_volumes(drives):
        return [d['root'] for d in drives if d.get('root') and d.get('fixed') is True
                and str(d.get('fstype', '')).upper() in ('NTFS', 'REFS')]

    def duplicate_pass(self, roots, minimum, cross_drives, drives):
        volumes = self._cache_volumes(drives)
        return self.dup_index.begin(roots, minimum, cross_drives, volumes) if volumes else None

    def m_dup_cache_info(self):
        return self.dup_index.info()

    def _clear_recovery_hints(self):
        if self.dup_backlog:
            self.dup_backlog.review_ids = ()
        if self.dups:
            self.dups['stats'].pop('recovered_reference_keys', None)

    def m_dup_cache_clear(self):
        self._clear_recovery_hints()
        self.preview_cache.clear()
        return self.dup_index.clear()

    def m_dup_cache_configure(self, remember: bool):
        if type(remember) is not bool:
            raise UserError('请选择是否在本机保存查重进度。')
        if not self.dup_index.allow_disk:
            raise UserError('请在自己的 Windows 账户下管理查重进度。')
        self.settings.update({'duplicates': {'remember_progress': remember}})
        if not remember:
            self._clear_recovery_hints()
        return self.dup_index.configure(remember)

    def m_dup_recover(self, ticket: str, fast_references: bool = False):
        """Resume from a reviewed local scope, never restore a trusted list of file paths."""
        info = self.dup_index.info()
        saved = info.get('resume')
        if type(fast_references) is not bool or not saved or not isinstance(ticket, str) or ticket != saved['id']:
            raise UserError('查重进度已失效。请核对范围后重新查找。')
        roots = saved['roots']
        volumes = self._cache_volumes(self.m_drives())
        if not all(any(paths.is_within(root, v) for v in volumes) for root in roots):
            raise UserError('上次的本机磁盘现不可用。请重新选择查找范围。')
        if not self.dup_index.matches(ticket, roots):
            raise UserError('原来的磁盘或文件夹已变化，无法继续上次的查重。请重新选择查找范围。')
        return self._start_dup_scan(roots, saved['min_size'], saved['cross_drives'], recovering=True,
                                    review_ids=self.dup_index.review_ids(ticket),
                                    split_managed=saved.get('split_managed', False), fast_references=fast_references)

    def m_dup_scan(self, roots: list, min_size_mb: float = 1, split_managed: bool | None = None,
                   fast_references: bool | None = None):
        prefs = self.settings.get()['checkup']
        if split_managed is None:
            split_managed = prefs.get('split_managed_duplicates', True) is True
        if fast_references is None:
            fast_references = prefs.get('fast_references') is True
        if type(split_managed) is not bool or type(fast_references) is not bool:
            raise UserError('请确认整盘查重方式。')
        return self._start_dup_scan(roots, int(float(min_size_mb) * 1024 * 1024), True,
                                    split_managed=split_managed, fast_references=fast_references)

    def _start_dup_scan(self, roots, minimum, cross_drives, recovering=False, review_ids=(),
                        split_managed=False, fast_references=False):
        if not isinstance(roots, list) or not roots:
            raise UserError('请至少选择一个存在的文件夹')
        if any(not isinstance(r, str) or not r or fsops.has_reparse_ancestor(r) or not os.path.isdir(r) for r in roots):
            raise UserError('有位置不存在、无法读取或经过链接。请核对查找范围后再试。')
        policy = self.policy()
        drives = self.m_drives()
        # your own folders inside the chosen places go first, as in the check-up: within the bounds they are
        # searched before the rest of a disk
        ordered = checkup.ordered_roots(self.env, self.settings.get(), roots)
        skip = checkup.system_skip(self.env, policy, ordered)
        ref_skip = checkup.system_skip(self.env, policy)
        containers = checkup.personal_roots(self.env, {}) + [d['root'] for d in drives] \
            + [self.env.get('USERPROFILE'), self.env.get('PUBLIC')]
        # a whole disk is searched with the check-up's bounds (reads, time); a chosen folder completely
        drive_keys = {paths.key(d['root']) for d in drives}
        bounds = checkup.DUP_BOUNDS if any(paths.key(r) in drive_keys or os.path.dirname(r.rstrip('\\/')) == r.rstrip('\\/')
                                           for r in roots) else {}

        def run(job):
            backlog = DuplicateBacklog(frozenset(paths.key(p) for p in policy.excluded))
            memo = self.duplicate_pass(ordered, minimum, cross_drives, drives)
            if memo and review_ids:
                memo.recovering_review = backlog.review_ids = review_ids
            result = find_duplicates(ordered, backlog=backlog, min_size=minimum, skip=skip, memo=memo,
                                     drive_roots=[d['root'] for d in drives], cross_drives=cross_drives,
                                     ref_skip=ref_skip, container_roots=containers, preview=LiveScan(job), **bounds,
                                     split_managed=split_managed, fast_references=fast_references,
                                     cancel=job.cancel, progress=lambda p: job.update(**p))
            if recovering:
                result['stats']['recovered_scope'] = True
            # Only restore previously displayed advice. A local-only search never starts an AI request.
            advice = {}
            for g in result['groups']:
                if any(f['path'] in self.dup_ai for f in g['files']):
                    advice.update(self.analyst.cached_duplicates(g))
                for f in g['files']:
                    checkup.apply_copy_policy(f, result['stats'], policy)
                    f['ai'] = advice.get(f['path'])
            if review_ids:
                self.dup_index.mark_recovered(result, review_ids)
            self._forget_dup_backlog()
            original = ((self.plan or {}).get('coverage') or {}).get('duplicates')
            if original:
                original['superseded'] = True
            self.dup_ai = advice
            self.dups = result
            self.dup_backlog = backlog if backlog.batches else None
            return result
        return self.jobs.start('dup_scan', run, group='dups')

    def m_dup_ai_review(self, group_ids: list, file_paths: list | None = None):
        """Ask the model which copy of these groups is safer to delete (paths and 盘序's findings only)."""
        if not self.dups:
            raise UserError('请先查找重复文件')
        wanted = {int(i) for i in group_ids or [] if isinstance(i, (int, str)) and str(i).isdigit()}
        allowed = None if file_paths is None else {p for p in file_paths if isinstance(p, str)}
        policy = self.policy()
        answers = self.dup_ai
        groups = [g for g in self.dups['groups'] if g['id'] in wanted and all(
            (allowed is None or f['path'] in allowed) and not f.get('account') and not self._other_account_file(f['path'])
            and not policy.reason(f['path']) for f in g['files'])]
        if not groups:
            raise UserError('没有可以发送的重复文件')
        s = self.settings.get()['ai']
        client = self._client()

        def run(job):
            result = self.analyst.review_duplicates(groups, client, s.get('anonymize_paths', True),
                                                    max_requests=request_limit(s.get('max_requests')), cancel=job.cancel,
                                                    progress=lambda p: job.update(**p))
            answers.update(result['copies'])
            for g in groups:
                for f in g['files']:
                    f['ai'] = answers.get(f['path'])
            if result['requests']:
                self.oplog.add('ai', f'AI 查看 {result["submitted"]} 组重复文件', details={
                    'usage': result['usage'], 'model': client.model, 'errors': result['errors'][:5]})
            return {'copies': result['copies'], 'usage': result['usage'], 'errors': result['errors'],
                    'unreviewed': result['unreviewed']}
        return self.jobs.start('dup_ai_review', run, group='ai')

    def m_dup_delete(self, paths_to_delete: list, scan_id: str):
        if not self.dups:
            raise UserError('请先查找重复文件')
        if not scan_id or scan_id != self.dups['stats'].get('scan_id'):
            raise UserError('查重结果已经更新，请重新核对要保留的文件')
        chosen = {paths.key(p) for p in paths_to_delete or [] if isinstance(p, str)}
        targets, groups = [], []
        for g in self.dups['groups']:
            members = [f for f in g['files'] if paths.key(f['path']) in chosen]
            if members:
                groups.append(g)
                targets.extend(f['path'] for f in members)
        if not targets or {paths.key(p) for p in targets} != chosen:
            raise UserError('所选副本已不在当前结果中，请重新查找')

        def preflight(job):
            for i, group in enumerate(groups, 1):
                job.update(current=f'核对副本和保留文件的内容（{i}/{len(groups)}）')
                if not verify_group(group['files'], group['size'], group.get('content_id'), job.cancel):
                    raise UserError('副本或保留文件已变化、缺失或无法读取。未移走任何文件，请重新查找。')

        return self._delete(targets, 'recycle', 'duplicates', before=preflight)

    # ------------------------------------------------------------------ startup & services
    def m_startup_list(self):
        return [{**item, 'ai': self.startup_ai.get(item['id'])} for item in self.startup.list()]

    def _sync_startup_item(self, item_id: str, enabled: bool, done_note: str = '已在「开机与服务」禁用'):
        for item in (self.plan or {}).get('items', []):
            if item.get('startup_id') == str(item_id):
                item.update(status='pending' if enabled else 'done',
                            result='' if enabled else done_note, selected=False)
        if self.plan:
            self.plan['summary'] = checkup.summarize(self.plan)

    def m_startup_set(self, item_id: str, enabled: bool):
        try:
            result = self.startup.set_enabled(str(item_id), bool(enabled))
            self._sync_startup_item(str(item_id), result['enabled'])
            return result
        except (ValueError, PermissionError) as exc:
            raise UserError(str(exc)) from None

    def m_services_list(self):
        return [{**s, 'ai': self.service_ai.get(s['name'])} for s in self.services.list()]

    def _sync_service_item(self, name: str, start_type: str):
        """The plan on 首页 shows a service changed on the tool page (or put back from 操作记录) as such."""
        for item in (self.plan or {}).get('items', []):
            if item.get('kind') == 'service' and item.get('service_name') == name and item['status'] in ('pending', 'done', 'failed', 'skipped'):
                off = start_type in ('manual', 'disabled')
                item.update(status='done' if off else 'pending', result='已在「开机与服务」修改' if off else '', selected=False)
        if self.plan:
            self.plan['summary'] = checkup.summarize(self.plan)

    def m_service_set(self, name: str, start_type: str, stop_now: bool = False):
        try:
            result = self.services.set_start_type(str(name), str(start_type), bool(stop_now))
        except (ValueError, PermissionError, RuntimeError) as exc:
            raise UserError(str(exc)) from None
        self._sync_service_item(result['name'], result['start_type'])
        return result

    def m_ai_explain(self, kind: str, use_cache: bool = True):
        if kind == 'startup':
            items = self.startup_items_for_ai(self.startup.list())
        elif kind == 'services':
            items = self.services_for_ai(self.services.list())
        elif kind == 'apps':
            running = itemfacts.running_programs()
            registry = ((self.app_residues or {}).get('registry') if self.app_residues is not None
                        else self.apps.registry_issues([d['root'] for d in self.m_drives() if d.get('fixed')]))
            items = [self._app_for_ai(a, running, registry=registry) for a in self.apps.list()]
        else:
            raise UserError('未知类型')
        s = self.settings.get()
        prefix = 'item:' if kind == 'apps' else 'item2:'  # as Analyst.explain_items keys them
        needs_model = any(self.cache.get(prefix + i['key']) is None for i in items) or not use_cache
        client = self._client() if needs_model else _NoCallClient()

        def run(job):
            job.update(count=len(items))
            result = self.analyst.explain_items(items, client, s['ai'].get('anonymize_paths', True), use_cache,
                                                 cancel=job.cancel, max_requests=request_limit(s['ai'].get('max_requests')))
            by_id = {i['id']: result['items'].get(i['key']) for i in items}
            # kept like the check-up's answers, so the page shows them again after switching away
            shared = {'startup': self.startup_ai, 'apps': self.app_ai, 'services': self.service_ai}[kind]
            shared.update({k: v for k, v in by_id.items() if v})
            return {'items': {k: v for k, v in by_id.items() if v}, 'usage': result['usage'],
                    'errors': result['errors']}
        return self.jobs.start('ai_explain', run, group='ai')

    # ------------------------------------------------------------------ installed programs
    def m_app_residues_result(self):
        return self.app_residues

    def m_app_residues_scan(self):
        """An independent tool scan; home disk/AI switches do not control this operation."""
        def run(job):
            policy = self.policy()
            roots = [self.env[k] for k in ('LOCALAPPDATA', 'APPDATA', 'LOCALLOW', 'ProgramData')
                     if self.env.get(k) and os.path.isdir(self.env[k])]
            roots += [a['location'] for a in self.apps.removed_apps() if a['location'] and os.path.isdir(a['location'])]
            roots = [r for r in dict.fromkeys(roots) if not any(paths.key(r) != paths.key(p) and paths.is_within(r, p) for p in roots)]
            scan = SpaceScan(roots, skip=checkup.space_skip(self.env, policy, self.app_dirs))
            scan.run(cancel=job.cancel, progress=lambda p: job.update(**p), preview=LiveScan(job))
            builder = checkup.PlanBuilder(policy, self.knowledge, threshold=self.settings.get()['checkup']['auto_threshold'])
            builder.reserve_rule_locations(self.env)
            stats = builder.add_removed_apps(self.apps, scan)
            stats.update(builder.add_heuristics(scan, self.analyst, self.env, set()))
            registry = self.apps.registry_issues([d['root'] for d in self.m_drives() if d.get('fixed')])
            self.app_residues = checkup.residue_result(builder, scan, stats, registry)
            return self.app_residues
        return self.jobs.start('app_residues_scan', run, group='apps')

    def m_apps_list(self, fresh: bool = False):
        apps = self.apps.list(fresh=bool(fresh))
        if fresh:
            self._sync_uninstalled({a['id'] for a in apps})
        return {'apps': apps, 'admin': self.admin, 'usage_known': any(a['usage_known'] for a in apps),
                'ai': {k: v for k, v in self.app_ai.items() if v}}

    def _sync_uninstalled(self, installed: set[str], checked: set[str] | None = None):
        """A program the plan on 首页 suggests uninstalling is gone (its uninstaller finished): say so there."""
        for item in (self.plan or {}).get('items', []):
            if item.get('kind') == 'app' and item['status'] == 'pending' and item['app_id'] not in installed \
                    and (checked is None or item['app_id'] in checked):
                item.update(status='done', result='已卸载', selected=False)

    def m_app_measure(self, app_id: str):
        try:
            return self.apps.measure(str(app_id))
        except ValueError as exc:
            raise UserError(str(exc)) from None

    def m_app_icons(self, ids: list):
        """{app id: PNG data URL} for the given programs; programs without a usable icon are left out."""
        wanted = {str(i) for i in ids or []}
        out = {}
        for a in self.apps.list():
            if a['id'] in wanted and a.get('icon'):
                url = self._icon(a['icon'], a.get('icon_index', 0))
                if url:
                    out[a['id']] = url
        return out

    def m_file_icons(self, files: list):
        """{path: PNG data URL} for executables (startup items, services)."""
        out = {}
        for p in (files or [])[:300]:
            if isinstance(p, str) and p.lower().endswith(('.exe', '.dll', '.ico', '.lnk')):
                url = self._icon(p)
                if url:
                    out[p] = url
        return out

    def m_type_icons(self, kinds: list):
        """{'.pdf' | 'folder': PNG data URL}: the icon Explorer shows for a file type, for file lists."""
        out = {}
        for k in (kinds or [])[:200]:
            k = str(k).lower()
            url = self._type_icon(k)
            if url:
                out[k] = url
        return out

    def m_apps_measure_all(self):
        """Measure every program folder that has no size yet (background job)."""
        def run(job):
            todo = [a for a in self.apps.list() if a['location_exists'] and a['size_source'] != 'measured' and not a['size']]
            out = {}
            preview = LiveScan(job)
            for i, a in enumerate(todo):
                fsops.check_cancel(job.cancel)
                job.update(done=i, total=len(todo), current=a['name'])
                try:
                    out[a['id']] = self.apps.measure(a['id'])['size']
                    preview.app(a['name'], out[a['id']])
                except (ValueError, OSError):
                    continue
            return out
        return self.jobs.start('apps_measure', run, group='apps')

    def m_app_uninstall(self, app_id: str):
        try:
            result = self.apps.uninstall(str(app_id))
        except (ValueError, FileNotFoundError, OSError) as exc:
            raise UserError(str(exc)) from None
        self._app_index = None
        return result

    def m_app_installed(self, app_ids: list):
        """{app id: still registered?} -- polled while an uninstaller runs."""
        out = {str(i): self.apps.installed(str(i)) for i in (app_ids or [])[:20]}
        self._sync_uninstalled({i for i, still in out.items() if still}, set(out))
        return out

    def m_app_leftovers(self, app_id: str):
        """Folders an uninstalled program left behind (a background job: sizes take a moment)."""
        def run(job):
            policy = self.policy()
            skip = checkup.space_skip(self.env, policy, self.app_dirs)
            marks = {}

            def inspect_folder(path):
                if blocked := policy.reason(path):
                    return {'blocked': blocked}
                try:
                    result = folder_review.inspect(path, cancel=job.cancel, skip=skip)
                except folder_review.Unverified as exc:
                    return {'blocked': str(exc)}
                marks[paths.key(path)] = result.mark
                return {'blocked': None, 'size': result.size, 'files': result.files, 'logical_size': result.logical_size}

            try:
                rows = self.apps.leftovers(str(app_id), inspect_folder=inspect_folder)
            except ValueError as exc:
                raise UserError(str(exc)) from None
            self._leftover_marks = marks
            return rows
        return self.jobs.start('app_leftovers', run, group='apps')

    def _app_for_ai(self, a: dict, running: set[str] | None = None, registry: list[dict] | None = None) -> dict:
        """``registry``: the registrations that look broken (default: the last check's)."""
        extra = {'version': a['version'], 'category': APP_KINDS.get(a['kind'], '应用')}
        if a['size']:
            extra['size'] = fmt_size(a['size'])
        if a['installed']:
            extra['installed'] = fmt_date(a['installed'])
        issues = registry if registry is not None else (self.app_residues or {}).get('registry', [])
        issue = next((r for r in issues if r['id'] == a['id']), None)
        if issue:
            extra['registration_check'] = issue['why'] + issue['advice']
        if a['usage_known']:
            extra['last_run'] = fmt_date(a['last_used']) if a['last_used'] else '没有运行记录'
        # without administrator rights there is no run history: a program open right now is still plainly in use
        own_loc = a.get('own_location')
        if running and own_loc and a.get('location_exists'):
            base = os.path.normcase(os.path.normpath(own_loc)) + os.sep
            if any(p.startswith(base) for p in running):
                extra['open_now'] = '现在正开着'
        key = ('app:' + a['name'] + '|' + a['version']
               + ('|missing-registration' if issue else '')
               + ('|u1' if a.get('usage_known') else ''))
        return {'key': key, 'id': a['id'], 'kind': 'app', 'name': a['name'],
                'publisher': a['publisher'], 'command': '', 'extra': extra}

    # ------------------------------------------------------------------ 我的文件
    def _other_accounts(self, wanted) -> list[str]:
        """Other accounts' folders, for an administrator who asked to look through them (never otherwise)."""
        return checkup.other_account_roots(self.env) if wanted and self.admin else []

    def m_insights_roots(self):
        settings = self.settings.get()
        accounts = self._other_accounts(settings.get('insights', {}).get('other_accounts'))
        return checkup.insights_roots(self.env, settings, self.m_drives(), accounts=accounts)

    def m_other_accounts(self):
        """What the 「其他账户」 switch would cover: the account names, and whether this run may read them."""
        return {'admin': self.admin,
                'accounts': [os.path.basename(p.rstrip('\\/')) for p in checkup.other_account_roots(self.env)]}

    def m_insights_scan(self, roots: list | None = None):
        settings = self.settings.get()
        drives = self.m_drives()
        # the whole-PC scan may include other accounts; a folder the user picked is looked through as it is
        accounts = self._other_accounts(settings.get('insights', {}).get('other_accounts'))
        if roots is not None:
            accounts = [a for a in accounts if any(isinstance(r, str) and (paths.is_within(r, a) or paths.is_within(a, r))
                                                   for r in roots)]
        chosen = roots if roots is not None else checkup.insights_roots(self.env, settings, drives, accounts=accounts)
        roots = [r for r in chosen if isinstance(r, str) and os.path.isdir(r)]
        if not roots:
            raise UserError('请至少选择一个存在的文件夹')
        policy = self.policy()

        def run(job):
            ins = insights.Insights(self.env, settings, apps=self.apps).collect(
                roots, skip=checkup.system_skip(self.env, policy, roots, accounts), cancel=job.cancel,
                container_roots=checkup.personal_roots(self.env, {}) + [d['root'] for d in drives]
                                + checkup.account_containers(accounts),
                accounts=accounts, progress=lambda p: job.update(**p), preview=LiveScan(job))
            self.insights = {'findings': ins.findings(), 'stats': ins.stats, 'roots': ins.roots, 'time': time.time()}
            self.file_ai = {}
            return self.m_insights_result()
        return self.jobs.start('insights_scan', run, group='insights')

    def m_insights_result(self):
        if not self.insights:
            return None
        policy = self.policy()
        findings = []
        for f in self.insights['findings']:
            files = [{**x, 'ai': self.file_ai.get(x['path']), 'blocked': policy.reason(x['path']),
                      'score': insights.with_ai(x.get('score', 0), self.file_ai.get(x['path']),
                                                bool(insights.content_question(f['kind'], x)))} for x in f['files']]
            findings.append({**f, 'files': files})
        return {**self.insights, 'findings': findings}

    def m_insights_delete(self, finding_id: str, paths_to_delete: list):
        if not self.insights:
            raise UserError('请先整理一次「我的文件」')
        finding = next((f for f in self.insights['findings'] if f['id'] == finding_id), None)
        if finding is None:
            raise UserError('这组结果已失效，请重新整理')
        known = {paths.key(x['path']): x['path'] for x in finding['files']}
        chosen = [known[paths.key(p)] for p in paths_to_delete or [] if isinstance(p, str) and paths.key(p) in known]
        if not chosen:
            raise UserError('没有选择任何文件')
        # every version of a document is the user's call too (the page warns); personal files only ever go to
        # the Recycle Bin
        marks = ({x['path']: x.get('folder_mark') for x in finding['files']}
                 if finding['kind'] == 'empty_folders' else None)
        return self._delete(chosen, 'recycle', 'insights', empty_marks=marks)

    def m_ai_review_preview(self, finding_ids: list, file_paths: list | None = None):
        """What would be sent: the confirmation dialog lists it, content files separately."""
        files = self.files_for_ai(finding_ids, include_content=False, file_paths=file_paths)
        readable = [f for f in files if not f.get('manual_reason') and os.path.splitext(f['path'])[1].lower() in
                    insights.TEXT_EXTS | set(insights.OFFICE)]
        s = self.settings.get()['ai']
        return {'files': [{'path': f['path'], 'name': f['name'], 'size': f['size']} for f in files],
                'content_files': [{'path': f['path'], 'name': f['name']} for f in readable],
                'content_allowed': bool(s.get('send_file_content')), 'anonymize': bool(s.get('anonymize_paths', True))}

    def m_ai_review_files(self, finding_ids: list, include_content: bool = False, file_paths: list | None = None):
        s = self.settings.get()
        if include_content and not s['ai'].get('send_file_content'):
            raise UserError('设置中没有允许读取文档内容')
        answers = self.file_ai
        files = self.files_for_ai(finding_ids, include_content=False, file_paths=file_paths)
        if not files:
            raise UserError('没有可以发送的文件')
        client = self._client()

        def run(job):
            if include_content:
                for f in files:
                    fsops.check_cancel(job.cancel)
                    if f.get('manual_reason'):
                        continue
                    excerpt = insights.content_excerpt(f['path'], 800)
                    if excerpt:
                        f['excerpt'] = excerpt
            result = self.analyst.review_files(files, client, s['ai'].get('anonymize_paths', True),
                                               max_requests=request_limit(s['ai'].get('max_requests')), cancel=job.cancel,
                                               progress=lambda p: job.update(**p))
            answers.update(result['files'])
            if result['requests']:
                submitted = set(result['sent'])
                content = [f['path'] for f in files if f.get('excerpt') and f['path'] in submitted]
                self.oplog.add('ai', f'AI 复核 {len(submitted)} 个文件' + (f'（含 {len(content)} 个文档的开头内容）' if content else ''),
                               details={'usage': result['usage'], 'model': client.model, 'errors': result['errors'][:5],
                                        'content_files': content})
            return {'files': result['files'], 'usage': result['usage'], 'errors': result['errors']}
        return self.jobs.start('ai_review', run, group='ai')

    # ------------------------------------------------------------------ 一键体检 and the plan
    def m_checkup(self, options: dict | None = None):
        if any(j['kind'] in ('junk_clean', 'delete', 'plan_execute') for j in self.jobs.running()):
            raise UserError('清理正在进行，完成后再体检')

        def run(job):
            # Completed stages can be browsed. Until a new plan commits, keep the matching
            # execution scopes, coverage, and advice together if a run is cancelled or fails.
            fields = ('plan', 'junk_rows', 'scan', 'insights', 'dups', 'dup_backlog', 'app_residues',
                      'ai_results', 'file_ai', 'large_ai', 'dup_ai', 'startup_ai', 'app_ai', 'service_ai')
            previous = {key: getattr(self, key) for key in fields}
            old_rules = self.junk.snapshot()
            try:
                plan = checkup.run(self, job, options if isinstance(options, dict) else {})
                if self.scan and self.scan is not previous['scan']:
                    packet = getattr(self.scan, 'history_packet', None)
                    self.scan.history_packet = None
                    if packet is not None and not job.cancel.is_set():
                        self.space_history.commit(self.scan, packet)
                return plan
            finally:
                if self.plan is previous['plan']:
                    for key, value in previous.items():
                        setattr(self, key, value)
                    self.junk.restore(old_rules)
                if self.dups is not previous['dups']:
                    self._reference_session = None
                    self._reference_bases.clear()
        return self.jobs.start('checkup', run, group='checkup')

    def m_plan(self):
        if self.plan is None:
            return None
        self.plan['summary'] = checkup.summarize(self.plan)
        return self.plan

    def m_plan_dup_choose(self, item_id: str, remove: list):
        """The user picks which copies of a duplicates item go to the Recycle Bin (all of them too: the item then
        says so and scores low); the item is scored again by the same rules and returned."""
        plan = self._require_plan()
        item = next((i for i in plan['items'] if i['id'] == item_id and i.get('kind') == 'dup'), None)
        if item is None or item['status'] != 'pending':
            raise UserError('这一项已经不在清理方案里了，请重新体检')
        wanted = {paths.key(p) for p in remove or [] if isinstance(p, str)}
        copies = item['dup_files']
        keep = {f['path'] for f in copies if paths.key(f['path']) not in wanted}
        if len(keep) == len(copies):
            raise UserError('至少选一份要移到回收站的副本')
        item.update(checkup.dup_choice(item['dup_size'], copies, keep), chosen=True)
        policy = self.policy()
        reasons = [policy.reason(p) for p in item['paths'] if policy.reason(p)]
        cautions = [policy.caution(p) for p in item['paths'] if policy.caution(p)]
        item['blocked'] = reasons[0] if reasons else None
        item['caution'] = cautions[0] if cautions else None
        if item['blocked']:
            item['selected'] = False
        threshold = plan.get('threshold', checkup.DEFAULT_THRESHOLD)
        item['basis'] = item['basis'] + checkup.decision_note(item, threshold)
        plan['summary'] = checkup.summarize(plan)
        return item

    def m_plan_preview(self, item_ids: list):
        """Totals for the confirmation dialog, split by what will happen."""
        plan = self._require_plan()
        wanted = {str(i) for i in item_ids or []}
        out = {'delete': {'count': 0, 'size': 0, 'titles': []}, 'recycle': {'count': 0, 'size': 0, 'titles': []},
               'disable': {'count': 0, 'titles': []}, 'service': {'count': 0, 'titles': []}, 'skipped': [], 'all_copies': []}
        for item in plan['items']:
            if item['id'] not in wanted:
                continue
            if item['blocked'] or item['status'] != 'pending' or item['action'] in ('none', 'uninstall'):
                reason = item['blocked'] or ('要单独运行它自己的卸载程序' if item['action'] == 'uninstall' else '不需要操作')
                out['skipped'].append({'title': item['title'], 'reason': reason})
                continue
            if item.get('kind') == 'dup' and not item.get('keep'):
                out['all_copies'].append(item['title'])  # every copy chosen: the dialog says so
            slot = out[item['action']]
            slot['count'] += 1
            slot['titles'].append(item['title'])
            if 'size' in slot:
                slot['size'] += item['size'] or 0
        return out

    def m_plan_execute(self, item_ids: list):
        plan = self._require_plan()
        if not isinstance(item_ids, list) or not item_ids:
            raise UserError('请选择要执行的项目')
        def run(job):
            try:
                report = checkup.execute(self, plan, [str(i) for i in item_ids], job)
                if any(report.get(k, {}).get('count') for k in ('deleted', 'recycled', 'permanent', 'unconfirmed')):
                    self.space_history.invalidate()
                return report
            except ValueError as exc:
                raise UserError(str(exc)) from None
            finally:
                if self.scan is not None and self.scan.complete:
                    self.scan.top_files = [f for f in self.scan.top_files if os.path.lexists(fsops.long_path(f['path']))]
        return self.jobs.start('plan_execute', run, group='modify')

    def _require_plan(self) -> dict:
        if self.plan is None:
            raise UserError('请先做一次体检')
        return self.plan

    # ------------------------------------------------------------------ 问 AI
    def m_ai_ask(self, messages: list, target: dict | None = None, page: str = '', include_content: bool = False,
                 connection_signature: str = ''):
        if not isinstance(messages, list) or not messages:
            raise UserError('请输入问题')
        client = self._client('advise')
        if connection_signature and connection_signature != getattr(client, 'cache_scope', ''):
            raise UserError('模型连接已更改，请重新确认提问对象和内容。')
        context = self._ask_context(target if isinstance(target, dict) else {'type': 'global'}, str(page or ''),
                                    include_content is True)

        def run(job):
            try:
                about = context.get('about', {})
                res = self.analyst.ask(client, context, messages, use_cache='excerpt' not in about)
                return {**res, 'model': res.get('model') or client.model}
            except (ai_client.AIError, ValueError) as exc:
                raise UserError(str(exc)) from None
        return self.jobs.start('ai_ask', run)

    def _anon(self, path: str) -> str:
        return paths.anonymize(path, self.env) if self.settings.get()['ai'].get('anonymize_paths', True) else path

    def _path_context(self, path: str) -> dict:
        if self._other_account_file(path):
            raise UserError('这是其他账户的文件，盘序不会把它的名字或内容发给 AI')
        if self.sandbox is not None and not paths.is_within(path, self.sandbox.root):
            raise UserError('演练环境不会读取电脑上的真实文件')
        policy = self.policy()
        if policy.is_excluded(path):
            raise UserError('这个位置已排除，不会将它发给 AI')
        ctx = {'path': self._anon(path)}
        node = self.scan.find(path) if self.scan is not None and self.scan.complete else None
        if node is not None:
            ctx.update(type='文件夹', size=fmt_size(node.size), logical_size=fmt_size(node.logical_size),
                       size_basis='本机磁盘占用', files=node.files, modified=fmt_date(node.mtime),
                       largest_subfolders=[[c.name, fmt_size(c.size)] for c in (node.children or ())[:8]
                                           if not policy.is_excluded(self.scan.path_of(c))])
            hints = self.analyst.hints(node)
            if hints:
                ctx['hints'] = hints
            if node.id in self.ai_results:
                r = self.ai_results[node.id]
                ctx['earlier_ai_verdict'] = {'verdict': r['verdict_label'], 'reason': r['reason']}
        elif os.path.isfile(path):
            st = os.lstat(fsops.long_path(path))
            ctx.update(type=paths.category_label(paths.category_of(path)), size=fmt_size(fsops.file_size(path, st)),
                       logical_size=fmt_size(st.st_size), size_basis='本机磁盘占用',
                       modified=fmt_date(st.st_mtime))
        elif os.path.isdir(path):
            ctx['type'] = '文件夹'
        note = self.knowledge.annotate(path)
        if note:
            ctx['panxu_knows'] = {'label': note['label'], 'advice': note['advice']}
        reason, caution = policy.reason(path), policy.caution(path)
        if reason:
            ctx['protected'] = reason
        elif caution:
            ctx['caution'] = caution
        app = self.analyst.installed_app(path)
        if app is not None:
            ctx['installed_app'] = app or '未找到对应的已安装程序'
        residue = next((item for item in (self.app_residues or {}).get('items', [])
                        if any(paths.key(p) == paths.key(path) for p in item['paths'])), None)
        if residue:
            ctx['residue_evidence'] = residue['basis']
            ctx['residue_caution'] = residue['effect']
        return ctx

    def _ask_context(self, target: dict, page: str, include_content: bool) -> dict:
        kind = target.get('type')
        if kind == 'performance':
            return {'about': self.resources.facts(target.get('token'))}
        if kind == 'process':
            return {'about': self.resources.facts(target.get('token'), '进程快照')}
        ctx: dict = {'current_page': page} if page else {}
        if kind == 'path' and isinstance(target.get('path'), str):
            ctx['about'] = self._path_context(target['path'])
        elif kind == 'rule' and target.get('id') in RULES_BY_ID:
            rule = RULES_BY_ID[target['id']]
            ctx['about'] = {'type': '垃圾清理规则', 'name': rule.name, 'description': rule.description,
                            'note': rule.note, 'needs_admin': rule.admin}
            row = next((r for r in self.junk_rows or [] if r['id'] == rule.id), None)
            if row and row.get('size') is not None:
                ctx['about']['found'] = fmt_size(row['size'])
        elif kind == 'startup':
            item = next((i for i in self.startup.list() if i['id'] == target.get('id')), None)
            if item is None:
                raise UserError('启动项已不存在，请刷新列表')
            ctx['about'] = {'type': '开机启动项', 'name': item['display_name'], 'command': self._anon_text(item['command']),
                            'publisher': item['publisher'], 'enabled': item['enabled'],
                            'facts': [self._anon_text(f) for f in itemfacts.startup_facts(item, itemfacts.running_programs())]}
        elif kind == 'service':
            svc = next((s for s in self.services.list() if s['name'] == target.get('id')), None)
            if svc is None:
                raise UserError('服务不存在，请刷新列表')
            ctx['about'] = {'type': '系统服务', 'name': svc['display_name'], 'service_name': svc['name'],
                            'description': svc['description'][:300], 'start_type': svc['start_label'],
                            'status': svc['status_label'], 'publisher': svc['publisher'],
                            'program': self._anon_text(svc['binpath']), 'microsoft': svc['kind'] != 'third_party',
                            'facts': [self._anon_text(f) for f in itemfacts.service_facts(svc, itemfacts.running_programs())[0]]}
        elif kind == 'app':
            app = self.apps.get(str(target.get('id')))
            if app is None:
                raise UserError('程序已不存在，请刷新列表')
            ctx['about'] = {'type': '已安装的程序', 'name': app['name'], 'publisher': app['publisher'],
                            **self._app_for_ai(app, itemfacts.running_programs())['extra']}
        elif kind == 'file' and isinstance(target.get('path'), str):
            ctx['about'] = self._file_context(target['path'], include_content)
        elif kind == 'plan_item':
            item = next((i for i in (self.plan or {}).get('items', []) if i['id'] == target.get('id')), None)
            if item is None:
                raise UserError('清理方案已更新，请重新打开')
            if item.get('account'):
                raise UserError('这是其他账户的文件，盘序不会把它的名字或内容发给 AI')
            policy = self.policy()
            if any(policy.is_excluded(p) for p in item['paths']):
                raise UserError('这个项目包含已排除的位置，不会将它发给 AI')
            ctx['about'] = {'type': '清理方案中的一项', 'title': item['title'], 'group': checkup.GROUPS[item['group']],
                            'action': checkup.ACTIONS[item['action']], 'source': checkup.SOURCES[item['source']],
                            'size': fmt_size(item['size'] or 0), 'what': item['what'], 'why': self._anon_text(item['why']),
                            'advice': item.get('advice', ''), 'effect': item['effect'],
                            'basis': [self._anon_text(b) for b in item.get('basis', [])[:8]],
                            'paths': [self._anon(p) for p in item['paths'][:5]]}
            if item.get('blocked'):
                ctx['about']['protected'] = item['blocked']
            if len(item['paths']) == 1:
                detail = (self._file_context(item['paths'][0], False) if item.get('personal')
                          else self._path_context(item['paths'][0]))
                if item.get('source') == 'insight':
                    # Local why/basis can name a keeper outside the question's scope.
                    evidence = detail.get('found_as', {})
                    ctx['about'].update(why=evidence.get('note', ''), basis=[evidence.get('group', item.get('category', ''))])
                ctx['about']['detail'] = detail
            elif item.get('kind') in ('service', 'app'):
                # the same facts as asking about it on its own page (whether it runs, which program it belongs to)
                target = {'type': item['kind'], 'id': item.get('service_name') or item.get('app_id')}
                try:
                    ctx['about']['detail'] = self._ask_context(target, '', False)['about']
                except UserError:
                    pass  # gone meanwhile: the plan item's own words are still there
        else:
            ctx['about'] = {'type': '整台电脑'}
            ctx.update(self._global_context())
        return ctx

    def _anon_text(self, text: str) -> str:
        from .analyst import anonymize_text
        return anonymize_text(text, self.env) if self.settings.get()['ai'].get('anonymize_paths', True) else text

    def _other_account_file(self, path: str) -> bool:
        return any(paths.is_within(path, a) for a in checkup.other_account_roots(self.env))

    def _file_context(self, path: str, include_content: bool) -> dict:
        if self._other_account_file(path):
            raise UserError('这是其他账户的文件，盘序不会把它的名字或内容发给 AI')
        if self.sandbox is not None and not paths.is_within(path, self.sandbox.root):
            raise UserError('演练环境不会读取电脑上的真实文件')
        policy = self.policy()
        if policy.is_excluded(path):
            raise UserError('这个文件已排除，不会将它发给 AI')
        ctx = {'path': self._anon(path), 'type': paths.category_label(paths.category_of(path))}
        # Only the selected copy's local flags. Never disclose its siblings or the sources mentioning it.
        copy = next((f for group in (self.dups or {}).get('groups', []) for f in group['files']
                     if f['path'] == path), None)
        if copy:
            refs = copy.get('refs') or {}
            ctx['duplicate'] = {'place': copy.get('place'), 'requires_review': bool(copy.get('manual_reason')),
                                'references': {k: refs[k] for k in ('complete', 'count', 'searched') if k in refs}}
        try:
            st = os.lstat(fsops.long_path(path))
            ctx.update(size=fmt_size(fsops.file_size(path, st)), logical_size=fmt_size(st.st_size),
                       size_basis='本机磁盘占用', modified=fmt_date(st.st_mtime))
        except OSError:
            ctx['missing'] = True
        for f in (self.insights or {}).get('findings', []):
            hit = next((x for x in f['files'] if paths.key(x['path']) == paths.key(path)), None)
            if hit:
                ctx['found_as'] = {'group': f['kind_label'], 'note': insights.review_note(f['kind'], hit)}
                break
        earlier = (self.file_ai if 'found_as' in ctx else self.large_ai).get(path)
        if earlier:
            # A previous batch's free text can mention files outside this question.
            ctx['earlier_ai_verdict'] = {'verdict': earlier['verdict_label']}
        if include_content:
            if not self.settings.get()['ai'].get('send_file_content'):
                raise UserError('设置中没有允许读取文档内容')
            if policy.reason(path) or insights.file_caution(path):
                raise UserError('这个文件受保护或需要特别留意，请取消读取文档内容后再提问')
            excerpt = insights.content_excerpt(path, 800)
            if excerpt:
                ctx['excerpt'] = excerpt
        return ctx

    def _global_context(self) -> dict:
        policy = self.policy()
        out: dict = {'drives': [{'drive': d.get('letter') or d['root'], 'label': d['label'], 'total': fmt_size(d['total']),
                                 'free': fmt_size(d['free']), 'system': d['system']} for d in self.m_drives()]}
        if self.junk_rows:
            rows = sorted((r for r in self.junk_rows if r.get('size')), key=lambda r: -r['size'])[:10]
            out['junk_found'] = [[RULES_BY_ID[r['id']].name, fmt_size(r['size'])] for r in rows]
        if self.scan is not None and self.scan.complete:
            nodes = []
            for child in self.scan.root.children or ():
                nodes.append(child)
                nodes.extend((child.children or ())[:5])
            nodes.sort(key=lambda n: -n.size)
            out['largest_folders'] = [[self._anon(self.scan.path_of(n)), fmt_size(n.size)] for n in nodes[:10]
                                      if not policy.is_excluded(self.scan.path_of(n))]
        if self.plan:
            out['cleanup_plan'] = [[self._anon_text(i['title']), checkup.GROUPS[i['group']], fmt_size(i['size'] or 0)]
                                   for i in self.plan['items'][:15]
                                   if not i.get('account') and not any(policy.is_excluded(p) for p in i['paths'])]
        return out

    # ------------------------------------------------------------------ 演练环境
    def _require_sandbox(self):
        if self.sandbox is None:
            raise UserError('现在不是演练环境')
        return self.sandbox

    def m_sandbox_recycle_list(self):
        sb = self._require_sandbox()
        return [{'id': r['id'], 'original': r['original'], 'name': os.path.basename(r['original']),
                 'size': r['size'], 'time': r['time']} for r in sb.recycle_items()]

    def m_sandbox_restore(self, item_id: str):
        sb = self._require_sandbox()
        try:
            return sb.restore(str(item_id))
        except (FileNotFoundError, FileExistsError, OSError) as exc:
            raise UserError(str(exc)) from None

    def m_sandbox_reset(self):
        sb = self._require_sandbox()
        if self.jobs.running():
            raise UserError('还有任务在进行，完成后再重建')
        try:
            sb.reset()
        except (RuntimeError, OSError) as exc:
            raise UserError(f'重建失败：{exc}') from None
        self._forget_dup_backlog()
        self.dup_index.clear()
        self.m_space_history_clear()
        self._folder_approvals.clear()
        self._leftover_marks.clear()
        self.scan, self.ai_results, self.dups, self.junk_rows = None, {}, None, None
        self.large_ai = {}
        self.startup_ai, self.app_ai, self.service_ai = {}, {}, {}
        self.app_residues = None
        self.insights, self.file_ai, self.dup_ai, self.plan, self._app_index = None, {}, {}, None, None
        self.apps._cache = None
        self.apps._measured.clear()
        self.apps._removed.clear()
        self.junk.last_scan.clear()
        return self._sandbox_info()

    # ------------------------------------------------------------------ history
    def m_history(self, limit: int = 200):
        return self.oplog.entries(int(limit))

    def m_recovery(self, entry_id: str):
        """Inspect one logged batch. No filesystem path is accepted from the client."""
        entry = self.oplog.get(str(entry_id))
        if not entry or entry.get('kind') != 'recycle':
            raise UserError('这条回收站记录已找不到，请刷新操作记录')
        if entry.get('state') == 'running':
            raise UserError('这次处理还在进行，请完成后再核对')
        if not self._bin_review:
            raise UserError('请在执行清理的原账户下核对回收站')
        return recovery.inspect_batch(entry, self.sandbox)

    def m_revert(self, entry_id: str):
        entry = self.oplog.get(str(entry_id))
        if not entry or 'revert' not in entry:
            raise UserError('这条记录不能撤销')
        if entry.get('followup', {}).get('reverted'):
            raise UserError('这条记录已经撤销过了')
        if entry.get('undo_blocked'):
            raise UserError(entry['undo_blocked'])
        revert = entry['revert']
        expected = (entry.get('items') or [{}])[0]
        if not isinstance(expected, dict) or not isinstance(revert, dict):
            raise UserError('记录不完整，未更改设置')
        try:
            if revert['action'] == 'startup':
                self.startup.set_enabled(revert['id'], revert['enabled'], log=False, expected=expected)
                self._sync_startup_item(revert['id'], revert['enabled'])
            elif revert['action'] == 'service':
                self.services.set_start_type(revert['name'], revert['start_type'], log=False, expected=expected)
                self._sync_service_item(revert['name'], revert['start_type'])
            elif revert['action'] == 'hibernate':
                if expected.get('path') != self._hiberfil() or self._has_hiberfil() == bool(revert['enabled']):
                    raise UserError('休眠状态或系统盘已变化，未覆盖当前设置')
                self._set_hibernate(bool(revert['enabled']))
                self._sync_hibernate_item(bool(revert['enabled']))
            else:
                raise UserError('这条记录不能撤销')
        except (ValueError, PermissionError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise UserError(str(exc)) from None
        self.oplog.mark(entry['id'], reverted=True, reverted_at=time.time())
        return True

    # ------------------------------------------------------------------ settings
    def _refresh_item_exclusions(self, items: list[dict], policy, threshold: int) -> bool:
        changed = False
        for item in items:
            if item.get('kind') == 'rule' or item.get('action') == 'none' or not item.get('paths'):
                continue
            reasons = [policy.reason(p) for p in item['paths'] if policy.reason(p)]
            cautions = [policy.caution(p) for p in item['paths'] if policy.caution(p)]
            new_blocked = reasons[0] if reasons else None
            item['caution'] = cautions[0] if cautions else None
            if new_blocked != item.get('blocked'):
                was_blocked = bool(item.get('blocked'))
                item['blocked'] = new_blocked
                if new_blocked:
                    item['selected'] = False
                elif was_blocked and item.get('status') == 'pending':
                    item['selected'] = bool(item.get('eligible') and (checkup.points(item.get('score')) or 0) >= threshold)
                item['basis'] = ([b for b in item.get('basis', [])
                                  if not b.startswith(('自动勾选：', '没有自动勾选：', '没有勾选：'))]
                                 + checkup.decision_note(item, threshold))
                changed = True
        return changed

    def _refresh_exclusions(self):
        """Sync in-memory plan and residue items when excluded_paths changes so the UI reflects it without rescanning."""
        self.preview_cache.clear()
        current = {paths.key(p) for p in self.settings.get()['excluded_paths'] if isinstance(p, str)}
        if current != self._dup_exclusions:
            self.dup_index.clear()
            self.space_history.invalidate()
            self._folder_approvals.clear()
            self._dup_exclusions = current
        policy = self.policy()
        self._reference_session = None
        self._reference_bases.clear()
        default_threshold = self.settings.get().get('checkup', {}).get('auto_threshold', checkup.DEFAULT_THRESHOLD)
        if self.dups and self.dups.get('read_examples'):
            self.dups['read_examples'] = [row for row in self.dups['read_examples']
                                          if not policy.reason(row['path'])]
        if self.dup_backlog and self.dup_backlog.excluded != frozenset(paths.key(p) for p in policy.excluded):
            self._forget_dup_backlog()
        plan = self.plan
        if plan and self._refresh_item_exclusions(plan.get('items', []), policy, plan.get('threshold', default_threshold)):
            plan['summary'] = checkup.summarize(plan)
        residues = self.app_residues
        if residues:
            self._refresh_item_exclusions(residues.get('items', []), policy, default_threshold)

    def _normalize_exclusion_target(self, path: str) -> str:
        if not isinstance(path, str) or not path.strip():
            raise UserError('路径格式不正确')
        raw = paths.strip_extended(path.strip())
        if not os.path.isabs(raw):
            raise UserError('请输入完整的绝对路径')
        norm = paths.native(os.path.abspath(raw))
        if ':' in ntpath.splitdrive(norm)[1]:
            raise UserError('路径格式不正确')
        if (paths.is_drive_root(norm)
                or paths.key(norm) in {paths.key(d) for d in paths.simulated_drives()}
                or (self.sandbox is not None and paths.key(norm) == paths.key(self.sandbox.root))):
            raise UserError('不能将整个磁盘根目录加入排除')
        if self.sandbox is not None and not paths.is_within(norm, self.sandbox.root):
            raise UserError('演练环境只能排除演练目录内的位置')
        return norm

    def _expand_user_input_path(self, path: str) -> str:
        if not isinstance(path, str) or not path.strip():
            raise UserError('请输入文件夹路径')
        raw = paths.strip_extended(path.strip().strip('"'))
        if '%' in raw:
            raw = paths.expand(raw, self.env)
        raw = os.path.expanduser(raw)
        if self.sandbox is not None and len(raw) >= 2 and raw[1] == ':' and raw[0].isalpha() \
                and not paths.is_within(raw, self.sandbox.root):
            sim_drive = os.path.join(self.sandbox.root, raw[0].upper())
            if os.path.isdir(sim_drive):
                rest = raw[2:].lstrip('\\/')
                raw = os.path.join(sim_drive, rest) if rest else sim_drive
        return raw

    def m_resolve_folder(self, path: str, for_exclude: bool = False):
        """Validate and normalize a typed/pasted folder path (supporting %APPDATA% etc.) for Settings."""
        raw = self._expand_user_input_path(path)
        if for_exclude:
            norm = self._normalize_exclusion_target(raw)
        else:
            if not os.path.isabs(raw):
                raise UserError('请输入完整的绝对路径')
            norm = paths.native(os.path.abspath(raw))
            if ':' in ntpath.splitdrive(norm)[1]:
                raise UserError('路径格式不正确')
            if self.sandbox is not None and not paths.is_within(norm, self.sandbox.root):
                raise UserError('演练环境只能添加演练目录内的位置')
        if not os.path.isdir(fsops.long_path(norm)):
            raise UserError('找不到这个文件夹，请检查路径是否正确')
        return {'path': norm}

    def m_exclude_path(self, path: str):
        """Add ``path`` to ``excluded_paths`` (idempotent) and update any open plan immediately."""
        norm = self._normalize_exclusion_target(path)
        k = paths.key(norm)
        cur = [x for x in (self.settings.get().get('excluded_paths') or []) if isinstance(x, str) and x.strip()]
        if not any(paths.key(x) == k for x in cur):
            cur.append(norm)
            s = self.settings.update({'excluded_paths': cur})
        else:
            s = self.settings.get()
        self._refresh_exclusions()
        return {'settings': s, 'path': norm}

    def m_unexclude_path(self, path: str):
        """Remove ``path`` from ``excluded_paths`` and update any open plan immediately."""
        norm = self._normalize_exclusion_target(path)
        k = paths.key(norm)
        cur = [x for x in (self.settings.get().get('excluded_paths') or [])
               if isinstance(x, str) and x.strip() and paths.key(x) != k]
        s = self.settings.update({'excluded_paths': cur})
        self._refresh_exclusions()
        return {'settings': s, 'path': norm}

    def _public_settings(self, s):
        ai = s['ai']
        subscription = ai['preset'] == 'chatgpt'
        return {'settings': s, 'has_key': not subscription and bool(self.settings.get_secret('ai_key:' + ai['preset'], ai=ai)),
                'has_login': subscription and bool(self.accounts.marker(ai.get('chatgpt_account')))}

    def m_settings_save(self, changes: dict):
        if not isinstance(changes, dict):
            raise UserError('设置格式不正确')
        changes = {k: v for k, v in changes.items() if k not in (
            'version', 'model_profiles', 'update_state', 'update_prepare', 'portable_update_prepare', 'remember_space', 'monitor')}
        if 'ai_check_on_start' in changes and type(changes['ai_check_on_start']) is not bool:
            raise UserError('请选择是否在启动时检测模型连接')
        # Saved scan scopes have a dedicated, serialized opt-in and removal operation.
        if isinstance(changes.get('checkup'), dict):
            for key in ('split_managed_duplicates', 'fast_references'):
                if key in changes['checkup'] and type(changes['checkup'][key]) is not bool:
                    raise UserError('请选择有效的查重方式。')
        if isinstance(changes.get('duplicates'), dict):
            prefs = changes['duplicates']
            if 'preview_mode' in prefs and prefs['preview_mode'] not in PREVIEW_MODES:
                raise UserError('请选择有效的列表预览方式')
            changes['duplicates'] = {k: v for k, v in prefs.items() if k != 'remember_progress'}
        for key in ('update_mode', 'portable_update_mode'):
            if key in changes and changes[key] not in UPDATE_MODES:
                raise UserError('请选择有效的更新方式')
        if isinstance(changes.get('ai'), dict):
            settings = self.settings.get()
            prior = settings['ai']
            edits = dict(changes['ai'])
            if 'max_requests' in edits:
                edits['max_requests'] = request_limit(edits['max_requests'])
            service = edits.get('preset', prior['preset'])
            if not isinstance(service, str) or service not in ai_client.PRESET_BY_ID:
                raise UserError('未知的模型服务')
            preset = ai_client.PRESET_BY_ID[service]
            if service != prior['preset']:
                fields = ('base_url', 'model', 'json_mode')
                profiles = {row['preset']: {key: row[key] for key in fields if key in row}
                            for row in settings['model_profiles'] if isinstance(row, dict)
                            and isinstance(row.get('preset'), str) and row['preset'] in ai_client.PRESET_BY_ID}
                profiles[prior['preset']] = {key: prior[key] for key in fields}
                for key, value in profiles.pop(service, {}).items():
                    if isinstance(value, type(prior[key])):
                        edits.setdefault(key, value)
                changes['model_profiles'] = [dict(preset=name, **entry) for name, entry in profiles.items()]
                edits.setdefault('base_url', preset['base_url'])
                edits.setdefault('model', (preset.get('models') or [''])[0])
                edits.setdefault('protocol', preset['protocol'])
                edits.setdefault('json_mode', preset.get('json_mode', False))
            draft = {**prior, **edits}
            if preset.get('requires_login'):
                edits.update(base_url=preset['base_url'], protocol='responses', json_mode=False)
            elif 'base_url' in edits or preset.get('local'):
                address = draft.get('base_url') or preset['base_url']
                try:
                    edits['base_url'] = ai_client.endpoint(address, bool(preset.get('local')))[0] if address else ''
                except ai_client.AIError as exc:
                    raise UserError(str(exc)) from None
                if preset.get('local'):
                    edits['protocol'] = preset['protocol']
            changes = {**changes, 'ai': edits}
            # Switching to another service or subscription never implicitly opts into paid startup
            # requests or automatic analysis of file metadata.
            if (draft['preset'] != prior['preset'] or edits.get('base_url', prior['base_url']) != prior['base_url']
                    or (preset.get('requires_login') and
                    draft.get('chatgpt_account') != prior.get('chatgpt_account'))):
                changes['ai_check_on_start'] = False
                changes['checkup'] = {**(changes.get('checkup') or {}), 'use_ai': False}
                edits['send_file_content'] = False
        s = self.settings.update(changes)
        if 'duplicates' in changes:
            self.preview_cache.clear()
        if {'update_mode', 'portable_update_mode'}.intersection(changes):
            self.update_service.changed()
        if 'ai' in changes:
            self.cache.select(s['ai'])
        if 'excluded_paths' in changes:
            self._refresh_exclusions()
        return self._public_settings(s)

    def m_set_api_key(self, preset: str, key: str, base_url: str | None = None):
        if preset not in ai_client.PRESET_BY_ID:
            raise UserError('未知的模型服务')
        if ai_client.PRESET_BY_ID[preset].get('requires_login'):
            raise UserError('请使用 ChatGPT 登录，不要粘贴 API Key 或登录凭证')
        ai = self.settings.get()['ai']
        if preset != ai['preset'] or (base_url is not None and base_url != ai['base_url']):
            raise UserError('服务地址已经变化，请再次核对后保存密钥')
        if key and not ai['base_url']:
            raise UserError('请先填写完整的接口地址，再保存密钥')
        value = (key or '').strip()
        if value != self.settings.get_secret('ai_key:' + preset, ai=ai):
            # Do not carry a previous account's consent over to a replacement key.
            self.settings.update({'ai_check_on_start': False, 'checkup': {'use_ai': False},
                                  'ai': {'send_file_content': False}})
        self.settings.set_secret('ai_key:' + preset, value, ai=ai)
        return bool(self.settings.get_secret('ai_key:' + preset, ai=ai))

    def m_save_model_key(self, preset: str, key: str, base_url: str):
        self.m_set_api_key(preset, key, base_url)
        return self._public_settings(self.settings.get())

    def m_has_api_key(self, preset: str):
        return self.settings.has_secret('ai_key:' + str(preset))

    def m_chatgpt_status(self):
        try:
            return self.accounts.status()
        except ai_client.AIError as exc:
            raise UserError(str(exc)) from None

    def m_chatgpt_login(self, account: str = ''):
        def sign_in(job):
            job.update(message='请在系统浏览器中完成 ChatGPT 授权，等待期间可以取消')
            try:
                return self.accounts.login(str(account), job.cancel)
            except ai_client.AIError as exc:
                raise UserError(str(exc)) from None
        return self.jobs.start('chatgpt_login', sign_in)

    def m_chatgpt_logout(self, account: str):
        def sign_out(job):
            job.update(message='正在撤销 ChatGPT 授权并清除本机凭证')
            try:
                result = self.accounts.logout(str(account))
                ai = self.settings.get()['ai']
                if ai['preset'] == 'chatgpt' and account == ai['chatgpt_account']:
                    self.settings.update({'ai_check_on_start': False, 'checkup': {'use_ai': False},
                                          'ai': {'send_file_content': False}})
                return result
            except ai_client.AIError as exc:
                raise UserError(str(exc)) from None
        return self.jobs.start('chatgpt_logout', sign_out)

    def m_open_ai_page(self, page: str):
        url = {'usage': 'https://chatgpt.com/settings/usage', 'chatgpt': 'https://chatgpt.com/',
               'claude': 'https://claude.ai/new', 'ollama': 'https://ollama.com/download/windows',
               'lmstudio': 'https://lmstudio.ai/download'}.get(page)
        if not url:
            raise UserError('未知的模型服务网页')
        if self.sandbox is None:
            winapi.open_uri(url)
        return {'simulated': self.sandbox is not None}

    def m_ai_models(self):
        try:
            return self._client('models').list_models()
        except ai_client.AIError as exc:
            raise UserError(str(exc)) from None

    def m_ai_test(self):
        try:
            return self.ai_health.test()
        except ai_client.AIError as exc:
            raise UserError(f'测试失败：{exc}') from None

    def m_ai_sample_preview(self):
        # The bridge never accepts sample paths, custom prompts or user-supplied model credentials.
        client = self._client()
        return {'groups': review_sample.examples(), 'model': client.model, 'signature': client.cache_scope,
                'simulated': self.sandbox is not None}

    def m_ai_sample_review(self, signature: str):
        client = self._client()
        if not signature or signature != client.cache_scope:
            raise UserError('模型连接已更改，请重新核对示例和接收方')

        def run(job):
            job.update(message='正在复核 3 组虚构副本，不读取磁盘文件')
            result = review_sample.review(self.analyst, client, job.cancel)
            if result['requests']:
                self.oplog.add('ai', '用虚构文件试用 AI 复核', details={
                    'model': client.model, 'usage': result['usage'], 'answered': result['answered'],
                    'total': result['total'], 'errors': result['errors'][:2]})
            fsops.check_cancel(job.cancel)
            return result
        return self.jobs.start('ai_sample_review', run, group='ai')

    def m_ai_cache_info(self):
        return self.cache.summary()

    def m_ai_clear_cache(self):
        self.cache.clear()
        return True


def _file_icon(path: str, index: int = 0) -> str | None:
    from . import icons
    try:
        data = icons.file_icon(path, index)
        return icons.data_url(data) if data else None
    except (OSError, ValueError):
        return None


def _type_icon(kind: str) -> str | None:
    from . import icons
    try:
        data = icons.type_icon(kind)
        return icons.data_url(data) if data else None
    except (OSError, ValueError):
        return None


class _NoCallClient:
    """Stands in when every answer comes from the cache."""
    model = '本地缓存'

    class usage:  # noqa: N801 - mimic Client.usage
        @staticmethod
        def as_dict():
            return {'requests': 0, 'input_tokens': 0, 'output_tokens': 0}

    def complete_json(self, *_):
        raise ai_client.AIError('请先在设置中配置模型')


class Bridge:
    """The only object handed to pywebview (``js_api``)."""

    def __init__(self, backend: Backend):
        self._backend = backend

    def call(self, method, params=None):
        handler = getattr(self._backend, 'm_' + str(method), None) if str(method).isidentifier() else None
        if handler is None:
            return {'ok': False, 'error': f'未知操作：{method}'}
        try:
            with self._backend.jobs.submission() if method in SERIAL_METHODS else nullcontext():
                data = handler(**(params or {})) if isinstance(params, dict) else handler()
            return {'ok': True, 'data': data}
        except BusyError as exc:
            return {'ok': False, 'error': str(exc), 'busy': exc.job}
        except UserError as exc:
            return {'ok': False, 'error': str(exc)}
        except TypeError as exc:
            log.exception('bad call %s', method)
            return {'ok': False, 'error': f'参数错误：{exc}'}
        except Exception as exc:  # noqa: BLE001
            log.exception('call %s failed', method)
            return {'ok': False, 'error': f'内部错误：{exc}'}
