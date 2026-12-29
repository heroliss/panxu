"""Space accounting with injected readings only, including absent/swapped volumes."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from helpers import TempDirTest
from panxu import junk, sandbox, winapi
from panxu.api import Backend
from panxu.space_change import SpaceWatch


class ReadingTest(unittest.TestCase):
    def test_two_drives_net_decrease_keeps_both_deltas_and_no_private_ids(self):
        read = Mock(side_effect=[('token-a', 1000), ('token-b', 400), ('token-a', 1100), ('token-b', 20)])
        with patch.object(winapi, 'simulation', return_value=None):
            watch = SpaceWatch([r'C:\Cache\a', r'c:\Cache\b', r'D:\Other'], read=read)
            result = watch.finish([800, None], system=True)
        self.assertEqual(read.call_count, 4)
        self.assertEqual(result['delta'], -280)
        self.assertEqual([r['delta'] for r in result['drives']], [100, -380])
        self.assertEqual((result['estimate'], result['unknown'], result['system']), (800, 1, True))
        self.assertNotIn('token-', json.dumps(result))
        self.assertNotIn('Cache', json.dumps(result))

    def test_letter_alias_does_not_double_count_the_same_volume(self):
        read = Mock(side_effect=[('same', 10), ('same', 10), ('same', 12)])
        with patch.object(winapi, 'simulation', return_value=None):
            result = SpaceWatch(['D:', 'X:'], read=read).finish()
        self.assertEqual(result['delta'], 2)
        self.assertEqual(len(result['drives']), 1)
        self.assertEqual(read.call_count, 3)

    def test_new_drive_with_same_letter_or_missing_snapshot_cannot_create_a_gain(self):
        for second in (None, ('replacement', 1 << 40)):
            with self.subTest(second=second), patch.object(winapi, 'simulation', return_value=None):
                read = Mock(side_effect=[('stable', 10), ('other', 700), ('stable', 30), second])
                result = SpaceWatch(['C:', 'E:'], read=read).finish()
                self.assertIsNone(result['delta'])
                self.assertIsNone(result['drives'][1]['after'])
                self.assertEqual(result['drives'][0]['delta'], 20)
        with patch.object(winapi, 'simulation', return_value=None):
            reader = Mock(return_value=None)
            result = SpaceWatch(['D:'], read=reader).finish()
            self.assertEqual(reader.call_count, 1)
            self.assertIsNone(result['delta'])
            self.assertIsNone(result['drives'][0]['before'])

    def test_no_queries_of_remote_or_non_drive_paths(self):
        with patch.object(winapi, 'simulation', return_value=None), \
                patch.object(winapi, 'drive_type', return_value=winapi.DRIVE_REMOTE) as classify, \
                patch.object(winapi, 'volume_id') as identity, patch.object(winapi, 'disk_usage') as usage:
            watch = SpaceWatch([r'\\server\private', r'Z:\docs', r'\\?\GLOBALROOT\other'])
            self.assertIsNone(watch.finish()['delta'])
        classify.assert_called_once_with('Z:\\')
        identity.assert_not_called()
        usage.assert_not_called()

    def test_measured_zero_and_unknown_have_different_meanings(self):
        with patch.object(winapi, 'simulation', return_value=None), \
                patch.object(winapi, 'drive_type', return_value=winapi.DRIVE_FIXED), \
                patch.object(winapi, 'volume_id', return_value='unit'), \
                patch.object(winapi, 'disk_usage', side_effect=[SimpleNamespace(free=50), SimpleNamespace(free=50),
                                                               OSError(), SimpleNamespace(free=999)]):
            self.assertEqual(SpaceWatch(['C:']).finish()['delta'], 0)
            self.assertIsNone(SpaceWatch(['D:']).finish()['delta'])


class CleanupReadingTest(TempDirTest):
    def test_system_command_does_not_treat_missing_measurement_as_zero_before(self):
        engine = junk.JunkEngine(self.posix_env(), admin=True, processes=set())
        with patch.object(engine, '_run_command', return_value=0), \
                patch.object(winapi, 'drive_type', return_value=winapi.DRIVE_FIXED), \
                patch.object(winapi, 'volume_id', return_value='unit'), \
                patch.object(winapi, 'disk_usage', side_effect=[OSError(), SimpleNamespace(free=1 << 42)]) as reads:
            result = engine.clean(['component_store'], meter=lambda targets: SpaceWatch(['C:']))
        self.assertEqual(reads.call_count, 1)
        self.assertEqual(result['freed'], 0)
        self.assertTrue(result['rules'][0]['unmeasured'])

    def test_partial_recycle_bin_pair_never_claims_measured_total(self):
        engine = junk.JunkEngine(self.posix_env(), admin=False, processes=set())
        with patch('panxu.space_change._local_letters', return_value={'C:', 'D:'}), \
                patch('panxu.space_change._reading', side_effect=[('a', 1), ('b', 300), ('a', 200), None]), \
                patch.object(winapi, 'empty_recycle_bin', return_value=True), \
                patch.object(winapi, 'recycle_bin_info', side_effect=[(900, 2), (0, 0)]):
            result = engine.clean(['recycle_bin'], meter=SpaceWatch, reviews={'recycle_bin': {'bin': [900, 2]}})
        self.assertEqual(result['freed'], 0)
        self.assertEqual(result['rules'][0]['recycle']['free_delta'], {'C:': 199})
        self.assertFalse(result['rules'][0]['recycle']['measured'])

    def test_sandbox_measurement_uses_only_fake_drive_and_history_matches(self):
        sim = sandbox.Sandbox(os.path.join(self.tmp, 'practice'))
        self.addCleanup(sandbox.deactivate)
        backend = Backend(os.path.join(self.tmp, 'profile'), sandbox=sim)
        self.addCleanup(backend.jobs.stop)
        row = backend.junk.scan(['rdp_cache'])[0]
        with patch('psutil.disk_partitions', side_effect=AssertionError('queried real drives')), \
                patch.object(winapi, 'drive_type', side_effect=AssertionError('queried real drive type')):
            result = backend.junk.clean(['rdp_cache'], reviews={'rdp_cache': row['review']},
                                        estimates={'rdp_cache': row['size']}, meter=backend.space_meter)
        change = result['space_change']
        self.assertEqual([r['drive'] for r in change['drives']], ['C:'])
        self.assertGreater(change['delta'], 0)
        self.assertEqual((change['estimate'], change['delta']), (row['size'], result['freed']))
        self.assertNotIn(self.tmp, repr(change))
        self.assertEqual(change, backend.oplog.entries()[0]['details']['space_change'])
