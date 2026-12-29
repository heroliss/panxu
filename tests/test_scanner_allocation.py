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
        self.assertTrue(scan.root.flags & scanner.FLAG_DENIED)
        self.assertEqual(scan.exts['.dat'], [1, 202])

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
