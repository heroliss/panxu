"""Space comparisons use only isolated fixtures. Never query a host drive in the bridge tests."""
import json
import os
import random
import threading
import time
import unittest
import zlib
from unittest.mock import patch

from helpers import TempDirTest
from test_api import wait

from panxu import fsops, space_history as history, winapi
from panxu.api import Backend, Bridge
from panxu.scanner import FLAG_CLOUD, FLAG_DENIED, FLAG_EXCLUDED, FLAG_LINKS, SpaceScan
from panxu.settings import Settings


def volume(_):
    return 'test-volume', 1500, True


def protect(plain):
    return plain[::-1], 'dpapi'


def unprotect(blob, scheme):
    if scheme != 'dpapi':
        raise ValueError
    return blob[::-1]


def make_frame(sizes, *, at=1, gap=0, omitted=0, free=1000):
    total = sum(sizes.values())
    rows = [[-1, '', total, len(sizes), gap, gap, omitted]]
    for name, size in sizes.items():
        if name:
            rows.append([0, name, size, 1, 0, 0, 0])
    return {'at': at, 'scope': 'a' * 64, 'location': 'b' * 64, 'id': f'{at:032x}', 'free': free, 'rows': rows}


def live(frame):
    return history.Current(frame, os.path.abspath('fixtures'), tuple(range(len(frame['rows']))), True)


class ComparisonTest(unittest.TestCase):
    def check_balance(self, result):
        gap = result['unknown']
        self.assertEqual(result['delta'], result['increase'] - result['decrease'] + gap['after'] - gap['before'])

    def test_reordered_top_list_does_not_invent_absence_or_a_new_folder(self):
        old = make_frame({'one': 250, 'shared': 240, '': 210}, omitted=10)
        current = make_frame({'two': 250, 'shared': 240, '': 210}, omitted=7, at=2)
        same = history.compare(old, live(current))
        self.assertEqual((same['items'], same['delta']), ([], 0))
        current['rows'][0][2] += 9
        result = history.compare(old, live(current))
        self.check_balance(result)
        self.assertEqual([(r['kind'], r['delta']) for r in result['items']], [('rest', 9)])
        self.assertTrue(result['previous']['limited'])

    def test_denied_cloud_excluded_and_link_gaps_preserve_independent_sibling(self):
        for gap in (FLAG_DENIED, FLAG_CLOUD, FLAG_EXCLUDED, FLAG_LINKS):
            before = make_frame({'public': 120, 'private': 880})
            current = make_frame({'public': 140}, gap=gap, at=2)
            for left, right in ((before, current), ({**current, 'at': 1}, {**before, 'at': 2})):
                result = history.compare(left, live(right))
                self.check_balance(result)
                self.assertEqual(len(result['items']), 1)
                self.assertEqual(result['items'][0]['kind'], 'own')
                self.assertTrue(result['items'][0]['path'].endswith('public'))
                self.assertEqual(result['unknown']['areas'], 1)
                self.assertEqual(abs(result['unknown']['after'] - result['unknown']['before']), 880)

    def test_partial_child_does_not_hide_a_clean_parent_or_claim_child_savings(self):
        old = make_frame({'known': 200, '': 11})
        current = make_frame({'known': 0, '': 10}, gap=FLAG_DENIED, at=2)
        current['rows'][0][5] = 0
        current['rows'][1][4:6] = [FLAG_DENIED] * 2
        result = history.compare(old, live(current))
        self.check_balance(result)
        self.assertEqual((result['unknown']['before'], result['decrease']), (200, 1))
        self.assertEqual(result['items'][0]['node_id'], 0)

    def test_nested_regions_new_disappeared_and_current_navigation_no_double_count(self):
        old = make_frame({'common': 500, 'before': 400})
        current = make_frame({'common': 400, 'new': 300}, at=2, free=1200)
        old['rows'].append([1, 'nested', 300, 1, 0, 0, 0])
        current['rows'].append([1, 'nested', 350, 1, 0, 0, 0])
        self.assertTrue(history._valid(old))
        result = history.compare(old, live(current))
        self.check_balance(result)
        self.assertEqual((result['delta'], result['free_delta'], result['increase'], result['decrease']),
                         (-200, 200, 350, 550))
        self.assertEqual([(r['kind'], r['delta'], r['node_id']) for r in result['items']],
                         [('absent', -400, 0), ('appeared', 300, 2), ('own', -150, 1), ('own', 50, 3)])
        current['free'] = None
        self.assertIsNone(history.compare(old, live(current))['free_delta'])

    def test_disjoint_totals_under_random_omissions_and_partial_coverage(self):
        rng = random.Random(32)
        for _ in range(120):
            def make(at):
                dirs = {str(i): rng.randrange(1000) for i in rng.sample(range(20), 12)}
                dirs[''] = rng.randrange(200)
                return make_frame(dirs, at=at, gap=rng.choice([0, 0, 0, FLAG_CLOUD]), omitted=rng.choice([0, 1]))
            result = history.compare(make(1), live(make(2)))
            self.check_balance(result)
            self.assertEqual(result['increase'], sum(max(0, r['delta']) for r in result['items']))
            self.assertEqual(result['decrease'], sum(max(0, -r['delta']) for r in result['items']))

    def test_page_bound_sort_order_and_invalid_filters(self):
        old = make_frame({str(i): 10 for i in range(200)})
        current = live(make_frame({str(i): i for i in range(200)}, at=2))
        result = history.compare(old, current, 'up', history.PAGE)
        self.assertEqual(result['counts'], {'all': 199, 'down': 10, 'up': 189})
        self.assertEqual(len(result['items']), history.PAGE)
        self.assertEqual(result['items'][0]['delta'], 189 - history.PAGE)
        self.assertEqual(result['largest'], 189)
        for direction, offset in (('unknown', 0), ('all', -1), ('up', True), ([], 0)):
            with self.assertRaises(ValueError):
                history.compare(old, current, direction, offset)
        current.data['scope'] = 'different'
        with self.assertRaises(ValueError):
            history.compare(old, current)

    def test_invalid_saved_tree_shapes(self):
        for index, bad in ((0, -1), (0, 1), (1, '..'), (1, 'a/b'), (1, 'a\\b'), (1, 'a:b'),
                           (2, -1), (2, 200), (3, False), (4, FLAG_DENIED), (5, FLAG_EXCLUDED), (6, -1)):
            data = make_frame({'folder': 100})
            data['rows'][1][index] = bad
            self.assertFalse(history._valid(data), (index, bad))
        data = make_frame({'folder': 1})
        data['rows'].append(data['rows'][1])
        self.assertFalse(history._valid(data))


class SpaceHistoryTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.home = os.path.dirname(self.make('home/private-title.txt', 193))
        self.make('home/子目录/不可记录的文件名.mp3', 210)
        self.clock = time.time() + 3600
        self.opts = {'admin': False, 'profile': self.tmp, 'exclusions': []}
        self.scan = SpaceScan(self.home).run()
        self.now = self.scan.finished_at
        self.store = self.history()
        self.path = self.store.store.path

    def history(self, **kwargs):
        settings = dict(allow_disk=True, remember=True, clock=lambda: self.clock, volume=volume,
                        protect=protect, unprotect=unprotect)
        return history.SpaceHistory(self.tmp, **{**settings, **kwargs})

    def record(self, store=None, scan=None, **kwargs):
        scan, store = scan or self.scan, store or self.store
        self.now += 1
        scan.finished_at = self.now
        packets = store.prepare(scan, **{**self.opts, **kwargs})
        store.commit(scan, packets)
        return store.info(scan)

    def test_session_default_is_private_opt_in_retains_only_current_and_later(self):
        store = self.history(remember=False)
        for _ in range(3):
            info = self.record(store)
        self.assertEqual((info['frames'], info['stored'], info['scopes'][0]['prior']), (3, 0, 2))
        self.assertFalse(os.path.lexists(self.path))
        flags = []
        store.configure(True, flags.append)
        self.assertEqual(self.history().info()['frames'], 1)
        self.assertTrue(os.path.exists(self.path))
        self.record(store)
        self.assertEqual(self.history().info()['frames'], 2)
        store.configure(False, flags.append)
        self.assertEqual(flags, [True, False])
        self.assertEqual(store.info()['frames'], 0)
        self.assertFalse(os.path.lexists(self.path))
        self.assertTrue(self.scan.complete)

    def test_new_protection_rule_does_not_report_false_space_recovery(self):
        from panxu import space_protection, paths
        self.make('home/System Volume Information/managed.bin', 894)
        self.record(scan=SpaceScan(self.home).run())
        match = space_protection.matcher({}, [self.home])
        scan = SpaceScan(self.home, skip=lambda p: match(paths.key(p))).run()
        self.assertEqual(scan.stats['protected'], 1)
        self.assertEqual(self.record(scan=scan)['scopes'][0]['prior'], 0)
        self.assertEqual(self.record(scan=scan)['scopes'][0]['prior'], 1)

    def test_repeated_enable_before_loading_does_not_erase_previous_scans(self):
        self.record()
        again = self.history()
        again.configure(True, lambda enabled: self.assertTrue(enabled))
        restored = self.history().info()
        self.assertEqual((restored['frames'], restored['stored']), (1, 1))
        self.assertEqual(self.record(again)['scopes'][0]['prior'], 1)

    def test_failed_opt_in_never_persists_older_session_frames_later(self):
        store = self.history(remember=False)
        self.record(store)
        def reject(_):
            raise OSError('read only')

        with self.assertRaises(OSError):
            store.configure(True, reject)
        self.assertFalse(os.path.lexists(self.path))
        self.assertFalse(store.remember)
        self.record(store)
        store.configure(True, lambda _: None)
        self.assertEqual(self.history().info()['stored'], 1)

    def test_compact_storage_and_current_ids_only(self):
        info = self.record()
        self.assertTrue(info['scopes'][0]['saved'])
        with open(self.path, 'rb') as fh:
            sealed = fh.read()
        self.assertLessEqual(len(sealed), history.MAX_FILE)
        payload = unprotect(sealed[len(history._MARKER):], 'dpapi')
        raw = zlib.decompress(payload[len(history._PLAIN):]).decode()
        self.assertNotIn('private-title', raw)
        self.assertNotIn('不可记录的文件名', raw)
        self.assertNotIn(self.home, raw)
        self.assertNotIn('test-volume', raw)
        self.assertIn('子目录', raw)
        self.assertEqual(json.loads(raw)[0]['rows'][0][2], 403)
        store = self.history()
        self.assertFalse(store.info(self.scan)['scopes'])
        self.make('home/子目录/another.txt', 21)
        scan = SpaceScan(self.home).run()
        second = self.record(store, scan)
        token = second['scopes'][0]['id']
        changes = store.detail(scan, token)
        self.assertEqual(changes['delta'], 21)
        self.assertEqual(len(changes['trend']), 2)
        self.assertEqual(scan.node(changes['items'][0]['node_id']).name, '子目录')
        store.clear()
        with self.assertRaises(ValueError):
            store.detail(scan, token)
        self.assertFalse(os.listdir(self.tmp).count('space-history-v1.bin'))

    @unittest.skipUnless(winapi.IS_WINDOWS, 'real current-user DPAPI requires Windows')
    def test_real_dpapi_round_trip_and_off_switch(self):
        store = self.history(protect=winapi.protect_secret, unprotect=winapi.unprotect_secret)
        self.assertFalse(self.record(store)['warning'])
        self.assertGreater(os.path.getsize(self.path), 0)
        self.assertFalse(any(name.endswith('.part') for name in os.listdir(self.tmp)))
        restored = self.history(protect=winapi.protect_secret, unprotect=winapi.unprotect_secret)
        self.assertEqual(self.record(restored)['scopes'][0]['prior'], 1)
        restored.configure(False, lambda _: None)
        self.assertFalse(os.path.exists(self.path))

    def test_volume_permissions_profile_exclusions_and_replaced_root_do_not_mix(self):
        original = self.record()['scopes'][0]
        for kwargs in ({'admin': True}, {'profile': self.home}, {'exclusions': [self.tmp]}):
            row = self.record(**kwargs)['scopes'][0]
            self.assertTrue(row['different'])
            self.assertEqual(row['prior'], 0)
        self.store.volume = lambda _: ('replacement', 1300, True)
        row = self.record()['scopes'][0]
        self.assertTrue(row['different'])
        self.assertEqual(row['prior'], 0)
        self.store.volume = volume
        row = self.record()['scopes'][0]
        self.assertEqual(row['prior'], 1)
        with self.assertRaises(ValueError):
            self.store.detail(self.scan, original['id'])
        os.rename(self.home, self.home + '-old')
        os.mkdir(self.home)
        self.assertFalse(self.record()['scopes'])
        row = self.record(scan=SpaceScan(self.home).run())['scopes'][0]
        self.assertEqual(row['prior'], 0)

    def test_only_fixed_volumes_persist_and_multi_root_scans_match_standalone(self):
        second = os.path.dirname(self.make('second/test.txt', 103))
        scan = SpaceScan([self.home, second]).run()
        self.store.volume = lambda root: ('drive-' + root, None, root != second)
        info = self.record(scan=scan)
        self.assertEqual(len(info['scopes']), 2)
        self.assertEqual(info['stored'], 1)
        self.assertEqual(self.record()['scopes'][0]['prior'], 1)
        self.assertEqual(self.history().info()['frames'], 2)
        self.store.volume = lambda _: None
        info = self.record()
        self.assertEqual((info['scopes'], info['skipped']), ([], 1))

    def test_retention_expiry_and_page_limit_are_enforced_on_load(self):
        for _ in range(history.PER_SCOPE + 3):
            info = self.record()
        self.assertEqual(info['frames'], history.PER_SCOPE)
        self.assertEqual(info['stored'], history.PER_SCOPE)
        self.clock += history.DAYS * 86400
        self.assertEqual(self.history().info()['frames'], 0)
        self.assertFalse(os.path.exists(self.path))

    def test_tree_budget_chooses_largest_branch_and_limits_depth(self):
        for i in range(80):
            self.make(f'home/branch{i}/cache.bin', i + 1)
        self.make('home/largest/deeper/nested/leaf.bin', 9000)
        scan = SpaceScan(self.home).run()
        with patch.object(history, 'NODES', 6), patch.object(history, 'DEPTH', 2), \
                patch.object(os, 'scandir', side_effect=AssertionError('walked again')):
            scope = self.record(scan=scan)['scopes'][0]
            self.assertTrue(scope['limited'])
            self.assertEqual(scope['nodes'], 6)
            rows = self.store.frames[0]['rows']
            self.assertEqual([r[1] for r in rows[1:4]], ['largest', 'deeper', '子目录'])
            self.assertTrue(history._valid(self.store.frames[0]))
            self.assertEqual(rows[0][2], scan.root.size)

    def test_aborted_incomplete_and_modified_scans_cannot_be_used(self):
        row = self.record()['scopes'][0]
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(fsops.Cancelled):
            self.store.prepare(self.scan, cancel=cancelled, **self.opts)
        self.assertEqual(self.store.info()['frames'], 1)
        self.scan.complete = False
        self.assertFalse(self.store.prepare(self.scan, **self.opts))
        self.scan.complete = True
        self.scan.stats['revision'] = 1
        self.assertFalse(self.store.prepare(self.scan, **self.opts))
        self.assertTrue(self.store.info(self.scan)['stale'])
        self.assertFalse(self.store.contains(self.scan, row['id'], 0))

    def test_damaged_and_oversized_records_do_not_replace_an_unrecognised_file(self):
        with open(self.path, 'wb') as fh:
            fh.write(b'keep')
        info = self.record()
        self.assertTrue(info['warning'])
        self.assertEqual(info['stored'], 0)
        with self.assertRaises(ValueError):
            self.store.clear()
        with open(self.path, 'rb') as fh:
            self.assertEqual(fh.read(), b'keep')
        with open(self.path, 'wb') as fh:
            fh.write(history._MARKER + b'wrong')
        damaged = self.history()
        self.assertTrue(damaged.info()['warning'])
        damaged.clear()
        plain = history._PLAIN + zlib.compress(b' ' * 1050 + b'[]')
        with open(self.path, 'wb') as fh:
            fh.write(history._MARKER + protect(plain)[0])
        with patch.object(history, 'MAX_RAW', 1024):
            self.assertTrue(self.history().info()['warning'])

    def test_untrusted_link_and_plain_fallback_never_write(self):
        store = self.history(protect=lambda data: (data, 'plain'))
        self.assertTrue(self.record(store)['warning'])
        self.assertFalse(os.path.lexists(self.path))
        other = self.make('other.bin', 32)
        os.link(other, self.path)
        self.assertTrue(self.record()['warning'])
        with self.assertRaises(ValueError):
            self.store.clear()
        self.assertTrue(os.path.samefile(other, self.path))

    def test_save_failure_does_not_lose_previous_snapshot_or_leave_temporary_file(self):
        self.record()
        with patch.object(os, 'replace', side_effect=OSError('disk full')):
            info = self.record()
        self.assertTrue(info['warning'])
        self.assertEqual(info['frames'], 2)
        self.assertEqual(self.history().info()['stored'], 1)
        self.assertFalse(any(name.endswith('.part') for name in os.listdir(self.tmp)))
        self.assertFalse(self.record()['warning'])


class SpaceHistoryBridgeTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.backend = Backend(os.path.join(self.tmp, 'data'), env=self.posix_env())
        self.bridge = Bridge(self.backend)
        self.leaf = self.make('scan/变化/file.bin', 300)
        self.root = os.path.dirname(os.path.dirname(self.leaf))

    def scan(self):
        final = wait(self.bridge, self.backend.m_space_scan(self.root))
        self.assertEqual(final['status'], 'done', final.get('error'))
        return final['result']['history']['scopes'][0]

    def test_generic_settings_cannot_enable_storage_or_read_other_volume(self):
        self.backend.m_settings_save({'remember_space': True})
        self.assertFalse(Settings(self.backend.data_dir).get()['remember_space'])
        self.assertFalse(self.bridge.call('space_history_configure', {'remember': True})['ok'])
        with patch.object(winapi, 'volume_id', side_effect=AssertionError('host drive queried')):
            self.assertEqual(self.scan()['prior'], 0)
        self.assertFalse(os.path.exists(self.backend.space_history.store.path))

    def test_stale_history_preview_and_wrong_scan_navigation_are_refused(self):
        first = self.scan()
        self.make('scan/变化/file.bin', 700)
        second = self.scan()
        self.assertEqual(second['delta'], 400)
        result = self.backend.m_space_history_detail(second['id'], first['id'])
        node = result['items'][0]['node_id']
        self.assertEqual(self.backend.m_space_node(node, history_id=second['id'])['node']['name'], '变化')
        for method in ('space_node', 'space_treemap'):
            self.assertFalse(self.bridge.call(method, {'node_id': node, 'history_id': first['id']})['ok'])
        for args in ({'token': first['id']}, {'token': second['id'], 'baseline': 'unknown'}, {'token': {}}):
            self.assertFalse(self.bridge.call('space_history_detail', args)['ok'])
        self.backend.forget_paths([self.leaf], {self.leaf: (700, 700, 1)})
        self.assertFalse(self.backend.m_space_history()['scopes'])
        self.assertFalse(self.bridge.call('space_history_detail', {'token': second['id']})['ok'])
        self.assertEqual(self.backend.m_space_history_clear()['frames'], 0)
        self.assertTrue(os.path.isfile(self.leaf))

    def test_cancelled_rescan_keeps_prior_session_and_no_history_entry(self):
        old = self.scan()
        with patch.object(self.backend.space_history, 'prepare', side_effect=fsops.Cancelled):
            status = wait(self.bridge, self.backend.m_space_scan(self.root))
        self.assertEqual(status['status'], 'cancelled')
        self.assertEqual(self.backend.m_space_history()['frames'], 1)
        self.assertEqual(self.backend.m_space_history()['scopes'][0]['id'], old['id'])
