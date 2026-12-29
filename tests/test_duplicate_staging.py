"""Whole-disk priorities must never detach a file from its possible peers."""
import os
import threading
from unittest.mock import Mock, patch

from helpers import TempDirTest
from panxu import duplicates as d
from panxu.duplicate_index import DuplicateIndex


class StagingTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.make('work/code/package.json', 2)
        self.make('other/package.json', 3)
        self.internal = [self.make(folder + '/internal.bin', 2400) for folder in ('work/code', 'other')]
        self.roots = [self.tmp]

    def scan(self, cap=3000, **kw):
        backlog = d.DuplicateBacklog()
        result = d.find_duplicates(self.roots, min_size=100, split_managed=True, backlog=backlog,
                                   max_hash_bytes=cap, **kw)
        self.accounted(result)
        return result, backlog

    def accounted(self, result):
        stats = result['stats']
        self.assertEqual(stats['checked_files'] + stats['deferred_files'] + stats['candidate_errors'], stats['candidates'])
        self.assertLessEqual(stats['deferred_managed_files'], stats['deferred_files'])
        self.assertLessEqual(stats['deferred_managed_bytes'], stats['read_upper_bytes'])

    @staticmethod
    def sets(result):
        return {frozenset(f['path'] for f in g['files']) for g in result['groups']}

    def test_keep_mixed_build_and_neighbour_batches_together_no_hidden_preview_or_reads(self):
        outside = self.make('albums/pic.jpg', 300)
        inside = self.make('work/code/out/cover.png', 300)
        beside = self.make('work/photos/image.jpg', 800)
        project = self.make('other/scene.bin', 800)
        preview = Mock()
        with patch.object(d, '_hash_partial', wraps=d._hash_partial) as read:
            first, queue = self.scan(preview=preview)
        self.assertEqual({c.args[0] for c in read.call_args_list}, {outside, inside, beside, project})
        self.assertEqual(self.sets(first), {frozenset((outside, inside)), frozenset((beside, project))})
        self.assertEqual(self.sets({'groups': [g for c in preview.duplicates.call_args_list for g in c.args[0]]}),
                         self.sets(first))
        self.assertEqual(first['stats']['checked_files'], 4)
        self.assertEqual(first['stats']['deferred_managed_files'], 2)
        self.assertEqual(first['stats']['deferred_managed_bytes'], 4800)
        self.assertTrue(first['stats']['split_managed'])
        deep, rest = d.continue_duplicates(first, queue)
        self.accounted(deep)
        self.assertIsNone(rest)
        self.assertFalse(deep['stats']['split_managed'])
        self.assertEqual(deep['stats']['deferred_managed_bytes'], 0)
        self.assertEqual(deep['stats']['added_groups'], 1)
        self.assertEqual(self.sets(deep), self.sets(d.find_duplicates(self.roots, min_size=100)))

    def test_small_search_and_manual_folders_keep_full_scope(self):
        first, _ = self.scan(cap=4800)
        self.assertFalse(first['stats']['split_managed'])
        self.assertEqual(self.sets(first), {frozenset(self.internal)})
        folder, _ = self.scan(cap=None)
        self.assertEqual(self.sets(first), self.sets(folder))
        # With no queue, the caller can never request an extra pass.
        self.make('other/one.bin', 400)
        self.make('work/code/two.bin', 400)
        plain = d.find_duplicates(self.roots, min_size=100, split_managed=True, max_hash_bytes=2000)
        self.assertFalse(plain['stats']['split_managed'])
        self.assertEqual(plain['groups'][0]['size'], 400)

    def test_private_queue_including_selective_pause_replacement_and_cache(self):
        self.make('pics/a.bin', 1600)
        self.make('work/code/y.bin', 1600)
        data = os.path.join(self.tmp, 'cache')
        os.makedirs(data)
        def reopen():
            return DuplicateIndex(data, True, protect=lambda b: (b, 'dpapi'), unprotect=lambda b, _: b)

        index = reopen()
        def memo():
            return index.begin(self.roots, 100, True, self.roots)
        first, queue = self.scan(memo=memo())
        self.assertEqual(first['stats']['deferred_files'], 4)
        self.assertEqual(first['stats']['deferred_managed_files'], 2)
        self.assertTrue(reopen().info()['resume']['split_managed'])
        event = threading.Event()
        event.set()
        paused, new = d.continue_duplicates(first, queue, outside_only=True, memo=memo(), cancel=event)
        self.assertTrue(paused['stats']['paused'])
        self.assertNotEqual(new.token, queue.token)
        self.assertEqual(reopen().info()['resume']['pending'], 4)
        self.accounted(paused)
        with self.assertRaises(ValueError):
            d.continue_duplicates(paused, queue)
        with patch.object(d, '_hash_partial', wraps=d._hash_partial) as read:
            priority, held = d.continue_duplicates(paused, new, outside_only=True, memo=memo())
        self.assertFalse(set(self.internal).intersection(c.args[0] for c in read.call_args_list))
        self.assertEqual(priority['stats']['deferred_files'], 2)
        self.assertEqual(reopen().info()['resume']['pending'], 2)
        self.assertTrue(reopen().info()['resume']['split_managed'])
        self.assertEqual(priority['stats']['added_groups'], 1)
        self.accounted(priority)
        with self.assertRaises(ValueError):
            d.continue_duplicates(priority, held, outside_only=True)
        os.rename(self.internal[0], self.internal[0] + '.old')
        self.make('work/code/internal.bin', 2400)
        all_files, end = d.continue_duplicates(priority, held, memo=memo())
        self.assertIsNone(end)
        self.assertIsNone(reopen().info()['resume'])
        self.accounted(all_files)
        self.assertEqual(all_files['stats']['candidate_errors'], 1)
        self.assertEqual(all_files['stats']['added_groups'], 0)
        self.assertEqual(self.sets(all_files), self.sets(priority))

    def test_only_internal_no_content_read_and_no_false_absence(self):
        with patch.object(d, '_hash_partial', side_effect=AssertionError('unexpected read')):
            result, queue = self.scan()
        stats = result['stats']
        self.assertFalse(result['groups'])
        self.assertEqual((stats['checked_files'], stats['deferred_files'], stats['hashed_bytes']), (0, 2, 0))
        self.assertEqual(stats['continuation_id'], queue.token)
        self.assertTrue(stats['truncated'])
        self.assertFalse(stats['timed_out'])

    def test_split_honours_drive_boundary_and_does_not_assume_equal_contents(self):
        self.make('vol1/loose.bin', 700)
        for part in ('a', 'b'):
            self.make('vol2/project/package.json', 2)
            self.make('vol2/project/' + part + '.bin', 700)
        self.make('vol1/alternate.bin', 700)
        with open(os.path.join(self.tmp, 'vol1', 'alternate.bin'), 'r+b') as fh:
            fh.write(b'!')
        volumes = [os.path.join(self.tmp, k) for k in ('vol1', 'vol2')]
        split, _ = self.scan(cross_drives=False, drive_roots=volumes)
        self.assertEqual(split['stats']['deferred_managed_files'], 4)
        self.assertEqual(split['stats']['checked_files'], 2)
        self.assertFalse(split['groups'])
        merged, _ = self.scan(cross_drives=True, drive_roots=volumes)
        self.assertEqual(merged['stats']['checked_files'], 4)
        self.assertEqual(len(merged['groups'][0]['files']), 3)
