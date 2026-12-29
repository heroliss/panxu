import os
import time
import unittest
from unittest.mock import patch

from helpers import TempDirTest
from panxu import fsops, recovery, sandbox, winapi
from panxu.api import Backend, UserError
from panxu.oplog import MAX_ITEMS_PER_ENTRY, OperationLog
from tools.sandbox_fixtures import FullSandbox


class RecoveryTests(TempDirTest):
    def batch(self, names, **details):
        return {'kind': 'recycle', 'id': 'A', 'time': 22, 'items': names,
                'details': {'receipt_interval': [10, 20], **details}}

    def test_only_targets_from_this_time_and_local_fixed_roots_are_looked_up(self):
        rows = [r'C:\one\same.txt', r'C:\two\same.txt', r'C:\three\same.txt', r'D:\file',
                r'E:\docs', r'\\server\share\p', r'\\?\GLOBALROOT\anything', r'C:\..\fake',
                r'C:\$Recycle.Bin\file', r'F:\too-many']
        def receipts(root, start, end, deadline):
            self.assertEqual((start, end), (10, 20))
            if root == 'E:\\':
                raise PermissionError()
            if root == 'F:\\':
                yield rows[-1], 12, None
                raise TimeoutError
            if root == 'C:\\':
                yield rows[0].upper(), 15, None
                yield rows[1], 9, None
                yield rows[1], 21, None
                yield rows[2], 13, None
                yield rows[2], 14, None
                yield r'C:\other\private.txt', 18, None
        with patch.object(winapi, 'recovery_records', side_effect=receipts) as read:
            report = recovery.inspect_batch(self.batch(rows, outcomes='b??p'))
        self.assertEqual([c.args[0] for c in read.call_args_list], ['C:\\', 'E:\\', 'F:\\'])
        self.assertEqual(report['counts'], {'found': 1, 'missing': 1, 'ambiguous': 1,
                                           'permanent': 1, 'unavailable': 5, 'limited': 1})
        self.assertNotIn('private.txt', str(report))
        self.assertEqual(report['items'][0]['deleted_at'], 15)
        self.assertTrue(report['items'][1]['uncertain'])
        self.assertNotIn('sandbox_id', str(report))

    def test_invalid_intervals_interruption_and_split_folders_use_manual_instructions(self):
        with patch.object(winapi, 'recovery_records', side_effect=AssertionError):
            for invalid in ([0, 1], [10, 9], [10, 23], [10, None], [], None):
                entry = self.batch([r'X:\gone'], receipt_interval=invalid)
                self.assertEqual(recovery.inspect_batch(entry)['counts'], {'manual': 1})
            entry = self.batch([r'X:\gone', r'C:\Temp'], outcomes='bs')
            entry['state'] = 'interrupted'
            self.assertEqual(recovery.inspect_batch(entry)['counts'], {'manual': 1, 'split': 1})

    def test_outcomes_remain_exact_past_the_limit_on_path_examples(self):
        gone = [f'D:\\batch\\{n}' for n in range(MAX_ITEMS_PER_ENTRY + 30)]
        stats = fsops.DeleteStats(receipt_interval=(10, 20), unconfirmed=gone[:500],
                                  permanent=gone[500:], split_in_bin={gone[150]})
        log = OperationLog(os.path.join(self.tmp, 'log'))
        entry = log.add('recycle', '回收站', items=gone, details=stats.recycle_log(gone))
        self.assertEqual(len(entry['details']['permanent']), 200)
        with patch.object(winapi, 'recovery_records', return_value=iter(())):
            report = recovery.inspect_batch(log.get(entry['id']))
        self.assertEqual(report['total'], len(gone))
        self.assertEqual(len(report['items']), MAX_ITEMS_PER_ENTRY)
        self.assertEqual(report['counts']['permanent'], MAX_ITEMS_PER_ENTRY - 500)
        self.assertTrue(report['items'][499]['uncertain'])
        self.assertEqual(report['items'][150]['status'], 'split')

    def test_old_logs_only_use_their_own_begin_and_end_time(self):
        log = OperationLog(os.path.join(self.tmp, 'log'))
        old = log.add('recycle', '旧记录', items=[r'C:\gone'])
        pending = log.begin('recycle', '开始')
        start = log.get(pending)['time']
        completed = log.add('recycle', '已处理', items=[r'C:\gone'], replaces=pending)
        self.assertEqual(log.get(completed['id'])['details']['receipt_interval'], [start, completed['time']])
        self.assertNotIn('receipt_interval', log.get(old['id'])['details'])

    @unittest.skipUnless(winapi.IS_WINDOWS, 'Windows Recycle Bin attributes')
    def test_windows_record_requires_payload_owner_time_range_and_budget(self):
        from pathlib import Path
        owner = 'S-1-5-101'
        folder = Path(self.tmp) / '$Recycle.Bin' / owner
        folder.mkdir(parents=True)
        now = time.time()
        for i, deleted in enumerate([now - 20, now - .25, now + 20]):
            raw = (r'C:\test\a' + '\0').encode('utf-16-le')
            timestamp = int(116444736000000000 + deleted * 10_000_000)
            header = (2).to_bytes(8, 'little') + bytes(8) + timestamp.to_bytes(8, 'little')
            (folder / f'$I{i}').write_bytes(header + (len(raw) // 2).to_bytes(4, 'little') + raw)
            (folder / f'$R{i}').write_bytes(b'test data')
        with patch.object(winapi, '_recycle_owner', return_value=owner):
            def lookup(**kw):
                return list(winapi._bin_records(self.tmp, now - 1, now, **kw))
            self.assertEqual([name for name, _ in lookup()], [r'C:\test\a'])
            with self.assertRaises(TimeoutError):
                lookup(deadline=0)
            with self.assertRaises(TimeoutError):
                lookup(deadline=time.monotonic() + 5, max_entries=1)
            (folder / '$R1').unlink()
            self.assertEqual(lookup(), [])

    def test_review_never_touches_unverified_drives(self):
        with patch.object(winapi, 'drive_type', return_value=4), patch.object(winapi, '_bin_records') as probe:
            for root in ('C:\\', '\\\\server\\share', 'C:\\folder', 'D:', '//invalid'):
                with self.assertRaises(OSError):
                    list(winapi.recovery_records(root, 1, 2, 10))
            probe.assert_not_called()


class DemoRecoveryTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.sb = FullSandbox(os.path.join(self.tmp, 'sb'))
        self.addCleanup(sandbox.deactivate)
        sandbox.activate(self.sb)
        self.backend = Backend(self.sb.native('data'), sandbox=self.sb)
        self.addCleanup(self.backend.jobs.stop)

    def test_reverse_in_order_and_refuse_to_overwrite_external_changes(self):
        from panxu.startup import RUN

        app = self.backend
        startup_id = 'hkcu_run:FooSoftUpdater'
        app.m_startup_set(startup_id, False)
        first = app.m_history()[0]
        app.m_startup_set(startup_id, True)
        second, earlier = app.m_history()[:2]
        self.assertIn('undo_blocked', earlier)
        with self.assertRaisesRegex(UserError, '更新的修改'):
            app.m_revert(first['id'])
        app.m_revert(second['id'])
        self.assertNotIn('undo_blocked', app.m_history()[1])
        self.sb.state['registry']['HKCU'][RUN]['FooSoftUpdater'] = 'another.exe'
        with self.assertRaisesRegex(UserError, '命令或启用状态'):
            app.m_revert(first['id'])
        self.assertFalse(next(s for s in app.startup.list() if s['id'] == startup_id)['enabled'])
        self.assertFalse(app.m_history()[1].get('followup'))

        service = next(s for s in self.sb.state['services'] if s['name'] == 'FooSoftLicense')
        app.m_service_set(service['name'], 'manual')
        change = app.m_history()[0]
        service['start_type'] = 'disabled'
        with self.assertRaisesRegex(UserError, '启动类型'):
            app.m_revert(change['id'])
        self.assertEqual(service['start_type'], 'disabled')
        service['start_type'] = 'manual'
        service['binpath'] += ' /new'
        with self.assertRaisesRegex(UserError, '程序已变化'):
            app.m_revert(change['id'])
        self.assertEqual(service['start_type'], 'manual')
        app.m_hibernate_set(False)
        hibernation = app.m_history()[0]
        self.sb.set_hibernate(True)
        with self.assertRaisesRegex(UserError, '休眠状态'):
            app.m_revert(hibernation['id'])

    def test_manual_delete_then_recheck_missing_collision_and_same_path_used_again(self):
        first = self.sb.native('C/Users/demo/Downloads/SteamSetup.exe')
        second = self.sb.native('D/demo/test.txt')
        os.makedirs(os.path.dirname(second), exist_ok=True)
        with open(second, 'wb') as handle:
            handle.write(b'original')
        job = self.backend.m_delete_paths([first, second])
        end = time.monotonic() + 15
        while (status := self.backend.m_job(job))['status'] == 'running' and time.monotonic() < end:
            time.sleep(.02)
        self.assertEqual(status['status'], 'done', status)
        ident = status['result']['entry_id']
        with patch.object(winapi, 'recovery_records', side_effect=AssertionError('real disk')):
            batch = self.backend.m_recovery(ident)
            self.assertEqual(batch['counts'], {'found': 2})
            by_name = {row['path']: row for row in batch['items']}
            self.assertNotIn('$R', str(batch))
            self.backend.m_sandbox_restore(by_name[first]['sandbox_id'])
            with open(second, 'wb') as handle:
                handle.write(b'new')
            with self.assertRaisesRegex(UserError, '同名'):
                self.backend.m_sandbox_restore(by_name[second]['sandbox_id'])
            with open(second, 'rb') as handle:
                self.assertEqual(handle.read(), b'new')
            self.assertEqual(self.backend.m_recovery(ident)['counts'], {'found': 1, 'restored': 1})
            self.sb.load()
            previous = next(row for row in self.backend.m_recovery(ident)['items'] if row['path'] == first)
            self.assertEqual(previous['status'], 'restored')
            self.assertNotIn('sandbox_id', previous)
            # Later reuse of the exact same original name is not a match.
            self.sb.recycle_paths([first])
            self.sb.state['recycle'][-1]['time'] += 60
            self.assertEqual(self.backend.m_recovery(ident)['counts'], {'found': 1, 'restored': 1})
            self.sb.empty_recycle_bin()
            self.assertEqual(self.backend.m_recovery(ident)['counts'], {'missing': 1, 'restored': 1})
            with self.assertRaises(UserError):
                self.backend.m_recovery(self.backend.oplog.add('delete', '永久删除', items=[first])['id'])
            pending = self.backend.oplog.begin('recycle', '还在进行', items=[first])
            with self.assertRaises(UserError):
                self.backend.m_recovery(pending)
            with self.assertRaises(UserError):
                self.backend.m_recovery('not-an-entry')
