import json
import os
from types import SimpleNamespace
from unittest.mock import patch

from helpers import TempDirTest
from panxu import checkup, handoff, paths, scanner, space_protection
from panxu.api import Backend, UserError


class SpaceProtectionTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.env = self.posix_env()
        self.env['ProgramFiles'] = os.path.join(self.tmp, 'Apps')
        known = patch('panxu.winapi.known_folder', return_value='')
        known.start()
        self.addCleanup(known.stop)
        self.policy = paths.ProtectionPolicy(self.env, allowed_roots=[self.tmp], drive_roots=[self.tmp])
        self.skip = checkup.space_skip(self.env, self.policy)
        self.backend = SimpleNamespace(env=self.env, policy=lambda: self.policy, app_dirs=[])

    def test_real_drive_spellings_exact_boundaries_and_not_network_shares(self):
        env = {'SystemDrive': 'F:', 'SystemRoot': r'F:\Win', 'ProgramData': r'G:\Data', 'ProgramFiles': r'G:\Apps'}
        match = space_protection.matcher(env, [])
        for path in [r'D:\SYSTEM volume information', r'\\?\X:\System Volume Information\child', r'A:\$MfeDeepRem',
                     r'f:\win\csc\v2.0.6', r'G:\Data\Microsoft\Windows Defender Advanced Threat Protection\Cache',
                     r'G:\Apps\Windows Defender Advanced Threat Protection\Classification\Configuration',
                     r'F:\Win\ServiceProfiles\LocalService\AppData\Local\Microsoft\Ngc', r'F:\BOOTMGR']:
            item = match(paths.key(path))
            self.assertIsInstance(item, space_protection.Boundary, path)
            self.assertTrue(item.title and item.note)
            self.assertTrue(paths.is_within(path, item.path))
        for path in [r'C:\copy\System Volume Information', r'\\host\share\System Volume Information',
                     r'C:\System Volume Information 2', r'G:\$MfeDeepRem.old', r'C:\Win\CSC', r'F:\Win\CSCache',
                     r'F:\Win\SystemTemp\PresentMonServiceEtl', r'G:\Data\Windows Master Store\ServiceData',
                     r'G:\Apps\Windows Defender Advanced Threat Protection\Other', r'G:\Data\Microsoft\Windows.old',
                     r'F:\hiberfil.sys', r'F:\pagefile.sys', r'F:\swapfile.sys', r'F:\$Recycle.Bin', r'G:\bootmgr',
                     r'F:\Users\me\.hidden', r'F:\Win\System32\config\BFS\..\Other', r'F:\Win\Temp']:
            self.assertFalse(match(paths.key(path)), path)

    def test_no_probe_for_protected_item_even_when_metadata_would_fail(self):
        self.make('Windows/CSC/never-list/doc.txt')
        self.make('System Volume Information/private.bin')
        self.make('bootmgr')
        self.make('Users/bob/private.doc')
        wanted = [self.make(rel, 24) for rel in ('work/System Volume Information/file', 'work/bootmgr',
                                                  'work/.hidden', 'hiberfil.sys', 'pagefile.sys', 'Windows/CSCache/log')]
        blocked_queries = []
        scandir = os.scandir
        skip = self.skip

        class Guard:
            def __init__(self, entry):
                self.name = entry.name
                self.entry = entry

            def stat(self, **kwargs):
                if skip(self.entry.path):
                    blocked_queries.append(self.entry.path)
                    raise PermissionError()
                return self.entry.stat(**kwargs)

        class Entries:
            def __init__(self, path):
                self.it = scandir(path)

            def __enter__(self):
                return map(Guard, self.it)

            def __exit__(self, *exc):
                self.it.close()

        with patch('panxu.scanner.os.scandir', Entries):
            scan = scanner.SpaceScan(self.tmp, skip=skip, threads=2).run()
            listed, total, _ = scan.own_files(scan.root)
        self.assertFalse(blocked_queries)
        self.assertEqual({paths.key(f['path']) for f in scan.top_files}, {paths.key(p) for p in wanted})
        self.assertEqual(total, 2)
        self.assertEqual({row['name'] for row in listed}, {'hiberfil.sys', 'pagefile.sys'})
        self.assertEqual(scan.stats['protected'], 3)
        self.assertTrue(scan.stats['incomplete'])
        self.assertFalse(scan.stats['denied'])
        self.assertEqual(scan.stats['read_issues'], {})
        self.assertIsNone(scan.folder_mark(scan.root))
        self.assertIsNone(scan.folder_mark(scan.find(self.env['SystemRoot'])))
        self.assertTrue(scan.folder_mark(scan.find(os.path.join(self.tmp, 'work'))))
        self.assertNotIn('never-list', json.dumps(handoff.scan_data(scan)))
        self.assertNotIn('bob', repr(scan.protected))
        self.assertNotIn('bootmgr', repr(scan.stats))
        data = handoff.scan_data(scan)
        restored = handoff.restore_scan(data, self.backend)
        self.assertEqual(restored.protected, scan.protected)
        data['protected'][0] = self.tmp
        with self.assertRaises(ValueError):
            handoff.restore_scan(data, self.backend)

    def test_private_exclusions_have_priority_and_an_explicit_child_never_gets_read(self):
        path = os.path.join(self.tmp, 'Windows', 'CSC', 'never-list')
        with patch('panxu.api.os.path.isdir', side_effect=AssertionError('must stop before stat')):
            with self.assertRaisesRegex(UserError, '脱机文件'):
                Backend.m_space_scan(self.backend, path)
        with patch('panxu.scanner.os.lstat', side_effect=AssertionError('must stop before lstat')):
            scan = scanner.SpaceScan(path, skip=self.skip).run()
        self.assertEqual(len(scan.protected), 1)
        self.assertFalse(scan.stats['denied'])
        self.assertNotIn('never-list', repr(scan.protected))
        self.policy.excluded = [self.env['SystemRoot']]
        self.assertIs(checkup.space_skip(self.env, self.policy)(path), True)

    def test_unknown_service_path_stays_in_denied_and_never_uses_hidden_alone(self):
        service = 'Windows/SystemTemp/PresentMonServiceEtl'
        path = os.path.dirname(self.make(service + '/example.etl'))
        self.make('System Volume Information/ignored')
        self.make('Windows/SystemTemp/PresentMonServiceEtl2/keep.etl')
        scandir = os.scandir

        def deny(location):
            if paths.key(location) == paths.key(path):
                err = PermissionError()
                err.winerror = 5
                raise err
            return scandir(location)
        with patch('panxu.scanner.os.scandir', deny):
            scan = scanner.SpaceScan(self.tmp, skip=self.skip).run()
        self.assertEqual(scan.stats['read_issues'], {'denied': 1})
        self.assertEqual(scan.stats['protected'], 1)
        row, = scan.read_samples(self.env)
        self.assertEqual((row['operation'], row['winerror'], row['area']), ('list', 5, 'windows'))
        self.assertIn('跟踪日志', row['note'])
        self.assertFalse(space_protection.denied_note(path + '2', self.env))
        self.assertEqual(scan.stats['files'], 1)
