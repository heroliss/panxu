"""Sign in with ChatGPT. One browser hand-off, no agent, web API or persistent listener."""
from __future__ import annotations

import base64
import hashlib
import re
import secrets
import socket
import time
import urllib.parse
import urllib.request

from . import __version__, winapi
from .ai_client import AIError, send
from .fsops import Cancelled

ISSUER = 'https://auth.openai.com'
AUTHORIZE = ISSUER + '/api/accounts/authorize'
TOKEN = ISSUER + '/api/accounts/oauth/token'
REVOKE = ISSUER + '/api/accounts/oauth/revoke'
JWKS = ISSUER + '/.well-known/jwks.json'
RESOURCE = 'https://api.openai.com/v1'
DYNAMIC = 'dynamic_agent_client'
DIRECT = 'chatgpt.tokens.use.direct'
SCOPE = 'openid profile email offline_access resource.invoke ' + DIRECT
CALLBACK = '/auth/callback'
_CLIENT = re.compile(r'[A-Za-z0-9_.:-]{1,256}')


def _challenge(verifier):
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def _callback(data, address, state):
    """Parse just the expected browser request. A favicon, stale redirect or failed state is ignored."""
    try:
        lines = data.split(b'\r\n\r\n', 1)[0].decode('ascii').split('\r\n')
        method, target, http = lines[0].split(' ')
        if method != 'GET' or http not in ('HTTP/1.1', 'HTTP/1.0') or not target.startswith(CALLBACK + '?'):
            return None
        hosts = [s.partition(':')[2].strip() for s in lines[1:] if s.lower().startswith('host:')]
        if hosts != [address]:
            return None
        params = urllib.parse.parse_qs(target.partition('?')[2], keep_blank_values=True, max_num_fields=24)
        if any(len(v) != 1 for v in params.values()) or not secrets.compare_digest(params['state'][0], state):
            return None
        return {k: v[0] for k, v in params.items()}
    except (KeyError, ValueError, TypeError):
        return None


def _receive(listener, address, state, cancel, seconds=180):
    end = time.monotonic() + seconds
    listener.settimeout(0.3)
    while time.monotonic() < end:
        if cancel.is_set():
            raise Cancelled()
        try:
            conn, _ = listener.accept()
        except TimeoutError:
            continue
        with conn:
            conn.settimeout(1.0)
            request = bytearray()
            answer = None
            try:
                until = min(end, time.monotonic() + 2)
                while len(request) < 16384 and time.monotonic() < until and not cancel.is_set():
                    part = conn.recv(2048)
                    if not part:
                        break
                    request.extend(part)
                    if b'\r\n\r\n' in request:
                        answer = _callback(bytes(request), address, state)
                        break
                page = ('<meta charset=utf-8><title>盘序</title><p>请返回盘序查看授权结果。可以关闭此页。</p>'
                        if answer else '<p>Invalid callback.</p>').encode('utf-8')
                status = '200 OK' if answer else '400 Bad Request'
                conn.sendall((f'HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n'
                              f'Content-Length: {len(page)}\r\nConnection: close\r\nCache-Control: no-store\r\n'
                              "Content-Security-Policy: default-src 'none'; frame-ancestors 'none'\r\n"
                              'Referrer-Policy: no-referrer\r\n\r\n').encode('ascii') + page)
            except OSError:
                pass  # a browser may close its tab after delivering the code
            if answer:
                return answer
    raise AIError('等待浏览器授权超时。请重新登录 ChatGPT')


def browser_grant(host_id, account, cancel, *, enable=False, open_browser=winapi.open_uri):
    """An ephemeral port is open only while the user's system browser returns the OAuth code."""
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    issued = account.get('client_id', '')
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(('127.0.0.1', 0))
            listener.listen(3)
            address = f'127.0.0.1:{listener.getsockname()[1]}'
            redirect = f'http://{address}{CALLBACK}'
            params = {'client_id': issued or DYNAMIC, 'ext_agent_host_id': host_id, 'response_type': 'code',
                      'redirect_uri': redirect, 'scope': SCOPE, 'resource': RESOURCE, 'state': state, 'nonce': nonce,
                      'code_challenge_method': 'S256', 'code_challenge': _challenge(verifier)}
            if not issued:
                params['agent_name_hint'] = '盘序'
            elif enable:
                params['force_reconsent'] = 'true'
            if cancel.is_set():
                raise Cancelled()
            open_browser(AUTHORIZE + '?' + urllib.parse.urlencode(params))
            result = _receive(listener, address, state, cancel)
    except OSError:
        raise AIError('无法打开系统浏览器或接收授权结果。请检查默认浏览器和本机网络') from None
    if cancel.is_set():
        raise Cancelled()
    if 'error' in result:
        if result['error'] == 'access_denied':
            raise AIError('你没有同意这次授权，原有连接保持不变')
        raise AIError('ChatGPT 未完成授权，请确认账号和工作区是否允许使用订阅')
    client_id = result.get('client_id', issued)
    if (not result.get('code') or not _CLIENT.fullmatch(client_id) or client_id == DYNAMIC
            or issued and client_id != issued or result.get('iss', ISSUER) != ISSUER):
        raise AIError('授权结果不完整或与所选账号不符，请重新登录')
    return {'grant_type': 'authorization_code', 'client_id': client_id, 'code': result['code'],
            'code_verifier': verifier, 'redirect_uri': redirect, 'resource': RESOURCE}, nonce


def _auth_request(url, form=None):
    req = urllib.request.Request(url, headers={'User-Agent': f'PanXu/{__version__}', 'Accept': 'application/json'},
                                 data=urllib.parse.urlencode(form).encode('ascii') if form else None)
    if url == REVOKE:
        return send(req, 8, consume=lambda r: r.status == 200)
    return send(req, 15)


def validate_identity(encoded, client_id, nonce, subject='', *, request=_auth_request):
    """Only accept a signature under a published OpenAI signing key, for this registration and attempt."""
    try:
        import jwt
    except ImportError:
        raise AIError('缺少身份校验组件。请安装最新版盘序或更新依赖') from None
    try:
        header = jwt.get_unverified_header(encoded)
        if header.get('alg') != 'RS256' or not header.get('kid'):
            raise ValueError
        keys = [k for k in request(JWKS)['keys'] if k.get('kid') == header['kid']
                and k.get('kty') == 'RSA' and k.get('use', 'sig') == 'sig' and k.get('alg', 'RS256') == 'RS256']
        if len(keys) != 1:
            raise ValueError
        key = jwt.PyJWK.from_dict(keys[0], algorithm='RS256')
        claims = jwt.decode(encoded, key, algorithms=['RS256'], audience=client_id, issuer=ISSUER,
                            options={'require': ['iss', 'aud', 'exp', 'sub', 'iat']})
        if (not claims['sub'] or (subject and claims['sub'] != subject)
                or claims.get('azp', client_id) != client_id
                or (isinstance(claims['aud'], list) and len(claims['aud']) > 1 and 'azp' not in claims)
                or (nonce is not None and not secrets.compare_digest(claims.get('nonce', ''), nonce))):
            raise ValueError
        return claims
    except (jwt.PyJWTError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise AIError('无法验证 ChatGPT 返回的身份、账号或登录时效。原有连接未被替换') from None


def credentials(data, client_id, previous, nonce, *, verify=validate_identity, now=time.time):
    """Only re-use a grant on refresh. A successful sign-in without plan permission cannot run inference."""
    refresh = nonce is None
    try:
        lifetime = int(data['expires_in'])
        if (str(data['token_type']).lower() != 'bearer' or lifetime <= 0 or lifetime > 86400 or
                any(not isinstance(data[k], str) or not re.fullmatch(r'[!-~]{1,65536}', data[k])
                    for k in ('access_token', 'refresh_token'))):
            raise ValueError
        granted = data.get('scope')
        scopes = previous.get('scopes', []) if refresh and granted is None else str(granted or '').split()
        if not refresh or data.get('id_token'):
            claims = verify(data['id_token'], client_id, nonce, previous.get('subject', ''))
            subject = claims['sub']
            email = claims.get('email') or ''
            label = (email.split('@')[0][:1] + '•••@' + email.split('@')[1][:80]
                     if isinstance(email, str) and email.count('@') == 1 and email.isprintable() else 'ChatGPT')
        else:
            subject, label = previous['subject'], previous['label']
        return {'client_id': client_id, 'subject': subject, 'label': label, 'scopes': scopes,
                'access_token': data['access_token'], 'refresh_token': data['refresh_token'],
                'expires_at': now() + lifetime, 'session': previous['session'] if refresh else secrets.token_hex(16)}
    except (ValueError, KeyError, TypeError, OverflowError):
        raise AIError('ChatGPT 授权信息不完整，请重新登录') from None


def refresh(account, *, request=_auth_request):
    updated = request(TOKEN, {'grant_type': 'refresh_token', 'client_id': account['client_id'],
                              'refresh_token': account['refresh_token'], 'resource': RESOURCE})
    return credentials(updated, account['client_id'], account, None)


def revoke(account, *, request=_auth_request):
    """Fixed public endpoint from OpenAI's OIDC discovery. One backoff on a transient outage."""
    for attempt in range(2):
        try:
            return bool(request(REVOKE, {'client_id': account['client_id'], 'token': account['refresh_token'],
                                         'token_type_hint': 'refresh_token'}))
        except AIError as exc:
            if not attempt and getattr(exc, 'status', 500) >= 500:
                time.sleep(0.5)
                continue
            break
    return False
