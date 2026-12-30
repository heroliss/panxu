"""Non-blocking model connectivity, independent of file scans and cleanup jobs."""
from __future__ import annotations

import hashlib
import json
import threading
import time

from .ai_client import AIError, PRESET_BY_ID, RequestLimit

NOTICE_SECONDS = 24 * 3600


class AIHealth:
    def __init__(self, settings, probe, clock=time.time, accounts=None):
        self.settings, self.probe, self.clock = settings, probe, clock
        self.accounts = accounts
        self._lock = threading.RLock()
        self._signature = ''
        self._state = {}
        self._running = False
        self._pending = None
        self._result = None
        self._done = threading.Condition(self._lock)
        self._read_at = None
        # Enabling the switch in a running process applies next launch, even
        # if its WebView is recreated after an initially disabled launch.
        self._startup_seen = settings.get()['ai_check_on_start'] is not True
        self._revision = 0
        self._pause = 0

    def configuration(self):
        ai = self.settings.get()['ai']
        preset = PRESET_BY_ID.get(ai['preset'], {})
        if preset.get('requires_login'):
            key, ai['_pause_code'] = self.accounts.connection_state(ai.get('chatgpt_account')) if self.accounts else ('', 0)
        else:
            key = self.settings.get_secret('ai_key:' + ai['preset'], ai=ai)
        signature = self.signature(ai, key)
        missing = []
        if not str(ai.get('base_url') or '').strip() and not preset.get('requires_login'):
            missing.append('服务地址')
        if not str(ai.get('model') or '').strip():
            missing.append('模型名称')
        if preset.get('needs_key', True) and not key.strip():
            missing.append('API Key')
        if preset.get('requires_login') and not key:
            missing.append('ChatGPT 授权')
        return signature, ai, key, missing

    @staticmethod
    def signature(ai, key):
        fields = {k: ai.get(k) for k in ('preset', 'base_url', 'model', 'protocol', 'json_mode')}
        return hashlib.sha256(json.dumps([fields, key], sort_keys=True).encode()).hexdigest()

    def _sync(self, config, *, reset=False):
        signature, ai, _, missing = config
        pause = ai.get('_pause_code', 0)
        # A manual test can lift a pause just before it returns. A concurrent
        # heartbeat must not turn that in-flight success back into "untested".
        if reset or signature != self._signature or (pause != self._pause and self._state['state'] != 'checking'):
            self._signature = signature
            self._pause = pause
            self._revision += 1
            self._result = None
            self._state = {'state': 'unconfigured' if missing else 'untested', 'checked_at': None,
                           'message': ('请登录 ChatGPT 并授权使用订阅' if 'ChatGPT 授权' in missing else
                                       '请填写 ' + '、'.join(missing) if missing else '已配置模型，本次尚未检测'),
                           'help': ('基础扫描仍可使用。配置模型后可选 AI 复核。' if missing else
                                    '可以直接使用 AI，首次请求返回后会更新连接状态。'),
                           'model': ai.get('model', ''), 'preset': ai['preset'], 'signature': signature}
            if pause and not missing:
                from .chatgpt_accounts import paused_error
                message, help_text = self.error_text(paused_error(pause), 'chatgpt')
                self._state.update(state='error', message=message, help=help_text, plan_limit=pause == 429)

    def status(self, *, heartbeat=False):
        # The activity poll runs every second. Reuse just public status between
        # polls. Explicit checks, settings refresh and model requests always
        # read the current credentials. Never cache the secret for this purpose.
        now = self.clock()
        with self._lock:
            refresh = (not heartbeat or self._read_at is None or not self._state
                       or not 0 <= now - self._read_at < 30)
            if refresh:
                self._sync(self.configuration())
                self._read_at = now
            s = dict(self._state, revision=self._revision)
        notice = self.settings.get().get('ai_status_notice')
        if not isinstance(notice, dict):
            notice = {}
        try:
            age = self.clock() - float(notice.get('time') or 0)
        except (ValueError, TypeError, OverflowError):
            age = NOTICE_SECONDS
        acknowledged = (notice.get('signature') == s['signature'] and notice.get('state') == s['state']
                        and notice.get('message') == s['message']
                        and 0 <= age < NOTICE_SECONDS)
        s['notice_due'] = s['state'] in ('unconfigured', 'error') and not acknowledged
        return s

    def acknowledge(self, signature):
        state = self.status()
        if state['signature'] == signature:
            self.settings.update({'ai_status_notice': {'signature': signature, 'state': state['state'], 'message': state['message'], 'time': self.clock()}})
        return self.status()

    @staticmethod
    def error_text(exc, preset=''):
        # Provider errors sometimes echo credentials. Publish our own explanations, never raw bodies.
        code = getattr(exc, 'status', None)
        if preset == 'chatgpt':
            if code == 429:
                return 'ChatGPT 订阅调用已暂停', '请在「管理用量」中查看订阅或应用限制，恢复后手动测试连接。'
            if code == 403:
                return '当前账号或工作区不允许此请求', '请确认 ChatGPT 账号、工作区和订阅权限。'
            if code == 401 or '授权' in str(exc):
                return 'ChatGPT 授权需要检查', '在设置中重新登录并授权，再测试连接。'
            return 'ChatGPT 未返回有效回答', '检查网络和所选模型，稍后再试。'
        if PRESET_BY_ID.get(preset, {}).get('local'):
            if code in (401, 403):
                return '本机模型服务需要授权', '检查服务端访问限制，按需填写本机服务配置的密钥。'
            if code == 404:
                return '本机未找到该模型或接口', '请检查接口路径，重新读取本机模型列表。'
            return '本机模型未就绪', '先启动本机服务、加载模型，核对端口和接口路径，再测试连接。'
        errors = {401: ('API Key 无效或已过期', '在设置中更新 API Key，再测试连接。'),
                  402: ('模型账户余额不足', '检查服务商账户余额或更换模型服务。'),
                  403: ('没有访问该模型的权限', '检查 Key 的权限，以及所选模型是否已开通。'),
                  404: ('接口地址或模型名称不正确', '核对接口地址和模型名称，再测试连接。'),
                  429: ('模型服务限流或额度已用完', '稍后重新检测，或检查服务商的额度限制。')}
        if code in errors:
            return errors[code]
        text = str(exc)
        if '超时' in text or isinstance(exc, TimeoutError):
            return '模型连接超时', '检查网络与服务地址，稍后重新检测；基础扫描仍可使用。'
        if '无效字符' in text:
            return 'API Key 包含无效字符', '在设置中重新粘贴 API Key（去除多余空格或全角符号），再测试连接。'
        if '截断' in text or '深度思考' in text:
            return '模型回答被截断', '思考内容过长导致未输出答案；可在设置中关闭或调低「深度思考」后重试。'
        return '模型暂时无法使用', '请检查网络、服务地址、模型名称和 API Key，再测试连接。'

    def record(self, signature, error=None, *, probe_revision=None):
        with self._lock:
            if probe_revision is not None and self._revision != probe_revision:
                return False  # a real model response already superseded this background check
            config = self.configuration()
            self._sync(config)
            if signature != self._signature:
                return False  # an old request must not certify different settings
            self._pause = config[1].get('_pause_code', 0)
            if self._pause and not error:
                from .chatgpt_accounts import paused_error
                error = paused_error(self._pause)
            message, help_text = self.error_text(error, config[1]['preset']) if error else ('模型连接正常', 'AI 分析与问 AI 可以使用。')
            limit = config[1]['preset'] == 'chatgpt' and getattr(error, 'status', None) == 429
            self._state.update(state='error' if error else 'ready', message=message, help=help_text,
                               plan_limit=limit, checked_at=self.clock())
            self._revision += 1
            return True

    def check(self, force=False, manual=False, *, startup=False):
        with self._lock:
            config = self.configuration()
            self._sync(config)
            if startup:
                # A reloaded WebView or an outdated settings snapshot must not incur a charge.
                if self._startup_seen:
                    return self.status()
                self._startup_seen = True
                if self.settings.get()['ai_check_on_start'] is not True or self._state['state'] != 'untested':
                    return self.status()
            if config[3] or (not force and self._state['state'] == 'ready'):
                return self.status()
            if self._running and self._state['state'] == 'checking':
                return self.status()
            self._revision += 1
            self._pending = (config[0], self._revision, manual, startup)
            self._state.update(state='checking', plan_limit=False, message='正在检测模型连接', help='仅发送固定测试消息，不包含文件名或文件内容。')
            if not self._running:
                self._running = True
                threading.Thread(target=self._run, daemon=True, name='ai-connection-check').start()
        return self.status()

    def _probe_once(self, signature, revision, manual, startup):
        # Only the fingerprint is queued. Verify destination and permission at dispatch.
        with self._lock:
            if revision != self._revision:
                return
            config = self.configuration()
            self._sync(config)
            if signature != self._signature:
                return
            if startup and (self.settings.get()['ai_check_on_start'] is not True or config[1].get('_pause_code')):
                self._sync(config, reset=True)
                return
        if manual and config[1]['preset'] == 'chatgpt':
            config[1]['_manual_test'] = True
        try:
            result = self.probe(config[1], config[2])
        except Exception as exc:
            self.record(signature, exc, probe_revision=revision)
        else:
            with self._lock:
                if self.record(signature, probe_revision=revision):
                    self._result = result

    def _run(self):
        while True:
            with self._lock:
                request, self._pending = self._pending, None
            try:
                self._probe_once(*request)
            except Exception:  # A local settings read must not strand the worker or leak a raw error.
                with self._lock:
                    if self._revision == request[1]:
                        self._revision += 1
                        self._state.update(state='error', message='无法核对模型配置', help='请检查设置后手动测试连接。')
            with self._lock:
                if self._pending is None:
                    self._running = False
                    self._done.notify_all()
                    return

    def test(self):
        self.check(force=True, manual=True)
        signature = self.configuration()[0]
        with self._done:
            if not self._done.wait_for(lambda: not self._running, timeout=45):
                raise AIError('连接测试仍在进行，请稍后查看状态')
        state = self.status()
        if state['signature'] != signature or state['state'] != 'ready':
            raise AIError(state['message'])
        return self._result or {'model': state['model'], 'reply': {'ok': True}}

    def observe(self, client, signature=None):
        health, signature = self, signature or self.configuration()[0]

        class ObservedClient:
            def __setattr__(self, name, value):
                setattr(client, name, value)

            def __getattr__(self, name):
                attr = getattr(client, name)
                if name not in ('chat', 'complete', 'complete_json'):
                    return attr
                def call(*args, **kwargs):
                    try:
                        result = attr(*args, **kwargs)
                    except RequestLimit:
                        raise
                    except AIError as exc:
                        if '没有要发送的问题' not in str(exc):
                            health.record(signature, exc)
                        raise
                    except ValueError:
                        # A HTTP 200 reply whose JSON could not be parsed means the connection itself worked.
                        health.record(signature)
                        raise
                    health.record(signature)
                    return result
                return call
        return ObservedClient()
