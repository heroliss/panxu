"""User settings (JSON) and the API key store (DPAPI-encrypted on Windows)."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import threading

from . import winapi

SETTINGS_VERSION = 7
PREVIEW_MODES = ('images', 'rich', 'manual')
MONITOR_DEFAULTS = {
    'widget': True, 'start_light': False, 'style': 'strip', 'palette': 'harbor', 'scale': 100,
    'metrics': ['ram', 'cpu', 'gpu'], 'side': 'bottom', 'tray_count': 1,
    'locked': False, 'fullscreen': True, 'interval': 2,
    'idle': 60, 'adapt': True, 'screen': -1, 'x': 1000, 'y': 1000,
}


def monitor_setting(key, value):
    if key not in MONITOR_DEFAULTS or type(value) is not type(MONITOR_DEFAULTS[key]):
        return False
    if key == 'metrics':
        from .meter_styles import FIELDS
        return (1 <= len(value) <= len(FIELDS) and all(type(item) is str and item in FIELDS for item in value)
                and len(set(value)) == len(value))
    if key in ('style', 'palette', 'side'):
        from .meter_styles import STYLES, PALETTES, SIDES
        return value in {'style': STYLES, 'palette': PALETTES, 'side': SIDES}[key]
    if key == 'tray_count':
        return 1 <= value <= 4
    if key == 'scale':
        return value in (100, 125, 150)
    if key in ('x', 'y'):
        return 0 <= value <= 1000
    if key == 'screen':
        return -1 <= value <= 63
    if key == 'interval':
        return value in (1, 2, 5)
    if key == 'idle':
        return value in (30, 60, 180)
    return True


DEFAULTS = {
    'version': SETTINGS_VERSION,
    'theme': 'system',  # system | light | dark
    'minimize_to_tray': False,
    'close_to_tray': True,
    'monitor': MONITOR_DEFAULTS,
    'admin_on_start': True,  # request UAC once; a refusal still opens the app normally
    'ai_check_on_start': True,
    'ai_status_notice': {'signature': '', 'state': '', 'message': '', 'time': 0},
    'update_mode': 'default',  # default | auto | notify | manual
    'portable_update_mode': 'default',
    'update_prepare': {'version': '', 'retry_at': 0, 'attempt': 0, 'blocked': False, 'message': ''},
    'portable_update_prepare': {'version': '', 'retry_at': 0, 'attempt': 0, 'blocked': False, 'message': ''},
    'model_profiles': [],  # last non-secret connection options per provider, never login credentials
    'update_state': {
        'checked_at': 0, 'latest_version': '', 'published_at': '', 'notes': [], 'ignored_version': '',
        'failures': 0, 'packages': [], 'failed_at': 0, 'retry_at': 0, 'limited_until': 0, 'source': '',
    },
    'ai': {
        'preset': 'deepseek',
        'chatgpt_account': '',   # opaque local identifier, no email or credential
        'base_url': 'https://api.deepseek.com',
        'model': 'deepseek-flash',
        'protocol': 'openai',  # openai | anthropic
        'json_mode': True,
        'thinking': 'low',       # off | low | high, for 问 AI only (classification never thinks)
        'anonymize_paths': True,
        'send_file_content': False,  # allow sending the first lines of documents (asked again each time)
        'max_requests': 8,       # per analysis run
        'min_dir_mb': 0,         # an optional floor; 0: any non-empty folder, biggest first, one budget per run
        'timeout': 120,
    },
    'checkup': {
        'space_scan': True,      # scan fixed local disks and explicitly added/redirected personal roots
        'selected_drives': None, # None means all fixed disks, [] means only personal locations
        'duplicates': True,
        'cross_drive_duplicates': True,
        'split_managed_duplicates': True,
        'fast_references': False,
        'use_ai': True,          # ask the model when a key is configured
        'other_accounts': False, # also look through other accounts' personal files (administrator only; never auto-ticked)
        'apps_services': True,   # read installed programs and third-party services (nothing is changed by the check-up)
        'ai_scopes': {'space': True, 'files': True, 'duplicates': True, 'startup': True, 'apps': True, 'services': True},
        'auto_threshold': 7,     # 勾选门槛 0-10: pre-tick eligible items scoring at least this (稳妥 8, 适中 7, 积极 5)
    },
    'insights': {
        'stale_days': 365,       # "很久没动" threshold for large personal files
        'large_mb': 100,
        'download_days': 180,    # downloads older than this are worth a look
        'other_accounts': False, # 「我的文件」 page: include other accounts' folders (administrator only)
    },
    'duplicates': {'min_size_mb': 1, 'preview_mode': 'images', 'remember_progress': False},
    'large_files': {'min_size_mb': 100},
    'remember_space': False,
    'excluded_paths': [],
    'extra_personal_paths': [],  # more folders for 「我的文件」 (e.g. D:\\资料)
}


def merge_settings(base: dict, extra: dict | None) -> dict:
    """Apply only known settings. Saved choices and per-run overrides share this schema."""
    out = copy.deepcopy(base)
    if not isinstance(extra, dict):
        return out
    for k, v in extra.items():
        if k not in out:
            continue
        # A stale flag in place of a whole section must not break every poll
        # of the task center, or erase choices when applying a partial patch.
        if k == 'monitor':
            if isinstance(v, dict):
                out[k].update({key: copy.deepcopy(value) for key, value in v.items() if monitor_setting(key, value)})
        elif isinstance(out[k], dict):
            if isinstance(v, dict):
                out[k] = merge_settings(out[k], v)
        elif k == 'preview_mode':
            out[k] = v if v in PREVIEW_MODES else 'manual'
        elif isinstance(out[k], str) and not isinstance(v, str):
            continue
        elif k == 'selected_drives':
            # A damaged explicit selection must never expand to all fixed disks.
            if isinstance(v, list):
                out[k] = [p for p in v if isinstance(p, str) and p.strip()]
            else:
                out[k] = None if v is None else []
        elif k == 'auto_threshold':
            if type(v) is int:
                out[k] = max(0, min(10, v))
        elif k == 'ai_check_on_start':
            out[k] = v is True  # A damaged opt-out cannot authorize a model request.
        elif isinstance(out[k], list) and not isinstance(v, list):
            continue
        elif isinstance(out[k], bool) and not isinstance(v, bool):
            continue
        else:
            out[k] = copy.deepcopy(v)
    return out


class Settings:
    def __init__(self, data_dir: str, *, session_secrets: bool = False):
        self.path = os.path.join(data_dir, 'settings.json')
        self.secret_path = os.path.join(data_dir, 'secrets.json')
        self._lock = threading.Lock()
        self._secrets: dict | None = None
        self._decrypted: dict[str, str] = {}
        self._session_secrets = session_secrets
        os.makedirs(data_dir, exist_ok=True)
        stored = self._read(self.path)
        # 2.15 wrote every default on any settings save. Migrate that untouched
        # block once. Keep a customized meter's visibility and placement.
        old = stored.get('monitor') if isinstance(stored, dict) else None
        if isinstance(old, dict) and 'style' not in old and 'compact' in old:
            if old['compact'] is True:
                old.update(style='pill', metrics=['ram'])
            elif not any(value != MONITOR_DEFAULTS.get(k) for k, value in old.items()
                         if k not in ('widget', 'compact')):
                old.pop('widget', None)
        self._data = merge_settings(DEFAULTS, stored)
        self._data['version'] = SETTINGS_VERSION

    @staticmethod
    def _read(path):
        try:
            with open(path, encoding='utf-8') as fh:
                value = json.load(fh)
                return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def _write(self, path, value):
        # written next to it, on disk, then swapped in: a crash or power cut leaves the old file or the new one
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(value, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    def has_session_secrets(self):
        with self._lock:
            return self._session_secrets and any(self._decrypted.values())

    def get(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, changes: dict) -> dict:
        with self._lock:
            updated = merge_settings(self._data, changes)
            updated['excluded_paths'] = [str(p) for p in updated.get('excluded_paths', []) if str(p).strip()]
            self._write(self.path, updated)
            self._data = updated
            return copy.deepcopy(self._data)

    # -- secrets -----------------------------------------------------------
    @staticmethod
    def _user_key(name: str) -> str:
        from . import paths
        if paths.is_foreign_user():
            return f'foreign:{os.environ.get("USERNAME", "admin")}:{name}'
        return name

    def _secret_key(self, name: str, ai: dict | None = None) -> str:
        """Bind an API key to the exact endpoint, including port and API prefix."""
        if name.startswith('ai_key:'):
            from .ai_client import AIError, PRESET_BY_ID, endpoint
            ai = self._data['ai'] if ai is None else ai
            preset = name[len('ai_key:'):]
            default = PRESET_BY_ID.get(preset, {}).get('base_url', '')
            address = (ai.get('base_url') or default) if ai.get('preset') == preset else default
            try:
                address, _ = endpoint(address)
            except AIError:
                address = ''
            if address != default or not default:
                name += ':' + hashlib.sha256(address.encode('utf-8')).hexdigest()
        return self._user_key(name)

    def set_secret(self, name: str, value: str, *, ai: dict | None = None) -> None:
        key = self._secret_key(name, ai)
        with self._lock:
            if self._session_secrets:
                self._decrypted[key] = value
                return
            store = dict(self._secrets) if self._secrets is not None else self._read(self.secret_path)
            if value:
                blob, scheme = winapi.protect_secret(value.encode('utf-8'))
                store[key] = {'scheme': scheme, 'data': base64.b64encode(blob).decode('ascii')}
            else:
                store.pop(key, None)
            self._write(self.secret_path, store)
            self._secrets = store
            if value:
                self._decrypted[key] = value
            else:
                self._decrypted.pop(key, None)

    def get_secret(self, name: str, *, ai: dict | None = None) -> str:
        key = self._secret_key(name, ai)
        with self._lock:
            if key in self._decrypted:
                return self._decrypted[key]
            if self._session_secrets:
                return ''
            if self._secrets is None:
                self._secrets = self._read(self.secret_path)
            row = self._secrets.get(key)
        if not row or not isinstance(row, dict):
            return ''
        try:
            text = winapi.unprotect_secret(base64.b64decode(row['data']), row['scheme']).decode('utf-8')
        except (ValueError, OSError, KeyError, TypeError):
            text = ''
        with self._lock:
            self._decrypted[key] = text
        return text

    def has_secret(self, name: str) -> bool:
        return bool(self.get_secret(name))
