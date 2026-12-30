import os
import re
import time
import unittest
from unittest.mock import patch

from helpers import TempDirTest

from panxu import fsops, paths, ui_bundle
from panxu.api import Backend, Bridge


def wait(bridge, job_id, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        s = bridge.call('job', {'job_id': job_id})['data']
        if s['status'] != 'running':
            return s
        time.sleep(0.05)
    raise AssertionError('job did not finish')


class BridgeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        # bases inside the temp dir: on Windows the temp dir itself lies under the real %LOCALAPPDATA%
        self.bridge = Bridge(Backend(os.path.join(self.tmp, 'data'), env=self.posix_env()))
        self.backend = self.bridge._backend

    def test_dispatch_and_errors(self):
        self.assertTrue(self.bridge.call('init')['ok'])
        self.assertFalse(self.bridge.call('__init__')['ok'])
        self.assertFalse(self.bridge.call('nope')['ok'])
        r = self.bridge.call('space_node', {'node_id': 0})
        self.assertFalse(r['ok'])
        self.assertIn('扫描', r['error'])
        self.assertFalse(self.bridge.call('init', {'unexpected': 1})['ok'])

    def test_preview_mode_has_one_value_and_cannot_enable_persistent_history(self):
        from panxu.settings import Settings
        def save(mode):
            return self.bridge.call('settings_save', {'changes': {
                'duplicates': {'preview_mode': mode, 'remember_progress': True}}})

        self.assertEqual(self.backend.settings.get()['duplicates']['preview_mode'], 'images')
        for mode in ('rich', 'images', 'manual'):
            response = save(mode)
            self.assertTrue(response['ok'])
            prefs = response['data']['settings']['duplicates']
            self.assertEqual(prefs['preview_mode'], mode)
            self.assertFalse(prefs['remember_progress'])
            self.assertEqual(Settings(self.backend.data_dir).get()['duplicates'], prefs)
        for mode in ('everything', False, None, {}):
            self.assertFalse(save(mode)['ok'])
        self.assertEqual(self.backend.settings.get()['duplicates']['preview_mode'], 'manual')
        self.backend.settings.update({'duplicates': {'preview_mode': 3}})
        self.assertEqual(Settings(self.backend.data_dir).get()['duplicates']['preview_mode'], 'manual')

    def test_navigation_summary_only_names_tools_that_have_results(self):
        self.assertEqual(self.bridge.call('nav_summary')['data'], {})
        self.make('area/a.bin', 4000)
        wait(self.bridge, self.bridge.call('space_scan', {'root': os.path.join(self.tmp, 'area')})['data'])
        nav = self.bridge.call('nav_summary')['data']
        self.assertEqual(set(nav), {'space', 'large'})
        self.assertEqual(nav['space']['size'], 4000)
        self.backend.junk_rows = [{'id': 'a', 'size': 30, 'selected': True}, {'id': 'b', 'size': 12, 'selected': False},
                                  {'id': 'c', 'size': None}]
        self.backend.insights = {'findings': [{'files': [{'size': 5}, {'size': 7}]}]}
        nav = self.bridge.call('nav_summary')['data']
        self.assertEqual(nav['junk'], {'size': 30, 'found': 42})
        self.assertEqual(nav['mine'], {'size': 12, 'count': 2})
        self.assertNotIn('dups', nav)
        self.assertNotIn('startup', nav)

    def test_scan_browse_and_delete_permanently(self):
        self.make('area/old/a.bin', 4000)
        self.make('area/keep/b.bin', 1000)
        area = os.path.join(self.tmp, 'area')
        s = wait(self.bridge, self.bridge.call('space_scan', {'root': area})['data'])
        self.assertEqual(s['status'], 'done')
        self.assertEqual(s['result']['stats']['bytes'], 5000)
        node = self.bridge.call('space_node', {'node_id': 0})['data']
        self.assertEqual([c['name'] for c in node['children']], ['old', 'keep'])
        target = node['children'][0]['path']
        checks = self.bridge.call('check_paths', {'items': [target]})['data']
        self.assertEqual(checks[0]['size'], 4000)
        reviewed = wait(self.bridge, self.bridge.call('review_folders', {
            'items': [target], 'versions': {target: checks[0]['version']}})['data'])['result'][0]
        self.assertFalse(reviewed['blocked'])
        self.assertTrue(reviewed['permanent'])
        job = self.bridge.call('delete_paths', {'items': [target], 'mode': 'permanent',
                                                'versions': {target: reviewed['version']}})['data']
        res = wait(self.bridge, job)
        self.assertEqual(res['result']['freed'], 4000)
        self.assertFalse(os.path.exists(target))
        self.assertEqual(self.backend.scan.root.size, 1000)
        hist = self.bridge.call('history')['data']
        self.assertEqual(hist[0]['kind'], 'delete')

    def test_manual_confirmation_rejects_same_name_replacement_and_changed_directory(self):
        target = self.make('review/pick.bin', 1024)
        folder = os.path.dirname(self.make('review/folder/old.bin', 51))
        stable = self.make('review/stable.bin', 73)
        checks = self.backend.m_check_paths([target, folder, stable])
        versions = {row['path']: row['version'] for row in checks}
        self.assertTrue(all(versions.values()))
        self.assertTrue(checks[1]['directory'])
        original = os.stat(target)
        os.rename(target, target + '.before')
        self.make('review/pick.bin', 1024)
        os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
        os.rename(folder, folder + '-before')
        inside = self.make('review/folder/new.bin', 51)
        with patch.object(fsops, 'programs_using', return_value=[]):
            job = self.backend.m_delete_paths([target, folder, stable], mode='permanent', versions=versions)
            result = wait(self.bridge, job)['result']
        self.assertEqual(result['done'], [stable])
        self.assertEqual(result['failed'], 2)
        self.assertTrue(all('已保留' in failure['reason'] for failure in result['failures']))
        self.assertTrue(os.path.isfile(target) and os.path.isfile(inside))

    def test_manual_move_or_delete_rechecks_immediately_after_waiting_on_apps(self):
        for mode in ('permanent', 'recycle'):
            target = self.make(f'after/{mode}.bin', 5)
            checked = self.backend.m_check_paths([target])[0]
            def changed(*args):
                with open(target, 'ab') as f:
                    f.write(b'changed')
                return [] if mode == 'permanent' else {target: []}
            method = 'programs_using' if mode == 'permanent' else 'programs_using_each'
            with patch.object(fsops, method, side_effect=changed), \
                    patch('panxu.winapi.recycle_paths', side_effect=AssertionError('called the shell')):
                job = self.backend.m_delete_paths([target], mode=mode, versions={target: checked['version']})
                result = wait(self.bridge, job)['result']
            self.assertEqual(result['done'], [])
            self.assertEqual(result['failed'], 1)
            self.assertTrue(os.path.isfile(target))

    def test_missing_manual_target_and_incomplete_confirmation_fail_closed(self):
        root = self.make('manual/still-here', 80)
        rows = self.backend.m_check_paths([root, root + '.missing'])
        self.assertFalse(rows[1]['exists'])
        self.assertTrue(rows[1]['blocked'])
        job = self.backend.m_delete_paths([root], mode='permanent', versions={})
        result = wait(self.bridge, job)['result']
        self.assertEqual((result['done'], result['failed']), ([], 1))
        self.assertTrue(os.path.isfile(root))

    def test_delete_refuses_protected_paths(self):
        r = self.bridge.call('delete_paths', {'items': ['/'], 'mode': 'permanent'})
        self.assertFalse(r['ok'])
        r = self.bridge.call('delete_paths', {'items': [], 'mode': 'recycle'})
        self.assertFalse(r['ok'])
        r = self.bridge.call('delete_paths', {'items': ['/x'], 'mode': 'shred'})
        self.assertFalse(r['ok'])

    def test_duplicates_skip_folders_programs_manage(self):
        for rel in ('area/proj/node_modules/a/lib.js', 'area/proj/node_modules/b/lib.js', 'area/app/Cache/x.bin',
                    'area/app/Cache/y.bin', 'area/mine/one.bin', 'area/mine/two.bin'):
            self.make(rel, 5000)
        s = wait(self.bridge, self.bridge.call('dup_scan', {'roots': [os.path.join(self.tmp, 'area')], 'min_size_mb': 0.001})['data'])
        found = [os.path.basename(f['path']) for g in s['result']['groups'] for f in g['files']]
        self.assertEqual(sorted(found), ['one.bin', 'two.bin'])
        # a folder the user picks explicitly is searched even if its name looks managed
        s = wait(self.bridge, self.bridge.call('dup_scan', {'roots': [os.path.join(self.tmp, 'area', 'app', 'Cache')],
                                                            'min_size_mb': 0.001})['data'])
        self.assertEqual(len(s['result']['groups']), 1)

    def test_duplicate_scope_does_not_silently_drop_a_missing_folder(self):
        root = os.path.dirname(self.make('area/good/file.bin', 20))
        rejected = self.bridge.call('dup_scan', {'roots': [root, os.path.join(root, 'missing')]})
        self.assertFalse(rejected['ok'])
        self.assertIn('核对查找范围', rejected['error'])

    def test_reveal_opens_the_nearest_folder_that_is_still_there(self):
        from unittest import mock
        from panxu import winapi
        f = self.make('area/sub/file.txt', 10)
        with mock.patch.object(winapi, 'reveal_in_explorer') as shown:
            r = self.bridge.call('reveal', {'path': f})['data']
            self.assertEqual((r['shown'], r['missing']), (f, False))
            gone = os.path.join(self.tmp, 'area', 'sub', 'cleaned', 'deep', 'x.tmp')  # cleaned, folders and all
            r = self.bridge.call('reveal', {'path': gone})['data']
            self.assertEqual((r['shown'], r['missing']), (os.path.join(self.tmp, 'area', 'sub'), True))
            self.assertEqual([c.args[0] for c in shown.call_args_list], [f, os.path.join(self.tmp, 'area', 'sub')])
            self.assertFalse(self.bridge.call('reveal', {'path': 'relative\\x'})['ok'])
            self.assertFalse(self.bridge.call('reveal', {'path': 7})['ok'])

    def test_open_documents_but_never_run_programs(self):
        from unittest import mock
        from panxu import winapi
        doc = self.make('area/report.pdf', 10)
        folder = os.path.dirname(doc)
        with mock.patch.object(winapi, 'open_file') as opened, mock.patch.object(winapi, 'reveal_in_explorer') as shown:
            self.assertEqual(self.bridge.call('open_path', {'path': doc})['data'], {'opened': doc})
            self.bridge.call('open_path', {'path': folder})
            for name in ('setup.exe', 'run.BAT', 'x.ps1', 'link.lnk', 'pkg.msi', 'a.vbs'):
                r = self.bridge.call('open_path', {'path': self.make('area/' + name, 10)})
                self.assertFalse(r['ok'], name)
                self.assertIn('运行', r['error'])
            self.assertFalse(self.bridge.call('open_path', {'path': os.path.join(folder, 'gone.pdf')})['ok'])
        opened.assert_called_once_with(doc)
        shown.assert_called_once_with(folder)

    def test_flash_window_targets_its_own_mode(self):
        from unittest import mock
        from panxu import winapi
        with mock.patch.object(winapi, 'flash_window', return_value=True) as flash:
            self.assertTrue(self.bridge.call('flash_window')['data'])
        self.assertEqual(flash.call_args[0][0], ('盘序',))

    def test_type_icons_only_for_types(self):
        r = self.bridge.call('type_icons', {'kinds': ['..\\x', 'C:\\a.pdf', '.pdf' + 'x' * 30]})
        self.assertTrue(r['ok'])
        self.assertEqual(r['data'], {}, 'only "folder" and plain extensions are asked for')

    def test_ai_requires_key(self):
        self.make('x/sub/y', 10)
        wait(self.bridge, self.bridge.call('space_scan', {'root': os.path.join(self.tmp, 'x')})['data'])
        self.backend.settings.update({'ai': {'min_dir_mb': 0}})
        r = self.bridge.call('ai_analyze')
        self.assertFalse(r['ok'])
        self.assertIn('API Key', r['error'])

    def test_large_file_review_shares_the_recovery_warning_and_is_local_only_by_default(self):
        big = self.make('x/state.vscdb.backup', 2 * 1024 * 1024)
        ordinary = self.make('x/collection.png', 2 * 1024 * 1024)
        wait(self.bridge, self.bridge.call('space_scan', {'root': os.path.join(self.tmp, 'x')})['data'])
        rows = {f['path']: f for f in self.bridge.call('large_files', {'min_mb': 1})['data']['files']}
        self.assertIn('恢复', rows[big]['manual_reason'])
        self.assertFalse(rows[ordinary]['manual_reason'])
        ai_rows = self.backend.large_files_for_ai([big])
        self.assertEqual(ai_rows[0]['manual_reason'], rows[big]['manual_reason'])
        self.assertEqual(ai_rows[0]['note'], rows[big]['manual_reason'])
        self.assertFalse(self.backend.large_ai)

    def test_large_files_ai_review_sends_only_listed_files(self):
        import json
        from panxu import ai_client
        big = self.make('x/videos/old-recording.mkv', 3 * 1024 * 1024)
        self.make('x/videos/small.txt', 10)
        wait(self.bridge, self.bridge.call('space_scan', {'root': os.path.join(self.tmp, 'x')})['data'])
        sent = []

        class Model:
            model = 'fake'
            usage = ai_client.Usage()

            def complete_json(self, system, user):
                payload = json.loads(user.split('\n', 1)[1])
                sent.extend(payload)
                return {'results': [{'id': r['id'], 'verdict': 'archive', 'what': '录像', 'reason': '很久没看'} for r in payload]}
        self.backend._client = lambda purpose='classify': Model()
        outside = self.make('elsewhere/secret.docx', 10)
        job = self.bridge.call('large_ai_review', {'files': [big, big, outside, 'C:\\nope']})
        self.assertTrue(job['ok'], job)
        self.assertEqual(wait(self.bridge, job['data'])['status'], 'done')
        self.assertEqual([r['name'] for r in sent], ['old-recording.mkv'], 'only files the scan listed, once each')
        self.assertEqual(sent[0]['group'], '大文件')
        rows = self.bridge.call('large_files', {'min_mb': 1})['data']['files']
        self.assertEqual(rows[0]['ai']['verdict'], 'archive', 'the 大文件 list shows the answer')
        self.assertFalse(self.bridge.call('large_ai_review', {'files': [outside]})['ok'])
        self.assertNotIn(big, self.backend.file_ai, 'different evidence from personal-file review')
        previous = self.backend.large_ai
        wait(self.bridge, self.bridge.call('space_scan', {'root': os.path.join(self.tmp, 'x')})['data'])
        previous[big] = {'verdict': 'delete'}
        current = self.bridge.call('large_files', {'min_mb': 1})['data']['files']
        self.assertIsNone(current[0]['ai'])

    def scripted_model(self, answer):
        import json
        from panxu import ai_client

        class Model:
            model = 'fake'
            usage = ai_client.Usage()
            calls = []

            def complete_json(self, system, user):
                payload = json.loads(user.split('\n', 1)[1])
                Model.calls.append(payload)
                return {'results': [answer(r) for r in payload]}
        return Model()

    def test_continue_asks_the_sub_folders_an_earlier_budget_cut(self):
        for name in ('cache/c.bin', 'data/d.db', 'more/m.bin'):
            self.make('Users/alice/AppData/Local/Mixed/' + name, 2000)
        wait(self.bridge, self.bridge.call('space_scan', {'root': self.tmp})['data'])
        self.backend.settings.update({'ai': {'max_requests': 1, 'min_dir_mb': 0}})
        model = self.scripted_model(lambda r: {'id': r['id'], 'verdict': 'descend', 'look_into': ['cache', 'data']}
                                    if r['path'].endswith('Mixed') else {'id': r['id'], 'verdict': 'keep', 'confidence': 0.9})
        self.backend._client = lambda purpose='classify': model
        first = wait(self.bridge, self.bridge.call('ai_analyze')['data'])['result']
        self.assertEqual(first['remaining']['count'], 2)
        preview = self.bridge.call('ai_preview')['data']
        self.assertEqual(preview['fresh'], 2, 'the confirmation counts them, and asks for a model when none is set')
        second = wait(self.bridge, self.bridge.call('ai_analyze')['data'])['result']
        self.assertEqual(second['errors'], [], 'the configured model is used, not the cache-only stand-in')
        self.assertEqual(second['remaining']['count'], 0)
        self.assertEqual(len(model.calls), 2)

    def test_large_files_ai_review_moves_on_to_the_next_batch(self):
        for i in range(32):
            self.make(f'x/big/file{i:02}.bin', 1024 * 1024 + i)
        wait(self.bridge, self.bridge.call('space_scan', {'root': os.path.join(self.tmp, 'x')})['data'])
        self.backend.settings.update({'ai': {'max_requests': 1}})
        model = self.scripted_model(lambda r: {'id': r['id'], 'verdict': 'review', 'what': 'x', 'reason': 'y'})
        self.backend._client = lambda purpose='classify': model
        page = self.bridge.call('large_files', {'min_mb': 1, 'limit': 10})['data']
        self.assertEqual(len(page['files']), 10)
        self.assertTrue(page['more'])
        self.assertFalse(self.bridge.call('large_files', {'min_mb': 1, 'limit': 32})['data']['more'])
        rows = self.bridge.call('large_files', {'min_mb': 1})['data']['files']
        paths_all = [r['path'] for r in rows]
        wait(self.bridge, self.bridge.call('large_ai_review', {'files': paths_all})['data'])
        self.assertEqual(len(model.calls[0]), 30, 'one request holds 30 files')
        # everything again: the 30 answered ones come from the cache and do not use up the budget
        wait(self.bridge, self.bridge.call('large_ai_review', {'files': paths_all})['data'])
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(len(model.calls[1]), 2, 'the next request carries the 2 files left')
        rows = self.bridge.call('large_files', {'min_mb': 1})['data']['files']
        self.assertTrue(all(r['ai'] for r in rows))

    def test_exclusions_block_deletion(self):
        p = self.make('mine/file.bin', 10)
        self.bridge.call('settings_save', {'changes': {'excluded_paths': [os.path.join(self.tmp, 'mine')]}})
        policy = self.backend.policy()
        if os.sep == '\\':
            self.assertIsNotNone(policy.reason(p))
        else:  # posix test paths are not absolute Windows paths; check the matcher directly
            self.assertTrue(paths.is_within(p, os.path.join(self.tmp, 'mine')))


class BundleTest(unittest.TestCase):
    def test_everything_inlined(self):
        html = ui_bundle.build()
        self.assertNotRegex(html, r'<script\s+src=')
        self.assertNotRegex(html, r'<link\s+rel="stylesheet"')
        self.assertNotIn('pywebview = { api', html, 'mock must not ship in the app bundle')
        for name in ('PX.pages.junk', 'PX.pages.space', 'PX.deleteFlow', 'PX.treemap', 'PX.pages.home', 'PX.pages.mine',
                     'PX.pages.apps', 'PX.ask'):
            self.assertIn(name, html)
        with open(os.path.join(ui_bundle.web_dir(), 'index.html'), encoding='utf-8') as fh:
            source = fh.read()
        self.assertEqual(html.count('<script>'), len(re.findall(r'<script\s+src=', source)))
        self.assertEqual(html.count('<style>'), len(re.findall(r'<link\s+rel="stylesheet"', source)))
        self.assertIn('PX.guide =', html)
        self.assertIn('.tool-suggestions', html)
        self.assertIn('.checkup-config', html)
        self.assertIn('PX.startActivity', html)


if __name__ == '__main__':
    unittest.main()
