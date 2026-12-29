"""Only the unchanged, actually reviewed versions of rebuildable files may be removed."""
import json
import os
import time
from unittest.mock import patch

from helpers import TempDirTest, age
from panxu import file_review, handoff, junk, sandbox, winapi
from panxu.api import Backend


class FileScopeTest(TempDirTest):
    cache = 'Users/alice/AppData/Local/Microsoft/Terminal Server Client/Cache/'
    temp = 'Users/alice/AppData/Local/Temp/'

    def engine(self):
        return junk.JunkEngine(self.posix_env(), admin=False, processes=set())

    def test_new_and_rewritten_files_and_unreviewed_empty_directories_survive(self):
        allowed = self.make(self.cache + 'unchanged.bmc', 14)
        rewritten = self.make(self.cache + 'updated.bmc', 16)
        review = self.engine().scan(['rdp_cache'])[0]
        self.assertEqual((review['size'], review['count']), (30, 2))
        added = self.make(self.cache + 'after-scan.bmc', 1024, 90)
        with open(rewritten, 'ab') as f:
            f.write(b'x' * 512)
        empty = os.path.join(os.path.dirname(added), 'after-scan')
        os.mkdir(empty)
        result = self.engine().clean(['rdp_cache'], reviews={'rdp_cache': review['review']})
        self.assertEqual(result['freed'], 14)
        self.assertFalse(os.path.exists(allowed))
        self.assertTrue(all(os.path.exists(p) for p in (added, rewritten, empty)))
        row = result['rules'][0]
        self.assertEqual((row['outside_review'], row['failed']), (2, 0))
        self.assertIn('保留', row['partial_reason'])

    def test_same_size_and_time_replacement_is_a_different_review(self):
        file = self.make(self.cache + 'file.bmc', 4096)
        when = time.time() - 432000
        winapi.set_file_times(file, created=when, modified=when, accessed=when)
        eng = self.engine()
        before = eng.scan(['rdp_cache'])[0]
        replacement = self.make('other/different.bmc', 4096)
        winapi.set_file_times(replacement, created=when, modified=when, accessed=when)
        os.replace(replacement, file)
        winapi.set_file_times(file, created=when, modified=when, accessed=when)
        newer = eng.scan(['rdp_cache'])[0]
        self.assertEqual((before['size'], before['count']), (newer['size'], newer['count']))
        self.assertNotEqual(before['review'], newer['review'])
        result = eng.clean(['rdp_cache'], reviews={'rdp_cache': before['review']})
        self.assertEqual(result['freed'], 0)
        self.assertTrue(os.path.isfile(file))

    def test_just_aged_in_temp_file_is_not_added_to_the_old_selection(self):
        still = self.make(self.temp + 'old.tmp', 51, 4)
        too_young = self.make(self.temp + 'new.tmp', 65, 0)
        eng = self.engine()
        self.assertEqual(eng.scan(['user_temp'])[0]['size'], 51)
        age(too_young, 4)
        self.assertEqual(eng.clean(['user_temp'])['freed'], 51)
        self.assertFalse(os.path.exists(still))
        self.assertTrue(os.path.isfile(too_young))

    def test_new_file_during_busy_check_is_checked_again_at_removal(self):
        target = self.make(self.temp + 'original.tmp', 45, 5)
        replacement = self.make('other/fresh.tmp', 99, 5)
        eng = self.engine()
        eng.scan(['user_temp'])

        def last_moment(_):
            os.replace(replacement, target)
            return True

        with patch.object(winapi, 'can_open_exclusive', side_effect=last_moment):
            result = eng.clean(['user_temp'])
        self.assertEqual(result['freed'], 0)
        self.assertEqual(os.path.getsize(target), 99)

    def test_scope_handoff_rejects_incomplete_or_modified_index(self):
        self.make(self.cache + 'before.bmc', 48)
        results = {'junk_rows': self.engine().scan(['rdp_cache'])}
        payload = file_review.export_inventories(results)
        self.assertEqual(len(payload), 1)
        plain = json.loads(json.dumps(results))
        for bad in ({}, {next(iter(payload)): 'QUJD'}, {next(iter(payload)): 'A' * 64}):
            with self.assertRaises(ValueError):
                file_review.restore_inventories(plain, bad)
        file_review.restore_inventories(plain, payload)
        self.assertEqual(plain, results)

    def test_a_saturated_rule_is_not_partially_processed(self):
        files = [self.make(self.cache + name, 24) for name in ('a.bmc', 'b.bmc')]
        with patch.object(file_review, 'MAX_FILES', 1):
            eng = self.engine()
            row = eng.scan(['rdp_cache'])[0]
            self.assertTrue(row['scope_blocked'])
            self.assertFalse(row['available'])
            self.assertTrue(eng.clean(['rdp_cache'])['rules'][0].get('rescan'))
            self.assertTrue(all(os.path.isfile(f) for f in files))

    def test_one_use_handoff_only_carries_the_original_reviewed_set_once(self):
        sim = sandbox.Sandbox(os.path.join(self.tmp, 'practice'))
        self.addCleanup(sandbox.deactivate)
        b = Backend(os.path.join(self.tmp, 'profile'), sandbox=sim)
        self.addCleanup(b.jobs.stop)
        b.junk_rows = b.junk.scan(['rdp_cache'])
        row = b.junk_rows[0]
        self.assertGreater(row['size'], 0)
        b.plan = {'items': [{'id': 'rule:rdp_cache', 'kind': 'rule', 'review': row['review']}]}
        self.assertEqual(len(file_review.export_inventories({'plan': b.plan, 'junk_rows': b.junk_rows})), 1)
        ticket = handoff.save(b)
        directory = row['locations'][0]
        self.assertTrue(os.path.commonpath([directory, self.tmp]) == self.tmp)
        later = os.path.join(directory, 'unexpected.bin')
        with open(later, 'xb') as f:
            f.write(b'new')
        replacement = Backend(b.data_dir, sandbox=sim)
        self.addCleanup(replacement.jobs.stop)
        handoff.consume(replacement, ticket)
        restored = replacement.junk_rows[0]['review']
        self.assertIs(restored.packed, replacement.plan['items'][0]['review'].packed)
        done = replacement.junk.clean(['rdp_cache'], reviews={'rdp_cache': restored})
        self.assertEqual(done['freed'], row['size'])
        self.assertEqual(done['rules'][0]['outside_review'], 1)
        self.assertTrue(os.path.isfile(later))
        self.assertFalse(os.path.lexists(handoff._file(replacement.data_dir, ticket)))

    def test_review_does_not_send_one_token_per_filename_to_webview(self):
        for i in range(100):
            self.make(self.cache + 'private-%d.bmc' % i, 8)
        eng = self.engine()
        snap = eng.scan(['rdp_cache'])[0]
        again = eng.scan(['rdp_cache'])[0]
        self.assertEqual(again['review'], snap['review'])
        wire = json.dumps(snap['review'])
        self.assertNotIn('private-', wire)
        self.assertLess(len(wire), 512)
        untrusted = json.loads(wire)
        row = eng.clean(['rdp_cache'], reviews={'rdp_cache': untrusted})['rules'][0]
        self.assertTrue(row.get('rescan'))
        self.assertEqual(row['files'], 0)
