import os
import queue
import stat
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from helpers import TempDirTest

from panxu import scanner, winapi


class ScannerAllocationTest(TempDirTest):
    def build(self, top_limit=scanner.TOP_FILES):
        self.make('root/sparse/huge.bin', 10000)
        self.make('root/solid/medium.mp4', 2000)
        self.make('root/top.iso', 300)
        root = os.path.join(self.tmp, 'root')

        def occupied(path, st=None):
            return 16 if os.path.basename(path) == 'huge.bin' else st.st_size

        with mock.patch.object(scanner.fsops, 'file_size', side_effect=occupied, create=True), \
                mock.patch.object(scanner, 'TOP_FILES', top_limit):
            scan = scanner.SpaceScan(root, threads=2).run()
        return scan, occupied

    def test_directory_rollup_extensions_and_top_order_use_occupied_bytes(self):
        scan, _ = self.build(top_limit=2)
        self.assertEqual(scan.root.size, 2316)
        self.assertEqual(scan.root.logical_size, 12300)
        self.assertEqual(scan.stats['bytes'], 2316)
        self.assertEqual(scan.stats['logical_bytes'], 12300)
        self.assertEqual([n.name for n in scan.root.children], ['solid', 'sparse'])
        self.assertEqual([os.path.basename(f['path']) for f in scan.top_files], ['medium.mp4', 'top.iso'])
        self.assertEqual(scan.exts['.bin'], [1, 16])
        self.assertEqual(sum(c['bytes'] for c in scan.ext_summary()), 2316)

    def test_map_separates_loose_files_from_folded_folders_even_under_a_tiny_budget(self):
        from panxu.api import Backend

        backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        self.addCleanup(backend.jobs.stop)
        backend.scan, _ = self.build()
        root = backend.m_space_treemap(0, max_items=1)
        self.assertEqual([(k['name'], k['size']) for k in root['children']],
                         [('solid', 2000), ('本层文件', 300), ('其余文件夹', 16)])
        self.assertEqual([k['count'] for k in root['children'] if k['id'] is None], [1, 1])
        backend.scan.remove_path(os.path.join(backend.scan.root_path, 'top.iso'), 300, 1)
        root = backend.m_space_treemap(0)
        self.assertEqual(root['size'], 2016)
        self.assertEqual(sum(k['size'] for k in root['children']), 2016)
        small = root['children'][1]
        self.assertEqual(small['children'], [{'name': '本层文件', 'id': None, 'size': 16, 'count': 1, 'kind': 'direct'}])
        self.assertNotIn('children', backend.m_space_treemap(0, depth=0))

    def test_map_prioritises_top_level_siblings_and_conserves_all_levels(self):
        for i in range(16):
            self.make(f'map/a/n{i}/file', 50)
        self.make('map/b/file', 100)
        self.make('map/c/file', 100)
        scan = scanner.SpaceScan([os.path.join(self.tmp, 'map')]).run()
        root = scan.treemap(scan.root, lambda n: 'unknown', depth=3, max_items=6)
        self.assertEqual(len(root['children']), 1)
        children = root['children'][0]['children']
        self.assertEqual([k['name'] for k in children], ['a', 'b', 'c'])
        self.assertEqual(children[0]['children'][0]['count'], 14)

        def verify(item):
            kids = item.get('children', [])
            if kids:
                self.assertEqual(sum(k['size'] for k in kids), item['size'])
            return int(item['id'] is not None) + sum(verify(k) for k in kids)
        self.assertEqual(verify(root), 7)

    def test_live_file_rows_keep_both_sizes_and_actual_remainder(self):
        scan, occupied = self.build()
        sparse = scan.find(os.path.join(scan.root_path, 'sparse'))
        with mock.patch.object(scanner.fsops, 'file_size', side_effect=occupied, create=True):
            rows, count, rest = scan.own_files(sparse)
            hidden, all_count, hidden_bytes = scan.own_files(sparse, limit=0)
        self.assertEqual((count, rest), (1, 0))
        self.assertEqual((rows[0]['size'], rows[0]['logical_size']), (16, 10000))
        self.assertEqual((hidden, all_count, hidden_bytes), ([], 1, 16))
        top = next(f for f in scan.top_files if f['path'] == rows[0]['path'])
        self.assertEqual((top['size'], top['logical_size']), (16, 10000))

    def test_small_window_keeps_ties_order_and_respects_skip_and_ancestry(self):
        for i in range(75):
            self.make(f'many/f{i:03}.bin', 1 + (i * 17) % 9)
        self.make('many/skip.bin', 1024)
        scan = scanner.SpaceScan(os.path.join(self.tmp, 'many'), skip=lambda path: path.endswith('skip.bin'))
        rows, count, rest = scan.own_files(scan.root, 10)
        with os.scandir(scan.root_path) as entries:
            sizes = [(e.name, e.stat().st_size) for e in entries if e.name != 'skip.bin']
        ordered = sorted(sizes, key=lambda e: -e[1])
        self.assertEqual([(r['name'], r['size']) for r in rows], ordered[:10])
        self.assertEqual((count, rest), (75, sum(size for _, size in ordered[10:])))
        with mock.patch.object(scanner.fsops, 'path_issue', return_value='link'), \
                mock.patch.object(scanner.os, 'scandir') as read:
            issues = {}
            self.assertEqual(scan.own_files(scan.root, issues=issues), ([], 0, 0))
            self.assertEqual(issues, {'read_issue': 'link', 'unavailable': True})
            read.assert_not_called()

    def test_partial_directory_preserves_results_and_flags_error(self):
        path = self.make('partial/known.dat', 202)
        scan = scanner.SpaceScan(os.path.dirname(path), threads=1)

        def entries():
            yield SimpleNamespace(name='known.dat', stat=lambda **kw: os.stat(path))
            raise PermissionError()

        @contextmanager
        def interrupted(_):
            yield entries()

        with mock.patch.object(scanner.os, 'scandir', interrupted):
            scan.run()
            issues = {}
            rows, count, rest = scan.own_files(scan.root, issues=issues)
        self.assertEqual((len(rows), count, rest), (1, 1, 0))
        self.assertEqual(issues, {'read_issue': 'denied', 'unavailable': False})
        self.assertEqual((scan.root.files, scan.root.size, scan.stats['denied']), (1, 202, 1))
        self.assertTrue(scan.stats['incomplete'])
        self.assertEqual(scan.stats['read_issues'], {'denied': 1})
        self.assertEqual(scan.read_samples()[0]['operation'], 'enumerate')
        self.assertTrue(scan.root.flags & scanner.FLAG_DENIED)
        self.assertEqual(scan.exts['.dat'], [1, 202])

    def test_only_first_failure_per_folder_is_in_the_bounded_local_examples(self):
        from panxu.api import Backend, UserError

        path = self.make('samples/example.txt', 40)
        scan = scanner.SpaceScan(os.path.dirname(path), threads=1)
        backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        self.addCleanup(backend.jobs.stop)

        @contextmanager
        def entries(_):
            yield iter([SimpleNamespace(name='gone', stat=mock.Mock(side_effect=FileNotFoundError())),
                        SimpleNamespace(name='other', stat=mock.Mock(side_effect=PermissionError()))])

        with mock.patch.object(scanner.os, 'scandir', entries):
            backend.scan = scan.run()
        with mock.patch.object(scanner.os, 'scandir', side_effect=AssertionError()):
            found = backend.m_space_issues(scan.finished_at)
            self.assertEqual(found['counts'], {'missing': 1})
            self.assertEqual(found['items'], [{'reason': 'missing', 'folder': scan.root_path, 'entry': True, 'operation': 'entry',
                                               'path': os.path.join(scan.root_path, 'gone')}])
            with self.assertRaises(UserError):
                backend.m_space_issues(scan.finished_at - 1)
            self.assertNotIn('gone', repr(scan.stats))

        scan = scanner.SpaceScan(self.tmp)
        states = [scanner._WorkerState(), scanner._WorkerState()]
        for state in states:
            for i in range(scanner.ISSUE_SAMPLES + 7):
                n = scanner.Node('x' + str(i), scan.root)
                scan.nodes.append(n)
                state.read_error(n, PermissionError())
            state.read_error(scanner.Node('lost', scan.root), FileNotFoundError())
        scan._finish(states, 0)
        self.assertEqual(len(scan.read_samples()), scanner.ISSUE_SAMPLES + 2)
        self.assertEqual(scan.stats['read_issues'], {'missing': 2, 'denied': 2 * (scanner.ISSUE_SAMPLES + 7)})

    def test_windows_failures_keep_operation_and_code_only_in_local_samples(self):
        for func, phase in (('lstat', 'attributes'), ('scandir', 'list')):
            scan = scanner.SpaceScan(self.tmp, threads=1)
            err = PermissionError('private-provider-message')
            err.winerror = 5
            with mock.patch.object(scanner.os, func, side_effect=err):
                scan.run()
            rows = scan.read_samples({'USERPROFILE': self.tmp})
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]['area'], rows[0]['operation'], rows[0]['winerror']), ('profile', phase, 5))
            self.assertNotIn('private-provider-message', repr(rows))
            self.assertNotIn('winerror', scan.stats)
            self.assertNotIn('operation', scan.stats)
            self.assertNotIn('area', scan.stats)
            self.assertTrue(scan.stats['incomplete'])

    def test_location_hints_use_label_boundaries_and_real_environment_roots(self):
        env = {'ProgramData': r'F:\Data', 'ProgramFiles': r'F:\Apps', 'SystemRoot': r'F:\Win'}
        for path, expected in [
            (r'C:\System Volume Information', 'volume'), (r'C:\demo\System Volume Information', 'other'),
            (r'F:\data\Microsoft\Windows Defender Advanced Threat Protection\Task', 'defender'),
            (r'F:\data\Windows Defender Advanced Threat Protection\Task', 'programdata'),
            (r'F:\Apps\Windows Defender Advanced Threat Protection - copy', 'programs'),
            (r'F:\Win\CSC', 'windows'), (r'F:\Windows\CSC', 'other'),
            (r'F:\data\example', 'programdata'), (r'F:\Data-2\example', 'other'),
        ]:
            self.assertEqual(scanner.issue_area(path, env), expected, path)

    def test_live_listing_never_returns_stale_children_after_folder_disappears(self):
        from panxu.api import Backend

        path = self.make('renamed/child/x.txt', 100)
        parent = os.path.dirname(os.path.dirname(path))
        backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        self.addCleanup(backend.jobs.stop)
        backend.scan = scanner.SpaceScan(parent).run()
        before = backend.m_space_node(backend.scan.root.id)
        self.assertEqual(len(before['children']), 1)
        os.rename(parent, parent + '-moved')
        after = backend.m_space_node(backend.scan.root.id)
        self.assertEqual(after['read_issue'], 'missing')
        self.assertTrue(after['unavailable'])
        self.assertEqual(after['children'] + after['files'], [])

    def test_progress_before_single_folder_finishes_and_failed_callback_stops_workers(self):
        path = self.make('wide/one.bin', 21)
        scan = scanner.SpaceScan(os.path.dirname(path), threads=1)
        cancel = threading.Event()
        pending = threading.Event()
        ended = threading.Event()
        first = SimpleNamespace(name='one.bin', stat=lambda **kw: os.stat(path))

        def entries():
            yield first
            pending.set()
            cancel.wait(timeout=3)

        @contextmanager
        def wide(_):
            try:
                yield entries()
            finally:
                ended.set()

        def progress(data):
            if pending.is_set():
                self.assertEqual((data['files'], data['bytes']), (1, 21))
                raise ValueError('consumer stopped')

        with mock.patch.object(scanner.os, 'scandir', wide), self.assertRaisesRegex(ValueError, 'consumer stopped'):
            scan.run(cancel, progress)
        self.assertTrue(ended.is_set())
        self.assertTrue(cancel.is_set())
        self.assertFalse(scan.complete)

    def test_top_file_uses_scanned_size_even_if_live_size_has_changed(self):
        scan, _ = self.build()
        scan.remove_path(os.path.join(scan.root_path, 'top.iso'), 100000, 1, logical_size=120000)
        self.assertEqual((scan.root.size, scan.root.logical_size, scan.root.files), (2016, 12000, 2))
        self.assertEqual(sum(c['bytes'] for c in scan.ext_summary()), 2016)
        self.assertNotIn('.iso', scan.exts)
        self.assertNotIn('types_stale', scan.stats)

    def test_post_scan_file_cannot_shrink_siblings_or_invent_negative_direct_files(self):
        scan, _ = self.build()
        scan.remove_path(os.path.join(scan.root_path, 'added.iso'), 100, 1, logical_size=100)
        scan.remove_path(os.path.join(scan.root_path, 'sparse', 'added.txt'), 100000, 1)
        self.assertEqual((scan.root.size, scan.root.logical_size, scan.root.files), (2316, 12300, 3))
        self.assertTrue(scan.stats['needs_rescan'])
        self.assertEqual(sum(t['size'] for t in scan.treemap(scan.root, lambda n: '')['children']), 2316)
        self.assertEqual(sum(c['bytes'] for c in scan.ext_summary()), 2316)

    def test_overlapping_batch_deducts_each_item_once_and_refreshes_types(self):
        scan, _ = self.build()
        keep = os.path.join(scan.root_path, 'solid', 'medium.mp4')
        folder = os.path.join(scan.root_path, 'sparse')
        other = os.path.join(scan.root_path, 'top.iso')
        scan.remove_paths([os.path.join(folder, 'huge.bin'), other, folder, other])
        self.assertEqual((scan.root.size, scan.root.logical_size, scan.root.files), (2000, 2000, 1))
        self.assertEqual(scan.stats['revision'], 1)
        self.assertEqual([f['path'] for f in scan.top_files], [keep])
        self.assertEqual(scan.exts, {'.mp4': [1, 2000]})
        self.assertEqual([c.name for c in scan.root.children], ['solid'])

    def test_partial_folder_breakdown_stays_labeled_until_rescan(self):
        scan, _ = self.build(top_limit=1)
        scan.remove_paths([os.path.join(scan.root_path, 'sparse')])
        self.assertEqual(scan.root.size, 2300)
        self.assertTrue(scan.stats['types_stale'])
        self.assertEqual(sum(c['bytes'] for c in scan.ext_summary()), 2316)

    def test_large_batch_uses_one_parent_lookup_per_folder(self):
        names = [self.make(f'same/sub/{i}.txt', 10) for i in range(140)]
        scan = scanner.SpaceScan(os.path.join(self.tmp, 'same')).run()
        with mock.patch.object(scan, 'find', wraps=scan.find) as find:
            scan.remove_paths(names[:-2])
        self.assertEqual(find.call_count, 1)
        self.assertEqual((scan.root.size, scan.root.files, scan.root.dirs), (20, 2, 1))
        self.assertEqual(scan.exts, {'.txt': [2, 20]})

    def test_remove_directory_updates_both_ancestor_totals(self):
        scan, _ = self.build()
        scan.remove_path(os.path.join(scan.root_path, 'sparse'), 0, 0)
        self.assertEqual((scan.root.size, scan.root.logical_size, scan.root.files), (2300, 2300, 2))
        self.assertEqual(scan.stats['logical_bytes'], 2300)
        self.assertEqual([c.name for c in scan.root.children], ['solid'])
        self.assertFalse(any(f['path'].endswith('huge.bin') for f in scan.top_files))

    def test_remove_file_outside_top_list_uses_explicit_logical_size(self):
        scan, _ = self.build(top_limit=1)
        scan.remove_path(os.path.join(scan.root_path, 'sparse', 'huge.bin'), 16, 1, logical_size=10000)
        self.assertEqual((scan.root.size, scan.root.logical_size), (2300, 2300))
        sparse = scan.find(os.path.join(scan.root_path, 'sparse'))
        self.assertEqual((sparse.size, sparse.logical_size, sparse.files), (0, 0, 0))

    def test_remove_top_file_can_recover_logical_size_for_old_callers(self):
        scan, _ = self.build()
        scan.remove_path(os.path.join(scan.root_path, 'sparse', 'huge.bin'), 16, 1)
        self.assertEqual((scan.root.size, scan.root.logical_size), (2300, 2300))

    def test_cloud_file_retains_logical_bytes_without_querying_allocation(self):
        path = self.make('cloud/online.bin', 10000)
        st = SimpleNamespace(st_mode=stat.S_IFREG, st_size=10000, st_mtime=1,
                             st_file_attributes=winapi.FILE_ATTRIBUTE_OFFLINE)
        entry = SimpleNamespace(name='online.bin', stat=lambda **kw: st)
        iterator = mock.MagicMock()
        iterator.__enter__.return_value = iter([entry])
        scan = scanner.SpaceScan(os.path.dirname(path))
        state = scanner._WorkerState()
        with mock.patch.object(scanner.os, 'scandir', return_value=iterator), \
                mock.patch.object(scanner.fsops, 'file_size', create=True) as occupied:
            scan._scan_dir(scan.root, scan.root_path, queue.Queue(), state)
        scan._finish([state], 0)
        self.assertEqual((scan.root.size, scan.root.logical_size, scan.root.files), (0, 10000, 1))
        self.assertEqual((scan.stats['cloud_bytes'], scan.stats['cloud_files']), (10000, 1))
        occupied.assert_not_called()
        self.assertEqual(scan.top_files, [])
