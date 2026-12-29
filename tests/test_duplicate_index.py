"""Regression coverage of local duplicate digest reuse and opt-in continuation."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from panxu import duplicates as d, fsops, winapi
from panxu.duplicate_index import DuplicateIndex


class IndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.folder = self.base / 'private-测试材料'
        self.data = self.base / 'store'
        self.folder.mkdir()
        self.data.mkdir()
        self.roots = [str(self.folder)]
        self.index = DuplicateIndex(self.data)

    def pair(self, size=300000, name='paired'):
        a = self.folder / (name + '-a.bin')
        b = self.folder / (name + '-b.bin')
        a.write_bytes(b'A' * size)
        b.write_bytes(b'A' * size)
        return a, b

    def scan(self, *, index=None, volumes=None, **kw):
        memo = (index or self.index).begin(self.roots, 1, True, self.roots if volumes is None else volumes)
        return d.find_duplicates(self.roots, min_size=1, memo=memo, **kw)

    def test_repeated_search_reuses_full_and_edge_digests_but_never_the_delete_check(self):
        self.pair()
        self.pair(54000, 'small')
        first = self.scan()
        self.assertEqual(len(first['groups']), 2)
        self.assertEqual(first['stats']['reused_digests'], 0)
        self.assertFalse(list(self.data.iterdir()))
        with patch.object(d, '_hash_partial', side_effect=AssertionError('read again')), \
                patch.object(d, '_hash_full', side_effect=AssertionError('read again')):
            warm = self.scan(max_hash_bytes=0)
        self.assertEqual(warm['groups'], first['groups'])
        self.assertEqual(warm['stats']['reused_digests'], 6)
        self.assertEqual(warm['stats']['saved_reads'], first['stats']['hashed_bytes'])
        self.assertEqual(warm['stats']['hashed_bytes'], 0)
        group = warm['groups'][0]
        with patch.object(d, '_hash_full', wraps=d._hash_full) as read:
            self.assertTrue(d.verify_group(group['files'], group['size'], group['content_id']))
            self.assertEqual(read.call_count, 2)

    def test_changed_middle_and_restored_mtime_are_rechecked(self):
        _, b = self.pair()
        group = self.scan()['groups'][0]
        before = b.stat()
        time.sleep(.02)
        with b.open('r+b') as f:
            f.seek(150000)
            f.write(b'B')
        os.utime(b, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertFalse(d.verify_group(group['files'], group['size'], group['content_id']))
        result = self.scan()
        self.assertEqual(result['groups'], [])
        self.assertGreaterEqual(result['stats']['hashed_bytes'], 300000)
        self.assertEqual(result['stats']['candidate_errors'], 0)

    def test_new_peer_uses_only_its_own_read_budget(self):
        a, _ = self.pair()
        self.scan()
        c = self.folder / 'new.bin'
        c.write_bytes(a.read_bytes())
        budget = d._read_cost(a.stat().st_size)
        new = self.scan(max_hash_bytes=budget)
        self.assertEqual(new['stats']['hashed_bytes'], budget)
        self.assertEqual(len(new['groups'][0]['files']), 3)
        self.assertEqual(new['stats']['deferred_files'], 0)

    def test_index_cannot_bypass_link_revision_or_drive_guards(self):
        _, b = self.pair()
        self.scan()
        with patch.object(winapi, 'file_revision', return_value=None):
            result = self.scan()
        self.assertGreater(result['stats']['hashed_bytes'], 0)
        self.assertEqual(result['stats']['reused_digests'], 0)
        refused = self.scan(volumes=[])
        self.assertEqual(refused['stats']['reused_digests'], 0)
        self.assertGreater(refused['stats']['hashed_bytes'], 0)
        with patch.object(winapi, 'file_revision', return_value=1):
            changed = self.scan(max_hash_bytes=0)
        self.assertEqual(changed['stats']['hashed_bytes'], 0)
        self.assertEqual(changed['stats']['deferred_files'], 2)
        self.assertFalse(changed['groups'])
        self.assertFalse(self.scan(skip=lambda path: path == str(b))['groups'])
        b.unlink()
        self.assertFalse(self.scan()['groups'])

    def test_change_under_an_open_read_never_commits_the_affected_digest(self):
        self.pair(55000)
        revisions = iter([1, 2, 3, 3])
        with patch.object(winapi, 'file_revision', side_effect=revisions):
            changed = self.scan()
        self.assertEqual(changed['stats']['candidate_errors'], 1)
        self.assertFalse(changed['groups'])
        self.assertEqual(self.index.info()['entries'], 1)

    def test_cache_limit_clear_disable_expire_and_bad_encryption(self):
        self.pair()
        with patch('panxu.duplicate_index._MAX_RECORDS', 3):
            self.scan()
        self.assertEqual(self.index.info()['entries'], 3)
        with patch.object(self.index, 'clock', return_value=time.time() + 16 * 86400):
            self.assertEqual(self.scan()['stats']['reused_digests'], 0)
        old = self.index.begin(self.roots, 1, True, self.roots)
        with patch.object(self.index, 'protect', side_effect=OSError()):
            config = self.index.configure(True)
        self.assertTrue(config['warning'])
        self.assertFalse(list(self.data.iterdir()))
        self.index.configure(False)
        old.checkpoint(2, finish=True)
        self.assertEqual(self.index.info()['entries'], 0)
        self.assertIsNone(self.index.info()['resume'])

    def test_resume_is_bound_to_original_root_and_must_not_probe_other_locations(self):
        self.pair()
        child = self.folder / 'child'
        child.mkdir()
        self.roots.insert(0, str(child))
        self.scan(max_hash_bytes=0)
        self.assertEqual(self.index.scope['roots'], [str(self.folder)])
        self.index.remember = True  # no disk I/O required to check the in-memory binding
        with patch.object(fsops, 'has_reparse_ancestor', side_effect=AssertionError('must not probe on page load')):
            saved = self.index.info()['resume']
            self.assertFalse(self.index.matches('wrong-ticket', saved['roots']))
            self.assertFalse(self.index.matches(saved['id'], [str(self.base)]))
            for invalid in (r'\\server\share', '//server/path', 'relative', str(self.folder) + os.sep + '..'):
                self.index.scope['roots'] = [invalid]
                self.assertIsNone(self.index.info()['resume'])
            self.index.scope['roots'] = saved['roots']
        self.assertTrue(self.index.matches(saved['id'], saved['roots']))
        self.folder.rename(self.base / 'previous')
        self.folder.mkdir()
        self.assertFalse(self.index.matches(saved['id'], saved['roots']))
        with patch.object(fsops, 'has_reparse_ancestor', return_value=True):
            self.assertIsNone(self.index.begin(saved['roots'], 1, True, saved['roots']).location)

    def test_memory_only_account_cannot_read_modify_or_remove_other_users_index(self):
        self.pair()
        path = Path(self.index.path)
        path.write_bytes(b'unrelated account')
        limited = DuplicateIndex(self.data, remember=True, allow_disk=False)
        with patch.object(limited, '_inspect', side_effect=AssertionError('unexpected disk access')):
            self.assertFalse(limited.info()['remember'])
            self.assertFalse(limited.configure(True)['remember'])
            self.assertTrue(self.scan(index=limited)['groups'])
            self.assertTrue(self.scan(index=limited)['stats']['reused_digests'])
            self.assertFalse(limited.clear()['entries'])
        self.assertEqual(path.read_bytes(), b'unrelated account')

    def test_non_dpapi_output_is_never_saved_and_unrelated_files_are_not_overwritten(self):
        index = DuplicateIndex(self.data, True, protect=lambda data: (data, 'plain'))
        self.pair()
        self.assertTrue(self.scan(index=index)['groups'])
        self.assertTrue(index.info()['warning'])
        self.assertEqual(list(self.data.iterdir()), [])
        path = Path(index.path)
        path.write_bytes(b'other data')
        index = DuplicateIndex(self.data, True)
        self.assertTrue(self.scan(index=index)['groups'])
        self.assertTrue(index.info()['warning'])
        self.assertTrue(index.clear()['warning'])
        self.assertEqual(path.read_bytes(), b'other data')

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
    def test_round_trip_resumes_with_new_enumeration_after_restart(self):
        self.pair()
        self.pair(70000, 'next')
        self.index.configure(True)
        first = self.scan(max_hash_bytes=d._read_cost(300000) * 2, backlog=d.DuplicateBacklog())
        self.assertEqual(first['stats']['deferred_files'], 2)
        info = self.index.info()
        self.assertFalse(info['warning'])
        self.assertEqual(info['resume']['pending'], 2)
        raw = Path(self.index.path).read_bytes()
        self.assertNotIn(self.folder.name.encode(), raw)
        self.assertNotIn(b'paired-a.bin', raw)
        self.assertLess(len(raw), 6 * 1024 * 1024)
        fresh = DuplicateIndex(self.data, True)
        self.assertEqual(fresh.info(), info)
        with patch.object(fsops, 'walk_files', wraps=fsops.walk_files) as walk:
            completed = self.scan(index=fresh, max_hash_bytes=2 * 70000)
        self.assertTrue(walk.called)
        self.assertEqual(completed['stats']['deferred_files'], 0)
        self.assertEqual(completed['stats']['hashed_bytes'], 140000)
        self.assertEqual(len(completed['groups']), 2)
        self.assertIsNone(DuplicateIndex(self.data, True).info()['resume'])
        fresh.configure(False)
        self.assertEqual(list(self.data.iterdir()), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
    def test_interruption_saves_scope_only_and_no_previous_selection(self):
        self.pair()
        self.index.configure(True)
        cancel = threading.Event()
        original = d._hash_full
        def stop_after(*a, **kw):
            result = original(*a, **kw)
            cancel.set()
            return result
        with patch.object(d, '_hash_full', side_effect=stop_after), self.assertRaises(fsops.Cancelled):
            self.scan(cancel=cancel)
        fresh = DuplicateIndex(self.data, True)
        scope = fresh.info()['resume']
        self.assertEqual(set(scope), {'id', 'saved', 'min_size', 'cross_drives', 'roots', 'pending'})
        self.assertEqual(scope['roots'], self.roots)
        self.assertTrue(fresh.info()['entries'])
        self.assertFalse(DuplicateIndex(self.data).info()['entries'])
        path = Path(fresh.path)
        path.write_bytes(path.read_bytes()[:-1])
        again = DuplicateIndex(self.data, True)
        self.assertTrue(again.info()['warning'])
        self.assertFalse(again.info()['entries'])
        self.assertTrue(self.scan(index=again)['groups'])
        self.assertFalse(again.info()['warning'])
        self.assertFalse(list(self.data.glob('*.part')))

    def test_cross_drive_partition_and_rechecking_material(self):
        self.pair(60000)
        self.scan()
        a, b = [str(self.folder / name) for name in ('one', 'two')]
        os.mkdir(a)
        os.mkdir(b)
        for folder in (a, b):
            Path(folder, 'same').write_bytes(b'example')
        roots = [a, b]
        together = d.find_duplicates(roots, min_size=1, memo=self.index.begin(roots, 1, True, roots))
        self.assertEqual(len(together['groups']), 1)
        separate = d.find_duplicates(roots, min_size=1, cross_drives=False, drive_roots=roots,
                                     memo=self.index.begin(roots, 1, False, roots))
        self.assertFalse(separate['groups'])

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
    def test_backend_opt_in_and_restore_in_new_backend_revalidates_and_clears(self):
        from panxu import checkup, sandbox
        from panxu.api import Backend, Bridge

        sb = sandbox.Sandbox(str(self.base / 'sandbox'))
        self.addCleanup(sandbox.deactivate)

        def open_app():
            backend = Backend(str(self.data), sandbox=sb)
            self.addCleanup(backend.jobs.stop)
            return backend, Bridge(backend)

        def result(app, ticket):
            self.assertTrue(ticket['ok'], ticket)
            end = time.monotonic() + 30
            while time.monotonic() < end:
                message = app.jobs.status(ticket['data'])
                if message['status'] == 'running':
                    time.sleep(.03)
                    continue
                self.assertEqual(message['status'], 'done', message.get('error'))
                return message['result']
            self.fail('duplicate job did not finish')

        app, bridge = open_app()
        self.assertFalse(app.m_dup_cache_info()['remember'])
        self.assertFalse(bridge.call('dup_cache_configure', {'remember': 'yes'})['ok'])
        self.assertFalse(bridge.call('dup_recover', {'ticket': 'unknown'})['ok'])
        self.assertFalse(app.m_dup_cache_info()['resume'])
        with patch.dict(checkup.DUP_BOUNDS, max_hash_bytes=8 * 1024 * 1024):
            first = result(app, bridge.call('dup_scan', {'roots': sb.drive_roots}))
        self.assertGreater(first['stats']['deferred_files'], 0)
        self.assertFalse(Path(app.dup_index.path).exists())
        info = bridge.call('dup_cache_configure', {'remember': True})['data']
        self.assertTrue(info['resume'])
        self.assertGreater(info['bytes'], 0)
        token = info['resume']['id']
        other, new = open_app()
        self.assertIsNone(other.m_dup_result())
        self.assertEqual(other.m_dup_cache_info()['resume']['id'], token)
        with self.assertRaises(TypeError):
            other.m_dup_recover(ticket=token, roots=sb.drive_roots)
        self.assertFalse(new.call('dup_recover', {'ticket': 'another'})['ok'])
        with patch.object(other, 'm_drives', return_value=[]):
            self.assertFalse(new.call('dup_recover', {'ticket': token})['ok'])
        with patch('panxu.duplicate_index._root_ids', return_value=None):
            self.assertFalse(new.call('dup_recover', {'ticket': token})['ok'])
        other.m_settings_save({'excluded_paths': [], 'duplicates': {'remember_progress': False}})
        self.assertEqual(other.m_dup_cache_info()['resume']['id'], token)
        restored = result(other, new.call('dup_recover', {'ticket': token}))
        self.assertTrue(restored['stats']['recovered_scope'])
        self.assertGreater(restored['stats']['saved_reads'], 0)
        self.assertFalse(restored['stats']['deferred_files'])
        self.assertFalse(new.call('dup_recover', {'ticket': token})['ok'])
        self.assertFalse(other.m_dup_cache_info()['resume'])
        self.assertGreater(other.m_dup_cache_info()['entries'], 0)
        self.assertFalse(new.call('dup_cache_clear')['data']['entries'])
        self.assertFalse(Path(other.dup_index.path).exists())
        self.assertTrue(other.m_dup_result()['groups'])
        self.assertFalse(other.m_dup_cache_configure(False)['remember'])

    def test_reference_restore_keeps_candidate_queue_and_ignores_replaced_or_blocked_locations(self):
        from panxu.references import ReferenceScan
        project = self.folder / 'private-project'
        project.mkdir()
        candidate = {'place_root': str(project), 'path': str(project / 'sensitive-name.png'), 'ref_key': 'old'}
        index = DuplicateIndex(self.data, True, protect=lambda s: (s, 'dpapi'), unprotect=lambda s, _: s)
        scan = ReferenceScan({'old': [candidate]}, memo=index.references(self.roots))
        stats = {'min_size': 1000, 'roots': self.roots, 'cross_drives': False, 'deferred_files': 27}
        self.assertEqual(index.review_checkpoint(scan, stats), 1)
        state = index.info()['resume']
        self.assertEqual((state['pending'], state['references']), (27, 1))
        opaque = index.review_ids(state['id'])
        self.assertTrue(opaque)
        self.assertNotIn(opaque[0], str(state))
        for private in (project.name, 'sensitive-name.png'):
            self.assertNotIn(private.encode(), Path(index.path).read_bytes())
        self.assertFalse(index.review_ids('stale'))
        def restore(**updates):
            fresh = {'stats': {'deferred_files': 27}, 'groups': [{'files': [dict(candidate, **updates)]}]}
            index.mark_recovered(fresh, opaque)
            return fresh['stats']['recovered_reference_keys']

        self.assertEqual(restore(ref_key='fresh'), ['fresh'])
        self.assertEqual(restore(blocked='protected'), [])
        self.assertEqual(restore(account='other'), [])
        # Hold the original directory open under its new name to prevent identity reuse.
        project.rename(project.with_name('original-project'))
        project.mkdir()
        self.assertEqual(restore(ref_key='replaced'), [])
        scan.advance(follow_up=True)
        self.assertFalse(index.review_checkpoint(scan, stats))
        self.assertEqual(index.info()['resume']['pending'], 27)
        self.assertNotIn('references', index.info()['resume'])
        # A later configure/clear must retire even an in-memory ticket.
        index.clear()
        self.assertEqual(index.review_checkpoint(scan, stats), 0)
        self.assertFalse(index.info()['resume'])
