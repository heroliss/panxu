import json
from pathlib import Path
import threading
import time
from unittest.mock import patch

from helpers import TempDirTest, WIN_ENV
from panxu import ai_client, analyst, checkup, fsops, review_sample
from panxu.review_budget import ReviewBudget, request_limit
from panxu.chatgpt_client import ChatGPTClient


class ReviewBoundaries(TempDirTest):
    def test_whole_groups_only_and_second_run_advances_past_cache(self):
        from panxu.sandbox import DemoModel
        cache = analyst.VerdictCache(str(Path(self.tmp) / 'cache.json'))
        reviewer = analyst.Analyst(cache, WIN_ENV)
        groups = [{'files': [{'path': f'group{g}/copy{i}'} for i in range(n)]} for g, n in enumerate((49, 26, 25))]
        first = reviewer.review_duplicates(groups, DemoModel({}), max_requests=1)
        self.assertEqual((first['submitted'], len(first['copies']), first['unreviewed']), (1, 26, 74))
        second = reviewer.review_duplicates(groups, DemoModel({}), max_requests=1)
        self.assertEqual((second['submitted'], len(second['copies']), second['unreviewed']), (1, 51, 49))
        self.assertTrue(all(not p.startswith('group0/') for p in second['copies']))
        self.assertIn('未拆开', second['errors'][0])

    def test_corrective_json_and_compatibility_retries_spend_from_same_limit(self):
        reject = ai_client.AIError('optional fields unsupported')
        reject.status = 400
        invalid = {'choices': [{'message': {'content': 'invalid'}}]}
        good = {'choices': [{'message': {'content': '{"ok": true}'}}]}
        for allowed in (1, 2, 3):
            client = ai_client.Client('https://example.invalid', 'test', json_mode=True)
            budget = ReviewBudget(client, allowed)
            with self.subTest(allowed=allowed), patch.object(client, '_request', side_effect=[reject, invalid, good]) as send:
                if allowed == 3:
                    self.assertEqual(budget.complete_json('sys', 'user'), {'ok': True})
                else:
                    with self.assertRaises(ai_client.RequestLimit):
                        budget.complete_json('sys', 'user')
                self.assertEqual((send.call_count, budget.attempts), (allowed, allowed))
                self.assertIsNone(client.before_inference)

    def test_no_subscription_retry_without_budget_or_after_cancellation(self):
        client = ChatGPTClient({'model': 'test'}, None, 'demo')
        cancel = threading.Event()
        for case in ('budget', 'cancel'):
            def send(*args):
                if case == 'cancel':
                    cancel.set()
                return 'not JSON', {}
            budget = ReviewBudget(client, 4 if case == 'cancel' else 1, cancel)
            with self.subTest(case=case), patch.object(client, '_call', side_effect=send) as transport:
                with self.assertRaises(fsops.Cancelled if case == 'cancel' else ai_client.RequestLimit):
                    budget.complete_json('sys', 'user')
                self.assertEqual(transport.call_count, 1)

    def test_provider_or_repeated_errors_stop_later_categories(self):
        for code, expected in [(429, 1), (403, 1), (401, 1), (500, 2)]:
            exc = ai_client.AIError('failed')
            exc.status = code
            client = ai_client.Client('https://example.invalid', 'test')
            budget = ReviewBudget(client, 8)
            with self.subTest(code=code), patch.object(client, '_request', side_effect=exc) as send:
                for later in range(5, -1, -1):
                    budget.allocate(later)
                    with self.assertRaises(ai_client.AIError):
                        budget.complete_json('sys', 'user')
                self.assertEqual(send.call_count, expected)
                self.assertTrue(budget.stopped)
        self.assertEqual([request_limit(v) for v in (0, 1, 8, 16, 100, None, {})], [1, 1, 8, 16, 16, 8, 8])

    def test_groups_confined_to_tools_and_each_referenced_copy_are_not_automatically_sent(self):
        groups = [{'files': [{'path': f'{i}/src/logo.png', 'place': 'project'},
                             {'path': f'{i}/out/logo.png', 'place': 'build'}]} for i in range(50)]
        managed = checkup._managed_count(groups)
        self.assertTrue(all(checkup._tool_only(g, managed) for g in groups))
        pair = groups[0]
        self.assertFalse(checkup._tool_only(pair, 1))
        for f in pair['files']:
            f['refs'] = {'count': 1}
        self.assertTrue(checkup._tool_only(pair, 1))
        pair['files'][1].pop('refs')
        self.assertFalse(checkup._tool_only(pair, 1))
        pair['files'][1]['ai'] = {'verdict': 'keep'}
        self.assertFalse(checkup._tool_only(pair, 1), 'advice alone must not hide a group')

    def test_example_uses_fixed_inputs_no_cache_and_respects_real_guards(self):
        cache = analyst.VerdictCache(str(Path(self.tmp) / 'ai_cache.json'))
        model = ai_client.Client('https://example.invalid', 'test')
        def perform(method, url, body):
            text = body['messages'][-1]['content']
            self.assertNotIn('alice', text)
            rows = json.loads(text.split('\n', 1)[1])
            self.assertEqual(len(rows), 3)
            return {'choices': [{'message': {'content': json.dumps({'results': [
                {'id': r['id'], 'copies': [{'n': f['n'], 'verdict': 'delete', 'reason': 'unsafe'}
                                           for f in r['copies']]} for r in rows]})}}]}
        with patch.object(model, '_request', side_effect=perform), patch.object(cache, 'get', side_effect=AssertionError):
            result = review_sample.review(analyst.Analyst(cache, WIN_ENV), model, None)
        self.assertFalse(Path(cache.path).exists())
        self.assertFalse(cache.data)
        self.assertEqual(result['requests'], 1)
        self.assertTrue(result['errors'])
        self.assertTrue(all(f['advice'] is None for f in result['groups'][0]['files']))
        for f in result['groups'][1]['files'] + result['groups'][2]['files'][:1]:
            self.assertEqual(f['advice']['verdict'], 'careful')


class CacheLimits(TempDirTest):
    def test_expired_corrupt_and_oversized_cache_is_safe_and_bounded(self):
        file = Path(self.tmp) / 'cache.json'
        for raw in ['[]', '{', '{"bad": 1}', '{"bad":{"time":"soon"}}', 'x' * 500]:
            file.write_text(raw, 'utf-8')
            with patch('panxu.analyst.CACHE_BYTES', 300):
                cache = analyst.VerdictCache(str(file))
                self.assertFalse(cache.get('bad'))
                cache.put('enormous', {'answer': 'x' * 500})
                cache.put('normal', {'verdict': 'keep'})
                self.assertTrue(cache.save())
                self.assertLessEqual(file.stat().st_size, 300)
                self.assertEqual(set(analyst.VerdictCache(str(file)).data), {'normal'})
                with patch('panxu.analyst.time.time', return_value=time.time() + 31 * 86400):
                    self.assertEqual(cache.summary()['entries'], 0)
                    cache.save()
                    self.assertEqual(json.loads(file.read_text('utf-8')), {})

    def test_scope_restores_same_account_without_accepting_late_writes(self):
        file = Path(self.tmp) / 'cache.json'
        cache = analyst.VerdictCache(str(file))
        one = {'preset': 'chatgpt', 'chatgpt_account': 'first', 'model': 'model1'}
        cache.select(one)
        start = cache.generation()
        cache.put('private-name', {'verdict': 'keep'})
        cache.save()
        self.assertNotIn('private-name', file.read_text('utf-8'))
        self.assertTrue(cache.get('private-name'))
        for change in ({'chatgpt_account': 'other'}, {'model': 'model2'}, {'preset': 'local'}):
            cache.select({**one, **change})
            self.assertIsNone(cache.get('private-name'))
            cache.put('late', {'verdict': 'clean'}, generation=start)
            self.assertIsNone(cache.get('late'))
        cache.select(one)
        self.assertEqual(cache.get('private-name')['verdict'], 'keep')
        with patch('panxu.analyst.os.replace', side_effect=AssertionError):
            self.assertTrue(cache.save(), 'no rewrite on a read-only cache hit')
        cache.clear()
        self.assertFalse(cache.data)
        self.assertFalse(list(file.parent.glob('.panxu-cache-*.tmp')))
