"""Only measured, non-actionable facts may cross the bridge before a job commits."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from panxu import checkup, duplicates, fsops, sandbox
from panxu.api import Backend
from panxu.jobs import Job
from panxu.live_scan import LiveScan, INTERVAL, ROWS
from panxu.scanner import SpaceScan


class LiveScanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'private-dir'
        self.root.mkdir()
        self.clock = 0
        self.job = Job('checkup', None)
        self.feed = LiveScan(self.job, lambda: self.clock)

    def snapshot(self):
        return self.job.snapshot()['progress']['preview']

    def test_stable_bounded_and_terminal_snapshot(self):
        self.feed.app('App', 17)
        first = self.snapshot()
        for i in range(10000):
            self.feed.app('x' * 120 + str(i), i)
        self.assertEqual(self.snapshot(), first)
        self.clock += INTERVAL
        self.feed.flush('apps')
        group = self.snapshot()['sections'][0]
        self.assertEqual(group['count'], 10001)
        self.assertEqual(len(group['rows']), ROWS)
        self.assertEqual(first['sections'][0]['count'], 1)
        self.assertLess(len(json.dumps(group)), 1000)
        seq = self.snapshot()['seq']
        self.feed.flush('apps')
        self.assertEqual(seq, self.snapshot()['seq'])
        self.job.status = 'cancelled'
        self.assertNotIn('preview', self.job.snapshot()['progress'])

    def test_space_and_duplicate_only_expose_names_and_confirmed_groups(self):
        block = b'x' * duplicates.EDGE
        for name, middle in [('a', b'1'), ('b', b'2'), ('c', b'1'), ('d', b'3')]:
            (self.root / f'{name}.bin').write_bytes(block + middle + block)
        SpaceScan(str(self.root)).run(preview=self.feed)
        result = duplicates.find_duplicates([str(self.root)], min_size=1, preview=self.feed)
        self.assertEqual(len(result['groups']), 1)
        preview = self.snapshot()
        self.assertNotIn('private-dir', str(preview))
        self.assertNotIn('content_id', str(preview))
        space, confirmed = preview['sections']
        self.assertEqual((space['count'], confirmed['count']), (4, 1))
        self.assertEqual(confirmed['rows'][0]['count'], 2)
        self.assertEqual(confirmed['size'], result['groups'][0]['wasted'])
        for section in preview['sections']:
            for row in section['rows']:
                self.assertEqual(set(row), {'name', 'size', 'count'})
                self.assertNotIn('\\', row['name'])
                self.assertNotIn('/', row['name'])

    def test_displayed_fingerprint_policy_matches_actual_whole_file_hashes(self):
        from panxu.preview import client_policy
        policy = client_policy()['fingerprint']
        for size in (policy['smallLimit'], policy['smallLimit'] + 1):
            content = bytes((size % 10,)) * size
            for name in ('x', 'y'):
                (self.root / name).write_bytes(content)
            group, = duplicates.find_duplicates([str(self.root)], min_size=1)['groups']
            bits = policy['smallBits'] if size == policy['smallLimit'] else policy['largeBits']
            self.assertEqual(group['content_id'], hashlib.blake2b(content, digest_size=bits // 8).hexdigest())
            self.assertEqual(group['size'], size)

    def test_hidden_or_unsafe_results_do_not_enter_totals(self):
        for size, protected, error in [(None, False, ''), (22, True, ''), (56, False, 'error'), (0, False, '')]:
            self.feed.junk('test', SimpleNamespace(size=size, scope_blocked=protected, error=error))
        self.assertFalse(self.job.progress)
        self.feed.junk('valid', SimpleNamespace(size=101, scope_blocked=False, error=''))
        files = [SimpleNamespace(category='document', disk_size=70), SimpleNamespace(category='image', disk_size=55)]
        self.feed.personal(files)
        self.feed.personal(files[1:], reset=True, force=True)
        junk, own = self.snapshot()['sections']
        self.assertEqual(junk['size'], 101)
        self.assertEqual((own['size'], own['count']), (55, 1))

    def test_abort_restores_matching_plan_tools_and_cleanup_scope(self):
        backend = Backend(str(self.root / 'profile'), sandbox=sandbox.Sandbox(str(self.root / 'sandbox')))
        self.addCleanup(sandbox.deactivate)
        self.addCleanup(backend.jobs.stop)
        backend.plan = {'id': 'before'}
        prior = {'junk_rows': [], 'scan': object(), 'insights': {}, 'dups': {}, 'dup_backlog': object(),
                 'app_residues': {}, 'file_ai': {}, 'dup_ai': {}, 'ai_results': {}, 'large_ai': {}}
        for key, value in prior.items():
            setattr(backend, key, value)
        backend.junk.restore({'previous': 'old-scope'})

        def abort(owner, job, opts):
            for key in prior:
                setattr(owner, key, object())
            owner.junk.restore({'later': 'new-scope'})
            LiveScan(job).app('partial', 45)
            raise fsops.Cancelled()

        with patch.object(checkup, 'run', abort):
            ident = backend.m_checkup()
            self.assertTrue(backend.jobs.stop(timeout=3))
        snapshot = backend.jobs.status(ident)
        self.assertEqual(snapshot['status'], 'cancelled')
        self.assertNotIn('preview', snapshot['progress'])
        self.assertEqual(backend.junk.snapshot(), {'previous': 'old-scope'})
        for key, value in prior.items():
            self.assertIs(getattr(backend, key), value)
