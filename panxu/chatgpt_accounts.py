"""Windows user-bound subscriptions, separate from API keys and general preferences."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager

from . import chatgpt_auth as auth, paths, winapi
from .ai_client import AIError
from .fsops import Cancelled


class Vault:
    """Atomic DPAPI file. Renewals and writes also exclude other PanXu processes."""
    _guard = threading.Lock()

    def __init__(self, directory):
        self.path = os.path.join(directory, 'chatgpt.dpapi')

    @staticmethod
    def check():
        if not winapi.IS_WINDOWS or paths.is_foreign_user():
            raise AIError('请在本人 Windows 账号下打开盘序，再连接 ChatGPT')

    def read(self):
        self.check()
        try:
            with open(self.path, 'rb') as fh:
                blob = fh.read(4 * 1024 * 1024 + 1)
            if len(blob) > 4 * 1024 * 1024:
                raise ValueError
            data = json.loads(winapi.unprotect_secret(blob, 'dpapi'))
            if (not isinstance(data, dict) or not isinstance(data.get('accounts'), dict)
                    or not all(isinstance(a, dict) for a in data['accounts'].values())):
                raise ValueError
            return data
        except FileNotFoundError:
            return {'accounts': {}}
        except (OSError, TypeError, ValueError, RecursionError):
            raise AIError('无法读取当前 Windows 用户的 ChatGPT 授权，请检查用户和盘序数据目录') from None

    def _write(self, data):
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        blob, scheme = winapi.protect_secret(raw)
        if scheme != 'dpapi' or len(blob) > 4 * 1024 * 1024:
            raise AIError('无法安全保存 ChatGPT 授权')
        name = None
        try:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(self.path), delete=False) as fh:
                name = fh.name
                fh.write(blob)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(name, self.path)
            name = None
        finally:
            if name:
                try:
                    os.unlink(name)
                except OSError:
                    pass

    @contextmanager
    def edit(self):
        self.check()
        import msvcrt
        try:
            with self._guard, open(self.path + '.lock', 'a+b') as guard:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    data = self.read()
                    before = json.dumps(data)
                    yield data
                    if json.dumps(data) != before:
                        self._write(data)
                finally:
                    guard.seek(0)
                    msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            raise AIError('无法更新 ChatGPT 授权，请关闭其他盘序窗口并检查数据目录权限') from None


def _ready(account):
    return bool(account.get('session') and auth.DIRECT in account.get('scopes', []))


def _signed_out(account):
    return {k: account[k] for k in ('label', 'client_id', 'subject')}


def _public(data):
    return {'accounts': [{'id': ident, 'label': account['label'], 'signed_in': bool(account.get('session')),
                          'enabled': _ready(account), 'paused': bool(account.get('paused'))}
                         for ident, account in data['accounts'].items()]}


class Accounts:
    """A UI selection is an opaque local id. In-flight operations bind to one particular login."""
    def __init__(self, vault):
        self.vault = vault

    def status(self):
        return _public(self.vault.read())

    def marker(self, ident):
        if not ident:
            return ''
        try:
            row = self.vault.read()['accounts'].get(ident, {})
            return row['session'] if _ready(row) else ''
        except AIError:
            return ''

    def login(self, ident, cancel, *, grant=auth.browser_grant, exchange=auth._auth_request):
        with self.vault.edit() as data:
            host = data.setdefault('host', 'urn:uuid:' + str(uuid.uuid4()))
            selected = data['accounts'].get(ident, {})
            if ident and not selected:
                raise AIError('找不到这个账号，请刷新连接列表')
        # Do not lock the vault or disturb the active account while the browser is open.
        form, nonce = grant(host, selected, cancel, enable=bool(selected.get('session') and not _ready(selected)))
        if cancel.is_set():
            raise Cancelled()
        try:
            response = exchange(auth.TOKEN, form)
        except AIError as exc:
            if getattr(exc, 'invalid_grant', False):
                raise AIError('本次授权码已失效，请重新登录 ChatGPT') from None
            raise AIError('未能完成 ChatGPT 授权，请检查网络、账号或工作区权限') from None
        account = auth.credentials(response, form['client_id'], selected, nonce)
        if cancel.is_set():
            auth.revoke(account)
            raise Cancelled()
        with self.vault.edit() as data:
            accounts = data['accounts']
            same = next((k for k, a in accounts.items() if a['client_id'] == account['client_id']), '')
            if same and accounts[same]['subject'] != account['subject']:
                raise AIError('ChatGPT 身份与原注册账号不符，未替换连接')
            if ident and (ident != same or accounts[ident].get('session') != selected.get('session')):
                raise AIError('授权期间账号已切换，请重新登录')
            ident = same or uuid.uuid4().hex
            accounts[ident] = account
            first = _ready(account) and not data.get('welcomed')
            if first:
                data['welcomed'] = True
        return {**_public(data), 'selected': ident, 'welcome': first}

    def logout(self, ident):
        with self.vault.edit() as data:
            account = data['accounts'].get(ident, {})
            if not account.get('session'):
                raise AIError('此账号已退出')
            confirmed = auth.revoke(account)
            data['accounts'][ident] = _signed_out(account)
        return {**_public(data), 'revoked': confirmed}

    @staticmethod
    def _bound(data, ident, marker):
        account = data['accounts'].get(ident, {})
        if not marker or marker != account.get('session') or not _ready(account):
            raise AIError('请在设置中登录 ChatGPT 并授权使用订阅')
        return account

    def token(self, ident, marker, *, test=False):
        account = self._bound(self.vault.read(), ident, marker)
        if account.get('paused') and not test:
            raise AIError('ChatGPT 订阅调用已暂停。请管理用量，再手动测试连接')
        if account['expires_at'] > time.time() + 90:
            return account['access_token']
        failure = None
        # Double check under the OS lock. A second window or thread may already have rotated it.
        with self.vault.edit() as data:
            account = self._bound(data, ident, marker)
            if account['expires_at'] <= time.time() + 90:
                try:
                    renewed = auth.refresh(account)
                except AIError as exc:
                    if getattr(exc, 'invalid_grant', False):
                        data['accounts'][ident] = _signed_out(account)
                        failure = 'ChatGPT 授权已失效，请重新登录'
                    else:
                        failure = '暂时无法刷新 ChatGPT 授权，请检查网络后重试'
                else:
                    if account.get('paused'):
                        renewed['paused'] = True
                    data['accounts'][ident] = account = renewed
                    if not _ready(account):
                        failure = '需要重新授权 ChatGPT 订阅用量'
        if failure:
            raise AIError(failure)
        return account['access_token']

    def pause(self, ident, marker, paused):
        with self.vault.edit() as data:
            row = self._bound(data, ident, marker)
            row['paused'] = bool(paused)
