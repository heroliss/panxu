import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from helpers import TempDirTest
from panxu.ai_health import AIHealth, NOTICE_SECONDS
from panxu.ai_client import AIError
from panxu.settings import Settings
from panxu.api import Backend, Bridge
from panxu import sandbox


class HealthTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.settings = Settings(self.tmp)
        self.calls = []
        self.now = 1000
        self.health = AIHealth(self.settings, lambda ai, key: self.calls.append((ai, key)) or {'model': ai['model'], 'reply': {'ok': True}},
                               clock=lambda: self.now)

    def key(self):
        self.settings.set_secret('ai_key:deepseek', 'test-secret')

    def test_window_poll_reuses_public_health_without_repeated_secret_access(self):
        self.key()
        with patch.object(self.settings, 'get_secret', wraps=self.settings.get_secret) as read:
            first = self.health.status()
            for _ in range(29):
                self.now += 1
                self.assertEqual(first, self.health.status(heartbeat=True))
            self.assertEqual(read.call_count, 1)
            self.now += 1
            self.health.status(heartbeat=True)
            self.assertEqual(read.call_count, 2)
            self.settings.update({'ai': {'model': 'changed'}})
            updated = self.health.status()
            self.assertNotEqual(first['signature'], updated['signature'])
            self.assertEqual(self.health.status(heartbeat=True)['model'], 'changed')
            self.assertEqual(read.call_count, 3)
        self.assertNotIn('test-secret', str(vars(self.health)))
        self.assertFalse(self.calls)

    def test_only_plan_limit_links_to_chatgpt_usage(self):
        error = AIError('test')
        error.status = 429
        self.key()
        self.health.record(self.health.configuration()[0], error)
        self.assertFalse(self.health.status()['plan_limit'])
        self.health.accounts = SimpleNamespace(connection_state=lambda _: ('approved', 0))
        self.settings.update({'ai': {'preset': 'chatgpt', 'chatgpt_account': 'sample', 'model': 'model'}})
        signature = self.health.configuration()[0]
        for status, limited in ((429, True), (401, False), (403, False)):
            error.status = status
            self.health.record(signature, error)
            self.assertIs(self.health.status()['plan_limit'], limited)
        self.health.record(signature)
        self.assertFalse(self.health.status()['plan_limit'])

    def finish(self):
        end = time.time() + 5
        while self.health._running and time.time() < end:
            time.sleep(.01)
        self.assertFalse(self.health._running)
        return self.health.status()

    def test_missing_config_never_probes_and_local_model_does_not_need_a_key(self):
        state = self.health.check()
        self.assertEqual(state['state'], 'unconfigured')
        self.assertIn('API Key', state['message'])
        self.assertEqual(self.calls, [])
        self.settings.update({'ai': {'preset': 'ollama', 'base_url': 'http://127.0.0.1:11434/v1', 'model': 'local'}})
        self.health.check()
        self.assertEqual(self.finish()['state'], 'ready')
        self.assertEqual(len(self.calls), 1)

    def test_model_key_and_endpoint_changes_invalidate_success_but_unrelated_options_do_not(self):
        self.key()
        self.health.check()
        self.assertEqual(self.finish()['state'], 'ready')
        self.settings.update({'ai': {'max_requests': 16}, 'theme': 'dark'})
        self.assertEqual(self.health.status()['state'], 'ready')
        for changes in ({'model': 'another'}, {'base_url': 'https://test.invalid/v1'}, {'json_mode': False}):
            self.settings.update({'ai': changes})
            if 'base_url' in changes:
                self.assertEqual(self.health.status()['state'], 'unconfigured')
                self.assertEqual(self.health.configuration()[2], '')
                self.settings.set_secret('ai_key:deepseek', 'separate-endpoint')
            self.assertEqual(self.health.status()['state'], 'untested')
            self.health.test()
        self.settings.set_secret('ai_key:deepseek', 'other-key')
        self.assertEqual(self.health.status()['state'], 'untested')

    def test_probe_is_async_coalesced_and_stale_result_does_not_certify_new_config(self):
        self.key()
        entered, release = threading.Event(), threading.Event()
        def probe(ai, key):
            self.calls.append(ai['model'])
            entered.set()
            release.wait(3)
        self.health.probe = probe
        self.health.check()
        self.assertTrue(entered.wait(2))
        for _ in range(5):
            self.assertEqual(self.health.check(force=True)['state'], 'checking')
        self.settings.update({'ai': {'model': 'new'}})
        self.assertEqual(self.health.status()['state'], 'untested')
        release.set()
        self.assertEqual(self.finish()['state'], 'untested')
        self.assertEqual(len(self.calls), 1)

    def test_new_probe_queued_during_old_config_is_checked_without_parallel_requests(self):
        self.key()
        entered, release = threading.Event(), threading.Event()
        def probe(ai, key):
            self.calls.append(ai['model'])
            entered.set()
            release.wait(3)
        self.health.probe = probe
        self.health.check()
        self.assertTrue(entered.wait(2))
        self.settings.update({'ai': {'model': 'new'}})
        self.health.check()
        release.set()
        self.assertEqual(self.finish()['model'], 'new')
        self.assertEqual(self.calls[-1], 'new')
        self.assertEqual(len(self.calls), 2)

    def test_reminder_ack_persists_for_one_day_and_never_exposes_key(self):
        state = self.health.status()
        self.assertTrue(state['notice_due'])
        self.health.acknowledge(state['signature'])
        self.assertFalse(AIHealth(Settings(self.tmp), self.health.probe, clock=lambda: self.now).status()['notice_due'])
        self.now += NOTICE_SECONDS + 1
        self.assertTrue(self.health.status()['notice_due'])
        self.key()
        exc = AIError('server echoed test-secret')
        exc.status = 401
        self.health.probe = lambda *args: (_ for _ in ()).throw(exc)
        self.health.check()
        state = self.finish()
        self.assertTrue(state['notice_due'])
        self.assertEqual(state['state'], 'error')
        self.assertNotIn('test-secret', str(state))
        self.assertIn('无效', state['message'])
        self.health.acknowledge(state['signature'])
        self.assertFalse(self.health.status()['notice_due'])
        exc.status = 402
        self.health.check(force=True)
        self.assertTrue(self.finish()['notice_due'], 'a different failure needs fresh guidance')
        self.assertEqual(self.health.error_text(TimeoutError())[0], '模型连接超时')

    def test_actual_model_requests_update_health_and_stale_client_is_ignored(self):
        self.key()
        client = SimpleNamespace(complete=lambda *a: 'ok', model='m', usage=SimpleNamespace(requests=0))
        observed = self.health.observe(client)
        self.assertEqual(observed.complete('a'), 'ok')
        self.assertEqual(self.health.status()['state'], 'ready')
        client.complete = lambda *a: (_ for _ in ()).throw(AIError('offline'))
        with self.assertRaises(AIError): observed.complete('a')
        self.assertEqual(self.health.status()['state'], 'error')
        self.settings.update({'ai': {'model': 'different'}})
        client.complete = lambda *a: 'ok'
        observed.complete('a')
        self.assertEqual(self.health.status()['state'], 'untested')

    def test_real_reply_wins_over_a_late_startup_timeout(self):
        self.key()
        started, release = threading.Event(), threading.Event()
        def timeout(*_):
            started.set()
            release.wait(3)
            raise TimeoutError()
        self.health.probe = timeout
        self.health.check(startup=True)
        self.assertTrue(started.wait(1))
        self.health.observe(SimpleNamespace(complete=lambda: 'ok')).complete()
        success = self.health.status()
        release.set()
        self.assertEqual(self.finish(), success)
        self.assertEqual(success['state'], 'ready')

    def test_pending_probe_rechecks_destination_before_using_credentials(self):
        self.key()
        started, release = threading.Event(), threading.Event()
        def probe(ai, key):
            self.calls.append(ai['model'])
            started.set()
            release.wait(3)
        self.health.probe = probe
        original = self.settings.get()['ai']['model']
        self.health.check()
        self.assertTrue(started.wait(1))
        self.settings.update({'ai': {'model': 'superseded'}})
        self.health.check()
        self.assertNotIn('test-secret', repr(self.health._pending))
        self.settings.update({'ai': {'model': 'latest'}})
        release.set()
        self.assertEqual(self.finish()['state'], 'untested')
        self.assertEqual(self.calls, [original])

    def test_paused_subscription_after_restart_does_not_require_a_network_probe(self):
        self.settings.update({'ai': {'preset': 'chatgpt', 'model': 'sample', 'chatgpt_account': 'sample'}})
        pause = [429]
        self.health.accounts = SimpleNamespace(connection_state=lambda _: ('demo-marker', pause[0]))
        def retry(ai, key):
            self.assertTrue(ai['_manual_test'])
            self.calls.append(key)
            pause[0] = 0
            self.assertEqual(self.health.status()['state'], 'checking')
            return {'reply': {'ok': True}}
        self.health.probe = retry
        first = self.health.check(startup=True)
        self.assertTrue(first['plan_limit'])
        self.assertEqual(first['state'], 'error')
        self.assertIsNone(first['checked_at'])
        self.assertFalse(self.calls)
        self.assertNotIn('demo-marker', repr(first))
        self.assertTrue(self.health.test()['reply']['ok'])
        self.assertEqual(self.health.status()['state'], 'ready')
        self.assertEqual(len(self.calls), 1)

    def test_local_failure_does_not_strand_a_check_or_disclose_error_text(self):
        self.key()
        with patch.object(self.health, '_probe_once', side_effect=OSError('sensitive')):
            self.health.check()
            state = self.finish()
        self.assertEqual(state['state'], 'error')
        self.assertNotIn('sensitive', repr(state))
        self.assertTrue(self.health.test()['reply']['ok'])


class HealthApiTest(TempDirTest):
    def test_restart_preserves_separate_preferences_and_bills_at_most_once_on_start(self):
        base = os.path.join(self.tmp, 'restart')
        def reopen():
            app = Backend(base, env=self.posix_env())
            self.addCleanup(app.jobs.stop)
            app.ai_health.probe = lambda *args: calls.append(1) or {'reply': {'ok': True}}
            return app
        calls = []
        app = reopen()
        app.m_settings_save({'ai': {'preset': 'ollama', 'model': 'test'}})
        app.m_settings_save({'checkup': {'use_ai': True}})
        self.assertTrue(app.m_ai_test()['reply']['ok'])
        app = reopen()
        self.assertIs(app.settings.get()['checkup']['use_ai'], True)
        self.assertIs(app.settings.get()['ai_check_on_start'], False)
        # A disabled UI starts with a local status call, then may reload after
        # opt-in. The paid probe still has to wait for the next process.
        self.assertEqual(app.m_ai_health()['state'], 'untested')
        self.assertFalse(Bridge(app).call('ai_health_check', {'manual': 'false'})['ok'])
        self.assertFalse(Bridge(app).call('settings_save', {'changes': {'ai_check_on_start': 'true'}})['ok'])
        app.m_settings_save({'ai_check_on_start': True})
        self.assertEqual(app.m_ai_health_check()['state'], 'untested')
        self.assertEqual(len(calls), 1)
        app.m_ai_test()
        self.assertEqual(len(calls), 2)
        app = reopen()
        for _ in range(5):
            app.m_ai_health_check()
        with app.ai_health._done:
            self.assertTrue(app.ai_health._done.wait_for(lambda: not app.ai_health._running, timeout=3))
        self.assertEqual(app.m_ai_health_check()['state'], 'ready')
        self.assertEqual(len(calls), 3)
        self.assertTrue(app.settings.get()['checkup']['use_ai'])
        self.assertFalse(app.settings.get()['ai']['send_file_content'])

    def test_invalid_saved_preference_never_enables_startup(self):
        from panxu.settings import merge_settings, DEFAULTS
        for value in ['false', 'true', None, 1, [], {}]:
            self.assertIs(merge_settings(DEFAULTS, {'ai_check_on_start': value})['ai_check_on_start'], False)

    def test_remember_model_per_service_but_never_copy_permissions_or_key(self):
        base = os.path.join(self.tmp, 'data')
        backend = Backend(base, env=self.posix_env())
        self.addCleanup(backend.jobs.stop)
        old = backend.settings.get()['ai']
        model = 'custom-disk-model'
        backend.m_settings_save({'ai': {'model': model, 'send_file_content': True}})
        settings = backend.m_save_model_key('deepseek', 'fixture-only-private', old['base_url'])['settings']
        self.assertFalse(settings['ai_check_on_start'] or settings['ai']['send_file_content'] or settings['checkup']['use_ai'])
        backend.m_settings_save({'ai': {'preset': 'ollama', 'model': 'local-demo'}})
        restarted = Backend(base, env=self.posix_env())
        self.addCleanup(restarted.jobs.stop)
        restored = restarted.m_settings_save({'ai': {'preset': 'deepseek'}})
        self.assertTrue(restored['has_key'])
        self.assertNotIn('fixture-only-private', str(restored))
        self.assertEqual(restored['settings']['ai']['model'], model)
        self.assertFalse(restored['settings']['checkup']['use_ai'])
        local = restarted.m_settings_save({'ai': {'preset': 'ollama'}})
        self.assertEqual(local['settings']['ai']['model'], 'local-demo')
        self.assertFalse(local['has_key'])

    def test_api_key_never_follows_a_change_of_origin_port_or_api_path(self):
        from panxu.api import UserError
        backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        self.addCleanup(backend.jobs.stop)
        url = 'https://provider.invalid/v1'
        preset = {'preset': 'custom', 'base_url': url, 'model': 'demo'}
        backend.m_settings_save({'ai': preset})
        self.assertTrue(backend.m_set_api_key('custom', 'first', url))
        backend.m_settings_save({'ai_check_on_start': True, 'checkup': {'use_ai': True}, 'ai': {'send_file_content': True}})
        for other in ('https://other.invalid/v1', 'https://provider.invalid:3001/v1', url + '/alternate'):
            changed = backend.m_settings_save({'ai': {'base_url': other}})
            self.assertFalse(changed['has_key'])
            self.assertFalse(changed['settings']['ai_check_on_start'])
            self.assertFalse(changed['settings']['checkup']['use_ai'])
            self.assertFalse(changed['settings']['ai']['send_file_content'])
            with self.assertRaises(UserError):
                backend.m_set_api_key('custom', 'stale-input', url)
            self.assertTrue(backend.m_set_api_key('custom', 'second', other))
        self.assertEqual(backend.settings.get_secret('ai_key:custom', ai=preset), 'first')
        self.assertTrue(backend.m_settings_save({'ai': {'base_url': url + '/'}})['has_key'])
        self.assertEqual(backend.ai_health.configuration()[2], 'first')
        with self.assertRaises(UserError):
            backend.m_settings_save({'ai': {'base_url': url + '?token=invalid'}})
        self.assertFalse(backend.m_settings_save({'ai': {'preset': 'local'}})['has_key'])
        self.assertEqual(backend.ai_health.configuration()[2], '')

    def test_probe_with_real_transport_for_openai_and_anthropic_against_fake_server(self):
        from http.server import HTTPServer
        from test_ai import FakeHandler, chat
        server = HTTPServer(('127.0.0.1', 0), FakeHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        try:
            for protocol in ('openai', 'anthropic'):
                backend.settings.update({'ai': {'preset': 'custom', 'model': 'fake', 'protocol': protocol,
                    'base_url': f'http://127.0.0.1:{server.server_port}/v1'}})
                backend.settings.set_secret('ai_key:custom', 'fake-key')
                FakeHandler.seen = []
                FakeHandler.replies = [chat('{"ok":true}')] if protocol == 'openai' else [
                    (200, {'content': [{'type': 'text', 'text': '{"ok":true}'}], 'usage': {}})]
                self.assertEqual(backend.m_ai_test()['reply'], {'ok': True})
                self.assertEqual(backend.ai_health.status()['state'], 'ready')
                req = FakeHandler.seen[0]
                self.assertEqual(req['path'], '/v1/chat/completions' if protocol == 'openai' else '/v1/messages')
                self.assertEqual(req['body']['max_tokens'], 64)
                self.assertEqual(req['body']['messages'][-1]['content'], '请回复 {"ok": true}')
                self.assertNotIn('USERPROFILE', str(req['body']))
        finally:
            server.shutdown()
            thread.join(2)
            server.server_close()

    def test_sandbox_probe_cannot_reach_network_and_never_blocks_file_jobs(self):
        sb = sandbox.Sandbox(os.path.join(self.tmp, 'sb'))
        backend = Backend(os.path.join(self.tmp, 'data'), sandbox=sb)
        self.addCleanup(sandbox.deactivate)
        self.addCleanup(backend.jobs.stop)
        backend.settings.set_secret('ai_key:deepseek', 'fake')
        bridge = Bridge(backend)
        job = backend.jobs.start('checkup', lambda j: j.cancel.wait(5))
        with patch('panxu.ai_client.client_from_settings', side_effect=AssertionError('no network')):
            self.assertTrue(bridge.call('ai_health_check')['ok'])
            self.assertEqual(bridge.call('ai_test')['data']['reply'], {'ok': True})
        self.assertEqual(bridge.call('activity')['data']['jobs'][0]['id'], job)
        self.assertEqual(bridge.call('ai_health')['data']['state'], 'ready')

    def test_real_probe_uses_only_fixed_message_and_short_budget(self):
        backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        seen = []
        fake = SimpleNamespace(model='m', max_tokens=999, usage=SimpleNamespace(as_dict=lambda: {'requests': 1}),
                               complete=lambda *a, **kw: seen.append((a, kw)) or '{"ok": true}')
        with patch('panxu.ai_client.client_from_settings', return_value=fake) as factory:
            backend._probe_ai({'timeout': 120}, 'fake')
        self.assertEqual(factory.call_args.args[0]['timeout'], 12)
        self.assertEqual(fake.max_tokens, 64)
        self.assertEqual(seen[0][0], ('你是连接测试助手。只输出 JSON。', '请回复 {"ok": true}'))
        fake.complete = lambda *a, **k: '{"ok": false}'
        with patch('panxu.ai_client.client_from_settings', return_value=fake), self.assertRaises(AIError):
            backend._probe_ai({'timeout': 120}, 'fake')
