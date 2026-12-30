"""Sign-in, local secret isolation and plan usage with an in-process issuer and a fake browser."""
import io
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from helpers import TempDirTest

from panxu import chatgpt_auth as auth, fsops, sandbox, winapi
from panxu.ai_client import AIError
from panxu.api import Backend, Bridge, UserError
from panxu.chatgpt_accounts import Accounts, Vault
from panxu.chatgpt_client import ChatGPTClient, stream_result


class BrowserTest(unittest.TestCase):
    def test_return_page_is_static_private_and_distinguishes_cancellation(self):
        for answer, title in ((None, '链接已失效'), ({'error': 'access_denied'}, '已取消'),
                              ({'error': 'unknown'}, '授权未完成'), ({'code': 'sensitive-code'}, '返回盘序')):
            with self.subTest(title=title):
                if answer:
                    answer['state'] = 'sensitive-state'
                    answer['error_description'] = '<script>private_input()</script>'
                headers, page = auth.chatgpt_callback.response(answer).split(b'\r\n\r\n', 1)
                self.assertIn(title, page.decode('utf-8'))
                self.assertNotIn(b'sensitive-', page)
                self.assertNotIn(b'private_input', page)
                self.assertNotIn(b'http:', page)
                self.assertNotIn(b'https:', page)
                self.assertIn(b'history.replaceState', page)
                self.assertIn(f'Content-Length: {len(page)}'.encode(), headers)
                self.assertIn(b'Cache-Control: no-store', headers)
                self.assertIn(b'Referrer-Policy: no-referrer', headers)
                self.assertIn(b"script-src 'sha256-", headers)
                self.assertIn(b"default-src 'none'", headers)
                self.assertNotIn(b'unsafe-inline', headers)

    def attempt(self, account, reply, enable=False):
        seen = {}
        responses = []
        threads = []

        def open_browser(url):
            base, query = url.split('?', 1)
            self.assertEqual(base, auth.AUTHORIZE)
            seen.update(dict(urllib.parse.parse_qsl(query)))
            self.assertRegex(seen['redirect_uri'], r'^http://127\.0\.0\.1:\d+/auth/callback$')

            def redirect():
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                for suffix in ('?code=stale&state=old',
                               '?state=' + seen['state'] + '&state=old',
                               '?' + urllib.parse.urlencode({**reply, 'state': seen['state']})):
                    try:
                        with opener.open(seen['redirect_uri'] + suffix, timeout=3) as resp:
                            responses.append((resp.status, resp.read()))
                    except urllib.error.HTTPError as exc:
                        with exc:
                            responses.append((exc.code, exc.read()))
            threads.append(threading.Thread(target=redirect, daemon=True))
            threads[-1].start()

        cancel = threading.Event()
        timer = threading.Timer(6, cancel.set)
        timer.start()
        try:
            form, nonce = auth.browser_grant('host', account, cancel, enable=enable, open_browser=open_browser)
        finally:
            timer.cancel()
            for t in threads:
                t.join(3)
        self.assertEqual([s for s, _ in responses], [400, 400, 200])
        self.assertNotIn(b'private-code', responses[-1][1])
        self.assertEqual(seen['nonce'], nonce)
        self.assertEqual(seen['resource'], auth.RESOURCE)
        self.assertEqual(form['redirect_uri'], seen['redirect_uri'])
        self.assertEqual(auth._challenge(form['code_verifier']), seen['code_challenge'])
        self.assertEqual(seen['code_challenge_method'], 'S256')
        self.assertEqual(form['client_id'], 'issued')
        self.assertEqual(form['code'], 'private-code')
        self.assertIn(auth.DIRECT, seen['scope'])
        self.assertNotIn('client_secret', form)
        return seen

    def test_dynamic_then_issued_client_and_fresh_state(self):
        first = self.attempt({}, {'client_id': 'issued', 'code': 'private-code'})
        second = self.attempt({'client_id': 'issued'}, {'code': 'private-code'}, enable=True)
        self.assertEqual(first['client_id'], auth.DYNAMIC)
        self.assertEqual(first['agent_name_hint'], '盘序')
        self.assertNotIn('force_reconsent', first)
        self.assertNotIn('agent_name_hint', second)
        self.assertEqual(second['force_reconsent'], 'true')
        self.assertEqual(second['client_id'], 'issued')
        for k in ('state', 'nonce', 'code_challenge'):
            self.assertNotEqual(first[k], second[k])

    def test_wrong_host_wrong_method_or_request_path_ignored(self):
        request = b'GET /auth/callback?state=ok HTTP/1.1\r\nHost: 127.0.0.1:123\r\n\r\n'
        for key, value in ((b'GET', b'POST'), (b'127.0.0.1', b'localhost'), (b'callback', b'callback/')):
            self.assertIsNone(auth._callback(request.replace(key, value), '127.0.0.1:123', 'ok'))

    def test_denial_mismatched_client_missing_issuance_and_cancel(self):
        with self.assertRaisesRegex(AIError, '没有同意'):
            self.attempt({}, {'error': 'access_denied', 'code': 'private-code'})
        for reply in ({'code': 'private-code'}, {'client_id': auth.DYNAMIC, 'code': 'private-code'}):
            with self.assertRaises(AIError):
                self.attempt({}, reply)
        with self.assertRaises(AIError):
            self.attempt({'client_id': 'issued'}, {'client_id': 'wrong', 'code': 'private-code'})
        cancel = threading.Event()
        with self.assertRaises(fsops.Cancelled):
            auth.browser_grant('host', {}, cancel, open_browser=lambda url: cancel.set())


def issued(**changes):
    return {'id_token': 'demo-id', 'refresh_token': 'demo-renew', 'access_token': 'demo-bearer',
            'scope': auth.SCOPE, 'token_type': 'Bearer', 'expires_in': 3600, **changes}


class IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _, cls.key = cls.keys(cls.signer)

    @staticmethod
    def keys(signer):
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signer.public_key()))
        return signer, {**public, 'kid': 'test', 'use': 'sig', 'alg': 'RS256'}

    def token(self, **overrides):
        now = int(time.time())
        return jwt.encode({'sub': 'person', 'iat': now, 'exp': now + 180, 'aud': 'issued', 'iss': auth.ISSUER,
                           'nonce': 'attempt', **overrides}, self.signer, algorithm='RS256', headers={'kid': 'test'})

    def test_signature_subject_issuer_audience_expiry_nonce(self):
        def verify(token, key=self.key):
            def issuer(url):
                self.assertEqual(url, auth.JWKS)
                return {'keys': [key]}
            return auth.validate_identity(token, 'issued', 'attempt', 'person', request=issuer)

        self.assertEqual(verify(self.token())['sub'], 'person')
        for changes in ({'nonce': 'old'}, {'sub': 'other'}, {'iss': 'https://wrong.invalid'}, {'aud': 'other'},
                        {'exp': int(time.time()) - 120}, {'azp': 'other'}, {'aud': ['issued', 'other']}):
            with self.subTest(changes=changes), self.assertRaises(AIError):
                verify(self.token(**changes))
        with self.assertRaises(AIError):
            verify(self.token(), self.keys(rsa.generate_private_key(public_exponent=65537, key_size=2048))[1])
        with self.assertRaises(AIError):
            verify(self.token(), {**self.key, 'kid': 'other'})

    def test_scope_and_refresh(self):
        account = auth.credentials(issued(scope='openid'), 'issued', {}, 'attempt',
                                   verify=lambda *a: {'sub': 'subject', 'email': 'person@example.org'})
        self.assertNotIn('person', account['label'])
        self.assertNotIn('id_token', account)
        self.assertNotIn(auth.DIRECT, account['scopes'])

        def rotate(url, form):
            self.assertEqual(url, auth.TOKEN)
            self.assertEqual(form, {'grant_type': 'refresh_token', 'client_id': 'issued',
                                    'refresh_token': 'demo-renew', 'resource': auth.RESOURCE})
            return {'expires_in': 3600, 'token_type': 'Bearer', 'refresh_token': 'next', 'access_token': 'new'}

        updated = auth.refresh(account, request=rotate)
        self.assertEqual(updated['refresh_token'], 'next')
        self.assertEqual(updated['scopes'], ['openid'])
        self.assertEqual(updated['session'], account['session'])
        for changes in ({'access_token': 'invalid\n'}, {'refresh_token': ''}, {'expires_in': 0}):
            with self.assertRaises(AIError):
                auth.credentials(issued(**changes), 'issued', {}, 'attempt')

    def test_revocation_uses_refresh_token_and_returns_failure_on_outage(self):
        seen = []

        def fail(url, form):
            seen.append((url, form))
            raise AIError('outage')

        with patch('panxu.chatgpt_auth.time.sleep'):
            self.assertFalse(auth.revoke({'client_id': 'issued', 'refresh_token': 'fixture'}, request=fail))
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], (auth.REVOKE, {'client_id': 'issued', 'token': 'fixture',
                                                'token_type_hint': 'refresh_token'}))


class MemoryVault:
    def __init__(self):
        self.data = {'accounts': {}}
        self.lock = threading.Lock()

    @contextmanager
    def edit(self):
        with self.lock:
            yield self.data

    def read(self):
        return self.data


class AccountTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.vault = MemoryVault()
        self.manager = Accounts(self.vault)
        self.hosts = []

    def login(self, ident='', name='one', scope=auth.SCOPE):
        def grant(host, account, cancel, enable):
            self.hosts.append(host)
            return {'client_id': name}, 'attempt'
        credentials = auth.credentials

        def validated(*args):
            return credentials(*args, verify=lambda *a: {'sub': 'subject', 'email': 'someone@example.org'})

        with patch.object(auth, 'credentials', side_effect=validated):
            return self.manager.login(ident, threading.Event(), grant=grant, exchange=lambda *a: issued(scope=scope))

    def test_permission_separate_from_login_multiple_accounts_and_reentry(self):
        self.assertFalse(self.login(scope='openid')['welcome'])
        self.assertFalse(self.manager.status()['accounts'][0]['enabled'])
        ident = self.manager.status()['accounts'][0]['id']
        self.assertFalse(self.manager.marker(ident))
        result = self.login(ident)
        self.assertTrue(result['welcome'])
        self.assertNotIn('someone', str(result))
        self.assertNotIn('demo-', str(result))
        self.assertNotIn('subject', str(result))
        other = self.login(name='two')
        self.assertFalse(other['welcome'])
        self.assertEqual(len(other['accounts']), 2)
        old = self.manager.marker(ident)
        self.assertTrue(old)
        with self.assertRaises(AIError):
            self.manager.token(other['selected'], old)
        with patch.object(auth, 'revoke', return_value=False):
            logged_out = self.manager.logout(ident)
        self.assertFalse(logged_out['revoked'])
        self.assertEqual(set(self.vault.data['accounts'][ident]), {'client_id', 'subject', 'label'})
        self.assertFalse(self.manager.marker(ident))
        self.assertTrue(self.manager.marker(other['selected']))
        self.assertFalse(self.login(ident)['welcome'])
        self.assertNotEqual(old, self.manager.marker(ident))
        with self.assertRaises(AIError):
            self.manager.token(ident, old)
        self.assertEqual(len(set(self.hosts)), 1)
        self.assertTrue(self.hosts[0].startswith('urn:uuid:'))

    def test_expired_authorization_code_gets_one_fresh_attempt_with_same_issued_id(self):
        selected, codes = [], []
        expired = AIError('expired')
        expired.invalid_grant = True

        def grant(host, account, cancel, enable):
            selected.append(account.get('client_id'))
            return {'client_id': 'issued', 'code': str(len(selected))}, 'nonce-' + str(len(selected))

        def exchange(url, form):
            codes.append(form['code'])
            raise expired

        with self.assertRaisesRegex(AIError, '失效'):
            self.manager.login('', threading.Event(), grant=grant, exchange=exchange)
        self.assertEqual(selected, [None, 'issued'])
        self.assertEqual(codes, ['1', '2'])
        self.assertEqual(self.manager.status()['accounts'], [])
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(fsops.Cancelled):
            self.manager.login('', cancelled, grant=grant, exchange=exchange)
        self.assertEqual(len(codes), 2)

    def test_simultaneous_refresh_rotates_once_and_failed_refresh_distinguishes_outage(self):
        ident = self.login()['selected']
        marker = self.manager.marker(ident)
        row = self.vault.data['accounts'][ident]
        row['expires_at'] = 0
        results = []
        with patch.object(auth, 'refresh', return_value={**row, 'expires_at': time.time() + 900,
                                                       'access_token': 'new', 'refresh_token': 'replacement'}) as renew:
            threads = [threading.Thread(target=lambda: results.append(self.manager.token(ident, marker))) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(3)
        self.assertEqual(results, ['new'] * 3)
        self.assertEqual(renew.call_count, 1)
        self.assertEqual(self.vault.data['accounts'][ident]['refresh_token'], 'replacement')
        self.vault.data['accounts'][ident]['expires_at'] = 0
        for invalid in (False, True):
            exc = AIError('failure')
            exc.invalid_grant = invalid
            with patch.object(auth, 'refresh', side_effect=exc), self.assertRaises(AIError):
                self.manager.token(ident, marker)
            self.assertEqual(bool(self.manager.marker(ident)), not invalid)

    @unittest.skipUnless(winapi.IS_WINDOWS, 'requires Windows DPAPI')
    def test_windows_encrypted_storage_survives_reopen_and_refuses_plaintext_or_foreign_account(self):
        vault = Vault(self.tmp)
        with vault.edit() as state:
            state['accounts']['id'] = {'refresh_token': 'simulated-private-value'}
        path = Path(vault.path)
        self.assertNotIn(b'simulated-private-value', path.read_bytes())
        self.assertEqual(Vault(self.tmp).read()['accounts']['id']['refresh_token'], 'simulated-private-value')
        with patch('panxu.paths.is_foreign_user', return_value=True), self.assertRaises(AIError):
            vault.read()
        with patch('panxu.winapi.protect_secret', return_value=(b'secret', 'plain')), self.assertRaises(AIError):
            with vault.edit() as state:
                state['new'] = True
        self.assertNotIn('new', vault.read())

    def client(self, purpose='classify'):
        ident = self.login()['selected']
        ai = {'preset': 'chatgpt', 'chatgpt_account': ident, 'base_url': 'https://untrusted.invalid', 'model': 'sample'}
        return ChatGPTClient(ai, self.manager, self.manager.marker(ident), purpose)

    def test_model_order_visible_names_and_restricted_responses_payload(self):
        client = self.client()
        seen = []

        def send(request, timeout, **kwargs):
            self.assertEqual(request.get_header('Authorization'), 'Bearer demo-bearer')
            seen.append(request)
            if request.get_method() == 'GET':
                return {'models': [{'visibility': 'list', 'slug': 'new', 'display_name': 'Latest'},
                                   {'visibility': 'hidden', 'slug': 'skip'}, {'visibility': 'list', 'slug': 'fast'}]}
            return kwargs['consume'](io.BytesIO(
                b'data: {"type":"response.output_text.delta","delta":"{\\"ok\\":true}"}\r\n\r\n'
                b'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":4}}}\n\n'))

        with patch('panxu.chatgpt_client.send', side_effect=send):
            self.assertEqual(client.list_models(), [{'id': 'new', 'name': 'Latest'}, {'id': 'fast', 'name': 'fast'}])
            self.assertTrue(client.complete_json('sys', 'ask')['ok'])
        self.assertEqual([r.full_url for r in seen], [auth.RESOURCE + '/models', auth.RESOURCE + '/responses'])
        self.assertEqual(json.loads(seen[1].data), {'instructions': 'sys', 'input': [{'role': 'user', 'content': 'ask'}],
                                                     'model': 'sample', 'stream': True, 'store': False})
        self.assertEqual(client.usage.input_tokens, 4)

    def test_subscription_limit_pauses_following_calls_no_other_account_or_key(self):
        client = self.client()
        error = AIError('fixture')
        error.status = 429
        with patch('panxu.chatgpt_client.send', side_effect=error) as transport:
            for _ in range(2):
                with self.assertRaisesRegex(AIError, '暂停') as error_info:
                    client.complete('sys', 'ask')
                self.assertEqual(error_info.exception.status, 429)
        self.assertEqual(transport.call_count, 1)
        self.assertTrue(self.manager.status()['accounts'][0]['paused'])
        self.assertEqual(self.manager.status()['accounts'][0]['pause_code'], 429)
        self.assertEqual(self.manager.connection_state(client.ident), (client.marker, 429))
        self.assertEqual(self.manager.connection_state('not-a-login'), ('', 0))
        self.assertTrue(self.manager.token(client.ident, client.marker, test=True))

    def test_permissions_are_not_reported_as_billing_limits_after_pause(self):
        client = self.client()
        for status in (401, 403):
            error = AIError('fixture')
            error.status = status
            with patch('panxu.chatgpt_client.send', side_effect=error) as transport:
                for _ in range(2):
                    with self.assertRaises(AIError) as caught:
                        client.complete('sys', 'ask')
                    self.assertEqual(caught.exception.status, status)
                    self.assertNotIn('管理用量', str(caught.exception))
                self.assertEqual(transport.call_count, 1)
            self.assertEqual(self.manager.status()['accounts'][0]['pause_code'], status)
            self.manager.pause(client.ident, client.marker, 0)
            self.assertEqual(self.manager.status()['accounts'][0]['pause_code'], 0)
            self.assertEqual(self.manager.connection_state(client.ident), (client.marker, 0))

    def test_only_completed_output_and_no_partial_json(self):
        def read(*events):
            return stream_result(io.BytesIO(b''.join(b'data: ' + json.dumps(e).encode() + b'\n\n' for e in events)),
                                 time.monotonic() + 5)
        delta = {'type': 'response.output_text.delta', 'delta': '{"ok":true}'}
        for end in ['response.failed', 'response.incomplete', 'error', 'response.cancelled', 'unknown']:
            with self.assertRaises(AIError):
                read(delta, {'type': end})
        with self.assertRaises(AIError):
            read(delta)
        for output in (42, {}, [], [None], [{'type': 'function_call'}],
                       [{'type': 'message', 'content': 'bad'}],
                       [{'type': 'message', 'content': [{'type': 'refusal'}]}]):
            with self.subTest(output=output), self.assertRaises(AIError):
                read(delta, {'type': 'response.completed', 'response': {'status': 'completed', 'output': output}})
        with self.assertRaises(AIError):
            read(delta, {'type': 'response.output_text.delta', 'delta': []},
                 {'type': 'response.completed', 'response': {'status': 'completed'}})
        self.assertEqual(read(delta, {'type': 'response.completed', 'response': {'status': 'completed', 'output': [
            {'type': 'message', 'content': [{'type': 'output_text', 'text': 'done'}]}]}})[0], 'done')


class SubscriptionBridgeTest(TempDirTest):
    def test_sandbox_flow_does_not_open_browser_read_vault_or_reach_network(self):
        sb = sandbox.Sandbox(os.path.join(self.tmp, 'sandbox'))
        backend = Backend(os.path.join(self.tmp, 'data'), sandbox=sb)
        self.addCleanup(sandbox.deactivate)
        self.addCleanup(backend.jobs.stop)
        bridge = Bridge(backend)

        def job(name, args=None):
            result = bridge.call(name, args)
            self.assertTrue(result['ok'], result)
            for _ in range(150):
                state = backend.m_job(result['data'])
                if state['status'] != 'running':
                    self.assertEqual(state['status'], 'done', state)
                    return state['result']
                time.sleep(0.01)
            self.fail('job timed out')

        with patch('panxu.chatgpt_accounts.Vault.read', side_effect=AssertionError), \
                patch('panxu.chatgpt_client.send', side_effect=AssertionError), \
                patch('panxu.winapi.open_uri', side_effect=AssertionError):
            initial = backend.m_settings_save({'ai': {'preset': 'chatgpt', 'model': '', 'base_url': 'http://example'}})
            self.assertFalse(initial['has_login'])
            self.assertFalse(initial['settings']['ai_check_on_start'])
            self.assertFalse(initial['settings']['checkup']['use_ai'])
            self.assertEqual(initial['settings']['ai']['base_url'], auth.RESOURCE)
            self.assertEqual(backend.m_ai_health_check()['state'], 'unconfigured')
            with self.assertRaises(UserError):
                backend.m_ai_models()
            with self.assertRaises(UserError):
                backend.m_set_api_key('chatgpt', 'unused')
            account = job('chatgpt_login')['selected']
            result = backend.m_settings_save({'ai': {'chatgpt_account': account}})
            self.assertTrue(result['has_login'])
            self.assertFalse(result['has_key'])
            model = backend.m_ai_models()[0]['id']
            backend.m_settings_save({'ai': {'model': model}})
            self.assertTrue(backend.m_ai_test()['reply']['ok'])
            self.assertEqual(backend.m_ai_health()['state'], 'ready')
            sample = backend.m_ai_sample_preview()
            self.assertTrue(sample['simulated'])
            self.assertEqual(len(sample['groups']), 3)
            advice = job('ai_sample_review', {'signature': sample['signature']})
            self.assertEqual((advice['answered'], advice['requests'], advice['errors']), (6, 1, []))
            self.assertIsNone(backend.dups)
            self.assertEqual(backend.m_ai_cache_info()['entries'], 0)
            backend.m_settings_save({'ai': {'model': 'demo-fast'}})
            with self.assertRaises(UserError):
                backend.m_ai_sample_review(sample['signature'])
            self.assertTrue(backend.m_open_ai_page('usage')['simulated'])
            with self.assertRaises(UserError):
                backend.m_open_ai_page('https://evil.invalid')
            backend.m_settings_save({'ai_check_on_start': True, 'checkup': {'use_ai': True},
                                     'ai': {'send_file_content': True}})
            other = job('chatgpt_login')['selected']
            self.assertTrue(job('chatgpt_logout', {'account': other})['revoked'])
            self.assertTrue(backend.settings.get()['ai']['send_file_content'])
            self.assertTrue(job('chatgpt_logout', {'account': account})['revoked'])
            self.assertEqual(backend.m_ai_health()['state'], 'unconfigured')
            after = backend.settings.get()
            self.assertFalse(after['ai_check_on_start'] or after['checkup']['use_ai'] or after['ai']['send_file_content'])
            self.assertEqual(job('chatgpt_login', {'account': account})['selected'], account)
            again = backend.m_settings_save({'ai': {'chatgpt_account': account}})['settings']
            self.assertFalse(again['ai_check_on_start'] or again['checkup']['use_ai'] or again['ai']['send_file_content'])
            with self.assertRaises(UserError):
                backend.m_settings_save({'ai': {'preset': 'lmstudio', 'base_url': 'https://remote.invalid'}})
            backend.m_settings_save({'ai': {'preset': 'lmstudio', 'base_url': 'http://localhost:1234/v1', 'model': ''}})
            self.assertTrue(backend.m_ai_models())
