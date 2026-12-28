"""User settings (JSON) and the API key store (DPAPI-encrypted on Windows)."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import os
import threading

from . import winapi

log = logging.getLogger(__name__)

SETTINGS_VERSION = 5
DEFAULTS = {
    'version': SETTINGS_VERSION,
    'theme': 'system',  # system | light | dark
    'minimize_to_tray': False,
    'admin_on_start': True,  # request UAC once; a refusal still opens the app normally
    'ai_check_on_start': True,
    'ai_status_notice': {'signature': '', 'state': '', 'message': '', 'time': 0},
    'update_check_on_start': True,  # retained for upgrades and older portable copies
    'update_mode': 'default',  # default | auto | notify | manual
    'portable_update_mode': 'default',
    'update_prepare': {'version': '', 'retry_at': 0, 'attempt': 0, 'blocked': False, 'message': ''},
    'portable_update_prepare': {'version': '', 'retry_at': 0, 'attempt': 0, 'blocked': False, 'message': ''},
    'model_profiles': [],  # last non-secret connection options per provider, never login credentials
    'update_state': {
        'checked_at': 0, 'latest_version': '', 'tag_name': '', 'release_url': '', 'download_url': '',
        'asset_name': '', 'asset_size': 0, 'size_label': '', 'published_at': '', 'notes': [], 'ignored_version': '',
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
        'other_drives': True,    # also enumerate other fixed disks; personal locations remain in the base scope
        'selected_drives': None, # None keeps legacy defaults; [] means personal locations only, no whole disks
        'duplicates': True,
        'cross_drive_duplicates': True,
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
    'duplicates': {'min_size_mb': 1, 'thumbnails': True, 'list_excerpts': False, 'remember_progress': False},
    'large_files': {'min_size_mb': 100},
    'excluded_paths': [],
    'extra_personal_paths': [],  # more folders for 「我的文件」 (e.g. D:\\资料)
}

# model ids that providers have retired -> replacement
_RETIRED_MODELS = {('deepseek', 'deepseek-chat'): 'deepseek-flash', ('deepseek', 'deepseek-reasoner'): 'deepseek-flash',
                   ('deepseek', 'deepseek-v4-flash'): 'deepseek-flash'}
# 0.x provider ids -> 1.x presets
_LEGACY_PROVIDERS = {'deepseek': 'deepseek', 'kimi_cn': 'kimi', 'kimi': 'kimi', 'glm': 'glm', 'zhipu': 'glm',
                     'qwen': 'qwen', 'dashscope': 'qwen', 'siliconflow': 'siliconflow', 'openai': 'openai',
                     'anthropic': 'anthropic', 'ollama': 'ollama'}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    if not isinstance(extra, dict):
        return out
    for k, v in extra.items():
        if k not in out:
            continue
        # A stale flag in place of a whole section must not break every poll
        # of the task center, or erase choices when applying a partial patch.
        if isinstance(out[k], dict):
            if isinstance(v, dict):
                out[k] = _merge(out[k], v)
        elif isinstance(out[k], str) and not isinstance(v, str):
            continue
        elif isinstance(out[k], list) and not isinstance(v, list) and k != 'selected_drives':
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
        raw = self._read(self.path)
        self._data = _merge(DEFAULTS, raw)
        ai = self._data['ai']
        replacement = _RETIRED_MODELS.get((ai.get('preset'), ai.get('model')))
        if replacement:
            ai['model'] = replacement
        try:
            version = int(raw.get('version') or 1)
        except (ValueError, TypeError, OverflowError):
            # An unreadable version isn't evidence of an old installation.
            version = SETTINGS_VERSION
        self._data['version'] = version if raw else SETTINGS_VERSION
        if raw and version < SETTINGS_VERSION:
            self._migrate(raw, version)

    def _migrate(self, raw: dict, version: int):
        """Settings written by earlier builds (once; the file then carries the current version)."""
        old_ai = raw.get('ai') if isinstance(raw.get('ai'), dict) else {}
        if version < 2:
            if old_ai.get('thinking') in (None, 'off'):
                self._data['ai']['thinking'] = 'low'   # 'off' was the default, not a choice
            old_checkup = raw.get('checkup') if isinstance(raw.get('checkup'), dict) else {}
            if old_checkup.get('auto_select') == 'careful' and 'auto_threshold' not in old_checkup:
                self._data['checkup']['auto_threshold'] = 8   # 自动勾选 稳妥/积极 -> 勾选门槛 8/5
        old_floor = old_ai.get('min_dir_mb')
        if old_floor is None or (version < 3 and old_floor == 500) or (version == 3 and old_floor == 200):
            # the default of the build that wrote the file (500 MB before version 3, then 200 MB), not a choice: a
            # 300 MB Temp folder was never looked at, and small folders are worth a look too now that each run takes
            # the next batch, biggest first. Any other value was picked by the user and is kept.
            self._data['ai']['min_dir_mb'] = 0
        try:
            if version < 5 and not self._session_secrets:
                # Older builds stored a single key per service. Keep the encrypted
                # record with the configured address before the user can change it.
                ai = self._data['ai']
                name = 'ai_key:' + ai['preset']
                old_key = self._user_key(name)
                new_key = self._secret_key(name, ai)
                if old_key != new_key:
                    store = self._read(self.secret_path)
                    if old_key in store and new_key not in store:
                        store[new_key] = store.pop(old_key)
                        self._write(self.secret_path, store)
            self._data['version'] = SETTINGS_VERSION
            self._write(self.path, self._data)
        except OSError:
            pass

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

    def get(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, changes: dict) -> dict:
        with self._lock:
            updated = _merge(self._data, changes)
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

    # -- migration from 0.x --------------------------------------------------------
    def import_legacy_key(self, candidates: list[str]) -> str | None:
        """Import the API key saved by PanXu 0.x (model_settings.json, DPAPI, same Windows user).

        Only a fresh profile may migrate. Existing settings or a secret store (even an empty
        one after a user removed a key) take precedence. Never opt into remote calls.
        """
        if self._session_secrets or os.path.exists(self.path) or os.path.exists(self.secret_path):
            return None
        from .ai_client import AIError, PRESET_BY_ID, endpoint
        for path in candidates:
            try:
                if not path or not os.path.isfile(path) or os.path.getsize(path) > 64 * 1024:
                    continue
                with open(path, encoding='utf-8') as fh:
                    old = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(old, dict) or not isinstance(old.get('key_dpapi'), str):
                continue
            preset = _LEGACY_PROVIDERS.get(str(old.get('provider') or '').lower(), 'custom')
            info = PRESET_BY_ID.get(preset, {})
            try:
                address, _ = endpoint(old.get('base_url') or info.get('base_url', ''))
            except AIError:
                continue
            target = {'preset': preset, 'base_url': address}
            try:
                key = winapi.unprotect_secret(base64.b64decode(old['key_dpapi'], validate=True), 'dpapi').decode('utf-8')
            except (ValueError, OSError, UnicodeDecodeError):
                continue  # another Windows user, or not on Windows
            if not key.strip():
                continue
            model = str(old.get('model') or '')
            model = _RETIRED_MODELS.get((preset, model), model) or (info.get('models') or [''])[0]
            changes = {**target, 'model': model, 'protocol': info.get('protocol', 'openai'),
                       'json_mode': bool(info.get('json_mode', False))}
            self.update({'ai': changes, 'ai_check_on_start': False, 'checkup': {'use_ai': False}})
            self.set_secret('ai_key:' + preset, key.strip(), ai=target)
            log.info('imported the 0.x API key for %s', preset)
            return preset
        return None
