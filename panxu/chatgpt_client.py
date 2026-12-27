"""Text-only Responses adapter for Sign in with ChatGPT plan usage (no tools, no server state)."""
from __future__ import annotations

import json
import time
import urllib.request

from . import __version__
from .ai_client import AIError, Client, send
from .chatgpt_auth import RESOURCE


def _completed(response, deltas):
    if not isinstance(response, dict) or response.get('status') != 'completed' or response.get('error'):
        raise AIError('ChatGPT 回答未完成，已丢弃不完整的结果')
    texts = []
    for item in response.get('output') or []:
        if not isinstance(item, dict) or item.get('type') != 'message':
            continue
        if item.get('status', 'completed') != 'completed' or item.get('role', 'assistant') != 'assistant':
            raise AIError('ChatGPT 没有返回完整回答')
        for piece in item.get('content') or []:
            if not isinstance(piece, dict) or piece.get('type') == 'refusal':
                raise AIError('ChatGPT 无法回答此问题，请调整问题后再试')
            if piece.get('type') == 'output_text' and isinstance(piece.get('text'), str):
                texts.append(piece['text'])
    content = ''.join(texts or deltas).strip()
    if not content:
        raise AIError('ChatGPT 没有返回文字内容')
    return content, response.get('usage') or {}


def stream_result(response, deadline):
    """Respect SSE event boundaries. Never parse a partial text delta as a cleanup judgment."""
    total, size = 0, 0
    lines, deltas = [], []
    while True:
        raw = response.readline(2 * 1024 * 1024 + 1)
        if not raw:
            break
        if time.monotonic() > deadline:
            raise AIError('等待 ChatGPT 回答超时')
        total += len(raw)
        if total > 16 * 1024 * 1024 or len(raw) > 2 * 1024 * 1024:
            raise AIError('ChatGPT 返回的内容过大，已停止读取')
        line = raw.rstrip(b'\r\n')
        if line.startswith(b'data:'):
            lines.append(line[5:].lstrip(b' '))
        if line or not lines:
            continue
        data = b'\n'.join(lines)
        lines.clear()
        if data == b'[DONE]':
            break
        try:
            event = json.loads(data.decode('utf-8'))
        except (ValueError, RecursionError):
            raise AIError('ChatGPT 的流式响应格式不正确') from None
        kind = event.get('type') if isinstance(event, dict) else None
        if kind == 'response.completed':
            return _completed(event.get('response'), deltas)
        if kind in ('response.failed', 'error', 'response.incomplete', 'response.cancelled', 'response.refusal.delta'):
            raise AIError('ChatGPT 回答未完成，已丢弃不完整的结果')
        if kind == 'response.output_text.delta' and isinstance(event.get('delta'), str):
            size += len(event['delta'])
            if size > 1024 * 1024:
                raise AIError('ChatGPT 回答过长，已停止读取')
            deltas.append(event['delta'])
    raise AIError('ChatGPT 连接提前中断，已丢弃不完整的结果')


class ChatGPTClient(Client):
    def __init__(self, ai, accounts, marker, purpose='classify'):
        self.accounts, self.marker = accounts, marker
        self.ident = ai.get('chatgpt_account')
        self.manual_test = purpose == 'manual_test'
        if not marker:
            raise AIError('请在设置中登录 ChatGPT 并授权使用订阅')
        super().__init__(RESOURCE, ai.get('model', ''), protocol='responses',
                         timeout=min(float(ai.get('timeout') or 120), 300), discovery=purpose == 'models')

    def _call(self, body=None):
        token = self.accounts.token(self.ident, self.marker, test=self.manual_test)
        headers = {'User-Agent': f'PanXu/{__version__}', 'Authorization': 'Bearer ' + token,
                   'Accept': 'application/json' if body is None else 'text/event-stream'}
        try:
            if body is None:
                return send(urllib.request.Request(RESOURCE + '/models', headers=headers), min(self.timeout, 25))
            headers['Content-Type'] = 'application/json'
            req = urllib.request.Request(RESOURCE + '/responses', json.dumps(body, ensure_ascii=False).encode(),
                                         headers=headers)
            deadline = time.monotonic() + self.timeout
            return send(req, self.timeout, consume=lambda r: stream_result(r, deadline))
        except AIError as exc:
            code = getattr(exc, 'status', None)
            if code in (401, 403, 429):
                self.accounts.pause(self.ident, self.marker, True)
                message = {401: 'ChatGPT 授权不可用，请重新登录',
                           403: '当前 ChatGPT 账号或工作区暂不允许此请求，请检查订阅权限',
                           429: 'ChatGPT 额度或请求频率受限，已暂停调用。请管理用量，再手动测试连接'}[code]
                err = AIError(message)
                err.status = code
                raise err from None
            raise

    def list_models(self):
        rows = self._call().get('models')
        if not isinstance(rows, list):
            raise AIError('无法获取此账号可用的 ChatGPT 模型列表')
        result = []
        for row in rows:
            if not isinstance(row, dict) or row.get('visibility') != 'list':
                continue
            slug, name = row.get('slug'), row.get('display_name')
            if isinstance(slug, str) and 0 < len(slug) <= 256 and slug.isprintable():
                label = name if isinstance(name, str) and name.isprintable() and len(name) <= 256 else ''
                result.append({'id': slug, 'name': label or slug})
        return result

    def chat(self, system, messages, want_json=False):
        body = {'model': self.model, 'instructions': system, 'input': self._messages(messages),
                'store': False, 'stream': True}
        content, usage = self._call(body)
        self.usage.add(usage)
        return content
