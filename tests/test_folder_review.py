"""All fixtures live in TempDirTest. No call may reach the real shell."""
import json
import os
import threading
from unittest.mock import patch

from helpers import TempDirTest
from test_api import wait

from panxu import file_review, folder_review, fsops, handoff, winapi
from panxu.api import Backend, Bridge
from panxu.scanner import FLAG_CLOUD, FLAG_DENIED, FLAG_EXCLUDED, FLAG_LINKS, SpaceScan


class FolderReviewTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        self.bridge = Bridge(self.backend)
        self.leaf = self.make('area/pick/child/deep/readme.txt', 151)
        self.deep = os.path.dirname(self.leaf)
        self.pick = os.path.dirname(os.path.dirname(self.deep))
        self.area = os.path.dirname(self.pick)
        self.stub(winapi, 'recycle_paths', side_effect=AssertionError('unexpected shell request'))
        self.stub(fsops, 'programs_using', return_value=[])
        self.stub(fsops, 'programs_using_each', side_effect=lambda files, *_: {f: [] for f in files})

    def stub(self, obj, name, **kwargs):
        context = patch.object(obj, name, **kwargs)
        self.addCleanup(context.stop)
        return context.start()

    def result(self, job):
        state = wait(self.bridge, job)
        self.assertEqual(state['status'], 'done', state.get('error'))
        return state['result']

    def scan(self):
        self.result(self.backend.m_space_scan(self.area))
        return self.backend.scan

    def review(self, path=None, source='space'):
        path = path or self.pick
        version = self.backend.m_check_paths([path])[0]['version']
        return self.result(self.backend.m_review_folders([path], {path: version}, source))[0]

    def ticket(self, source='space'):
        row = self.review(source=source)
        self.assertFalse(row['blocked'])
        self.assertNotIn('inventory', json.dumps(row))
        return {self.pick: row['version']}

    def delete(self, versions, mode='permanent', source='space'):
        return self.result(self.backend.m_delete_paths([self.pick], mode=mode, versions=versions, source=source))

    def retained(self, report):
        self.assertEqual((report['failed'], report['done'], report['freed']), (1, [], 0))
        self.assertTrue(os.path.isfile(self.leaf))
        self.assertIn('保留', report['failures'][0]['reason'])

    def test_sibling_is_independent_and_handoff_roundtrips(self):
        neighbor = self.make('area/other/sibling.tmp', 33)
        scan = self.scan()
        expected = folder_review.inspect(self.pick, strong=True)
        self.assertEqual(expected.mark, scan.folder_mark(scan.find(self.pick)))
        self.assertEqual(len(scan.folder_marks), len(scan.nodes) * folder_review.WIDTH)
        exported = json.loads(json.dumps(handoff.scan_data(scan)))
        self.backend.scan = handoff.restore_scan(exported, self.backend)
        exported['folder_marks'] = ''
        with self.assertRaises(ValueError):
            handoff.restore_scan(exported, self.backend)
        os.utime(neighbor, (5, 10))
        row = self.review()
        self.assertFalse(row['blocked'])
        self.assertTrue(row['newest'])
        self.assertEqual((row['size'], row['files'], row['dirs']), (151, 1, 2))
        self.assertTrue(row['permanent'])
        done = self.delete({self.pick: row['version']})
        self.assertEqual((done['done'], done['freed']), ([self.pick], 151))
        self.assertTrue(os.path.isfile(neighbor))
        self.assertIsNone(self.backend.scan.folder_mark(self.backend.scan.root))

    def test_no_scan_incomplete_scan_and_ui_tokens_cannot_authorize_folder(self):
        self.assertTrue(self.review()['blocked'])
        token = self.backend.m_check_paths([self.pick])[0]['version']
        for versions in (None, {}, {self.pick: token}, {self.pick: 5}):
            self.retained(self.delete(versions))
        scan = self.scan()
        node = scan.find(self.pick)
        self.assertTrue(scan.folder_mark(node))
        for issue in (FLAG_CLOUD, FLAG_DENIED, FLAG_EXCLUDED, FLAG_LINKS):
            node.flags = issue
            self.assertTrue(self.review()['blocked'])
        scan.complete = False
        self.assertTrue(self.review()['blocked'])

    def test_change_from_original_scan_even_if_parent_timestamp_restored(self):
        for operation in ('new', 'size', 'renamed', 'removed', 'mtime'):
            self.scan()
            original = os.stat(self.pick)
            if operation == 'new':
                extra = self.make('area/pick/child/deep/new.tmp')
            elif operation == 'size':
                with open(self.leaf, 'ab') as fh:
                    fh.write(b'new-data')
            elif operation == 'renamed':
                os.rename(extra, extra + '2')
            elif operation == 'removed':
                os.unlink(extra + '2')
            else:
                os.utime(self.leaf, (40, 40))
            os.utime(self.pick, ns=(original.st_atime_ns, original.st_mtime_ns))
            self.assertIn('变化', self.review()['blocked'], operation)

    def test_version_one_use_and_bound_to_scan_and_source(self):
        self.scan()
        old = self.ticket()
        replacement = self.ticket()
        self.retained(self.delete(old))
        self.retained(self.delete(replacement, 'recycle', 'ai'))
        self.retained(self.delete(replacement))
        old = self.ticket()
        self.scan()
        self.retained(self.delete(old))
        expired = self.ticket()
        approval = self.backend._folder_approvals[expired[self.pick]]
        self.assertFalse(approval.valid(self.leaf, 'space', approval.generation))
        with patch.object(folder_review.time, 'monotonic', return_value=approval.created + 901):
            self.assertFalse(approval.valid(self.pick, 'space', approval.generation))

    def test_equal_size_equal_mtime_replacement_after_confirmation_checks_identity(self):
        self.scan()
        ticket = self.ticket()
        before = os.stat(self.leaf)
        original = os.path.join(self.area, 'before.txt')
        os.rename(self.leaf, original)
        self.make('area/pick/child/deep/readme.txt', 151)
        os.utime(self.leaf, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertNotEqual(before.st_ino, os.stat(self.leaf).st_ino)
        # Even an equal first-pass digest cannot override the changed ID.
        receipt = self.backend._folder_approvals[ticket[self.pick]]
        fresh = folder_review.inspect(self.pick, strong=True)
        self.assertNotEqual(receipt.signature[-1], fresh.signature()[-1])
        fresh.mark = receipt.signature[0]
        with patch.object(folder_review, 'inspect', return_value=fresh):
            self.retained(self.delete(ticket))
        self.assertTrue(os.path.isfile(original))

    def test_recheck_after_waiting_for_an_application_and_never_call_shell(self):
        for mode in ('permanent', 'recycle'):
            self.scan()
            ticket = self.ticket()

            def during_use_check(*args):
                self.make('area/pick/child/deep/late-' + mode, 9)
                return [] if mode == 'permanent' else {self.pick: []}

            method = 'programs_using' if mode == 'permanent' else 'programs_using_each'
            with patch.object(fsops, method, side_effect=during_use_check):
                self.retained(self.delete(ticket, mode))

    def test_unreviewed_late_members_survive_a_partial_permanent_removal(self):
        self.make('area/pick/child/deep/second.tmp', 82)
        self.scan()
        ticket = self.ticket()
        first = []
        files = [self.leaf, os.path.join(self.deep, 'second.tmp')]
        original = fsops.remove_file

        def after_one(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if not first:
                first.append(path)
                other = next(f for f in files if f != path)
                with open(other, 'ab') as out:
                    out.write(b'replaced')
                self.make('area/pick/child/deep/surprise/mine.txt', 100)
            return result

        with patch.object(fsops, 'remove_file', side_effect=after_one):
            report = self.delete(ticket)
        self.assertEqual((report['done'], report['incomplete'], report['removed_files']), ([], [self.pick], 1))
        self.assertEqual(report['failed'], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.deep, 'surprise', 'mine.txt')))
        self.assertEqual(sum(map(os.path.isfile, files)), 1)

    def test_project_and_program_only_recycle_even_when_mode_forged(self):
        for name in ('tool.exe', 'package.json'):
            self.make('area/pick/child/' + name)
            self.scan()
            row = self.review()
            self.assertFalse(row['permanent'])
            self.assertIn('程序' if name.endswith('.exe') else '工程', row['risk'])
            self.retained(self.delete({self.pick: row['version']}))

    def test_inspection_fails_closed_on_omissions_limit_denied_or_cancellation(self):
        for issue in ('link', 'offline', 'excluded', 'denied'):
            with self.assertRaises(folder_review.Unverified):
                with patch.object(fsops, 'path_issue', side_effect=lambda p, **_: issue if p == self.deep else None):
                    folder_review.inspect(self.pick, strong=True)
        with self.assertRaises(folder_review.Unverified):
            folder_review.inspect(self.pick, skip=lambda p: p == self.leaf)
        with patch.object(file_review, 'MAX_FILES', 0), self.assertRaisesRegex(folder_review.Unverified, '太多'):
            folder_review.inspect(self.pick, strong=True)
        cancelled = threading.Event()
        with self.assertRaises(fsops.Cancelled):
            folder_review.inspect(self.pick, cancel=cancelled, progress=lambda *args: cancelled.set())
        with self.assertRaises(folder_review.Unverified):
            folder_review.inspect(self.pick, progress=lambda *args: self.make('area/pick/late'))

    def test_empty_folder_rejects_gained_file_in_insights(self):
        self.backend.insights = {'findings': [
            {'id': 'zero', 'kind': 'empty_folders', 'files': [{'path': self.pick}]}]}
        report = self.result(self.backend.m_insights_delete('zero', [self.pick]))
        self.retained(report)
        self.assertIn('已有文件', report['failures'][0]['reason'])

    def test_previously_empty_tree_rejects_new_empty_descendant(self):
        root = os.path.join(self.area, 'empty')
        os.makedirs(os.path.join(root, 'outer'))
        stamp = folder_review.inspect(root).mark
        self.backend.insights = {'findings': [
            {'id': 'empty', 'kind': 'empty_folders', 'files': [{'path': root, 'folder_mark': stamp}]}]}
        extra = os.path.join(root, 'outer', 'new-empty')
        os.mkdir(extra)
        report = self.result(self.backend.m_insights_delete('empty', [root]))
        self.assertEqual(report['failed'], 1)
        self.assertIn('变化', report['failures'][0]['reason'])
        self.assertTrue(os.path.isdir(extra))

    def test_busy_temp_must_not_drop_a_replaced_empty_directory(self):
        empty = os.path.join(self.area, 'mixed')
        os.mkdir(empty)
        guard = folder_review.FolderGuard(self.backend.policy(), empty, None,
                                          mark=folder_review.inspect(empty).mark, pieces=True)

        def replace(*_):
            os.rename(empty, empty + '-old')
            os.mkdir(empty)
            return {empty: ['test']}

        with patch.object(fsops, 'programs_using_each', side_effect=replace):
            stats, done = fsops.recycle([empty], piecewise={empty}, verify_folders={empty: guard})
        self.assertEqual((done, stats.failed), ([], 1))
        self.assertTrue(os.path.isdir(empty) and os.path.isdir(empty + '-old'))

    def test_busy_temp_leaf_is_checked_again_before_dispatch(self):
        guard = folder_review.FolderGuard(self.backend.policy(), self.pick, None,
                                          mark=folder_review.inspect(self.pick).mark, pieces=True)

        def change(items, *_):
            if items == [self.pick]:
                return {self.pick: ['test']}
            self.make('area/pick/child/deep/late')
            return {p: [] for p in items}

        with patch.object(fsops, 'programs_using_each', side_effect=change):
            stats, done = fsops.recycle([self.pick], piecewise={self.pick}, verify_folders={self.pick: guard})
        self.assertEqual((done, stats.bytes), ([], 0))
        self.assertIn('变化', stats.problems()[0]['reason'])
        self.assertTrue(os.path.isfile(self.leaf))

    def test_cancel_during_rollup_does_not_expose_a_partial_scan(self):
        scan = SpaceScan(self.area)
        stop = threading.Event()
        original = folder_review.tree_mark

        def stop_now(*args):
            stop.set()
            return original(*args)

        with patch.object(folder_review, 'tree_mark', side_effect=stop_now), self.assertRaises(fsops.Cancelled):
            scan.run(cancel=stop)
        self.assertFalse(scan.complete)
