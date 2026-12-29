import os
import threading
import time
import unittest
import zipfile
from unittest.mock import patch

from helpers import TempDirTest, age
from panxu import checkup, duplicates, fsops, insights, junk, paths
from panxu.scanner import FLAG_CLOUD, FLAG_DENIED, FLAG_EXCLUDED, FLAG_LINKS, Node, SpaceScan


class ScopeTest(TempDirTest):
    def test_interleaved_hash_progress_explains_work_and_never_rewinds(self):
        events = []
        report = checkup.duplicate_reporter(lambda value, **kw: events.append((value, kw['count'])))
        report({'phase': 'listing', 'files': 200})
        report({'phase': 'full', 'bytes_done': 3 * 1024**3, 'bytes_total': 4 * 1024**3})
        report({'phase': 'quick', 'done': 50, 'total': 200})
        report({'phase': 'refs', 'done': 1, 'total': 2})
        self.assertIsNone(events[0][0])
        self.assertIn('3,072 MB', events[1][1])
        self.assertEqual(events[1][0], events[2][0])
        self.assertIn('50 / 200', events[2][1])
        self.assertGreater(events[3][0], events[2][0])

    def test_normalized_ancestor_checks_keep_drive_and_folder_boundaries(self):
        for base, child, expected in (
                ('C:\\', r'c:\users\alice', True),
                (r'D:\work', r'\\?\d:\WORK\build\a.bin', True),
                (r'D:\work', r'D:\working\a.bin', False),
                (r'C:\work', r'C:\work\..\public\a', False),
                (r'C:\work', r'D:\work\a', False),
                (r'\\host\share', r'\\host\share\dir\path', True),
                (r'\\host\share', r'\\host\share2\dir', False),
                ('/home/test', '/home/test/data', True)):
            with self.subTest(base=base, child=child):
                self.assertIs(paths.within_any(child, {paths.key(base)}), expected)
                self.assertIs(paths.key_within_any(paths.key(child), {paths.key(base)}), expected)

    def test_multiple_disks_have_one_tree_unique_ids_and_correct_deletion_updates(self):
        a = self.make('C/Data/a.bin', 20)
        b = self.make('D/Stuff/b.bin', 30)
        c, d = [os.path.join(self.tmp, n) for n in ('C', 'D')]
        scan = SpaceScan([c, d, os.path.dirname(a)]).run()
        self.assertEqual(scan.root.size, 50)
        self.assertEqual(scan.stats['dirs'], 4)  # C, D, Data, Stuff. No virtual overview.
        self.assertEqual(scan.root.dirs, scan.stats['dirs'])
        self.assertEqual(scan.path_of(scan.root), '')
        self.assertIsNone(scan.find(''))
        self.assertEqual(scan.own_files(scan.root), ([], 0, 0))
        self.assertEqual(len({n.id for n in scan.nodes}), len(scan.nodes))
        self.assertEqual(scan.path_of(scan.find(os.path.dirname(b))), os.path.dirname(b))
        self.assertEqual({f['path'] for f in scan.top_files}, {a, b})
        scan.remove_path(b, 30, 1)
        self.assertEqual(scan.stats['bytes'], 20)
        self.assertEqual(scan.find(d).size, 0)
        self.assertEqual(scan.stats['dirs'], 4)
        scan.remove_paths([os.path.dirname(a), a])
        self.assertEqual(scan.stats['dirs'], 3)
        self.assertEqual(scan.stats['dirs'], scan.root.dirs)
        scan.remove_paths([c, d])
        self.assertEqual(scan.stats['dirs'], 0)

    def test_space_scan_obeys_exclusions_and_does_not_list_omitted_files_live(self):
        kept = self.make('disk/keep/a', 7)
        secret = self.make('disk/secret/private', 11)
        root = os.path.dirname(os.path.dirname(kept))
        scan = SpaceScan([root], skip=lambda p: paths.is_within(p, os.path.dirname(secret))).run()
        self.assertEqual(scan.root.size, 7)
        self.assertTrue(scan.root.flags & FLAG_EXCLUDED)
        self.assertTrue(scan.stats['incomplete'])
        self.assertIsNone(scan.find(os.path.dirname(secret)))
        files, _, _ = scan.own_files(scan.find(os.path.dirname(kept)))
        self.assertEqual([f['path'] for f in files], [kept])

    def test_space_scope_includes_data_drives_but_not_other_accounts(self):
        env = self.posix_env()
        for p in ('Users/alice/Desktop/a', 'Users/bob/private/a', 'Data/a', 'other/Projects/a'):
            self.make(p)
        other = os.path.join(self.tmp, 'other')
        with patch('panxu.winapi.known_folder', return_value=''):
            policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp], drive_roots=[self.tmp])
            skip = checkup.space_skip(env, policy)
            self.assertFalse(skip(os.path.join(self.tmp, 'Users/alice/Desktop')))
            self.assertTrue(skip(os.path.join(self.tmp, 'Users/bob/private')))
            roots = checkup.space_roots(env, {}, [{'root': other, 'fixed': True}, {'root': self.tmp, 'fixed': True}])
            self.assertEqual([paths.key(r) for r in roots], [paths.key(self.tmp)])

    def test_creation_time_counts_as_activity(self):
        file = self.make('disk/app/file', 8)
        # Preserve an old archive timestamp while creation is fresh on Windows.
        old = time.time() - 400 * 86400
        os.utime(file, (old, old))
        scan = SpaceScan(os.path.join(self.tmp, 'disk')).run()
        if os.name == 'nt':
            self.assertGreater(scan.root.changed, old + 300 * 86400)


class DuplicateScopeTest(TempDirTest):
    def test_cross_drive_backup_requires_an_individual_choice_on_both_pages(self):
        copies = [{'path': letter + r':\photos\original.jpg', 'mtime': 100} for letter in 'CD']
        suggestion = checkup.dup_choice(1234, copies, {copies[0]['path']})
        self.assertTrue(suggestion['manual_only'])
        self.assertLessEqual(suggestion['score'], 40)
        self.assertTrue(any('备份' in line for line in suggestion['basis']))

    def test_many_managed_groups_remain_available_without_flooding_the_home_plan(self):
        policy = paths.ProtectionPolicy(paths.environment(), allowed_roots=[self.tmp])
        builder = checkup.PlanBuilder(policy)
        groups = [{'size': 100, 'files': [{'path': os.path.join(self.tmp, str(i), letter), 'place': 'program',
                                         'place_root': self.tmp, 'mtime': 1} for letter in ('a', 'b')]}
                  for i in range(50)]
        groups.append({'size': 120, 'files': [{'path': os.path.join(self.tmp, n), 'mtime': 1}
                                              for n in ('ordinary', 'second')]})
        result = {'groups': groups, 'stats': {}}
        builder.add_duplicates(result)
        self.assertEqual(result['stats']['review_in_tool'], 50)
        self.assertEqual(len(result['groups']), 51)
        self.assertEqual(len(builder.items), 1)
        self.assertFalse(builder.items[0]['selected'])
        self.assertTrue(builder._taken(groups[32]['files'][0]['path']))

    def test_unity_generated_artifacts_and_sources_have_different_guards(self):
        self.make('game/ProjectSettings/ProjectVersion.txt', 12)
        self.make('game/Assets/Build/hero.png', 600)
        self.make('game/Library/Bee/artifacts/Android/main/lib.so', 600)
        self.make('game/Library/Bee/artifacts/Android/output/obj/lib.so', 600)
        self.make('game/Library/Bee/artifacts/Android/output/obj/editor.dll', 8)
        self.make('game/UserSettings/PlayerFeedback-test/frame.cache.bin', 600)
        self.make('project/package.json', 12)
        self.make('project/Library/Bee/artifacts/assets/original.png', 600)
        result = duplicates.find_duplicates([self.tmp], min_size=500)
        copies = {os.path.relpath(f['path'], self.tmp).replace('\\', '/'): f for f in result['groups'][0]['files']}
        for rel, f in copies.items():
            if rel.startswith('game/Library/'):
                self.assertEqual(f['place'], 'build')
                self.assertIn('Unity', f['manual_reason'])
                self.assertNotIn('refs', f)
            else:
                self.assertEqual(f['place'], 'project')
        self.assertIn('诊断', copies['game/UserSettings/PlayerFeedback-test/frame.cache.bin']['manual_reason'])

    def test_a_pause_during_reference_search_keeps_verified_content_but_no_unused_claim(self):
        self.make('project/package.json', 2)
        self.make('project/a.png', 200000)
        self.make('project/b.png', 200000)
        backlog = duplicates.DuplicateBacklog()
        first = duplicates.find_duplicates([self.tmp], min_size=100, max_hash_bytes=0, backlog=backlog)
        stop = threading.Event()

        def progress(event):
            if event['phase'] == 'refs':
                stop.set()

        resumed, queue = duplicates.continue_duplicates(first, backlog, cancel=stop, progress=progress)
        self.assertIsNone(queue)
        self.assertTrue(resumed['stats']['paused'])
        self.assertEqual(resumed['stats']['deferred_files'], 0)
        self.assertEqual(resumed['stats']['groups'], 1)
        self.assertFalse(resumed['stats']['references_complete'])
        for f in resumed['groups'][0]['files']:
            self.assertFalse(f['refs']['complete'])
            self.assertLess(duplicates.removal_score(f)[0], 50)

    def test_an_oversize_batch_can_be_ruled_out_with_a_small_bounded_probe(self):
        for name in ('one', 'two', 'three'):
            self.make('large/' + name, 400000)
        with open(os.path.join(self.tmp, 'large', 'one'), 'r+b') as f:
            f.write(b'?')
        queue = duplicates.DuplicateBacklog()
        # Simulate much larger files while fixing the real read size at a small test value.
        with patch('panxu.duplicates.EDGE', 1024):
            result = duplicates.find_duplicates([self.tmp], min_size=1, max_hash_bytes=500000, backlog=queue)
            self.assertEqual(result['stats']['checked_files'], 1)
            self.assertEqual(result['stats']['deferred_files'], 2)
            self.assertEqual(result['stats']['hashed_bytes'], 6144)
            self.assertFalse(result['groups'])
            final, pending = duplicates.continue_duplicates(result, queue)
        self.assertIsNone(pending)
        self.assertEqual(len(final['groups'][0]['files']), 2)

    def test_bounded_project_pass_checks_small_batches_first_within_the_same_priority(self):
        home = os.path.join(self.tmp, 'code')
        homes = {paths.key(home): ('project', home)}
        candidates = {(size, ''): [(os.path.join(home, name),) for name in ('a', 'b')]
                      for size in (360 * 1024**2, 4 * 1024**2, 3 * 1024**2)}
        ordered = duplicates._candidate_batches(candidates, homes, True, None, 16 * 1024**3)
        self.assertEqual([key[0] // 1024**2 for key, _ in ordered], [4, 3, 360])
        self.assertEqual(duplicates._candidate_batches(candidates, homes, False, None), list(candidates.items()))

    def test_resume_only_pending_batches_preserves_ids_and_requires_full_match(self):
        root = os.path.join(self.tmp, 'queue')
        for name in ('a', 'b'):
            self.make('queue/' + name, 200000)
            self.make('queue/' + name + '.txt', 30000)
        collision = self.make('queue/different.bin', 200000)
        with open(collision, 'r+b') as f:
            f.seek(100000)
            f.write(b'?')
        queue = duplicates.DuplicateBacklog()
        first = duplicates.find_duplicates([root], min_size=1, max_hash_bytes=70000, backlog=queue)
        self.assertEqual(first['stats']['checked_files'], 2)
        self.assertEqual(first['stats']['deferred_files'], 3)
        self.assertEqual(first['stats']['read_upper_bytes'], 3 * (200000 + 2 * duplicates.EDGE))
        self.assertTrue(first['stats']['continuation_id'])
        with patch('panxu.duplicates.fsops.walk_files', side_effect=AssertionError('no new directory scan')), \
                patch('panxu.duplicates._hash_partial', wraps=duplicates._hash_partial) as sampled:
            final, pending = duplicates.continue_duplicates(first, queue)
        self.assertIsNone(pending)
        self.assertEqual(sampled.call_count, 3)
        self.assertEqual([(g['size'], g['id']) for g in final['groups']], [(200000, 1), (30000, 0)])
        self.assertEqual(len(final['groups'][0]['files']), 2)
        self.assertTrue(final['groups'][0]['continued'])
        self.assertFalse(final['groups'][1].get('continued'))
        self.assertNotIn(collision, {f['path'] for g in final['groups'] for f in g['files']})
        self.assertEqual(final['stats']['checked_files'], 5)
        self.assertFalse(final['stats']['truncated'])
        self.assertFalse(final['stats'].get('continuation_id'))
        self.assertEqual(first['stats']['deferred_files'], 3)  # published only on success

    def test_pause_in_a_full_read_saves_finished_batches_and_resumes_the_rest(self):
        for name in ('a', 'b'):
            for size in (500000, 400000, 300000):
                self.make(f'queue/{size}/{name}', size)
        queue = duplicates.DuplicateBacklog()
        first = duplicates.find_duplicates([self.tmp], min_size=1, max_hash_seconds=0, backlog=queue)
        self.assertEqual(first['stats']['deferred_files'], 6)
        stop = threading.Event()
        original = duplicates._hash_full

        def pause(path, *args, **kwargs):
            if kwargs.get('expected_size') == 400000:
                stop.set()
            return original(path, *args, **kwargs)

        with patch('panxu.duplicates._hash_full', side_effect=pause):
            partial, pending = duplicates.continue_duplicates(first, queue, cancel=stop)
        self.assertEqual([g['size'] for g in partial['groups']], [500000])
        self.assertEqual(partial['stats']['deferred_files'], 4)
        self.assertTrue(partial['stats']['paused'])
        self.assertNotEqual(first['stats']['continuation_id'], partial['stats']['continuation_id'])
        with patch('panxu.duplicates._hash_full', wraps=original) as reads:
            final, pending = duplicates.continue_duplicates(partial, pending)
        self.assertEqual(reads.call_count, 4)
        self.assertIsNone(pending)
        self.assertFalse(final['stats']['paused'])
        self.assertFalse(final['stats']['timed_out'])
        self.assertEqual(len(final['groups']), 3)
        self.assertEqual(final['stats']['candidate_errors'], 0)

    def test_resume_revalidates_files_and_preserves_original_drive_partition(self):
        drives = [os.path.join(self.tmp, letter) for letter in ('C', 'E')]
        for letter in ('C', 'E'):
            for name in ('a', 'b', 'c', 'd'):
                self.make(f'{letter}/{name}', 180000)
        queue = duplicates.DuplicateBacklog()
        first = duplicates.find_duplicates(drives, min_size=1, max_hash_bytes=0, backlog=queue,
                                           cross_drives=False, drive_roots=drives)
        replaced = os.path.join(drives[0], 'a')
        before = os.stat(replaced)
        os.rename(replaced, replaced + '.old')
        self.make('C/a', 180000)
        os.utime(replaced, ns=(before.st_atime_ns, before.st_mtime_ns))
        with open(os.path.join(drives[1], 'a'), 'ab') as changed:
            changed.write(b'!')
        with patch('panxu.duplicates.fsops.has_reparse_ancestor', side_effect=lambda p: p.endswith('b')), \
                patch('panxu.duplicates._hash_partial', wraps=duplicates._hash_partial) as sampled:
            final, _ = duplicates.continue_duplicates(first, queue)
        self.assertEqual(sampled.call_count, 4)
        self.assertEqual(final['stats']['candidate_errors'], 4)
        self.assertEqual(final['stats']['checked_files'], 4)
        self.assertEqual(len(final['groups']), 2)
        for g in final['groups']:
            self.assertEqual(len({os.path.dirname(f['path']) for f in g['files']}), 1)

    def reference_project(self, name, files):
        duplicate = self.make(name + '/asset.bin', 8)
        for i in range(files):
            with open(self.make(f'{name}/ref-{i}.js'), 'wb') as out:
                out.write(b'ASSET.BIN')
        return {'path': duplicate, 'place': 'project', 'place_root': os.path.dirname(duplicate)}

    def test_reference_time_is_shared_and_no_skipped_folder_is_reported_as_checked(self):
        first = self.reference_project('large', 40)
        second = self.reference_project('small', 1)
        clock, events = [0], []
        decode = duplicates._decode_source

        def slow(raw):
            clock[0] += 0.3
            return decode(raw)

        with patch('panxu.duplicates.time.monotonic', side_effect=lambda: clock[0]), \
                patch('panxu.duplicates._decode_source', side_effect=slow):
            stats = duplicates.check_references([{'files': [first, second]}], progress=events.append, max_seconds=2)
        self.assertFalse(stats['complete'])
        self.assertFalse(first['refs']['complete'])
        self.assertEqual(second['refs']['count'], 1)
        self.assertTrue(second['refs']['complete'])
        self.assertEqual(stats['completed'], 1)
        self.assertEqual(stats['locations'], 2)
        self.assertGreater(stats['searched'], 1)
        self.assertTrue(any(p['searched'] > 0 and p['done'] == 0 for p in events))
        self.assertIn('个文件', checkup.dup_progress(events[-1])[2])
        self.assertEqual([p['searched'] for p in events], sorted(p['searched'] for p in events))
        skipped = []
        stats = duplicates.check_references([{'files': [first, second]}], progress=skipped.append, max_seconds=0)
        self.assertEqual(stats['searched'], 0)
        self.assertFalse(any(p['done'] for p in skipped))
        self.assertFalse(second['refs']['complete'])

    def test_reference_bytes_are_shared_without_reopening_or_exceeding_the_limit(self):
        first = self.reference_project('one', 20)
        second = self.reference_project('two', 1)
        groups = [{'files': [first, second]}]
        stats = duplicates.check_references(groups, max_bytes=9 * 5)
        self.assertFalse(stats['complete'])
        self.assertEqual(stats['bytes'], 9 * 5)
        self.assertEqual(first['refs']['count'], 4)
        self.assertEqual(second['refs']['count'], 1)
        self.assertTrue(second['refs']['complete'])
        stats = duplicates.check_references(groups, max_bytes=1024)
        self.assertTrue(stats['complete'])
        self.assertEqual(stats['bytes'], 9 * 21)
        self.assertEqual(first['refs']['count'], 20)
        self.assertEqual(len(set(first['refs']['found'])), 5)
        unbounded = duplicates.check_references(groups)
        self.assertEqual(unbounded, stats)
        self.assertEqual(second['refs']['found'], ['ref-0.js'])

    def test_reference_exclusions_are_explained_without_opening_or_naming_protected_data(self):
        from panxu.references import ReferenceScan, combine_large_evidence, decode_source
        sample = self.reference_project('demo', 2)
        self.make('demo/.private/account.json', 12)
        self.make('demo/ImageCache/hidden.json', 12)
        hidden = self.make('demo/skip-me.txt', 13)
        env = self.posix_env()
        skip = checkup.system_skip(env, paths.ProtectionPolicy(env, excluded=[hidden]))
        scan = ReferenceScan({'here': [sample]})
        reads = []

        def decode(raw):
            reads.append(raw)
            return decode_source(raw)

        scan.advance(skip=skip, follow_up=True, concurrent_reads=True, decode=decode)
        self.assertEqual(reads, [b'ASSET.BIN', b'ASSET.BIN'])
        evidence = scan.evidence('here', sample['path'])
        self.assertEqual(evidence['count'], 2)
        self.assertFalse(evidence['complete'])
        self.assertEqual(evidence['issues'], ['excluded'])
        self.assertEqual(evidence['exclusions'], ['dot_path', 'excluded_path', 'managed_path'])
        self.assertNotIn('account.json', str(evidence))
        self.assertNotIn(hidden, str(evidence))
        later = {**evidence, 'exclusions': ['managed_path', 'protected_copy']}
        combined = combine_large_evidence(evidence, later, True)
        self.assertEqual(combined['exclusions'], ['dot_path', 'excluded_path', 'managed_path', 'protected_copy'])
        self.assertFalse(combined['complete'])

    def test_only_explicit_walk_can_enter_allowlisted_local_config_and_respects_private_files(self):
        sample = self.reference_project('repo', 1)
        root = sample['place_root']
        allowed = ['.github/workflows/check.yml', '.vscode/tasks.json', '.vscode/extensions.json']
        protected = ['.vscode/launch.json', '.vscode/settings.json', '.idea/workspace.xml', '.github/owners.yml',
                     '.github/workflows/secrets.yaml', '.github/workflows/sub/a.yml', 'credentials.json',
                     'private-key.txt', 'client_secret.json', '.env.json', '.git/config.json']
        for path in allowed + protected:
            with open(self.make('repo/' + path), 'wb') as f:
                f.write(b'asset.bin')
        env = self.posix_env()
        skip = checkup.system_skip(env, paths.ProtectionPolicy(env))
        self.assertTrue(skip(os.path.join(root, '.vscode')))
        from panxu.references import ReferenceScan
        real_open, seen = open, []

        def record(path, *a, **kw):
            seen.append(os.path.relpath(path, root).replace('\\', '/'))
            return real_open(path, *a, **kw)

        with patch('panxu.references.open', record):
            scan = ReferenceScan({'k': [sample]})
            scan.advance(skip=skip)
            row = scan.evidence('k', sample['path'])
            self.assertIn('project_config', row['issues'])
            self.assertEqual(seen, ['ref-0.js'])
            seen.clear()
            scan = ReferenceScan({'k': [sample]})
            while scan.pending:
                scan.advance(skip=skip, follow_up=True, concurrent_reads=True, max_files=1)
            row = scan.evidence('k', sample['path'])
            self.assertEqual(set(seen), set(allowed) | {'ref-0.js'})
            self.assertEqual(row['count'], 4)
            self.assertEqual(row['issues'], ['excluded'])
            self.assertIn('private_config', row['exclusions'])
            for path in protected:
                self.assertNotIn(os.path.basename(path), str(row))
            excluded = [os.path.join(root, '.vscode'), os.path.join(root, '.github', 'workflows')]
            seen.clear()
            scan = ReferenceScan({'k': [sample]})
            scan.advance(skip=checkup.system_skip(env, paths.ProtectionPolicy(env, excluded=excluded)), follow_up=True)
            self.assertEqual(seen, ['ref-0.js'])
            self.assertIn('excluded_path', scan.evidence('k', sample['path'])['exclusions'])

    def test_explicit_reference_scan_continues_after_budgets_without_reopening_sources(self):
        from panxu.references import ReferenceScan, decode_source
        a, b = self.reference_project('small', 2), self.reference_project('big', 9)
        scan = ReferenceScan({'a': [a], 'b': [b]})
        seen = []

        def record(raw):
            seen.append(len(raw))
            return decode_source(raw)

        first = scan.advance(follow_up=True, max_files=3, max_bytes=1000, decode=record)
        self.assertEqual(first['searched'], 3)
        self.assertFalse(first['complete'])
        self.assertEqual(scan.evidence('b', b['path'])['issues'], ['budget'])
        final = scan.advance(follow_up=True, max_files=20, max_bytes=1000, decode=record)
        self.assertTrue(final['complete'])
        self.assertEqual(final['searched'], len(seen))
        self.assertEqual(len(seen), 11)
        self.assertEqual(len(scan.evidence('b', b['path'])['found']), 5)
        self.assertEqual(scan.evidence('b', b['path'])['count'], 9)
        self.assertEqual(scan.evidence('a', a['path'])['count'], 2)

    def test_nested_reviews_read_once_and_keep_each_scope_and_its_gaps(self):
        from panxu.references import ReferenceScan, decode_source
        top = self.reference_project('top', 1)
        sub = self.reference_project('top/sub', 2)
        inner = self.reference_project('top/sub/deep', 2)
        top['path'] = self.make('top/outer.jpg', 8)
        with open(self.make('top/sub/deep/last.js'), 'wb') as out:
            out.write(b'outer.jpg')
        for order in (['a', 'b', 'c'], ['c', 'a', 'b']):
            targets = {'a': [top], 'b': [sub], 'c': [inner]}
            scan = ReferenceScan({key: targets[key] for key in order})
            reads = []

            def record(raw):
                reads.append(len(raw))
                return decode_source(raw)
            for _ in range(9):
                info = scan.advance(follow_up=True, max_files=1, decode=record)
                if not scan.pending:
                    break
                self.assertGreaterEqual(scan.unfinished, len(scan.pending))
                self.assertFalse(scan.evidence('a', top['path'])['complete'])
            self.assertTrue(info['complete'])
            self.assertEqual((info['searched'], len(reads), info['bytes']), (6, 6, sum(reads)))
            self.assertEqual([scan.locations[k].coverage()['searched'] for k in 'abc'], [6, 5, 3])
            self.assertEqual(scan.evidence('a', top['path'])['found'], [os.path.join('sub', 'deep', 'last.js')])
            self.assertEqual(scan.evidence('b', sub['path'])['count'], 4)
            self.assertEqual(scan.evidence('c', inner['path'])['count'], 2)
        scan = ReferenceScan(targets)
        final = scan.advance(follow_up=True, skip=lambda path: path.endswith('last.js'))
        self.assertEqual(final['searched'], 5)
        self.assertEqual((scan.unfinished, final['completed']), (0, 0))
        self.assertEqual(scan.evidence('a', top['path'])['issues'], ['excluded'])

    def test_nested_review_never_imports_matches_across_ignored_or_excluded_folders(self):
        from panxu.references import ReferenceScan
        top = self.reference_project('root', 1)
        hidden = self.reference_project('root/node_modules/dep', 2)
        other = self.reference_project('root/ignored/sub', 3)
        scan = ReferenceScan({'a': [top], 'b': [hidden], 'c': [other]})
        final = scan.advance(follow_up=True, skip=lambda path: os.path.basename(path) == 'ignored')
        self.assertEqual(final['searched'], 6)
        a = scan.evidence('a', top['path'])
        self.assertEqual((a['count'], a['searched'], a['issues']), (1, 1, ['excluded']))

    def test_explicit_reference_scan_rechecks_parents_and_changed_sources_after_pause(self):
        from panxu.references import ReferenceScan
        f = self.reference_project('work', 4)
        scan = ReferenceScan({'k': [f]})
        scan.advance(follow_up=True, max_files=1)
        path = scan.locations['k'].sources[0][0]
        with open(path, 'ab') as fd:
            fd.write(b'changed')
        out = scan.advance(follow_up=True, max_files=1)
        self.assertEqual(out['searched'], 2)
        self.assertIn('changed', scan.evidence('k', f['path'])['issues'])
        with patch('panxu.references.fsops.path_issue', return_value='link'), \
                patch('builtins.open', side_effect=AssertionError('escaped original scope')):
            out = scan.advance(follow_up=True)
        self.assertFalse(out['complete'])
        self.assertFalse(scan.pending)
        self.assertEqual(scan.evidence('k', f['path'])['issues'], ['changed', 'link'])

    def test_reference_cancel_keeps_position_only_for_explicit_review(self):
        from panxu.references import ReferenceScan
        stop = threading.Event()
        f = self.reference_project('read', 2)
        scan = ReferenceScan({'k': [f]})
        scan.advance(follow_up=True, cancel=stop, progress=lambda p: stop.set())
        self.assertTrue(scan.paused)
        self.assertEqual(scan.evidence('k', f['path'])['issues'], ['stopped'])
        stop.clear()
        self.assertEqual(scan.advance(follow_up=True, cancel=stop)['searched'], 2)
        self.assertFalse(scan.paused)
        self.assertFalse(scan.pending)

    def test_concurrent_reference_reads_respect_file_and_byte_limits_and_keep_evidence_order(self):
        from panxu import references
        item = self.reference_project('many', 11)
        serial = references.ReferenceScan({'k': [item]})
        serial.advance(follow_up=True)
        scan = references.ReferenceScan({'k': [item]})
        opened, callers = [], set()
        pair = threading.Barrier(2, timeout=5)
        real_open = open

        def record(path, *a, **kw):
            opened.append(path)
            callers.add(threading.get_ident())
            pair.wait()
            return real_open(path, *a, **kw)

        with patch('panxu.references.open', record):
            first = scan.advance(follow_up=True, concurrent_reads=True, max_files=6, max_bytes=18)
            self.assertEqual((first['searched'], first['bytes'], len(opened)), (2, 18, 2))
            self.assertEqual(len(callers), 2)
            second = scan.advance(follow_up=True, concurrent_reads=True, max_files=2, max_bytes=100)
            self.assertEqual((second['searched'], second['bytes'], len(opened)), (4, 36, 4))
        self.assertEqual(len(set(opened)), 4)
        self.assertTrue(scan.advance(follow_up=True, concurrent_reads=True)['complete'])
        self.assertEqual(scan.evidence('k', item['path']), serial.evidence('k', item['path']))
        self.assertEqual(scan.visited, serial.visited)

    def test_concurrent_review_pause_discards_inflight_bytes_checks_scope_again_and_resumes_once(self):
        from panxu import references
        stop = threading.Event()
        item = self.reference_project('batch', 9)
        scan = references.ReferenceScan({'k': [item]})
        real_open, opened = open, []

        def record(path, *a, **kw):
            opened.append(path)
            return real_open(path, *a, **kw)

        def pause(raw):
            stop.set()
            return references.decode_source(raw)

        with patch('panxu.references.open', record):
            scan.advance(follow_up=True, concurrent_reads=True, cancel=stop, decode=pause)
        self.assertTrue(scan.paused)
        self.assertLessEqual(len(opened), 4)
        self.assertEqual(scan.evidence('k', item['path'])['count'], 0)
        stop.clear()
        with open(scan.locations['k'].sources[1][0], 'ab') as stream:
            stream.write(b'changed')
        result = scan.advance(follow_up=True, concurrent_reads=True, cancel=stop)
        self.assertFalse(scan.pending)
        self.assertEqual(result['searched'], 8)
        self.assertEqual(scan.evidence('k', item['path'])['count'], 8)
        self.assertEqual(scan.evidence('k', item['path'])['issues'], ['changed'])

    def test_concurrent_review_stays_in_small_batches_and_never_runs_in_the_automatic_or_large_pass(self):
        from panxu import references
        item = self.reference_project('limits', 7)
        targets = {'k': [item]}
        batches = []
        original = references.ThreadPoolExecutor.map

        def record(pool, fn, batch):
            batches.append((len(batch), sum(stamp[0] for _, stamp in batch)))
            return original(pool, fn, batch)

        with patch.object(references.ThreadPoolExecutor, 'map', record), patch.object(references, 'REF_BATCH_BYTES', 23):
            scan = references.ReferenceScan(targets)
            scan.advance(follow_up=True, concurrent_reads=True)
        self.assertEqual(batches, [(2, 18)] * 3)
        self.assertEqual(scan.searched, 7)
        with patch.object(references, 'ThreadPoolExecutor', side_effect=AssertionError('unexpected workers')):
            references.ReferenceScan(targets).advance(concurrent_reads=True)
            references.ReferenceScan(targets).advance(follow_up=True)
            references.ReferenceScan(targets, large_only=True).advance(follow_up=True, concurrent_reads=True)

    def test_concurrent_review_never_opens_a_replaced_parent_or_an_excluded_file(self):
        from panxu import references
        item = self.reference_project('parent', 8)
        scan = references.ReferenceScan({'k': [item]})
        scan.advance(follow_up=True, concurrent_reads=True, max_files=2, skip=lambda p: p.endswith('ref-1.js'))
        self.assertNotIn('ref-1.js', scan.evidence('k', item['path'])['found'])
        self.assertFalse(any(path.endswith('ref-1.js') for path, _ in scan.locations['k'].sources))
        with patch('panxu.references.fsops.path_issue', return_value='link'), \
                patch('panxu.references.open', side_effect=AssertionError('opened a source under a link')):
            result = scan.advance(follow_up=True, concurrent_reads=True)
        self.assertEqual(result['searched'], 2)
        self.assertFalse(scan.pending)
        self.assertEqual(scan.evidence('k', item['path'])['issues'], ['excluded', 'link'])

    def test_concurrent_review_keeps_neighboring_hits_when_one_file_is_unreadable(self):
        from panxu import references
        item = self.reference_project('locked', 6)
        real_open = open

        def selective(path, *a, **kw):
            if path.endswith('ref-2.js'):
                raise PermissionError
            return real_open(path, *a, **kw)

        scan = references.ReferenceScan({'k': [item]})
        with patch('panxu.references.open', selective):
            result = scan.advance(follow_up=True, concurrent_reads=True)
        self.assertFalse(result['complete'])
        self.assertFalse(scan.pending)
        evidence = scan.evidence('k', item['path'])
        self.assertEqual((result['searched'], result['bytes'], evidence['count']), (5, 45, 5))
        self.assertEqual(evidence['issues'], ['denied'])
        self.assertNotIn('ref-2.js', evidence['found'])

    def test_reference_scope_distinguishes_ignored_dependencies_from_exclusions(self):
        f = self.reference_project('bundle', 2)
        self.make('bundle/node_modules/demo/package.json', 100)
        out = duplicates.check_references([{'files': [f]}], skip=lambda p: 'node_modules' in p)
        self.assertTrue(out['complete'])
        self.assertEqual(out['searched'], 2)

    def test_reference_cancellation_stops_before_reading_the_next_source(self):
        project = self.reference_project('cancel', 8)
        stop = threading.Event()
        decode = duplicates._decode_source

        def cancel_on_read(raw):
            stop.set()
            return decode(raw)

        with patch('panxu.duplicates._decode_source', side_effect=cancel_on_read) as reads, \
                self.assertRaises(fsops.Cancelled):
            duplicates.check_references([{'files': [project]}], cancel=stop)
        self.assertEqual(reads.call_count, 1)
        self.assertNotIn('refs', project)

    def test_reference_report_skips_profile_hives_and_does_not_claim_missing_sources(self):
        project = self.reference_project('coverage', 1)
        self.make('coverage/NTUSER.INI', 45)
        self.make('coverage/generated.json', duplicates.REF_MAX_FILE + 1)
        copy = self.make('loose/extra.bin', 8)
        result = duplicates.find_duplicates([project['place_root'], os.path.dirname(copy)], min_size=1)
        self.assertEqual(result['stats']['groups'], 1)
        self.assertEqual(result['stats']['reference_locations'], 0)
        self.make('coverage/package.json', 3)
        result = duplicates.find_duplicates([project['place_root'], os.path.dirname(copy)], min_size=1,
                                            container_roots=[self.tmp])
        self.assertEqual(result['stats']['reference_locations'], 1)
        self.assertEqual(result['stats']['reference_completed'], 0)
        self.assertEqual(result['stats']['reference_files'], 2)
        self.assertFalse(result['stats']['references_complete'])
        f = next(f for g in result['groups'] for f in g['files'] if f.get('refs'))
        self.assertEqual(f['refs']['issues'], ['large'])
        self.assertEqual(result['stats']['reference_skipped'], 1)
        self.assertEqual(result['stats']['reference_cut_short'], 0)
        self.assertTrue(f['ref_key'])

    def test_within_drive_mode_skips_cross_disk_only_candidates_before_hashing(self):
        a = self.make('C/Docs/a.bin', 200000)
        b = self.make('D/Photos/b.bin', 200000)
        drives = [os.path.join(self.tmp, d) for d in ('C', 'D')]
        cross = duplicates.find_duplicates(drives, min_size=1, drive_roots=drives)
        self.assertEqual(len(cross['groups']), 1)
        with patch('panxu.duplicates._hash_partial', side_effect=AssertionError('unnecessary disk read')):
            local = duplicates.find_duplicates(drives, min_size=1, cross_drives=False, drive_roots=drives)
        self.assertEqual(local['groups'], [])
        self.assertEqual(local['stats']['hashed_bytes'], 0)
        self.make('C/Other/c.bin', 200000)
        # Two selected folders on C: still compare together, regardless of traversal roots.
        roots = [os.path.dirname(a), os.path.join(self.tmp, 'C/Other'), os.path.dirname(b)]
        local = duplicates.find_duplicates(roots, min_size=1, cross_drives=False, drive_roots=drives)
        self.assertEqual(len(local['groups']), 1)
        self.assertTrue(all(paths.is_within(f['path'], drives[0]) for f in local['groups'][0]['files']))

    def test_time_limit_keeps_completed_groups_before_visiting_more_candidates(self):
        for name, size in [('a', 200000), ('b', 200000), ('c', 190000), ('d', 190000)]:
            self.make('batches/' + name, size)
        clock = [0]
        partial = duplicates._hash_partial

        def slow_next_batch(path, size):
            if size == 190000:
                clock[0] = 100
            return partial(path, size)

        with patch('panxu.duplicates.time.monotonic', side_effect=lambda: clock[0]), \
                patch('panxu.duplicates._hash_partial', side_effect=slow_next_batch):
            result = duplicates.find_duplicates([os.path.join(self.tmp, 'batches')], min_size=1, max_hash_seconds=10)
        self.assertTrue(result['stats']['timed_out'])
        self.assertEqual([g['size'] for g in result['groups']], [200000])

    def test_time_limit_never_returns_a_partially_verified_duplicate(self):
        self.make('limited/a.bin', 200000)
        self.make('limited/b.bin', 200000)
        result = duplicates.find_duplicates([os.path.join(self.tmp, 'limited')], min_size=1, max_hash_seconds=0)
        self.assertTrue(result['stats']['timed_out'])
        self.assertTrue(result['stats']['truncated'])
        self.assertEqual(result['groups'], [])

    def test_incomplete_reference_search_never_claims_a_copy_is_unused(self):
        code = self.make('project/main.js', 20)
        duplicate = self.make('project/asset.bin', 10)
        f = {'path': duplicate, 'place': 'project', 'place_root': os.path.dirname(code)}
        stats = duplicates.check_references([{'files': [f]}], max_bytes=1)
        self.assertFalse(stats['complete'])
        self.assertFalse(f['refs']['complete'])
        self.assertEqual(f['refs']['issues'], ['budget'])
        self.assertEqual(duplicates.removal_score(f)[0], 30)
        with open(code, 'w', encoding='utf-8') as out:
            out.write('load("asset.bin")')
        stats = duplicates.check_references([{'files': [f]}], skip=lambda p: p == code)
        self.assertFalse(stats['complete'])
        self.assertFalse(f['refs']['complete'])
        self.assertEqual(f['refs']['issues'], ['excluded'])

    def test_cross_disk_duplicates_and_overlapping_roots(self):
        a = self.make('C/Data/first.txt', 200)
        b = self.make('D/Archive/second.txt', 200)
        roots = [os.path.dirname(a), os.path.join(self.tmp, 'C'), os.path.join(self.tmp, 'D')]
        result = duplicates.find_duplicates(roots, min_size=1)
        self.assertEqual(result['stats']['files'], 2)
        self.assertEqual({f['path'] for f in result['groups'][0]['files']}, {a, b})

    def test_file_skip_applies_to_system_files_at_drive_root(self):
        a = self.make('C/pagefile.sys', 200)
        b = self.make('C/Data/copy.bin', 200)
        result = duplicates.find_duplicates([os.path.join(self.tmp, 'C')], min_size=1, skip=lambda p: p == a)
        self.assertEqual(result['groups'], [])
        self.assertEqual(result['stats']['files'], 1)

    def test_limits_are_explicit_and_never_report_partial_hash_as_duplicate(self):
        for n in ('one', 'two', 'three'):
            self.make('disk/' + n, 140000)
        root = os.path.join(self.tmp, 'disk')
        result = duplicates.find_duplicates([root], min_size=1, max_files=2)
        self.assertTrue(result['stats']['truncated'])
        self.assertEqual(result['stats']['files'], 2)
        result = duplicates.find_duplicates([root], min_size=1, max_hash_bytes=400000)
        self.assertTrue(result['stats']['truncated'])
        self.assertGreater(result['stats']['deferred_files'], 0)
        self.assertEqual(result['groups'], [])

    def test_bounded_search_prioritises_personal_files_without_splitting_mixed_groups(self):
        for name in ('player', 'editor'):
            self.make(f'pool/{name}/runtime.dll', 700000)
        self.make('pool/player/asset.bin', 200000)
        self.make('pool/download/asset-copy.bin', 200000)
        self.make('pool/upload/a.jpg', 90000)
        self.make('pool/upload/b.jpg', 90000)
        root = os.path.join(self.tmp, 'pool')
        result = duplicates.find_duplicates([root], min_size=1, max_hash_bytes=1700000)
        self.assertEqual([g['size'] for g in result['groups']], [200000, 90000])
        self.assertEqual({f.get('place') for f in result['groups'][0]['files']}, {'program', None})
        self.assertEqual(result['stats']['deferred_files'], 2)
        self.assertLessEqual(result['stats']['hashed_bytes'], 1700000)
        self.assertEqual(result['stats']['candidates'], 6)
        self.assertEqual(result['stats']['sampled_files'], 4)
        complete = duplicates.find_duplicates([root], min_size=1)
        self.assertEqual([g['size'] for g in complete['groups']], [700000, 200000, 90000])

    def test_impossible_pair_leaves_read_allowance_for_smaller_full_match(self):
        for name in ('a', 'b'):
            self.make('pool/' + name, 8 * 1024 ** 2)
            self.make('pool/' + name + '.jpg', 65000)
        with patch('panxu.duplicates._hash_partial', wraps=duplicates._hash_partial) as sampled:
            result = duplicates.find_duplicates([os.path.join(self.tmp, 'pool')], min_size=1, max_hash_bytes=180000)
        self.assertEqual([g['size'] for g in result['groups']], [65000])
        self.assertEqual(sampled.call_count, 2)
        self.assertEqual(result['stats']['hashed_bytes'], 130000)
        self.assertEqual(result['stats']['deferred_files'], 2)

    def test_deferred_pairs_keep_both_folders_without_claiming_a_match_or_reading_content(self):
        root = os.path.join(self.tmp, 'pool')
        for n in range(3):
            self.make(f'pool/a/source{n}.mov', 250 + n)
            self.make(f'pool/b/copy{n}.mov', 250 + n)
        self.make('pool/skip/c.bin', 888)
        self.make('pool/skip/d.bin', 888)
        with patch('panxu.duplicates._hash_partial', side_effect=AssertionError('no extra reads')):
            result = duplicates.find_duplicates([root], min_size=1, max_hash_bytes=0,
                                                skip=lambda p: os.path.basename(p) == 'skip')
        self.assertEqual(result['groups'], [])
        self.assertEqual(result['stats']['deferred_files'], 6)
        self.assertEqual(result['stats']['wasted'], 0)
        expected = [os.path.join(root, folder) for folder in ('a', 'b')]
        self.assertEqual(result['stats']['deferred_scopes'], [{'files': 6, 'roots': expected}])
        follow = duplicates.find_duplicates(expected, min_size=1)
        self.assertEqual(len(follow['groups']), 3)
        self.assertFalse(follow['stats']['deferred_scopes'])

    def test_deferred_hints_are_limited_and_keep_project_context(self):
        root = os.path.join(self.tmp, 'pool')
        self.make('pool/code/Cargo.toml', 11)
        for i in range(4):
            self.make(f'pool/code/target/debug/output{i}.png', 321)
        for i in range(5):
            for name in ('a', 'b'):
                self.make(f'pool/loose/{i}/{name}.png', 400 + i)
        for name in ('a', 'b'):
            self.make(f'pool/{name}.png', 800)
        stats = duplicates.find_duplicates([root], min_size=100, container_roots=[root], max_hash_bytes=0)['stats']
        self.assertEqual(len(stats['deferred_scopes']), 3)
        self.assertEqual(stats['deferred_scopes'][0], {'files': 4, 'roots': [os.path.join(root, 'code')]})
        self.assertTrue(all(root not in s['roots'] for s in stats['deferred_scopes']))
        self.assertEqual(stats['deferred_files'], 16)

    def test_inaccessible_duplicates_have_distinct_coverage_and_no_match(self):
        for name in ('a', 'b'):
            self.make('pool/' + name, 140000)
        with patch('panxu.duplicates._hash_full', return_value=None):
            result = duplicates.find_duplicates([os.path.join(self.tmp, 'pool')], min_size=1)
        self.assertEqual(result['stats']['read_errors'], 2)
        self.assertEqual(result['stats']['read_issue_counts'], {'full:unreadable': 2})
        self.assertEqual(len(result['read_examples']), 2)
        self.assertNotIn('read_examples', result['stats'])
        self.assertFalse(result['stats']['truncated'])
        self.assertFalse(result['groups'])

    def test_listing_and_changed_metadata_are_separate_from_comparison_failures(self):
        root = os.path.join(self.tmp, 'pool')
        for name in ('a', 'b', 'c'):
            self.make('pool/' + name, 10)
        walk = fsops.walk_files

        def mixed(folder, cancel, on_error, skip_tree):
            on_error(os.path.join(folder, 'locked'), PermissionError('no'))
            on_error(os.path.join(folder, 'ignored'), FileNotFoundError('gone'))
            yield from walk(folder, cancel, skip_tree=skip_tree)
            os.utime(os.path.join(folder, 'c'), (101000, 101000))

        queue = duplicates.DuplicateBacklog(frozenset())
        with patch('panxu.duplicates.fsops.walk_files', side_effect=mixed):
            initial = duplicates.find_duplicates([root], min_size=1, skip=lambda p: p.endswith('ignored'),
                                                 backlog=queue, max_hash_bytes=0)
        self.assertEqual(initial['stats']['read_issue_counts'], {'directory:denied': 1, 'identity:mtime': 1})
        self.assertEqual(initial['stats']['candidate_errors'], 0)
        self.assertEqual(initial['stats']['deferred_files'], 2)
        os.remove(os.path.join(root, 'a'))
        final, _ = duplicates.continue_duplicates(initial, queue)
        self.assertEqual(final['stats']['read_errors'], 3)
        self.assertEqual(final['stats']['candidate_errors'], 1)
        self.assertEqual(final['stats']['read_issue_counts']['sample:missing'], 1)
        self.assertEqual(len(final['read_examples']), 3)
        self.assertEqual(len(initial['read_examples']), 2)
        self.assertNotIn('sample:missing', initial['stats']['read_issue_counts'])
        self.assertFalse(final['groups'])

    def test_error_examples_are_bounded_and_only_in_local_result(self):
        def denied(root, cancel, on_error, skip_tree):
            for n in range(64):
                on_error(os.path.join(root, str(n)), PermissionError('sensitive message'))
            return iter(())

        with patch('panxu.duplicates.fsops.walk_files', side_effect=denied):
            result = duplicates.find_duplicates([self.tmp])
        self.assertEqual(result['stats']['read_issue_counts'], {'directory:denied': 64})
        self.assertEqual(len(result['read_examples']), 30)
        self.assertNotIn('sensitive message', repr(result))

    def test_subsecond_changes_invalidate_a_duplicate(self):
        a = self.make('a', 10)
        before = os.stat(a).st_mtime
        os.utime(a, (before + 0.5, before + 0.5))
        self.assertFalse(duplicates.verify_unchanged(a, 10, before))


class ScoringTest(TempDirTest):
    def test_content_dat_exception_is_for_a_confirmed_old_idea_cache_only(self):
        env = self.posix_env()
        policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp])
        cases = ['JetBrains/IntelliJIdea2021.1/caches', 'JetBrains/IntelliJIdea2021.1/LocalHistory',
                 'JetBrains/IntelliJIdea2020.3/caches', 'Unrelated/IntelliJIdea2021.1/caches']
        for case in cases:
            self.make(f'Users/alice/AppData/Local/{case}/content.dat', age_days=700)
        self.make(f'Users/alice/AppData/Local/{cases[2]}/prefs.json', age_days=700)
        tree = SpaceScan(env['LOCALAPPDATA']).run()
        builder = checkup.PlanBuilder(policy, threshold=0)
        for i, case in enumerate(cases):
            path = os.path.normpath(os.path.join(env['LOCALAPPDATA'], case))
            node = tree.find(path)
            self.assertTrue(builder._folder_guards(path, node, None, []))
            reason = builder._folder_guards(path, node, None, [], old_version=True)
            self.assertEqual(reason is None, i == 0, case)

    def test_ai_folder_auto_selection_needs_cache_layout_and_only_known_files(self):
        env = self.posix_env()
        root = env['LOCALAPPDATA']
        policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp])
        cases = {
            'Graphics': ['Cache/shader.cache', 'GPUCache/v1/a.tmp'],
            'Unity': ['cache/packages/packages.unity.com/com.unity.render/pkg.tgz'],
            'Mystery': ['a.tmp'],
            'Mixed': ['Cache/a.tmp', 'work.tmp'],
            'Other': ['Cache/a.tmp', 'workspace/data.tmp'],
            'Profiles': ['Cache/a.tmp'],
            'OldCache': ['nested/one/two/three/four/five/notes.docx', 'a.tmp'],
            'ArchiveCache': ['backup.tgz'],
            'AppCache': ['user.sqlite', 'log.log'],
            'LicenseCache': ['config.json', 'license.dat'],
            'IndexCache': ['content.dat'],
            'DraftCache': ['unrecognised'],
        }
        for base, names in cases.items():
            for name in names:
                self.make(f'Users/alice/AppData/Local/{base}/{name}', age_days=400)
        scan = SpaceScan(root).run()
        rows = [{'path': scan.path_of(n), 'size': n.size, 'node_id': n.id, 'files': n.files,
                 'source': 'cache', 'verdict': 'clean', 'confidence': 1} for n in scan.root.children]
        builder = checkup.PlanBuilder(policy, threshold=0)
        builder.add_ai_dirs(rows, env, scan=scan)
        result = {os.path.basename(i['paths'][0]): i for i in builder.items}
        self.assertEqual(set(result), set(cases))
        self.assertEqual({name for name, i in result.items() if i['selected']}, {'Graphics', 'Unity'})
        checkup.assess_ai_dirs(rows, policy, env, scan=scan, threshold=0)
        for row in rows:
            item = result[os.path.basename(row['path'])]
            self.assertEqual(row['selected'], item['selected'])
            if not item['selected']:
                self.assertFalse(item['eligible'])
                self.assertIn('没有自动勾选', item['basis'][-1])
                self.assertLessEqual(item['score'], 30)

    def test_ai_folder_suggestion_must_belong_to_current_scan(self):
        env = self.posix_env()
        policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp])
        self.make('Users/alice/AppData/Local/OneCache/a.tmp', age_days=90)
        self.make('Users/alice/AppData/Local/OtherCache/b.docx', age_days=90)
        scan = SpaceScan(env['LOCALAPPDATA']).run()
        for index in (None, -1, scan.find(os.path.join(env['LOCALAPPDATA'], 'OneCache')).id):
            builder = checkup.PlanBuilder(policy, threshold=0)
            builder.add_ai_dirs([{'path': os.path.join(env['LOCALAPPDATA'], 'OtherCache'), 'size': 10,
                                  'node_id': index, 'mtime': time.time() - 90 * 86400,
                                  'source': 'ai', 'verdict': 'clean', 'confidence': 1}], env, scan=scan)
            self.assertFalse(builder.items[0]['eligible'])
            self.assertFalse(builder.items[0]['selected'])

    def test_recorded_uninstall_does_not_autoselect_an_install_folder_named_cache(self):
        env = self.posix_env()
        env['ProgramFiles'] = os.path.join(self.tmp, 'Program Files')
        folder = os.path.join(env['ProgramFiles'], 'cache')
        os.makedirs(folder)
        node = Node('cache', None)
        node.size = node.logical_size = 10 * 1024 ** 2
        node.files = 1
        node.mtime = node.changed = time.time() - 500 * 86400
        scan = type('Scan', (), {'path_of': lambda *a: folder, 'find': lambda *a: node})()
        apps = type('Apps', (), {
            'removed_apps': lambda *a: [{'id': 'gone', 'name': 'Old App'}],
            'leftovers': lambda *a, **k: [{'path': folder, 'where': '安装文件夹', 'caution': None}],
        })()
        policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp])
        builder = checkup.PlanBuilder(policy, threshold=0)
        builder.add_removed_apps(apps, scan)
        self.assertTrue(builder.items)
        self.assertFalse(builder.items[0]['eligible'])
        self.assertFalse(builder.items[0]['selected'])

    def test_missing_install_registration_alone_never_autoselects_old_app_data(self):
        env = self.posix_env()
        folder = os.path.join(env['LOCALAPPDATA'], 'PortableEditor')
        os.makedirs(folder)
        node = Node('PortableEditor', None)
        node.size = node.logical_size = 600 * 1024 ** 2
        node.files = 1
        node.mtime = node.changed = time.time() - 500 * 86400
        analyst = type('Analyst', (), {'frontier': lambda *a, **k: [node], 'installed_app': lambda *a: ''})()
        scan = type('Scan', (), {'path_of': lambda *a: folder})()
        policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp])
        builder = checkup.PlanBuilder(policy, threshold=0)
        builder.add_heuristics(scan, analyst, env, set())
        self.assertTrue(builder.items)
        self.assertFalse(builder.items[0]['eligible'])
        self.assertFalse(builder.items[0]['selected'])

        # An excluded subtree or its parent is not a residue candidate, even when old and unregistered.
        for excluded in (folder, os.path.join(folder, 'keep')):
            protected = paths.ProtectionPolicy(env, excluded=[excluded], allowed_roots=[self.tmp])
            builder = checkup.PlanBuilder(protected, threshold=0)
            builder.add_heuristics(scan, analyst, env, set())
            self.assertEqual(builder.items, [])
            builder.add_ai_dirs([{'path': folder, 'size': node.size, 'source': 'ai',
                                  'verdict': 'clean', 'confidence': 1}], env)
            self.assertEqual(builder.items, [])
            suggestions = [{'path': folder, 'size': node.size, 'source': 'ai', 'verdict': 'clean', 'confidence': 1}]
            checkup.assess_ai_dirs(suggestions, protected, env)
            self.assertEqual(suggestions[0]['score'], 0)
            self.assertFalse(suggestions[0]['selected'])
            self.assertIn('保护规则', suggestions[0]['basis'][-1])

    def test_rule_cost_activity_and_irreversible_actions(self):
        def score(rule, **kw):
            return checkup.rule_assessment({'id': rule, 'size': 100, **kw})
        self.assertGreater(score('user_temp')['score'], score('shader_cache')['score'])
        self.assertGreater(score('chrome', stale_bytes=90)['score'], score('chrome', recent_bytes=90)['score'])
        self.assertEqual(score('chrome', size=1000000)['score'], score('chrome')['score'])
        self.assertFalse(score('maven')['eligible'])
        self.assertLess(score('maven')['score'], 50)
        self.assertFalse(score('recycle_bin')['eligible'])

    def test_high_ai_confidence_does_not_override_incomplete_or_valuable_contents(self):
        env = self.posix_env()
        with patch('panxu.winapi.known_folder', return_value=''):
            policy = paths.ProtectionPolicy(env, allowed_roots=[self.tmp])
        for flag in (FLAG_CLOUD, FLAG_DENIED, FLAG_LINKS, FLAG_EXCLUDED):
            node = Node('oldcache', None)
            node.flags = flag
            node.mtime = time.time() - 400 * 86400
            builder = checkup.PlanBuilder(policy, threshold=0)
            suggestion = {'path': os.path.join(env['LOCALAPPDATA'], 'oldcache'), 'size': 100,
                          'source': 'ai', 'verdict': 'clean', 'confidence': 1, 'node_id': 0}
            scan = type('Scan', (), {'complete': True, 'node': lambda _, n: node,
                                     'path_of': lambda *_: suggestion['path']})()
            builder.add_ai_dirs([suggestion], env, scan=scan)
            self.assertFalse(builder.items[0]['selected'])
            self.assertLessEqual(builder.items[0]['score'], 30)

    def test_cache_word_does_not_mean_catalog_or_dialog(self):
        for name in ('catalog', 'dialog', 'templates', 'savelogic'):
            self.assertFalse(checkup.cache_like(name), name)
        for name in ('GPUCache', 'Code Cache', 'logs', '.cache', 'temp'):
            self.assertTrue(checkup.cache_like(name), name)

    def test_new_installer_and_resumable_download_score_lower(self):
        self.assertLess(insights.file_score('installer_installed', {'installed_version_comparison': 'newer'}), 50)
        self.assertLess(insights.file_score('installer_installed', {'age_days': 1}), 60)
        self.assertLess(insights.file_score('incomplete_download', {'age_days': 4}),
                        insights.file_score('incomplete_download', {'age_days': 60}))
        self.assertLess(insights.KIND_SCORE['empty_folders'], 50)

    def test_names_only_cannot_promote_archives_or_old_personal_files(self):
        for kind in ('stale_large', 'old_downloads', 'archive_extracted', 'name_versions'):
            question = insights.content_question(kind, {'remove': False})
            self.assertTrue(question)
            self.assertEqual(insights.with_ai(30, {'verdict': 'delete'}, bool(question)), 30)


class ZipEvidenceTest(TempDirTest):
    def archive(self, names):
        archive = os.path.join(self.tmp, 'pack.zip')
        with zipfile.ZipFile(archive, 'w') as z:
            for name, data in names.items():
                z.writestr(name, data)
        folder = os.path.join(self.tmp, 'pack')
        os.makedirs(folder, exist_ok=True)
        return archive, folder

    def test_same_size_different_content_is_not_verified(self):
        archive, folder = self.archive({'a.txt': b'abc'})
        self.make('pack/a.txt', 3)
        self.assertFalse(insights._verify_zip(archive, folder)[0])
        with open(os.path.join(folder, 'a.txt'), 'wb') as f:
            f.write(b'abc')
        self.assertTrue(insights._verify_zip(archive, folder)[0])

    def test_ninety_percent_extracted_is_not_complete(self):
        archive, folder = self.archive({f'{i}.txt': b'x' for i in range(10)})
        for i in range(9):
            self.make(f'pack/{i}.txt', 1)
        self.assertFalse(insights._verify_zip(archive, folder)[0])

    def test_path_traversal_and_large_entry_sets_are_never_verified(self):
        archive, folder = self.archive({'../outside': b'x'})
        self.make('outside', 1)
        self.assertFalse(insights._verify_zip(archive, folder)[0])
        archive, folder = self.archive({f'{i}': b'' for i in range(5001)})
        self.assertIsNone(insights._verify_zip(archive, folder)[0])


class JunkScopeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.env = self.posix_env()
        self.folders = patch('panxu.winapi.known_folder', return_value='')
        self.folders.start()
        self.addCleanup(self.folders.stop)

    def test_exclusions_apply_when_scanning_and_are_rechecked_before_deletion(self):
        a = self.make('Users/alice/AppData/Local/Temp/old/a', 10, 3)
        b = self.make('Users/alice/AppData/Local/Temp/private/b', 20, 3)
        excluded = [os.path.dirname(b)]
        engine = junk.JunkEngine(self.env, admin=False, processes=set(), excluded=lambda: excluded)
        self.assertEqual(engine.scan(['user_temp'])[0]['size'], 10)
        excluded.append(a)  # setting changed after the scan
        self.assertEqual(engine.clean(['user_temp'])['freed'], 0)
        self.assertTrue(os.path.exists(a) and os.path.exists(b))

    def test_new_rules_only_clean_render_caches_and_obey_process_guard(self):
        a = self.make('Users/alice/AppData/Roaming/obsidian/Cache/data', 10, 30)
        b = self.make('Users/alice/AppData/Roaming/obsidian/IndexedDB/notes', 20)
        c = self.make('Users/alice/AppData/Roaming/obsidian/obsidian.json', 30)
        busy = junk.JunkEngine(self.env, admin=False, processes={'obsidian.exe'})
        self.assertEqual(busy.scan(['obsidian'])[0]['size'], 10)
        self.assertTrue(busy.clean(['obsidian'])['rules'][0]['skipped'])
        engine = junk.JunkEngine(self.env, admin=False, processes=set())
        self.assertEqual(engine.clean(['obsidian'])['freed'], 10)
        self.assertFalse(os.path.exists(a))
        self.assertTrue(os.path.exists(b) and os.path.exists(c))

    def test_excluded_component_store_never_offers_or_runs_a_command(self):
        keep = self.make('Windows/WinSxS/private/data', 10)
        engine = junk.JunkEngine(self.env, admin=True, processes=set(), excluded=[os.path.dirname(keep)])
        row = engine.scan(['component_store'])[0]
        self.assertTrue(row['scope_blocked'])
        self.assertFalse(row['available'])
        with patch.object(engine, '_run_command') as run:
            self.assertTrue(engine.clean(['component_store'])['rules'][0]['skipped'])
            run.assert_not_called()

    def test_rule_counts_old_and_recent_allocated_bytes(self):
        base = 'Users/alice/AppData/Local/pip/cache/http-v2/a/b/c/d/e/abcde'
        self.make(base + '0' * 51, 80, 100)
        self.make(base + '1' * 51, 20, 2)
        row = junk.JunkEngine(self.env, admin=False, processes=set()).scan(['pip'])[0]
        self.assertEqual((row['size'], row['stale_bytes'], row['recent_bytes']), (100, 80, 20))


if __name__ == '__main__':
    unittest.main()
