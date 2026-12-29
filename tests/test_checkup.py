import json
import os
import time
import threading
import unittest
from unittest.mock import patch

from helpers import TempDirTest
from tools.sandbox_fixtures import FullSandbox

from panxu import ai_client, fsops, junk, paths, sandbox
from panxu.api import Backend, Bridge


class ScriptedModel:
    """Stands in for the model in every request the check-up makes."""

    model = 'scripted'

    def __init__(self):
        self.usage = ai_client.Usage()
        self.requests = []

    def complete_json(self, system, user):
        self.usage.add({})
        payload = json.loads(user.split('\n', 1)[1])
        self.requests.append(payload)
        out = []
        for row in payload:
            if 'subdirs' in row:      # folders: confident "clean" for caches, otherwise "review"
                # confident "clean" for caches -- and, wrongly, for FooSoft, a program that is still installed
                cache = any(w in row['path'] for w in ('Unity', 'ms-playwright', 'FooSoft'))
                out.append({'id': row['id'], 'verdict': 'clean' if cache else 'review', 'app': row['path'].split('\\')[-1],
                            'reason': '缓存' if cache else '不确定', 'effect': '', 'confidence': 0.95 if cache else 0.5})
            elif 'group' in row:      # 我的文件
                out.append({'id': row['id'], 'verdict': 'delete', 'what': '文件', 'reason': '测试'})
            elif 'copies' in row:     # 重复文件: and, wrongly, 「delete」 for every copy
                out.append({'id': row['id'], 'copies': [{'n': c['n'], 'verdict': 'delete', 'reason': '测试'}
                                                        for c in row['copies']]})
            else:                     # startup items: the model suggests disabling everything
                out.append({'id': row['id'], 'what': '程序', 'suggestion': 'disable', 'reason': '测试'})
        return {'results': out}

    def chat(self, system, messages):
        self.usage.add({})
        self.requests.append({'system': system, 'messages': messages})
        return '可以删除。'


class CheckupTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.sb = FullSandbox(os.path.join(self.tmp, 'sb'))
        self.backend = Backend(os.path.join(self.tmp, 'data'), sandbox=self.sb)
        self.bridge = Bridge(self.backend)
        self.model = ScriptedModel()
        self.backend.client_or_none = lambda purpose='classify': self.model
        self.backend._client = lambda purpose='classify': self.model

    def tearDown(self):
        sandbox.deactivate()
        super().tearDown()

    def call(self, method, **params):
        r = self.bridge.call(method, params)
        self.assertTrue(r['ok'], r.get('error'))
        return r['data']

    def wait(self, job_id, timeout=120):
        end = time.time() + timeout
        while time.time() < end:
            s = self.call('job', job_id=job_id)
            if s['status'] != 'running':
                self.assertEqual(s['status'], 'done', s.get('error'))
                return s['result']
            time.sleep(0.05)
        raise AssertionError('job did not finish')

    def checkup(self, **options):
        return self.wait(self.call('checkup', options=options))

    def test_continuation_is_bound_to_public_result_and_does_not_change_plan_choices(self):
        with patch.dict('panxu.checkup.DUP_BOUNDS', max_hash_bytes=0):
            plan = self.checkup(use_ai=False)
        proposed = json.dumps(plan['items'], sort_keys=True)
        first = plan['coverage']['duplicates']
        self.assertGreater(first['deferred_files'], 0)
        token = first['continuation_id']
        nav = self.call('nav_summary')['dups']
        self.assertTrue(nav['can_continue'])
        self.assertEqual(nav['pending'], first['deferred_files'])
        self.assertNotIn(token, json.dumps(nav))
        self.assertNotIn('batches', json.dumps(self.call('dup_result')))
        self.assertFalse(self.bridge.call('dup_continue', {'continuation_id': 'wrong'})['ok'])
        with patch.object(self.backend.analyst, 'review_duplicates', side_effect=AssertionError('no AI')):
            result = self.wait(self.call('dup_continue', continuation_id=token))
        self.assertGreater(result['stats']['added_groups'], 0)
        self.assertEqual(result['stats']['deferred_files'], 0)
        self.assertFalse(self.call('nav_summary')['dups']['can_continue'])
        after = self.call('plan')
        self.assertEqual(after['coverage']['duplicates'], result['stats'])
        self.assertEqual(json.dumps(after['items'], sort_keys=True), proposed)
        self.assertIsNone(self.backend.dup_backlog)
        self.assertFalse(self.bridge.call('dup_continue', {'continuation_id': token})['ok'])

    def test_priority_continuation_confirmed_by_token_does_not_expand_a_checkup_plan(self):
        folder = os.path.join(self.sb.drive_roots[0], 'LocalProject')
        os.makedirs(folder)
        with open(os.path.join(folder, 'package.json'), 'wb') as out:
            out.write(b'{}')
        for n in range(2):
            with open(os.path.join(folder, f'image-{n}.bin'), 'wb') as out:
                out.write(b'A' * 1234567)
        for invalid in ('yes', 1, []):
            self.assertFalse(self.bridge.call('dup_scan', {'roots': [folder], 'split_managed': invalid})['ok'])
            self.assertFalse(self.bridge.call('dup_scan', {'roots': [folder], 'fast_references': invalid})['ok'])
            self.assertFalse(self.bridge.call('settings_save', {'changes': {'checkup': {'fast_references': invalid}}})['ok'])
        with patch.dict('panxu.checkup.DUP_BOUNDS', max_hash_bytes=1):
            plan = self.checkup(use_ai=False, fast_references=True)
        before = json.dumps(plan['items'], sort_keys=True)
        stats = plan['coverage']['duplicates']
        self.assertTrue(stats['fast_references'])
        self.assertTrue(stats['split_managed'])
        self.assertGreaterEqual(stats['deferred_managed_files'], 2)
        self.assertGreater(stats['deferred_files'], stats['deferred_managed_files'])
        params = {'continuation_id': stats['continuation_id']}
        self.assertFalse(self.bridge.call('dup_continue', {**params, 'outside_only': 'yes'})['ok'])
        with self.assertRaises(TypeError):
            self.backend.m_dup_continue(**params, roots=[folder])
        selected = self.wait(self.call('dup_continue', **params, outside_only=True))
        later = selected['stats']
        self.assertEqual(later['deferred_files'], stats['deferred_managed_files'])
        self.assertEqual(later['deferred_managed_files'], later['deferred_files'])
        self.assertFalse(self.bridge.call('dup_continue', params)['ok'])
        token = later['continuation_id']
        self.assertFalse(self.bridge.call('dup_continue', {'continuation_id': token, 'outside_only': True})['ok'])
        self.assertEqual(self.call('nav_summary')['dups']['internal'], later['deferred_files'])
        self.assertTrue(all(not f['path'].startswith(folder) for g in selected['groups'] for f in g['files']))
        self.assertEqual(json.dumps(self.call('plan')['items'], sort_keys=True), before)
        final = self.wait(self.call('dup_continue', continuation_id=token))
        self.assertTrue(any(g.get('continued') and g['size'] == 1234567 for g in final['groups']))
        self.assertFalse(final['stats']['deferred_files'])
        self.assertFalse(final['stats']['deferred_managed_files'])
        self.assertEqual(json.dumps(self.call('plan')['items'], sort_keys=True), before)
        self.assertFalse(self.model.requests)

    def test_exclusions_and_independent_search_retire_the_old_continuation(self):
        with patch.dict('panxu.checkup.DUP_BOUNDS', max_hash_bytes=0):
            plan = self.checkup(use_ai=False)
            old = plan['coverage']['duplicates']['continuation_id']
            new = self.wait(self.call('dup_scan', roots=self.sb.drive_roots))['stats']['continuation_id']
        self.assertNotEqual(old, new)
        self.assertFalse(self.bridge.call('dup_continue', {'continuation_id': old})['ok'])
        self.assertFalse(self.call('plan')['coverage']['duplicates'].get('continuation_id'))
        self.assertTrue(self.call('plan')['coverage']['duplicates']['superseded'])
        self.assertNotIn('superseded', self.call('dup_result')['stats'])
        self.call('exclude_path', path=self.backend.env['USERPROFILE'])
        self.assertIsNone(self.backend.dup_backlog)
        self.assertFalse(self.call('dup_result')['stats'].get('continuation_id'))
        self.assertFalse(self.call('nav_summary')['dups']['can_continue'])
        self.assertFalse(self.bridge.call('dup_continue', {'continuation_id': new})['ok'])

    def test_local_reference_review_is_bound_to_one_scanned_project_and_keeps_the_plan(self):
        roots = [os.path.join(self.sb.drive_roots[0], 'Example' + n) for n in ('One', 'Two')]
        for root in roots:
            os.makedirs(root)
            for leaf, body in [('package.json', b'{}'), ('main.js', b'/*secret text*/ load("wall.bin")'),
                               ('wall.bin', b'w' * 1200000), ('tiles.bin', b't' * 1100000)]:
                with open(os.path.join(root, leaf), 'wb') as out:
                    out.write(body)
        with patch.dict('panxu.checkup.DUP_BOUNDS', max_reference_bytes=0):
            self.checkup(use_ai=False)
        initial = self.call('dup_result')
        by_path = {f['path']: f for g in initial['groups'] for f in g['files']}
        wall, other = [os.path.join(root, 'wall.bin') for root in roots]
        key = by_path[wall]['ref_key']
        self.assertNotEqual(key, by_path[other]['ref_key'])
        self.assertGreaterEqual(initial['stats']['reference_cut_short'], 2)
        self.assertEqual(by_path[wall]['refs']['issues'], ['budget'])
        before = json.dumps([self.call('plan'), initial], sort_keys=True)
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': [roots[0]]})['ok'])
        report = self.wait(self.call('dup_references', ref_keys=[key]))['reports'][key]
        self.assertTrue(report['complete'])
        self.assertEqual(report['root'], roots[0])
        self.assertEqual(set(report['copies']), {wall, os.path.join(roots[0], 'tiles.bin')})
        self.assertEqual(report['copies'][wall]['found'], ['main.js'])
        self.assertEqual(report['copies'][os.path.join(roots[0], 'tiles.bin')]['count'], 0)
        self.assertNotIn('secret text', json.dumps(report))
        self.assertEqual(json.dumps([self.call('plan'), self.call('dup_result')], sort_keys=True), before)
        self.assertFalse(self.model.requests)
        self.call('exclude_path', path=roots[0])
        blocked = self.wait(self.call('dup_references', ref_keys=[key]))
        self.assertEqual(blocked['skipped'], [key])
        self.assertEqual(blocked['skipped_reasons'], {key: 'excluded_path'})
        self.assertEqual(blocked['stop_reason'], 'unavailable')
        self.assertFalse(blocked['complete'])
        self.assertFalse(blocked['reports'])
        self.backend._forget_dup_backlog()
        self.assertNotIn('ref_key', json.dumps(self.call('dup_result')))

    def test_large_reference_supplement_is_bound_to_finished_review_and_reads_only_large_text(self):
        from panxu import references
        root = os.path.join(self.sb.drive_roots[0], 'Artist')
        os.makedirs(root)
        for name in ('main.js', 'assets.json', 'levels.asset', 'skip.log'):
            size = 128 if name == 'main.js' else references.REF_MAX_FILE + 1
            with open(os.path.join(root, name), 'wb') as out:
                out.write(b' ' * (size - 35) + b'wall.bin: synthetic secret marker!!')
        path = os.path.join(root, 'wall.bin')
        copy = {'ref_key': 'key', 'place': 'project', 'place_root': root, 'path': path,
                'refs': {'count': 0, 'found': [], 'complete': False, 'issues': ['timeout']}}
        self.backend.dups = {'stats': {'roots': [root]}, 'groups': [{'files': [copy]}]}
        original = json.dumps(self.backend.dups)
        params = {'ref_keys': ['key'], 'large_only': True}
        for bad in (params, {**params, 'large_only': 'yes'}, {**params, 'ref_keys': [root]}):
            self.assertFalse(self.bridge.call('dup_references', bad)['ok'])
        small = self.wait(self.call('dup_references', ref_keys=['key']))['reports']['key']
        self.assertEqual(small['searched'], 1)
        self.assertEqual(small['copies'][path]['issues'], ['large'])
        self.assertEqual(small['copies'][path]['found'], ['main.js'])
        opened = []
        real_open = open
        def track(p, *a, **kw):
            opened.append(os.path.basename(p))
            return real_open(p, *a, **kw)
        with patch('panxu.references.open', track), patch('panxu.api.REF_MAX_FILES', 1):
            partial = self.wait(self.call('dup_references', **params))
            token = partial['resume_id']
            self.assertTrue(token)
            self.assertFalse(self.bridge.call('dup_references', {'ref_keys': ['key'], 'resume_id': token})['ok'])
            done = self.wait(self.call('dup_references', **params, resume_id=token))
        self.assertEqual(sorted(opened), ['assets.json', 'levels.asset'])
        self.assertEqual(done['added_files'], 1)
        self.assertTrue(done['complete'])
        self.assertEqual(done['searched'], 2)
        self.assertEqual(done['reports']['key']['copies'][path]['count'], 3)
        self.assertEqual(set(done['reports']['key']['copies'][path]['found']), {'main.js', 'assets.json', 'levels.asset'})
        self.assertNotIn('secret marker', json.dumps(done))
        self.assertEqual(json.dumps(self.backend.dups), original)
        self.assertFalse(self.model.requests)
        self.call('exclude_path', path=root)
        blocked = self.wait(self.call('dup_references', **params))
        self.assertEqual(blocked['skipped'], ['key'])
        self.assertFalse(blocked['reports'])

    def test_skipped_projects_explain_boundaries_without_walking_or_disclosing_them(self):
        disk = self.sb.drive_roots[0]
        base = os.path.join(disk, 'Selected')
        os.makedirs(base)
        copies = []
        cases = {'Missing': 'missing', 'Locked': 'denied', 'Offline': 'offline', 'Link': 'link',
                 'Private': 'other_account', 'External': 'outside_scope'}
        for name in cases:
            root = os.path.join(disk if name == 'External' else base, name)
            copies.append({'place': 'project', 'place_root': root, 'ref_key': name[:2] + 'id',
                           'path': os.path.join(root, 'private-name.png'), 'refs': {'complete': False, 'issues': ['timeout']},
                           'account': 'other' if name == 'Private' else ''})
        self.backend.dups = {'groups': [{'files': copies}], 'stats': {'roots': [base]}}
        initial = self.call('dup_result')
        self.assertEqual(initial['groups'][0]['files'][-1]['ref_boundary'], 'outside_scope')
        self.assertEqual(initial['groups'][0]['files'][-2]['ref_boundary'], 'other_account')
        real_issue = fsops.path_issue
        touched = set()

        def status(path, *, directory=False):
            if not directory:
                return real_issue(path)
            name = os.path.basename(path)
            touched.add(name)
            return real_issue(path, directory=True) if name == 'Missing' else cases[name]

        expected = {f['ref_key']: cases[os.path.basename(f['place_root'])] for f in copies}
        with patch.object(fsops, 'path_issue', side_effect=status):
            checked = self.wait(self.call('dup_references', ref_keys=list(expected)))
        self.assertEqual(touched, {'Missing', 'Locked', 'Offline', 'Link'})
        self.assertEqual(checked['skipped_reasons'], expected)
        self.assertEqual(checked['skipped'], list(expected))
        self.assertFalse(checked['reports'])
        self.assertFalse(checked['complete'])
        self.assertFalse(checked['resume_id'])
        self.assertEqual(checked['searched'], 0)
        self.assertNotIn('private-name', json.dumps(checked))

    def test_large_reference_review_does_not_claim_coverage_after_change_or_over_limit(self):
        from panxu import references
        root = os.path.join(self.sb.drive_roots[0], 'Changed')
        os.makedirs(root)
        large = os.path.join(root, 'main.js')
        with open(large, 'wb') as out:
            out.write(b' ' * (references.REF_MAX_FILE + 1))
        with open(os.path.join(root, 'massive.json'), 'wb') as out:
            out.truncate(16 * 1024 * 1024 + 1)
        target = os.path.join(root, 'wall.bin')
        copy = {'ref_key': 'changed', 'place': 'project', 'place_root': root, 'path': target, 'refs': {'complete': False}}
        self.backend.dups = {'stats': {'roots': [root]}, 'groups': [{'files': [copy]}]}
        small = self.wait(self.call('dup_references', ref_keys=['changed']))['reports']['changed']
        self.assertEqual(set(small['copies'][target]['issues']), {'large', 'oversized'})
        with open(large, 'wb') as out:
            out.write(b'wall.bin')
        done = self.wait(self.call('dup_references', ref_keys=['changed'], large_only=True))['reports']['changed']
        self.assertEqual(done['searched'], 0)
        self.assertFalse(done['complete'])
        self.assertEqual(set(done['copies'][target]['issues']), {'changed', 'oversized'})

    def test_extended_text_range_requires_consent_a_finished_basis_and_the_original_resume_mode(self):
        from panxu import references
        root = os.path.join(self.sb.drive_roots[0], 'LargeAssets')
        os.makedirs(root)
        path = os.path.join(root, 'logo.bin')
        copy = {'ref_key': 'data', 'place': 'project', 'place_root': root, 'path': path,
                'refs': {'count': 0, 'found': [], 'complete': False, 'issues': ['timeout']}}
        self.backend.dups = {'stats': {'roots': [root]}, 'groups': [{'files': [copy]}]}
        opts = {'ref_keys': ['data'], 'large_only': True, 'extended_size': True}
        for name in ('asset.json', 'scene.json'):
            with open(os.path.join(root, name), 'wb') as f:
                f.write(b'logo.bin ' * 200)
        for bad in (opts, {**opts, 'large_only': False}, {**opts, 'extended_size': 1}):
            self.assertFalse(self.bridge.call('dup_references', bad)['ok'])
        with patch.multiple(references, REF_MAX_FILE=100, REF_LARGE_FILE=1024):
            row = self.wait(self.call('dup_references', ref_keys=['data']))['reports']['data']
            self.assertEqual(row['copies'][path]['issues'], ['oversized'])
            self.assertFalse(self.bridge.call('dup_references', {**opts, 'extended_size': False})['ok'])
            with patch('panxu.api.REF_MAX_FILES', 1):
                cursor = self.wait(self.call('dup_references', **opts))['resume_id']
                self.assertTrue(cursor)
                self.assertFalse(self.bridge.call('dup_references', {**opts, 'resume_id': cursor, 'extended_size': False})['ok'])
                result = self.wait(self.call('dup_references', **opts, resume_id=cursor))
            self.assertTrue(result['complete'])
            self.assertEqual(result['reports']['data']['copies'][path]['count'], 2)
            self.assertTrue(result['reports']['data']['extended_size'])
            self.assertFalse(self.model.requests)

    def test_first_scan_large_gap_can_be_checked_directly_without_reading_small_text_again(self):
        from panxu import duplicates, references
        root = os.path.join(self.sb.drive_roots[0], 'Public')
        os.makedirs(root)
        target = os.path.join(root, 'wall.bin')
        with open(os.path.join(root, 'code.js'), 'wb') as out:
            out.write(b'wall.bin')
        with open(os.path.join(root, 'file.json'), 'wb') as out:
            out.write(b' ' * references.REF_MAX_FILE + b'wall.bin')
        copy = {'ref_key': 'first', 'place': 'project', 'place_root': root, 'path': target}
        groups = [{'files': [copy]}]
        duplicates.check_references(groups)
        self.backend.dups = {'stats': {'roots': [root]}, 'groups': groups}
        self.assertEqual(copy['refs']['issues'], ['large'])
        done = self.wait(self.call('dup_references', ref_keys=['first'], large_only=True))
        self.assertTrue(done['complete'])
        self.assertEqual((done['added_files'], done['completed']), (1, 1))
        self.assertEqual(done['reports']['first']['copies'][target]['count'], 2)
        self.assertEqual(copy['refs']['count'], 1)
        self.assertFalse(self.model.requests)

    @unittest.skipUnless(os.name == 'nt', 'Windows user DPAPI')
    def test_reopening_an_interrupted_review_marks_only_fresh_roots_and_never_restores_a_selection(self):
        from pathlib import Path
        from panxu import duplicates
        parent = Path(self.sb.drive_roots[0]) / 'TestWork'
        project = parent / 'privateProject'
        project.mkdir(parents=True)
        (project / 'package.json').write_text('{}')
        (project / 'a.js').write_text('wall.bin')
        (project / 'b.js').write_text('const n = 2;')
        for name in ('wall.bin', 'other.bin'):
            (project / name).write_bytes(b'x' * 32768)
        self.call('dup_cache_configure', remember=True)
        original = duplicates.check_references

        def defer(*args, **kwargs):
            kwargs['max_bytes'] = 0
            return original(*args, **kwargs)

        with patch.object(duplicates, 'check_references', defer):
            result = self.wait(self.call('dup_scan', roots=[str(parent)], min_size_mb=0.01))
        key = result['groups'][0]['files'][0]['ref_key']
        with patch('panxu.api.REF_MAX_FILES', 1):
            review = self.wait(self.call('dup_references', ref_keys=[key]))
        self.assertEqual(review['saved_locations'], 1)
        state = self.call('dup_cache_info')['resume']
        self.assertEqual((state['references'], state['pending'], state['roots']), (1, 0, [str(parent)]))
        self.assertNotIn('review_ids', state)
        self.assertNotIn('privateProject', json.dumps(state))

        # New backend, same Windows account. Never trust the old session key or cursor.
        self.backend = Backend(os.path.join(self.tmp, 'data'), sandbox=self.sb)
        self.bridge = Bridge(self.backend)
        self.addCleanup(self.backend.jobs.stop)
        self.assertIsNone(self.call('dup_result'))
        with patch.object(duplicates, 'check_references', defer):
            fresh = self.wait(self.call('dup_recover', ticket=state['id']))
        rows = fresh['groups'][0]['files']
        new_key = rows[0]['ref_key']
        self.assertNotEqual(key, new_key)
        self.assertEqual(fresh['stats']['recovered_reference_keys'], [new_key])
        self.assertFalse(any(r.get('selected') for r in rows))
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': [key]})['ok'])
        self.assertFalse(self.bridge.call('dup_recover', {'ticket': state['id']})['ok'])
        finished = self.wait(self.call('dup_references', ref_keys=[new_key]))
        self.assertEqual(finished['saved_locations'], 0)
        self.assertTrue(finished['complete'])
        self.assertFalse(self.call('dup_cache_info')['resume'])
        self.assertFalse(self.model.requests)

    def test_batch_reference_review_resumes_once_and_cannot_expand_scope(self):
        roots = [os.path.join(self.sb.drive_roots[0], 'Work' + n) for n in ('One', 'Two')]
        files = []
        for i, root in enumerate(roots):
            os.makedirs(root)
            for name in ('one.js', 'two.js', 'three.js'):
                with open(os.path.join(root, name), 'wb') as out:
                    out.write(b'load("wall.bin")')
            files.append({'ref_key': str(i), 'path': os.path.join(root, 'wall.bin'), 'place_root': root,
                          'place': 'project', 'refs': {'complete': False}})
        self.backend.dups = {'stats': {'roots': roots}, 'groups': [{'files': files}]}
        before = json.dumps(self.backend.dups)
        keys = ['0', '1']
        for bad in (['0', '0'], [], '0', ['0', roots[1]], [None], [[]]):
            self.assertFalse(self.bridge.call('dup_references', {'ref_keys': bad})['ok'])
        with patch('panxu.api.REF_MAX_FILES', 2):
            first = self.wait(self.call('dup_references', ref_keys=keys))
        self.assertEqual(first['added_files'], 2)
        self.assertTrue(first['resume_id'])
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': ['0'], 'resume_id': first['resume_id']})['ok'])
        last = self.wait(self.call('dup_references', ref_keys=keys, resume_id=first['resume_id']))
        self.assertEqual(last['added_files'], 4)
        self.assertEqual(last['searched'], 6)
        self.assertTrue(last['complete'])
        self.assertFalse(last['resume_id'])
        self.assertEqual(last['reports']['1']['copies'][files[1]['path']]['count'], 3)
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': keys, 'resume_id': first['resume_id']})['ok'])
        self.assertEqual(before, json.dumps(self.backend.dups))
        self.assertFalse(self.model.requests)
        with patch('panxu.api.REF_MAX_FILES', 1), patch('panxu.api.REF_CONTINUOUS_SLICES', 3):
            batch = self.wait(self.call('dup_references', ref_keys=keys, mode='continuous'))
            self.assertEqual((batch['slices'], batch['added_files']), (3, 3))
            self.assertTrue(batch['resume_id'])
        with patch('panxu.api.REF_MAX_FILES', 1):
            finish = self.wait(self.call('dup_references', ref_keys=keys, mode='continuous', resume_id=batch['resume_id']))
        self.assertEqual(finish['added_files'], 3)
        self.assertEqual(finish['searched'], 6)
        self.assertTrue(finish['complete'])
        self.assertEqual(before, json.dumps(self.backend.dups))
        with patch('panxu.api.REF_MAX_FILES', 0):
            stalled = self.wait(self.call('dup_references', ref_keys=keys, mode='continuous'))
        self.assertEqual((stalled['slices'], stalled['stop_reason']), (1, 'stalled'))
        self.assertEqual(first['stop_reason'], 'round_limit')
        self.assertEqual(last['stop_reason'], 'finished')
        self.assertEqual(last['bytes'], first['added_bytes'] + last['added_bytes'])
        own = files[0]
        foreign = dict(own, account='Another profile', path=os.path.join(roots[0], 'private.bin'))
        files.append(foreign)
        scoped = self.wait(self.call('dup_references', ref_keys=keys, mode='continuous'))
        self.assertEqual(scoped['completed'], 1)
        self.assertEqual(scoped['reports']['0']['omitted'], 1)
        self.assertNotIn(foreign['path'], repr(scoped))
        self.assertFalse(scoped['reports']['0']['complete'])
        files.pop()
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': keys, 'mode': 'yes'})['ok'])
        for cap in (0, True, '1', 1.5, 13):
            self.assertFalse(self.bridge.call('dup_references', {'ref_keys': keys, 'mode': 'continuous',
                                                                  'slice_limit': cap})['ok'])
        for params in ({'mode': []}, {'mode': True}, {'mode': 'once', 'slice_limit': 2},
                       {'mode': 'extended', 'slice_limit': 161}):
            self.assertFalse(self.bridge.call('dup_references', {'ref_keys': keys, **params})['ok'])
        with patch('panxu.api.REF_MAX_FILES', 1), patch('panxu.api.REF_EXTENDED_SLICES', 4):
            longer = self.wait(self.call('dup_references', ref_keys=keys, mode='extended'))
            self.assertEqual((longer['slices'], longer['added_files']), (4, 4))
            finish = self.wait(self.call('dup_references', ref_keys=keys, resume_id=longer['resume_id'],
                                         mode='extended'))
            self.assertTrue(finish['complete'])
            self.assertEqual((finish['slices'], finish['shared_files']), (2, 0))
        with patch('panxu.api.REF_MAX_FILES', 1):
            more = self.wait(self.call('dup_references', ref_keys=keys))
        self.call('exclude_path', path=roots[0])
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': keys, 'resume_id': more['resume_id']})['ok'])
        current = self.wait(self.call('dup_references', ref_keys=keys))
        self.assertEqual(current['skipped'], ['0'])
        self.assertNotIn('0', current['reports'])

    def test_execute_does_not_add_new_files_to_the_confirmed_set(self):
        root = os.path.join(self.backend.env['LOCALAPPDATA'], 'Microsoft', 'Terminal Server Client', 'Cache')
        self.assertEqual(os.path.commonpath([self.tmp, root]), self.tmp)
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, 'before.bmc'), 'xb') as fh:
            fh.write(b'old')
        plan = self.checkup(use_ai=False)
        item = next(i for i in plan['items'] if i.get('rule') == 'rdp_cache')
        row = next(r for r in self.backend.junk_rows if r['id'] == 'rdp_cache')
        directory = row['locations'][0]
        self.assertEqual(os.path.commonpath([self.tmp, directory]), self.tmp)
        added = os.path.join(directory, 'after-confirmation.bmc')
        with open(added, 'xb') as fh:
            fh.write(b'new')
        report = self.wait(self.call('plan_execute', item_ids=[item['id']]))
        self.assertEqual(report['outside_review'], 1)
        self.assertEqual(report['space_change']['estimate'], item['size'])
        self.assertEqual(report['space_change']['delta'], report['deleted']['bytes'])
        self.assertEqual(report['space_change']['drives'][0]['drive'], 'C:')
        self.assertEqual(report['failures'], [])
        self.assertEqual(report['skipped'], [])
        self.assertEqual(report['items'][item['id']]['status'], 'partial')
        self.assertTrue(os.path.isfile(added))
        self.assertFalse(row['available'])
        self.assertIn('保留', row['error'])

    def _stop_during_file_cleanup(self, home):
        root = os.path.join(self.backend.env['LOCALAPPDATA'], 'Microsoft', 'Terminal Server Client', 'Cache')
        self.assertEqual(os.path.commonpath([self.tmp, root]), self.tmp)
        os.makedirs(root, exist_ok=True)
        for i in range(3):
            with open(os.path.join(root, f'stop-{i}.bmc'), 'xb') as fh:
                fh.write(b'fixture')
        plan = self.checkup(use_ai=False, space_scan=False, duplicates=False)
        rules = {i['rule']: i for i in plan['items'] if i.get('rule')}
        first = rules['rdp_cache']['id']
        later = rules['user_temp']['id']
        started, resume = threading.Event(), threading.Event()
        original = fsops.remove_file

        def after_one(path, stats, *args, **kwargs):
            changed = original(path, stats, *args, **kwargs)
            if changed:
                started.set()
                if not resume.wait(10):
                    raise AssertionError('did not receive cancel')
            return changed

        with patch.object(fsops, 'remove_file', side_effect=after_one):
            job = self.call('plan_execute', item_ids=[first, later]) if home else self.call(
                'junk_clean', rule_ids=['rdp_cache', 'user_temp'])
            try:
                self.assertTrue(started.wait(10))
                self.assertTrue(self.call('cancel_job', job_id=job))
            finally:
                resume.set()
            report = self.wait(job)
        self.assertTrue(report['cancelled'])
        self.assertEqual(len(os.listdir(root)), 2)
        if home:
            self.assertEqual(report['deleted']['count'], 1)
            self.assertNotIn(later, report['items'])
            size = report['deleted']['bytes']
        else:
            self.assertEqual(len(report['rules']), 1)
            self.assertEqual(report['rules'][0]['files'], 1)
            size = report['freed']
        self.assertGreater(size, 0)
        self.assertLess(size, report['space_change']['estimate'])
        entry = self.backend.oplog.entries()[0]
        self.assertTrue(entry['details']['cancelled'])
        self.assertEqual(entry['freed'], size)
        self.assertEqual(entry['details']['space_change'], report['space_change'])
        current = {it['id']: it for it in self.call('plan')['items']}
        self.assertEqual(current[first]['status'], 'partial')
        self.assertIn('已停止', current[first]['result'])
        self.assertFalse(current[first]['selected'])
        self.assertNotIn('review', current[first])
        self.assertEqual(current[later]['status'], 'pending')
        rows = {r['id']: r for r in self.call('junk_result')}
        self.assertFalse(rows['rdp_cache']['available'])
        self.assertTrue(rows['rdp_cache']['scope_blocked'])
        self.assertTrue(rows['user_temp']['available'])
        old = self.wait(self.call('junk_clean', rule_ids=['rdp_cache']))
        self.assertTrue(old['rules'][0]['rescan'])
        self.assertEqual(len(os.listdir(root)), 2)

    def test_stop_mid_file_cleanup_from_plan_keeps_completed_work_and_pauses_remaining_stages(self):
        self._stop_during_file_cleanup(True)

    def test_stop_mid_file_cleanup_from_junk_updates_the_plan_and_invalidates_touched_review(self):
        self._stop_during_file_cleanup(False)

    def reviewed_versions(self, selected, source='space'):
        rows = self.call('check_paths', items=selected)
        versions = {row['path']: row['version'] for row in rows}
        folders = [row['path'] for row in rows if row['directory']]
        if folders:
            for row in self.wait(self.call('review_folders', items=folders, versions=versions, source=source)):
                self.assertFalse(row.get('blocked'), row.get('blocked'))
                versions[row['path']] = row['version']
        return versions

    def test_stopping_permanent_delete_inside_one_directory_returns_and_logs_progress(self):
        root = os.path.join(self.backend.env['USERPROFILE'], 'Downloads', 'stop-mid-directory')
        self.assertEqual(os.path.commonpath([self.tmp, root]), self.tmp)
        os.makedirs(root)
        for i in range(8):
            with open(os.path.join(root, f'example-{i}.tmp'), 'xb') as fh:
                fh.write(b'fixture')
        original = fsops.remove_file
        started, resume = threading.Event(), threading.Event()
        def after_one(*args, **kwargs):
            result = original(*args, **kwargs)
            started.set()
            if not resume.wait(10):
                raise AssertionError('cancel was never requested')
            return result

        self.wait(self.call('space_scan', root=os.path.dirname(root)))
        versions = self.reviewed_versions([root])
        with patch.object(fsops, 'remove_file', side_effect=after_one):
            job = self.call('delete_paths', items=[root], mode='permanent', versions=versions)
            try:
                self.assertTrue(started.wait(10))
                self.assertTrue(self.call('cancel_job', job_id=job))
            finally:
                resume.set()
            report = self.wait(job)
        self.assertTrue(report['cancelled'])
        self.assertEqual((report['done'], report['incomplete'], report['removed_files']), ([], [root], 1))
        self.assertEqual(len(os.listdir(root)), 7)
        self.assertEqual(report['failed'], 0)
        self.assertGreater(report['freed'], 0)
        entry = self.backend.oplog.entries()[0]
        self.assertTrue(entry['details']['cancelled'])
        self.assertEqual(entry['details']['incomplete_count'], 1)
        self.assertIn('已停止', entry['title'])
        self.assertEqual(entry['items'], [root])
        self.assertEqual(entry['freed'], report['freed'])

    def test_stop_during_recycle_validation_keeps_the_previous_stage(self):
        plan = self.checkup(use_ai=False)
        cache = next(i for i in plan['items'] if i.get('rule') == 'user_temp')
        directory = next(i for i in plan['items'] if i['kind'] == 'paths' and i.get('eligible')
                         and i['source'] in ('ai', 'heuristic') and not i.get('blocked'))
        with patch('panxu.checkup.cache_changes', side_effect=fsops.Cancelled):
            result = self.wait(self.call('plan_execute', item_ids=[cache['id'], directory['id']]))
        self.assertTrue(result['cancelled'])
        self.assertGreater(result['deleted']['bytes'], 0)
        self.assertNotIn(directory['id'], result['items'])
        self.assertIn(cache['id'], result['items'])
        self.assertTrue(os.path.isdir(directory['paths'][0]))

    def test_careful_selection(self):
        plan = self.checkup(auto_threshold=8)
        selected = [i for i in plan['items'] if i['selected']]
        self.assertTrue(selected)
        for item in selected:
            self.assertEqual(item['group'], 'safe', item['title'])
            self.assertIsNone(item['blocked'], item['title'])
            self.assertFalse(item.get('personal'), 'personal files are never pre-selected: ' + item['title'])
            if item['source'] == 'rule':
                self.assertGreaterEqual(int(item['score'] / 10 + 0.5), 8, item['title'])
            else:
                self.assertEqual(item['source'], 'ai')
                self.assertGreaterEqual(item['confidence'], 0.8)
                self.assertTrue(paths.is_within(item['paths'][0], self.backend.env['LOCALAPPDATA']))
                self.assertEqual(item['action'], 'recycle')
        titles = {i['title'] for i in plan['items']}
        self.assertIn('Microsoft Edge', titles)
        edge = next(i for i in plan['items'] if i['title'] == 'Microsoft Edge')
        self.assertIn('msedge.exe', edge['blocked'], 'a running browser blocks its rule')
        self.assertTrue(any(i['group'] == 'info' and i['title'] == '休眠文件' for i in plan['items']))

    def test_checkup_scans_both_disks_and_never_reuses_space_when_disabled(self):
        plan = self.checkup(use_ai=False)
        scan = self.backend.scan
        self.assertEqual({paths.key(r) for r in plan['coverage']['space']['roots']},
                         {paths.key(r) for r in self.sb.drive_roots})
        for root in self.sb.drive_roots:
            self.assertIsNotNone(scan.find(root))
        self.assertEqual(self.call('space_node', node_id=0)['node']['name'], '本机磁盘')
        self.assertEqual(self.call('space_node', node_id=0)['files'], [])
        result = self.call('space_result')
        self.assertTrue(result['root']['virtual'])
        self.assertEqual(result['scanned_at'], scan.finished_at)
        self.assertEqual(result['stats']['roots'], scan.roots)
        known = [s for s in self.call('ai_results') if s.get('source') == 'knowledge']
        self.assertEqual(len(known), 2)
        self.assertTrue(all(s['score'] == 40 and not s['selected'] for s in known))
        self.assertTrue(self.call('dup_result')['stats']['roots'])
        self.model.requests.clear()
        second = self.checkup(space_scan=False, duplicates=False)
        self.assertIsNone(second['coverage']['space'])
        self.assertIsNone(second['coverage']['duplicates'])
        self.assertFalse([row for req in self.model.requests if isinstance(req, list) for row in req if 'subdirs' in row])

    def test_component_denial_in_junk_retires_the_stale_selection_on_both_pages(self):
        plan = self.checkup(use_ai=False)
        item = next(i for i in plan['items'] if i.get('rule') == 'component_store')
        with patch.object(self.backend.junk, '_run_command',
                          side_effect=junk.CleanupCommandError('component_store', 5, 'denied')) as run:
            result = self.wait(self.call('junk_clean', rule_ids=['component_store']))
            self.assertIn('拒绝访问', result['rules'][0]['error'])
            current = next(i for i in self.call('plan')['items'] if i['id'] == item['id'])
            self.assertEqual(current['status'], 'failed')
            self.assertFalse(current['selected'])
            row = next(r for r in self.call('junk_result') if r['id'] == 'component_store')
            self.assertFalse(row['available'])
            self.assertIn('重新扫描', row['error'])
            self.assertTrue(row['cleanup_failed'])
            self.wait(self.call('junk_clean', rule_ids=['component_store']))
            run.assert_called_once()

    def test_home_report_includes_command_failure_code_and_advice(self):
        plan = self.checkup(use_ai=False)
        item = next(i for i in plan['items'] if i.get('rule') == 'component_store')
        with patch.object(self.backend.junk, '_run_command',
                          side_effect=junk.CleanupCommandError('component_store', 0x80070005, 'denied')):
            report = self.wait(self.call('plan_execute', item_ids=[item['id']]))
        self.assertEqual(report['items'][item['id']]['status'], 'failed')
        self.assertIn('0x80070005', report['failures'][0]['reason'])
        self.assertIn('Windows 更新', report['failures'][0]['advice'])
        self.assertEqual(report['deleted']['bytes'], 0)

    def test_junk_tool_uses_the_same_rule_scores_and_threshold_as_home(self):
        plan = self.checkup(use_ai=False)
        rows = {r['id']: r for r in self.wait(self.call('junk_scan'))}
        for item in plan['items']:
            if item['kind'] == 'rule':
                self.assertEqual((item['score'], item['selected']),
                                 (rows[item['rule']]['score'], rows[item['rule']]['selected']))

    def test_rescan_shares_review_but_does_not_transfer_a_tick_to_a_different_scope(self):
        plan = self.checkup(use_ai=False)
        before = {r['id']: r for r in self.call('junk_result')}
        old = before['user_temp']
        first = [dict(r) for r in before.values()]
        changed = next(r for r in first if r['id'] == 'user_temp')
        changed.update(size=old['size'] + 4096, count=old['count'] + 1)
        expanded = next(r for r in first if r['id'] == 'wer')
        expanded.update(review={'roots': [*expanded['review']['roots'], 'extra-test-root']})
        next(r for r in first if r['id'] == 'edge').update(available=False, size=0, count=0)
        preserved = [i['id'] for i in plan['items'] if i['kind'] != 'rule']
        with patch.object(self.backend.junk, 'scan', return_value=first):
            rows = {r['id']: r for r in self.wait(self.call('junk_scan'))}
        fresh = self.call('plan')
        self.assertEqual(fresh['id'], plan['id'])
        self.assertCountEqual(preserved, [i['id'] for i in fresh['items'] if i['kind'] != 'rule'])
        rules = {i['rule']: i for i in fresh['items'] if i['kind'] == 'rule'}
        self.assertNotIn('edge', rules)
        self.assertEqual(rules['user_temp']['size'], old['size'] + 4096)
        for key in ('user_temp', 'wer'):
            self.assertTrue(rows[key]['reset_pick'])
            self.assertEqual(rules[key]['review'], rows[key]['review'])
            self.assertEqual(rules[key]['group'], 'review')
            for item in (rules[key], rows[key]):
                self.assertTrue(item['review_changed'])
                self.assertFalse(item['selected'] or item['eligible'])
                self.assertIn('重新核对', item['basis'][-1])
        # An unchanged follow-up should preserve a manual tick, never make it a bulk suggestion.
        again = [{k: v for k, v in row.items() if k not in ('review_changed', 'reset_pick')} for row in first]
        with patch.object(self.backend.junk, 'scan', return_value=again):
            stable = {r['id']: r for r in self.wait(self.call('junk_scan'))}['user_temp']
        self.assertFalse(stable.get('reset_pick'))
        self.assertTrue(stable['review_changed'])
        self.assertFalse(stable['eligible'])

    def test_stopped_checkup_does_not_replace_the_scope_of_an_older_plan(self):
        original = [{'id': 'user_temp', 'review': {'roots': ['original']}}]
        self.backend.junk_rows = original
        self.backend.plan = {'id': 'existing', 'items': []}
        def stop_after_junk(backend, job, options):
            backend.junk_rows = [{'id': 'user_temp', 'review': {'roots': ['new']}}]
            raise fsops.Cancelled()
        with patch('panxu.checkup.run', side_effect=stop_after_junk):
            job_id = self.call('checkup')
            for _ in range(100):
                result = self.call('job', job_id=job_id)
                if result['status'] != 'running':
                    break
                time.sleep(0.01)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(self.call('junk_result'), original)

    def test_home_options_scope_all_scan_stages_and_do_not_reuse_previous_ai(self):
        c, d = self.sb.drive_roots
        self.call('settings_save', changes={'checkup': {'selected_drives': [c], 'use_ai': False}})
        self.backend.dup_ai = {'old-path': {'verdict': 'delete', 'reason': 'previous run'}}
        plan = self.checkup()
        self.assertEqual([paths.key(p) for p in plan['coverage']['space']['roots']], [paths.key(c)])
        self.assertNotIn(paths.key(d), {paths.key(p) for p in plan['coverage']['personal_roots']})
        self.assertNotIn(paths.key(d), {paths.key(p) for p in plan['coverage']['duplicates']['roots']})
        self.assertIsNone(self.backend.scan.find(d))
        self.assertFalse(plan['ai']['used'])
        self.assertEqual(self.model.requests, [])
        self.assertEqual(self.backend.dup_ai, {})
        # A home choice must not narrow the standalone personal-file tool.
        self.assertIn(paths.key(d), {paths.key(p) for p in self.call('insights_roots')})
        broad = self.checkup(selected_drives=None, duplicates=False)
        self.assertEqual({paths.key(p) for p in broad['coverage']['space']['roots']},
                         {paths.key(c), paths.key(d)})
        self.assertIsNone(broad['coverage']['duplicates'])
        self.assertEqual(self.backend.settings.get()['checkup']['selected_drives'], [c],
                         'per-run overrides do not overwrite saved choices')

    def test_drive_choices_are_per_checkup_and_personal_locations_stay_in_scope(self):
        c, d = self.sb.drive_roots
        for selected in ([d], []):
            with self.subTest(selected=selected):
                plan = self.checkup(selected_drives=selected, use_ai=False)
                self.assertEqual([paths.key(r) for r in plan['coverage']['whole_drives']], [paths.key(r) for r in selected])
                self.assertNotIn(paths.key(c), {paths.key(r) for r in plan['coverage']['space']['roots']})
                self.assertIsNotNone(self.backend.scan.find(self.backend.env['USERPROFILE']))
                for name in ('personal_roots',):
                    self.assertEqual(paths.key(d) in {paths.key(r) for r in plan['coverage'][name]}, bool(selected))
                self.assertEqual(paths.key(d) in {paths.key(r) for r in plan['coverage']['duplicates']['roots']}, bool(selected))
        self.assertIn(paths.key(d), {paths.key(r) for r in self.call('insights_roots')})
        self.assertIsNone(self.backend.settings.get()['checkup']['selected_drives'])

    def test_one_shared_ai_limit_and_cache_costs_no_requests(self):
        self.backend.settings.update({'ai': {'max_requests': 2}})
        for _ in range(2):
            before = len(self.model.requests)
            plan = self.checkup()
            ai = plan['ai']
            self.assertEqual(ai['limit'], 2)
            self.assertEqual(ai['attempts'], len(self.model.requests) - before)
            self.assertLessEqual(ai['attempts'], 2)
            self.assertEqual(ai['attempts'], sum(x['requests'] for x in ai['breakdown']))
            self.assertEqual([x['scope'] for x in ai['breakdown']], ai['scopes'])
            self.assertTrue(any(x['remaining'] for x in ai['breakdown']))
        self.assertTrue(any(x['cached'] for x in ai['breakdown']))

    def test_ai_subscopes_only_call_the_chosen_analysis(self):
        # startup items, programs and services all go through explain_items: told apart by what is sent
        methods = {'space': 'analyze_space', 'files': 'review_files', 'duplicates': 'review_duplicates', 'startup': 'explain_items',
                   'apps': 'explain_items', 'services': 'explain_items'}
        kinds = {'startup': 'startup', 'apps': 'app', 'services': 'service'}
        from contextlib import ExitStack
        for chosen in methods:
            with self.subTest(chosen=chosen), ExitStack() as stack:
                spies = {method: stack.enter_context(patch.object(self.backend.analyst, method, wraps=getattr(self.backend.analyst, method)))
                         for method in set(methods.values())}
                if chosen == 'duplicates':
                    self.backend.settings.update({'ai': {'max_requests': 1}})
                plan = self.checkup(ai_scopes={key: key == chosen for key in methods})
                if chosen == 'duplicates':
                    self.assertEqual(spies['review_duplicates'].call_args.kwargs['max_requests'], 1)
                for method, spy in spies.items():
                    self.assertEqual(bool(spy.call_count), methods[chosen] == method, method)
                if chosen in kinds:
                    sent = {item['kind'] for call in spies['explain_items'].call_args_list for item in call.args[0]}
                    self.assertEqual(sent, {kinds[chosen]})
                self.assertEqual(plan['ai']['scopes'], ['dups' if chosen == 'duplicates' else chosen])
                if chosen == 'files':
                    self.assertTrue(all('excerpt' not in file for file in spies['review_files'].call_args.args[0]))

    def test_all_ai_subscopes_off_never_creates_client_but_manual_ai_still_works(self):
        off = dict.fromkeys(('space', 'files', 'duplicates', 'startup', 'apps', 'services'), False)
        self.call('settings_save', changes={'checkup': {'ai_scopes': off}})
        with patch.object(self.backend, 'client_or_none', side_effect=AssertionError('AI is off')):
            plan = self.checkup()
        self.assertFalse(plan['ai']['enabled'])
        self.assertFalse(plan['ai']['used'])
        self.assertEqual(self.model.requests, [])
        result = self.wait(self.call('ai_explain', kind='startup'))
        self.assertTrue(result['items'])
        self.assertTrue(self.model.requests)
        self.assertTrue(any(item['ai'] for item in self.call('startup_list')))

    def test_checkup_results_are_reused_by_junk_and_startup_tools(self):
        plan = self.checkup()
        with patch.object(self.backend.junk, 'scan', side_effect=AssertionError('must reuse scan')):
            rows = {row['id']: row for row in self.call('junk_result')}
        for item in plan['items']:
            if item['kind'] == 'rule':
                self.assertEqual((item['score'], item['selected']), (rows[item['rule']]['score'], rows[item['rule']]['selected']))
        item = next(i for i in plan['items'] if i['kind'] == 'startup' and not i['blocked'])
        row = next(i for i in self.call('startup_list') if i['id'] == item['startup_id'])
        self.assertEqual(row['ai']['suggestion'], 'disable')
        self.call('startup_set', item_id=row['id'], enabled=False)
        self.assertEqual(item['status'], 'done')
        self.call('startup_set', item_id=row['id'], enabled=True)
        self.assertEqual(item['status'], 'pending')
        self.assertFalse(item['selected'])
        self.assertTrue(plan['coverage']['startup']['count'])
        self.checkup(use_ai=False)
        self.assertFalse(any(i['ai'] for i in self.call('startup_list')))
        self.assertFalse(any(file.get('ai') for f in self.call('insights_result')['findings'] for file in f['files']))

    def test_residue_and_registration_results_sync_without_claiming_missing_apps_are_junk(self):
        plan = self.checkup(use_ai=False)
        report = self.call('app_residues_result')
        small = next(i for i in report['items'] if i['title'] == 'OldSmallEditor')
        self.assertLess(small['size'], 500 * 1024 ** 2, 'small residual candidates are now discoverable')
        self.assertFalse(small['eligible'])
        self.assertFalse(small['selected'])
        self.assertTrue(any(i['id'] == small['id'] for i in plan['items']))
        issue = next(r for r in report['registry'] if '失效登记' in r['title'])
        context = self.backend._ask_context(issue['ask'], 'apps', False)
        self.assertIn('registration_check', context['about'])
        self.assertTrue(self.call('app_installed', app_ids=[issue['id']])[issue['id']], 'detection never deletes a key')
        self.assertTrue(plan['coverage']['apps']['residues'])
        self.assertTrue(plan['coverage']['apps']['registry'])

    def test_independent_residue_scan_obeys_exclusions_and_ignores_home_switches(self):
        excluded = os.path.join(self.backend.env['LOCALAPPDATA'], 'OldSmallEditor')
        self.call('settings_save', changes={'checkup': {'selected_drives': [], 'space_scan': False, 'use_ai': False},
                                            'excluded_paths': [excluded]})
        with patch.object(self.backend, '_client', side_effect=AssertionError('local scan must not call AI')):
            report = self.wait(self.call('app_residues_scan'))
        self.assertTrue(report['stats']['roots'])
        self.assertNotIn('OldSmallEditor', [i['title'] for i in report['items']])
        self.assertIsNone(self.backend.scan, 'standalone residue scan does not replace the space tool scan')
        self.assertTrue(os.path.isdir(excluded))

    def test_every_item_explains_its_score_and_selection(self):
        plan = self.checkup()
        for item in plan['items']:
            if item['action'] == 'none':
                self.assertIsNone(item['score'])
                continue
            self.assertTrue(0 <= item['score'] <= 100, item['title'])
            self.assertTrue(item['basis'], item['title'])
            last = item['basis'][-1]
            self.assertTrue(last.startswith(('自动勾选', '没有自动勾选', '没有勾选')), (item['title'], last))
            if item['selected']:
                self.assertGreaterEqual(int(item['score'] / 10 + 0.5), plan['threshold'], item['title'])
                self.assertTrue(item['eligible'], item['title'])
            if item.get('personal'):
                self.assertFalse(item['selected'])
        empty = [i for i in plan['items'] if i.get('finding_kind') == 'empty_folders']
        self.assertEqual(len(empty), 1, 'all empty folders are one item')
        self.assertEqual(len(empty[0]['paths']), 3)
        for item in plan['items']:
            if item.get('finding_kind') == 'name_versions':
                self.assertNotIn('最新', item['why'], 'the newest version is never offered')

    def test_no_path_offered_twice_and_duplicates_keep_one(self):
        plan = self.checkup()
        offered = [paths.key(p) for i in plan['items'] for p in i['paths']]
        self.assertEqual(len(offered), len(set(offered)))
        for item in plan['items']:
            if item['source'] == 'dup':
                self.assertNotIn(paths.key(item['keep']), offered)
        invoice = [p for p in offered if os.path.basename(p).startswith('发票')]
        self.assertEqual(len(invoice), 1, 'two identical invoices: only one may ever be offered')
        self.assertFalse([p for p in offered if 'engine_film' in p], "a code project's documents are not old versions")

    def test_folders_of_installed_programs_are_never_pre_ticked(self):
        plan = self.checkup()
        foo = [i for i in plan['items'] if i['kind'] == 'paths' and i['source'] == 'ai' and 'FooSoft' in i['paths'][0]]
        self.assertTrue(foo, 'the model judged the FooSoft folders')
        for item in foo:
            self.assertFalse(item['selected'], item['paths'][0])
            self.assertEqual(item['group'], 'review')
            self.assertLessEqual(item['score'], 70)
            self.assertTrue(any('仍在使用的程序' in line for line in item['basis']), item['basis'])
        unity = next(i for i in plan['items'] if i['kind'] == 'paths' and i['source'] == 'ai' and i['paths'][0].endswith('Unity'))
        self.assertTrue(unity['selected'], 'a leftover cache with no installed program is still pre-ticked')

    def _scanned_cache_rows(self, cases):
        from panxu.scanner import SpaceScan
        local = self.backend.env['LOCALAPPDATA']
        base = os.path.relpath(local, self.tmp).replace('\\', '/')
        for name, days, _ in cases:
            self.make(f'{base}/{name}/Cache/test.tmp', age_days=days)
        scan = SpaceScan([os.path.join(local, name) for name, _, _ in cases]).run()
        rows = []
        for name, _, confidence in cases:
            path = os.path.join(local, name)
            node = scan.find(path)
            rows.append({'path': path, 'size': node.size, 'files': node.files, 'verdict': 'clean',
                         'verdict_label': '可清理', 'confidence': confidence, 'source': 'ai',
                         'mtime': node.mtime, 'node_id': node.id, 'reason': '缓存'})
        return scan, rows

    def test_recently_changed_folders_are_never_pre_ticked(self):
        from panxu import checkup
        builder = checkup.PlanBuilder(paths.ProtectionPolicy(self.backend.env, allowed_roots=[self.sb.root],
                                                             drive_roots=self.sb.drive_roots))
        scan, rows = self._scanned_cache_rows([('Busy', 1, 0.95), ('Quiet', 90, 0.95)])
        builder.add_ai_dirs(rows, self.backend.env, scan=scan)
        busy, quiet = builder.items
        self.assertFalse(busy['selected'])
        self.assertTrue(any('最近' in b for b in busy['basis']))
        self.assertTrue(quiet['selected'])

    def test_space_ai_suggestions_are_ticked_like_the_plan(self):
        plan = self.checkup()  # also scans the system drive
        result = self.wait(self.call('ai_analyze', use_cache=False))
        rows = [s for s in result['suggestions'] if not s.get('expanded') and s['verdict'] in ('clean', 'review')]
        self.assertTrue(rows)
        in_plan = {paths.key(i['paths'][0]): i for i in plan['items'] if i['source'] == 'ai' and i['kind'] == 'paths'}
        for s in rows:
            self.assertIsNotNone(s['score'], s['path'])
            self.assertTrue(s['basis'][-1].startswith(('自动勾选', '没有')), s['basis'])
            if s['verdict'] == 'review':
                self.assertFalse(s['selected'])
            item = in_plan.get(paths.key(s['path']))
            if item is not None:
                self.assertEqual(s['selected'], item['selected'], s['path'])
        foo = next(s for s in rows if 'FooSoft' in s['path'])
        self.assertEqual(foo['verdict'], 'clean')
        self.assertFalse(foo['selected'], 'a 95% verdict on an installed program is still not ticked')
        self.assertTrue(foo['basis'][-1].startswith('没有自动勾选'), foo['basis'])
        self.assertTrue(any('仍在使用的程序' in line for line in foo['basis']), foo['basis'])
        self.assertTrue(next(s for s in rows if s['path'].endswith('Unity'))['selected'])

    def test_plan_rechecks_preselected_cache_before_recycling_the_directory(self):
        plan = self.checkup()
        cache = next(i for i in plan['items'] if i['source'] == 'ai' and i['selected'] and i['kind'] == 'paths')
        target = cache['paths'][0]
        new_file = os.path.join(target, '私人资料.docx')
        with open(new_file, 'wb') as fh:
            fh.write(b'new user file')
        report = self.wait(self.call('plan_execute', item_ids=[cache['id']]))
        self.assertEqual(report['recycled']['count'], 0)
        self.assertIn('重新', report['failures'][0]['reason'])
        self.assertTrue(os.path.isfile(new_file))
        self.assertEqual(self.call('sandbox_recycle_list'), [])

    def test_space_rechecks_preselected_cache_when_only_the_file_type_changed(self):
        self.checkup(use_ai=False)
        ai = self.wait(self.call('ai_analyze', use_cache=False))
        suggestion = next(s for s in ai['suggestions'] if s['path'].endswith('Unity') and s['selected'])
        target = suggestion['path']
        old = os.path.join(target, 'cache', 'packages', 'packages.unity.com', 'com.unity.render-pipelines', 'pkg.tgz')
        private = old + '.docx'
        os.rename(old, private)
        for source in ('ai', 'space'):
            result = self.wait(self.call('delete_paths', items=[target], source=source))
            self.assertEqual(result['done'], [])
            self.assertIn('重新', result['failures'][0]['reason'])
            self.assertTrue(os.path.isfile(private))
        rejected = self.bridge.call('delete_paths', {'items': [target], 'mode': 'permanent', 'source': 'ai'})
        self.assertFalse(rejected['ok'])
        self.assertTrue(os.path.isfile(private))

    def test_a_portable_program_in_downloads_is_left_alone(self):
        prog = os.path.join(self.backend.env['USERPROFILE'], 'Downloads', 'Snipaste-2.11.3-x64')
        self.assertTrue(os.path.isfile(os.path.join(prog, 'Snipaste.exe')))
        plan = self.checkup(use_ai=False)
        offered = [p for i in plan['items'] for p in i['paths'] if paths.is_within(p, prog)]
        self.assertEqual(offered, [])
        found = self.call('insights_result')
        self.assertFalse([f['path'] for x in found['findings'] for f in x['files'] if paths.is_within(f['path'], prog)])
        self.assertTrue(any(f['kind'] == 'installer_installed' for f in found['findings']), 'real installers still are')

    def test_a_drives_temp_folder_is_listed_without_asking_the_model(self):
        plan = self.checkup()  # scans the system drive
        sent = [row['path'] for req in self.model.requests if isinstance(req, list) for row in req if 'subdirs' in row]
        result = self.wait(self.call('ai_analyze', use_cache=False))
        temp = [s for s in result['suggestions'] if s['source'] == 'knowledge']
        self.assertEqual([os.path.basename(s['path']) for s in temp], ['Temp', 'Temp'])
        self.assertEqual((temp[0]['app'], temp[0]['verdict'], temp[0]['selected'], temp[0]['score']), ('临时文件夹', 'clean', False, 40))
        self.assertIn('没有问 AI', temp[0]['basis'][0])
        self.assertFalse([p for p in sent if p.lower().endswith('\\temp')], 'the model is not asked about it')
        self.assertFalse([i for i in plan['items'] if i['source'] == 'ai' and i['paths'] and i['paths'][0] == temp[0]['path']])

    def test_uninstall_then_leftovers_through_the_bridge(self):
        qv = next(a for a in self.call('apps_list')['apps'] if a['name'] == '快看图大师')
        self.assertEqual(self.call('app_installed', app_ids=[qv['id']]), {qv['id']: True})
        job = self.call('app_leftovers', app_id=qv['id'])
        while (s := self.call('job', job_id=job))['status'] == 'running':
            time.sleep(0.02)
        self.assertEqual(s['status'], 'error', 'nothing to look for before it was uninstalled here')
        self.assertTrue(self.call('app_uninstall', app_id=qv['id'])['simulated'])
        self.assertEqual(self.call('app_installed', app_ids=[qv['id']]), {qv['id']: False})
        rows = self.wait(self.call('app_leftovers', app_id=qv['id']))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r['blocked'] is None for r in rows))
        selected = [r['path'] for r in rows if not r['caution']]
        r = self.wait(self.call('delete_paths', items=selected, mode='recycle', source='uninstalled',
                                versions=self.reviewed_versions(selected, 'uninstalled')))
        self.assertEqual(len(r['done']), 2)
        self.assertEqual(self.call('history', limit=1)[0]['details']['source'], 'uninstalled')

    def test_closing_a_program_unlocks_its_rule_without_rescanning(self):
        plan = self.checkup(use_ai=False)
        edge = next(i for i in plan['items'] if i['id'] == 'rule:edge')
        self.assertTrue(edge['blocked'].startswith('请先关闭'))
        self.assertFalse(edge['selected'])
        r = self.call('running_check')
        self.assertEqual(r['running']['edge'], ['msedge.exe'])
        self.assertEqual(r['plan_changed'], [], 'still running: nothing changes')
        self.sb.state['processes'] = ['explorer.exe']  # the user closes Edge
        r = self.call('running_check')
        self.assertEqual(r['running']['edge'], [])
        self.assertEqual(r['plan_changed'], ['rule:edge'])
        edge = next(i for i in self.call('plan')['items'] if i['id'] == 'rule:edge')
        self.assertIsNone(edge['blocked'])
        self.assertEqual((edge['group'], edge['selected']), ('safe', False), 'unlock without expanding permanent deletion')
        self.assertIn('解除占用', edge['basis'][-1])
        self.assertFalse(next(row for row in self.call('junk_result') if row['id'] == 'edge')['selected'])
        self.assertFalse(self.call('running_check')['plan_changed'])
        self.assertEqual(sum(1 for b in edge['basis'] if b.startswith(('自动勾选', '没有'))), 1)
        self.sb.state['processes'] = ['msedge.exe']  # opened again
        self.assertEqual(self.call('running_check')['plan_changed'], ['rule:edge'])
        edge = next(i for i in self.call('plan')['items'] if i['id'] == 'rule:edge')
        self.assertFalse(edge['selected'])
        self.assertEqual(edge['blocked'], '请先关闭 msedge.exe')

    def test_info_items_offer_what_to_do(self):
        plan = self.checkup(use_ai=False)
        info = {i['title']: i for i in plan['items'] if i['group'] == 'info'}
        self.assertEqual(info['休眠文件']['actions'][0]['kind'], 'hibernate')
        self.assertEqual(info['虚拟内存页面文件']['actions'][0], {'kind': 'settings', 'arg': 'virtual_memory', 'label': '打开虚拟内存设置'})
        self.assertEqual(info['组件存储（WinSxS）']['actions'][0]['arg'], 'junk')
        self.assertIn('copy', [a['kind'] for a in info['Docker Desktop 数据']['actions']])
        for page in ('virtual_memory', 'windows_update'):
            r = self.bridge.call('open_system_page', {'page': page})
            self.assertFalse(r['ok'], 'the simulation never opens real system settings')
            self.assertIn('演练环境', r['error'])

    def test_hibernation_off_and_undo(self):
        self.checkup(use_ai=False)
        hiberfil = os.path.join(self.backend.env['SystemDrive'], 'hiberfil.sys')
        self.assertTrue(os.path.exists(hiberfil))
        self.call('hibernate_set', enabled=False)
        self.assertFalse(os.path.exists(hiberfil))
        item = next(i for i in self.call('plan')['items'] if i['title'] == '休眠文件')
        self.assertEqual(item['status'], 'done')
        entry = self.call('history')[0]
        self.assertEqual(entry['kind'], 'system')
        self.assertEqual(entry['freed'], 3270 * 1024 * 1024)
        self.call('revert', entry_id=entry['id'])
        self.assertTrue(os.path.exists(hiberfil), 'undo turns hibernation back on')

    def test_the_prompt_asks_to_look_inside_installed_programs(self):
        from panxu.analyst import SPACE_SYSTEM_PROMPT
        self.assertIn('installed_app', SPACE_SYSTEM_PROMPT)
        self.assertIn('descend', SPACE_SYSTEM_PROMPT.split('10.')[1])

    def test_model_cannot_put_windows_components_into_the_plan(self):
        plan = self.checkup()
        startup = [i['title'] for i in plan['items'] if i['action'] == 'disable']
        self.assertTrue(startup)
        self.assertNotIn('Windows Security notification icon', startup)
        self.assertNotIn('Realtek HD Audio Universal Service', startup)

    def test_checkup_never_sends_file_content(self):
        self.backend.settings.update({'ai': {'send_file_content': True}})
        self.checkup()
        sent = [row for req in self.model.requests for row in (req if isinstance(req, list) else [])]
        self.assertTrue(any('group' in r for r in sent))
        self.assertFalse(any('excerpt' in r for r in sent))

    def test_bold_selection(self):
        plan = self.checkup(use_ai=False, auto_threshold=5)  # explicit 积极 selection remains supported
        by_id = {i['id']: i for i in plan['items']}
        self.assertNotIn('rule:uv', by_id, 'uv manages its own shared cache')
        for rule in ('npm', 'pip', 'shader_cache', 'adobe_media_cache', 'thumbcache'):
            self.assertTrue(by_id['rule:' + rule]['selected'], rule)
            self.assertIn('勾选门槛（5 分）', by_id['rule:' + rule]['basis'][-1])
        self.assertFalse(by_id['rule:gradle']['eligible'], 'offline dependencies require an explicit choice')
        self.assertIn('离线', by_id['rule:gradle']['hold_reason'])
        for rule in ('recycle_bin', 'windows_old', 'component_store', 'gradle', 'wer', 'cbs_logs',
                     'delivery_opt', 'upgrade_leftovers', 'browser_downloads'):
            if 'rule:' + rule in by_id:
                self.assertFalse(by_id['rule:' + rule]['selected'], rule)
        guessed = {i['title']: i for i in plan['items'] if i['source'] == 'heuristic'}
        self.assertTrue(guessed['caches']['selected'], 'offer the old cache separately from rule-covered logs')
        self.assertIn('IntelliJIdea2021.1', guessed['caches']['paths'][0])
        game = guessed['OldGameStudio']
        self.assertFalse(game['selected'], 'it holds SaveGames')
        self.assertIn('存档', game['basis'][-1])
        tool = guessed['SimTool-1.0']
        self.assertFalse(tool['selected'], 'an old version that is a program itself, not its data')
        self.assertIn('程序文件', tool['basis'][-1])
        for item in plan['items']:
            if item['selected']:
                self.assertFalse(item.get('personal'), item['title'])
                self.assertTrue(item['basis'][-1].startswith('自动勾选'), item['title'])
                self.assertIn(item['action'], ('delete', 'recycle'))
                if item['action'] == 'delete':
                    self.assertEqual(item['source'], 'rule', 'only rebuildable rule caches are deleted for good')

    def test_cleaning_on_a_tool_page_updates_the_plan(self):
        plan = self.checkup(use_ai=False)
        self.wait(self.call('junk_clean', rule_ids=['user_temp']))
        file_item = next(i for i in plan['items'] if i.get('finding_kind') == 'incomplete_download')
        finding = next(f for f in self.call('insights_result')['findings'] if f['id'] == file_item['finding'])
        self.wait(self.call('insights_delete', finding_id=finding['id'], paths_to_delete=file_item['paths']))
        fresh = {i['id']: i for i in self.call('plan')['items']}
        self.assertEqual(fresh['rule:user_temp']['status'], 'done')
        self.assertIn('垃圾清理', fresh['rule:user_temp']['result'])
        self.assertEqual(fresh[file_item['id']]['status'], 'done')

    def test_threshold_option(self):
        strict = self.checkup(use_ai=False, auto_threshold=10)
        self.assertEqual(strict['threshold'], 10)
        ticked = [i for i in strict['items'] if i['selected']]
        self.assertTrue(ticked)
        self.assertTrue(all(i['source'] == 'rule' and i['score'] == 95 for i in ticked), 'only default rules reach 10')
        loose = self.checkup(use_ai=False, auto_threshold=0)
        held = [i for i in loose['items'] if not i['selected'] and i['action'] != 'none' and not i['blocked']]
        self.assertTrue(held, 'a threshold of 0 still leaves personal and guarded items alone')
        self.assertTrue(all(i.get('personal') or not i['eligible'] for i in held))

    def test_bold_ai_threshold_and_guards(self):
        from panxu import checkup
        policy = paths.ProtectionPolicy(self.backend.env, allowed_roots=[self.sb.root], drive_roots=self.sb.drive_roots)
        scan, rows = self._scanned_cache_rows([('SureEnough', 90, 0.72), ('Unsure', 90, 0.6)])
        careful = checkup.PlanBuilder(policy, threshold=8)
        careful.add_ai_dirs(rows, self.backend.env, scan=scan)
        self.assertEqual([i['selected'] for i in careful.items], [False, False])
        bold = checkup.PlanBuilder(policy, threshold=5)
        bold.add_ai_dirs(rows, self.backend.env, scan=scan)
        self.assertEqual([i['selected'] for i in bold.items], [True, False])
        self.assertIn('70%', bold.items[1]['basis'][-1])
        # 「需要你确认」 is the model saying it cannot tell: its confidence in that is no reason to clean
        unsure = [{**row, 'verdict': 'review', 'verdict_label': '需要你确认', 'confidence': conf}
                  for row, conf in zip(rows, (0.95, 0.35))]
        both = checkup.PlanBuilder(policy, threshold=5)
        both.add_ai_dirs(unsure, self.backend.env, scan=scan)
        self.assertEqual([i['score'] for i in both.items], [50, 50])

    def test_the_model_cannot_raise_an_older_version_it_only_knew_by_name(self):
        # found on a real PC: delivery_notes.md (an older version, not identical) got 7 points because the model,
        # which saw only names, sizes and 盘序's own note 「较旧的版本」, said 「可以删除」
        from panxu import checkup
        policy = paths.ProtectionPolicy(self.backend.env, allowed_roots=[self.sb.root], drive_roots=self.sb.drive_roots)
        docs = os.path.join(self.backend.env['USERPROFILE'], 'Documents')
        mb = 1024 * 1024

        def rec(name, **extra):
            return {'path': os.path.join(docs, name), 'name': name, 'size': 5 * mb, 'category': 'document', **extra}
        older = rec('delivery_notes.md', note='较旧的版本', remove=False, score=35)
        copy = rec('notes - 副本.md', note='和「notes.md」内容完全相同', remove=True, score=85)
        tiny = rec('plan.md', size=2039, note='较旧的版本', remove=False, score=35)
        archive = rec('pack.rar', note='旁边有同名文件夹「pack」，可能已经解压过', remove=False, score=50, category='archive')
        versions = {'id': 'ver-1', 'kind': 'name_versions', 'kind_label': '同一文件的多个版本',
                    'files': [older, copy, tiny], 'reason': '名字相近', 'advice': '保留最新的一份', 'confidence': 0.45}
        archives = {'id': 'archives', 'kind': 'archive_extracted', 'kind_label': '已经解压过的压缩包', 'files': [archive],
                    'reason': '旁边已有同名的解压文件夹', 'advice': '', 'confidence': 0.6}
        said = {'verdict': 'delete', 'verdict_label': '可以删除', 'reason': '已有 v9 版本', 'with_content': False}

        def scores(ai):
            builder = checkup.PlanBuilder(policy)
            builder.add_insights([versions, archives], {x['path']: ai for x in (older, copy, tiny, archive)})
            return {i['title']: i for i in builder.items}
        by_name = scores(said)
        self.assertEqual(by_name['delivery_notes.md']['score'], 35)
        self.assertTrue(any('没有读取文件内容' in line for line in by_name['delivery_notes.md']['basis']))
        self.assertEqual(by_name['notes - 副本.md']['score'], 85, 'an identical copy needs no content to be judged')
        self.assertEqual(scores({**said, 'with_content': True})['delivery_notes.md']['score'], 55)
        self.assertNotIn('pack.rar', by_name, 'an archive 盘序 could not check against its folder is not offered')
        self.assertNotIn('plan.md', by_name, 'a 2 KB file frees nothing worth a place in the plan')

    def test_duplicates_in_projects_are_shown_but_scored_low(self):
        # found on a real PC: the same font in two projects' lib\fonts folders; each project loads its own copy
        from panxu import checkup
        policy = paths.ProtectionPolicy(self.backend.env, allowed_roots=[self.sb.root], drive_roots=self.sb.drive_roots)
        docs = os.path.join(self.backend.env['USERPROFILE'], 'Documents')

        def copy(rel, place=None, root=None):
            f = {'path': os.path.join(docs, *rel.split('/')), 'mtime': 100.0}
            if place:
                f.update(place=place, place_root=os.path.join(docs, root))
            return f
        groups = [
            {'size': 5 << 20, 'files': [copy('瑜伽/代码工程/lib/fonts/Noto.woff', 'project', '瑜伽/代码工程'),
                                        copy('动画/代码工程/lib/fonts/Noto.woff', 'project', '动画/代码工程')]},
            {'size': 6 << 20, 'files': [copy('游戏/assets/hero.png', 'project', '游戏'),
                                        copy('游戏/dist/hero.png', 'build', '游戏')]},
            {'size': 7 << 20, 'files': [copy('下载/score.wav'), copy('片子/public/score.wav', 'project', '片子')]},
            {'size': 8 << 20, 'files': [copy('照片/a.jpg'), copy('照片/a (1).jpg')]},
            # the story's audio folder next to its code project: maybe the material a script reads
            {'size': 9 << 20, 'files': [copy('故事/代码工程/public/mix.wav', 'project', '故事/代码工程'),
                                        copy('故事/audio/mix.wav', 'near', '故事')]},
            {'size': 10 << 20, 'files': [copy('故事/audio/take.wav', 'near', '故事'), copy('下载/take.wav')]},
        ]
        builder = checkup.PlanBuilder(policy)
        builder.add_duplicates({'groups': groups})
        by_title = {i['title'].split(' 等')[0]: i for i in builder.items}
        fonts = by_title['Noto.woff']
        self.assertEqual(fonts['score'], 30, 'each project may load its own copy')
        self.assertIn('可能各自引用', fonts['basis'][1])
        self.assertFalse(fonts['selected'])
        self.assertEqual(by_title['hero.png']['score'], 50, 'only the build output goes: a build writes it again')
        self.assertIn('assets', by_title['hero.png']['keep'])
        wav = by_title['score.wav']
        self.assertEqual((wav['score'], len(wav['paths'])), (40, 1))
        self.assertTrue(wav['manual_only'])
        self.assertTrue(any('独立副本' in line for line in wav['basis']))
        self.assertIn('下载', wav['paths'][0], 'the loose copy goes, the project keeps its own')
        self.assertEqual(by_title['a.jpg']['score'], 85)
        mix = by_title['mix.wav']
        self.assertEqual(mix['score'], 50, 'the project keeps its copy; the one next to it may be its material')
        self.assertTrue(any('素材来源' in line for line in mix['basis']))
        take = by_title['take.wav']
        self.assertEqual((take['score'], take['keep']), (40, os.path.join(docs, '故事', 'audio', 'take.wav')),
                         'the copy next to the project stays, the one in 下载 goes')

    def test_duplicates_follow_what_the_project_mentions_and_the_ai(self):
        from panxu import checkup
        policy = paths.ProtectionPolicy(self.backend.env, allowed_roots=[self.sb.root], drive_roots=self.sb.drive_roots)
        docs = os.path.join(self.backend.env['USERPROFILE'], 'Documents')

        def copy(rel, place=None, root=None, mentioned=None):
            f = {'path': os.path.join(docs, *rel.split('/')), 'mtime': 100.0}
            if place:
                f.update(place=place, place_root=os.path.join(docs, root))
            if mentioned is not None:
                f['refs'] = {'found': mentioned, 'count': len(mentioned), 'searched': 40, 'complete': True}
            return f
        yoga = copy('瑜伽/代码工程/lib/fonts/Noto.woff', 'project', '瑜伽/代码工程', ['src\\style.css'])
        film = copy('短片/代码工程/lib/fonts/Noto.woff', 'project', '短片/代码工程', [])
        dl = copy('下载/song.mp3')
        archive = copy('归档/song.mp3')
        groups = {'groups': [{'size': 5 << 20, 'files': [film, yoga]}, {'size': 6 << 20, 'files': [dl, archive]}]}

        def plan(dup_ai=None):
            builder = checkup.PlanBuilder(policy)
            builder.add_duplicates(groups, dup_ai)
            return {i['title'].split(' 等')[0]: i for i in builder.items}
        fonts = plan()['Noto.woff']
        self.assertEqual((fonts['keep'], fonts['paths'], fonts['score']), (yoga['path'], [film['path']], 60),
                         'the project whose CSS loads the font keeps it; the other never mentions it')
        self.assertTrue(any('style.css' in line for line in fonts['basis']))
        self.assertTrue(any('没有提到' in line for line in fonts['basis']))
        said = lambda verdict: {'verdict': verdict, 'verdict_label': verdict, 'reason': '测试'}  # noqa: E731
        # the model may hold a copy back...
        held = plan({film['path']: said('keep')})['Noto.woff']
        self.assertIn('建议先保留', held['why'])
        self.assertFalse(held['selected'] or held['eligible'])
        self.assertEqual((held['keep'], held['score']), (yoga['path'], 20), 'both stay: offered, but at 2 points')
        self.assertEqual(plan({archive['path']: said('careful')})['song.mp3']['score'], 40)
        # ...and choose which loose copy goes, but never remove what the project mentions
        self.assertEqual(plan({archive['path']: said('delete'), dl['path']: said('keep')})['song.mp3']['keep'], dl['path'])
        self.assertEqual(plan({yoga['path']: said('delete')})['Noto.woff']['keep'], yoga['path'])
        self.assertEqual(plan({film['path']: said('delete')})['Noto.woff']['score'], 70, 'a little higher, at most 7')

    def test_without_ai_heuristics_fill_in(self):
        plan = self.checkup(use_ai=False, auto_threshold=8)
        self.assertEqual(self.model.requests, [])
        self.assertFalse(plan['ai']['used'])
        guessed = {i['title']: i for i in plan['items'] if i['source'] == 'heuristic'}
        self.assertIn('OldGameStudio', guessed, 'no installed program and untouched for years')
        self.assertIn('caches', guessed, 'the old-version cache stays visible without also offering its rule-covered logs')
        self.assertNotIn('FooSoft', guessed, 'FooSoft is still installed')
        for item in guessed.values():
            self.assertFalse(item['selected'])

    def test_a_folder_a_running_program_uses_is_left_alone_and_stays_in_the_plan(self):
        plan = self.checkup()
        folders = [i for i in plan['items'] if i['action'] == 'recycle' and i['kind'] == 'paths' and not i['blocked']
                   and len(i['paths']) == 1 and os.path.isdir(i['paths'][0])]
        self.assertGreaterEqual(len(folders), 2)
        busy, free = folders[0], folders[1]
        before = sorted(os.listdir(busy['paths'][0]))
        self.backend.sandbox.state['in_use'] = {busy['paths'][0]: 'Unity Hub'}
        report = self.wait(self.call('plan_execute', item_ids=[busy['id'], free['id']]))
        self.assertEqual(report['failures'], [], 'in use is not a failure')
        self.assertEqual([(s['title'], s['by']) for s in report['skipped']], [(busy['title'], ['Unity Hub'])])
        self.assertEqual(sorted(os.listdir(busy['paths'][0])), before, 'nothing in it was touched')
        self.assertFalse(os.path.exists(free['paths'][0]), 'and it did not cost the other item')
        self.assertEqual(report['items'][busy['id']]['status'], 'held')
        items = {i['id']: i for i in self.call('plan')['items']}
        self.assertEqual(items[busy['id']]['status'], 'pending')      # still to do: no new check-up needed
        self.assertEqual(items[busy['id']]['in_use'], '「Unity Hub」正在使用')
        self.assertEqual(items[free['id']]['status'], 'done')
        # the program was closed: the same item now goes
        self.backend.sandbox.state['in_use'] = {}
        report = self.wait(self.call('plan_execute', item_ids=[busy['id']]))
        self.assertEqual((report['failures'], report['skipped']), ([], []))
        self.assertFalse(os.path.exists(busy['paths'][0]))
        item = next(i for i in self.call('plan')['items'] if i['id'] == busy['id'])
        self.assertEqual(item['status'], 'done')
        self.assertNotIn('in_use', item)

    def test_execute_everything(self):
        plan = self.checkup()
        # a program's uninstaller runs from its own row, never with the rest of the plan
        ids = [i['id'] for i in plan['items'] if not i['blocked'] and i['action'] not in ('none', 'uninstall')]
        preview = self.call('plan_preview', item_ids=ids)
        self.assertGreater(preview['delete']['count'], 0)
        self.assertGreater(preview['recycle']['count'], 0)
        recycle_paths = [p for i in plan['items'] if i['id'] in ids and i['action'] == 'recycle' for p in i['paths']]
        report = self.wait(self.call('plan_execute', item_ids=ids))
        self.assertEqual(report['failures'], [])
        self.assertEqual(report['recycled']['count'], len(recycle_paths))
        for p in recycle_paths:
            self.assertFalse(os.path.exists(p), p)
        originals = {paths.key(r['original']) for r in self.call('sandbox_recycle_list')}
        self.assertEqual(originals, {paths.key(p) for p in recycle_paths})
        temp_left = os.path.join(self.backend.env['TEMP'], 'still_in_use.tmp')
        self.assertTrue(os.path.exists(temp_left), 'files younger than 24 hours stay')
        done = [i for i in self.call('plan')['items'] if i['id'] in ids]
        self.assertEqual({i['status'] for i in done}, {'done'})
        # sizes come back as numbers (the page writes the unit), the words stay short
        for item in done:
            if item['action'] in ('delete', 'recycle'):
                self.assertIsInstance(item.get('freed'), int, item['title'])
            self.assertNotIn('字节', item['result'])
        self.assertEqual(sum(i['freed'] for i in done if i['action'] == 'delete'), report['deleted']['bytes'])
        kinds = [h['kind'] for h in self.call('history')]
        for kind in ('junk', 'recycle', 'startup', 'service', 'ai'):
            self.assertIn(kind, kinds)
        self.assertTrue(report['services'], 'third-party services the model would not start at boot were changed')
        again = self.bridge.call('plan_execute', {'item_ids': ids})
        self.assertTrue(again['ok'])
        status = self.bridge.call('job', {'job_id': again['data']})
        while status['data']['status'] == 'running':
            time.sleep(0.05)
            status = self.bridge.call('job', {'job_id': again['data']})
        self.assertEqual(status['data']['status'], 'error', 'finished items cannot run twice')

    def test_plan_refuses_paths_that_became_protected(self):
        plan = self.checkup()
        item = next(i for i in plan['items'] if i['source'] == 'insight' and not i['blocked'])
        self.backend.settings.update({'excluded_paths': [os.path.dirname(item['paths'][0])]})
        report = self.wait(self.call('plan_execute', item_ids=[item['id']]))
        self.assertTrue(os.path.exists(item['paths'][0]))
        self.assertEqual(report['failures'][0]['reason'], '位于你设置的排除目录中')

    def test_ask_includes_only_the_selected_copys_flags(self):
        path = os.path.join(self.sb.drive_roots[0], 'project', 'file.png')
        self.backend.dups = {'groups': [{'files': [
            {'path': path, 'place': 'project', 'place_root': 'private-root',
             'refs': {'found': ['private-name.js'], 'count': 1, 'searched': 9, 'complete': False}},
            {'path': 'private-sibling'}]}]}
        ctx = self.backend._file_context(path, False)
        self.assertEqual(ctx['duplicate']['references'], {'count': 1, 'searched': 9, 'complete': False})
        self.assertNotIn('private-', json.dumps(ctx))

    def test_ask_builds_context_without_user_names(self):
        plan = self.checkup()
        item = next(i for i in plan['items'] if i['source'] == 'heuristic' or i['source'] == 'ai')
        answer = self.wait(self.call('ai_ask', messages=[{'role': 'user', 'content': '这是什么？'}],
                                     target={'type': 'plan_item', 'id': item['id']}, page='首页'))
        self.assertEqual(answer['answer'], '可以删除。')
        system = self.model.requests[-1]['system']
        self.assertIn('%LOCALAPPDATA%', system)
        self.assertNotIn(self.sb.root, system)
        # the same first question is answered from the cache
        again = self.wait(self.call('ai_ask', messages=[{'role': 'user', 'content': '这是什么？'}],
                                    target={'type': 'plan_item', 'id': item['id']}, page='首页'))
        self.assertTrue(again['cached'])
        glob = self.wait(self.call('ai_ask', messages=[{'role': 'user', 'content': 'C 盘怎么了？'}]))
        self.assertTrue(glob['answer'])
        system = self.model.requests[-1]['system']
        self.assertIn('cleanup_plan', system)
        # the context is JSON inside the prompt, so compare JSON-escaped text
        self.assertIn(json.dumps('C:\\Users')[1:-1], system, 'simulated drive folders are shown as drive letters')
        leaked = json.dumps(self.tmp)[1:-1]
        self.assertNotIn(leaked, system, 'nothing outside the simulation reaches the model')
        startup = self.wait(self.call('ai_ask', messages=[{'role': 'user', 'content': '这是什么？'}],
                                      target={'type': 'startup', 'id': 'hkcu_run:QuickViewHelper'}))
        self.assertTrue(startup['answer'])
        self.assertNotIn(leaked, self.model.requests[-1]['system'])

    def test_advisor_document_scoped_to_current_permission_and_connection(self):
        folder = os.path.join(self.backend.env['USERPROFILE'], 'Documents', 'sample-qa')
        os.makedirs(folder)
        path = os.path.join(folder, 'document.txt')
        with open(path, 'w', encoding='utf-8') as out:
            out.write('甲' * 800 + '尾部不得发送')
        query = {'messages': [{'role': 'user', 'content': '简介'}], 'target': {'type': 'file', 'path': path},
                 'include_content': True}
        self.assertFalse(self.bridge.call('ai_ask', query)['ok'])
        self.model.cache_scope = 'current'
        self.backend.settings.update({'ai': {'send_file_content': True}})
        with patch('panxu.insights.content_excerpt', side_effect=AssertionError('read too early')):
            self.assertFalse(self.bridge.call('ai_ask', {**query, 'connection_signature': 'previous'})['ok'])
        for _ in range(2):
            result = self.wait(self.call('ai_ask', **query, connection_signature='current'))
            self.assertFalse(result['cached'])
            self.assertIn('甲' * 800, self.model.requests[-1]['system'])
            self.assertNotIn('尾部不得发送', self.model.requests[-1]['system'])
        self.backend.settings.update({'excluded_paths': [folder]})
        with patch('panxu.insights.content_excerpt', side_effect=AssertionError('excluded')):
            for kind in ('file', 'path'):
                for content in (True, False):
                    response = self.bridge.call('ai_ask', {**query, 'target': {'type': kind, 'path': path},
                                                          'include_content': content})
                    self.assertFalse(response['ok'])
                    self.assertIn('排除', response['error'])
        self.assertEqual(len(self.model.requests), 2)

    def test_file_content_needs_the_setting(self):
        self.checkup(use_ai=False)
        ids = [f['id'] for f in self.call('insights_result')['findings']]
        r = self.bridge.call('ai_review_files', {'finding_ids': ids, 'include_content': True})
        self.assertFalse(r['ok'])
        self.backend.settings.update({'ai': {'send_file_content': True}})
        preview = self.call('ai_review_preview', finding_ids=ids)
        self.assertTrue(any(f['name'].endswith('.docx') for f in preview['content_files']))
        result = self.wait(self.call('ai_review_files', finding_ids=ids, include_content=True))
        self.assertTrue(result['files'])
        sent = [row for req in self.model.requests for row in req]
        self.assertTrue(any('毕业论文' in r.get('excerpt', '') or '基于深度学习' in r.get('excerpt', '') for r in sent))
        log = next(h for h in self.call('history') if h['kind'] == 'ai')
        self.assertTrue(log['details']['content_files'], 'the log records which documents were read')

    def test_file_review_intersects_search_results_with_current_permission_and_preview(self):
        self.checkup(use_ai=False)
        self.backend.settings.update({'ai': {'send_file_content': True}})
        ids = [f['id'] for f in self.call('insights_result')['findings']]
        docs = self.call('ai_review_preview', finding_ids=ids)['content_files']
        self.assertGreater(len(docs), 1)
        one = docs[0]
        allowed = [one['path'], 'not-in-the-scan']
        preview = self.call('ai_review_preview', finding_ids=ids, file_paths=allowed)
        self.assertEqual(preview['content_files'], [one])
        self.assertEqual([f['path'] for f in preview['files']], [one['path']])
        self.assertFalse(self.call('ai_review_preview', finding_ids=ids, file_paths=[])['files'])
        with patch('panxu.insights.content_excerpt', return_value='ok') as excerpt:
            result = self.wait(self.call('ai_review_files', finding_ids=ids, file_paths=allowed, include_content=True))
            excerpt.assert_called_once_with(one['path'], 800)
        self.assertEqual(list(result['files']), [one['path']])
        self.assertEqual([r['name'] for batch in self.model.requests for r in batch], [one['name']])
        self.backend.settings.update({'excluded_paths': [one['path']]})
        self.assertFalse(self.bridge.call('ai_review_files', {'finding_ids': ids, 'file_paths': allowed})['ok'])

    def test_review_of_one_copy_keeps_the_other_filename_and_group_fingerprint_local(self):
        plan = self.checkup(use_ai=False)
        original = '毕业论文_最终版.docx'
        versions = next(f for f in self.backend.insights['findings'] if f['kind'] == 'name_versions'
                        and any(x['name'] == original for x in f['files']))
        copy = next(x for x in versions['files'] if original in x['note'])
        path = copy['path']
        self.wait(self.call('ai_review_files', finding_ids=[versions['id']], file_paths=[path]))
        sent = [row for batch in self.model.requests for row in batch]
        self.assertEqual([x['name'] for x in sent], [copy['name']])
        self.assertIn('内容完全相同', sent[0]['note'])
        self.assertNotIn(versions['id'], str(sent))
        self.assertIsInstance(sent[0]['group_id'], int)
        self.backend.file_ai[path]['reason'] = '保留' + original
        item = next(i for i in plan['items'] if i.get('paths') == [path])
        for payload in (sent, self.backend._ask_context({'type': 'file', 'path': path}, 'mine', False),
                        self.backend._ask_context({'type': 'plan_item', 'id': item['id']}, 'home', False)):
            self.assertNotIn(original, str(payload))
        self.assertIn(original, copy['note'], 'local notes still identify the retained file')
        self.assertNotIn(path, self.backend.large_ai)
        previous = self.backend.file_ai
        self.wait(self.call('insights_scan', roots=[os.path.dirname(path)]))
        previous[path] = {'verdict': 'delete'}
        self.assertNotIn(path, self.backend.file_ai, 'stale answers should not follow paths into a new scan')

    def test_file_review_cache_depends_on_the_current_local_evidence(self):
        self.checkup(use_ai=False)
        x = {'name': '笔记.docx', 'path': self.make('笔记.docx', 120), 'mtime': 100, 'size': 120,
             'group': '同一文件的多个版本', 'note': '与另一份内容完全相同'}
        client = self.backend._client()
        review = self.backend.analyst.review_files
        self.assertEqual(review([x], client)['requests'], 1)
        self.assertEqual(review([x], client)['requests'], 0)
        self.assertEqual(review([{**x, 'note': '最新的一份'}], client)['requests'], 1)

    def test_excerpt_skips_a_replaced_or_redirected_path(self):
        from panxu import insights
        path = self.make('article.txt', 100)
        with patch.object(fsops, 'has_reparse_ancestor', return_value=True), \
                patch('builtins.open', side_effect=AssertionError('unexpected file read')):
            self.assertIsNone(insights.content_excerpt(path))

    def test_my_files_page_scores_follow_the_same_rule(self):
        self.checkup(use_ai=False)
        versions = next(f for f in self.call('insights_result')['findings'] if f['kind'] == 'name_versions'
                        and any(x['note'] == '较旧的版本' for x in f['files']))
        older = next(x for x in versions['files'] if x['note'] == '较旧的版本')
        self.backend.file_ai[older['path']] = {'verdict': 'delete', 'verdict_label': '可以删除', 'with_content': False}
        shown = next(f for f in self.call('insights_result')['findings'] if f['id'] == versions['id'])
        self.assertEqual(next(x for x in shown['files'] if x['path'] == older['path'])['score'], 35,
                         'a name-only 「可以删除」 does not raise an older version on 我的文件 either')

    def test_progress_says_how_far_each_stage_is_and_remembers_how_long_it_took(self):
        from panxu import checkup

        def watch():
            seen, job_id = [], self.call('checkup')
            while True:
                s = self.call('job', job_id=job_id)
                seen.append(dict(s['progress']))
                if s['status'] != 'running':
                    self.assertEqual(s['status'], 'done', s.get('error'))
                    return seen
                time.sleep(0.005)
        first = watch()
        parts = [p['part'] for p in first if isinstance(p.get('part'), (int, float))]
        self.assertTrue(parts and all(0 <= x <= 1 for x in parts))
        self.assertTrue(any(p.get('count') for p in first), 'a count shows it is working')
        learned = checkup.load_timings(self.backend.data_dir)
        self.assertTrue({'junk', 'insights', 'ai', 'plan'} <= set(learned), learned)
        # the next check-up's bar is in the proportions this PC took
        self.assertEqual(watch()[-1]['expected'].keys(), learned.keys())
        # find_duplicates' phases as one part of the stage; listing has no total
        self.assertEqual(checkup.dup_progress({'phase': 'listing', 'files': 12}), (None, '列出文件', '已找到 12 个文件'))
        self.assertAlmostEqual(checkup.dup_progress({'phase': 'quick', 'done': 5, 'total': 10})[0], 0.4)
        self.assertAlmostEqual(checkup.dup_progress({'phase': 'full', 'bytes_done': 1, 'bytes_total': 2})[0], 0.725)

    def test_the_user_chooses_which_duplicate_copies_go(self):
        plan = self.checkup(use_ai=False)
        fonts = next(i for i in plan['items'] if i['source'] == 'dup' and 'NotoSerifJP' in i['title'])
        copies = [f['path'] for f in fonts['dup_files']]
        mentioned = next(f['path'] for f in fonts['dup_files'] if (f.get('refs') or {}).get('count'))
        self.assertNotIn(mentioned, fonts['paths'], 'by default the copy style.css loads stays')
        # the user removes the mentioned one instead: allowed, and the item says what that risks
        item = self.call('plan_dup_choose', item_id=fonts['id'], remove=[mentioned])
        self.assertEqual(item['paths'], [mentioned])
        self.assertEqual(item['score'], 20)
        self.assertTrue(any('提到' in line for line in item['basis']))
        self.assertTrue(item['basis'][-1].startswith('没有自动勾选'))
        self.assertEqual(self.call('plan')['items'][[i['id'] for i in plan['items']].index(fonts['id'])]['paths'], [mentioned])
        r = self.bridge.call('plan_dup_choose', {'item_id': fonts['id'], 'remove': []})
        self.assertFalse(r['ok'], 'nothing to remove is no choice')
        # what runs is what was chosen
        report = self.wait(self.call('plan_execute', item_ids=[fonts['id']]))
        self.assertEqual(report['recycled']['count'], 1)
        self.assertFalse(os.path.exists(mentioned))
        self.assertTrue(all(os.path.exists(p) for p in copies if p != mentioned))

    def test_unknown_recycle_receipts_do_not_inflate_confirmed_counts_or_release_bytes(self):
        plan = self.checkup(use_ai=False)
        item = next(i for i in plan['items'] if i['action'] == 'recycle' and not i['blocked'] and i['size']
                    and len(i['paths']) == 1)
        with patch.object(fsops, '_arrived_in_bin', return_value=set()), \
                patch.object(fsops.winapi, 'simulation', return_value=None):
            report = self.wait(self.call('plan_execute', item_ids=[item['id']]))
        self.assertEqual(report['unconfirmed']['count'], 1)
        self.assertGreater(report['unconfirmed']['bytes'], 0)
        self.assertEqual(report['unconfirmed']['paths'], item['paths'])
        for key in ('permanent', 'recycled'):
            self.assertEqual((report[key]['bytes'], report[key]['count']), (0, 0))
        entry = next(h for h in self.call('history') if h['kind'] == 'recycle')
        self.assertEqual(entry['details']['unconfirmed_count'], 1)
        self.assertEqual(entry['details']['permanent_bytes'], 0)
        self.assertIn('待核实', entry['title'])
        self.assertIn('待核实', report['items'][item['id']]['note'])

    def test_what_windows_deleted_instead_of_recycling_is_said_and_recorded(self):
        plan = self.checkup(use_ai=False)
        going = [i for i in plan['items'] if i['action'] == 'recycle' and not i['blocked'] and i['size']]
        biggest = max(going, key=lambda i: i['size'])
        self.sb.recycle_limit = biggest['size'] - 1  # only the largest does not fit (the user said yes to Windows)
        report = self.wait(self.call('plan_execute', item_ids=[i['id'] for i in going]))
        self.assertEqual(report['permanent']['count'], len(biggest['paths']))
        self.assertGreater(report['permanent']['bytes'], 0)
        item = next(i for i in self.call('plan')['items'] if i['id'] == biggest['id'])
        self.assertTrue(item.get('permanent'))
        self.assertIn('直接删除', item['result'])
        entry = next(h for h in self.call('history') if h['kind'] == 'recycle')
        self.assertIn('直接删除', entry['title'])
        self.assertEqual(entry['details']['permanent_bytes'], report['permanent']['bytes'])
        # a deletion from a tool page says it too
        self.call('sandbox_reset')
        self.sb.recycle_limit = 0
        target = os.path.join(self.backend.env['USERPROFILE'], 'Downloads', 'SteamSetup.exe')
        result = self.wait(self.call('delete_paths', items=[target], mode='recycle'))
        self.assertEqual((result['permanent'], result['mode']), ([target], 'recycle'))
        self.assertIn('直接删除', self.call('history')[0]['title'])

    def test_every_copy_of_a_duplicate_may_go_when_the_user_says_so(self):
        plan = self.checkup(use_ai=False)
        fonts = next(i for i in plan['items'] if i['source'] == 'dup' and 'NotoSerifJP' in i['title'])
        copies = [f['path'] for f in fonts['dup_files']]
        item = self.call('plan_dup_choose', item_id=fonts['id'], remove=copies)
        self.assertEqual((sorted(item['paths']), item['keep']), (sorted(copies), None))
        self.assertEqual(item['score'], 15, 'the file itself goes: 2 points')
        self.assertTrue(any('一份都不剩' in line for line in item['basis']))
        self.assertEqual(self.call('plan_preview', item_ids=[fonts['id']])['all_copies'], [item['title']], 'the dialog warns')
        report = self.wait(self.call('plan_execute', item_ids=[fonts['id']]))
        self.assertEqual(report['recycled']['count'], len(copies))
        self.assertFalse(any(os.path.exists(p) for p in copies))
        # 重复文件 page: the same
        self.call('sandbox_reset')
        docs = os.path.join(self.backend.env['USERPROFILE'], 'Documents')
        group = next(g for g in self.wait(self.call('dup_scan', roots=[docs], min_size_mb=1))['groups']
                     if g['files'][0]['path'].endswith('NotoSerifJP-600.woff'))
        every = [f['path'] for f in group['files']]
        stale = self.bridge.call('dup_delete', {'paths_to_delete': every, 'scan_id': 'earlier'})
        self.assertFalse(stale['ok'])
        self.assertIn('查重结果已经更新', stale['error'])
        self.assertTrue(all(os.path.isfile(p) for p in every))
        result = self.wait(self.call('dup_delete', paths_to_delete=every,
                                     scan_id=self.backend.dups['stats']['scan_id']))
        self.assertEqual(sorted(result['done']), sorted(every))
        self.assertFalse(any(os.path.exists(p) for p in every))

    def test_removing_last_pair_refreshes_reference_coverage_and_retires_old_review(self):
        folder = os.path.join(self.sb.drive_roots[0], 'ReferenceExample')
        os.makedirs(folder)
        for name, data in (('package.json', b'{}'), ('a.bin', b'a' * 1100000), ('b.bin', b'a' * 1100000)):
            with open(os.path.join(folder, name), 'wb') as out:
                out.write(data)
        with patch.dict('panxu.checkup.DUP_BOUNDS', max_reference_bytes=0):
            first = self.wait(self.call('dup_scan', roots=[self.sb.drive_roots[0]], fast_references=True))
        stats = first['stats']
        self.assertTrue(stats['fast_references'])
        before = stats['reference_locations']
        files = next(g['files'] for g in first['groups'] if g['size'] == 1100000)
        old = files[0]['ref_key']
        with patch('panxu.api.REF_MAX_FILES', 0):
            review = self.wait(self.call('dup_references', ref_keys=[old]))
        self.assertTrue(review['resume_id'])
        removed = self.wait(self.call('dup_delete', paths_to_delete=[files[0]['path']], scan_id=stats['scan_id']))
        self.assertEqual(removed['done'], [files[0]['path']])
        after = self.call('dup_result')['stats']
        self.assertEqual(after['reference_locations'], before - 1)
        self.assertEqual(removed['dup_coverage']['reference_locations'], after['reference_locations'])
        self.assertNotIn('roots', removed['dup_coverage'])
        self.assertFalse(self.bridge.call('dup_references', {'ref_keys': [old], 'resume_id': review['resume_id']})['ok'])

    def test_duplicate_tools_leave_the_copy_when_the_keeper_disappears(self):
        plan = self.checkup(use_ai=False)
        item = next(i for i in plan['items'] if i['source'] == 'dup' and 'NotoSerifJP' in i['title'])
        os.remove(item['keep'])
        job = self.call('dup_delete', paths_to_delete=item['paths'], scan_id=self.backend.dups['stats']['scan_id'])
        end = time.time() + 15
        while time.time() < end:
            status = self.call('job', job_id=job)
            if status['status'] != 'running':
                break
            time.sleep(.05)
        self.assertIn('保留文件', status.get('error') or '')
        self.assertTrue(all(os.path.isfile(p) for p in item['paths']))
        report = self.wait(self.call('plan_execute', item_ids=[item['id']]))
        self.assertEqual(report['recycled']['count'], 0)
        self.assertTrue(any('保留文件' in r['reason'] for r in report['failures']))
        self.assertTrue(all(os.path.isfile(p) for p in item['paths']))

    def test_duplicates_page_asks_the_ai_about_copies(self):
        docs = os.path.join(self.backend.env['USERPROFILE'], 'Documents')
        result = self.wait(self.call('dup_scan', roots=[docs], min_size_mb=1))
        fonts = next(g for g in result['groups'] if g['files'][0]['path'].endswith('NotoSerifJP-600.woff'))
        mentioned = [f for f in fonts['files'] if (f.get('refs') or {}).get('count')]
        self.assertEqual(len(mentioned), 1, 'one project loads the font from its CSS')
        before = len(self.model.requests)
        rejected = self.bridge.call('dup_ai_review', {'group_ids': [fonts['id']], 'file_paths': [mentioned[0]['path']]})
        self.assertFalse(rejected['ok'], 'a changed set of copies must not send an unreviewed path')
        self.assertEqual(len(self.model.requests), before)
        copies = self.wait(self.call('dup_ai_review', group_ids=[fonts['id']]))['copies']
        self.assertEqual(copies[mentioned[0]['path']]['verdict'], 'careful', 'the scripted model said delete: overruled')
        reopened = next(g for g in self.call('dup_result')['groups'] if g['id'] == fonts['id'])
        self.assertEqual([f['ai'] for f in reopened['files']], [copies[f['path']] for f in reopened['files']])
        again = self.wait(self.call('dup_scan', roots=[docs], min_size_mb=1))
        same = next(g for g in again['groups'] if g['id'] == fonts['id'])
        self.assertTrue(all(f['ai'] for f in same['files']), 'a new search shows the advice already given')
        self.assertTrue(any(h['title'].startswith('AI 查看') for h in self.call('history')))

    def test_asking_about_a_service_brings_its_facts(self):
        answer = self.wait(self.call('ai_ask', messages=[{'role': 'user', 'content': '能禁用吗？'}],
                                     target={'type': 'service', 'id': 'CoworkVMService'}))
        self.assertTrue(answer['answer'])
        system = self.model.requests[-1]['system']
        self.assertIn('自己的应用包里', system)
        self.assertIn('现在正开着', system)
        self.assertIn('Anthropic, PBC', system)
        self.assertNotIn(self.backend.env['USERPROFILE'], system)

    def test_insights_delete_only_recycles_known_files(self):
        self.checkup(use_ai=False)
        finding = next(f for f in self.call('insights_result')['findings'] if f['kind'] == 'incomplete_download')
        target = finding['files'][0]['path']
        stranger = os.path.join(self.backend.env['USERPROFILE'], 'Documents', '简历_2025.docx')
        self.wait(self.call('insights_delete', finding_id=finding['id'], paths_to_delete=[target, stranger]))
        self.assertFalse(os.path.exists(target))
        self.assertTrue(os.path.exists(stranger), 'paths not in the finding are ignored')
        # every version of a document: the user's call too (the page warns), and all of them go to the Recycle Bin
        versions = next(f for f in self.call('insights_result')['findings'] if f['kind'] == 'name_versions')
        every = [x['path'] for x in versions['files']]
        result = self.wait(self.call('insights_delete', finding_id=versions['id'], paths_to_delete=every))
        self.assertEqual(sorted(result['done']), sorted(every))
        self.assertEqual(result['mode'], 'recycle')
        self.assertFalse(any(os.path.exists(p) for p in every))

    def test_sandbox_reset_restores_everything(self):
        target = os.path.join(self.backend.env['USERPROFILE'], 'Downloads', 'SteamSetup.exe')
        os.remove(target)
        info = self.call('sandbox_reset')
        self.assertEqual(info['recycle_count'], 0)
        self.assertTrue(os.path.exists(target))
        self.assertIsNone(self.call('plan'))


if __name__ == '__main__':
    unittest.main()
