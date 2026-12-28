import json
import os
import unittest
from unittest.mock import patch

from helpers import WIN_ENV, TempDirTest

from panxu import fsops, paths, winapi
from panxu.oplog import OperationLog
from panxu.settings import Settings


class PathPolicyTest(unittest.TestCase):
    def test_expand_and_unknown_vars(self):
        self.assertEqual(paths.expand('%LOCALAPPDATA%\\Temp', WIN_ENV), 'C:\\Users\\alice\\AppData\\Local\\Temp')
        self.assertIsNone(paths.expand('%NOPE%\\x', WIN_ENV))

    def test_is_within_is_case_insensitive_and_component_based(self):
        self.assertTrue(paths.is_within('c:\\users\\ALICE\\x', 'C:\\Users\\alice'))
        self.assertFalse(paths.is_within('C:\\Users\\alice2', 'C:\\Users\\alice'))
        self.assertTrue(paths.is_within('C:\\Users\\alice', 'C:\\Users\\alice\\'))

    def test_within_any_looks_at_the_parents(self):
        import time
        keys = {paths.key('C:\\Users\\alice\\Downloads\\old'), paths.key('D:\\Temp')}
        self.assertTrue(paths.within_any('c:\\users\\ALICE\\downloads\\old', keys))
        self.assertTrue(paths.within_any('C:\\Users\\alice\\Downloads\\old\\a\\b.zip', keys))
        self.assertFalse(paths.within_any('C:\\Users\\alice\\Downloads\\older', keys))
        self.assertFalse(paths.within_any('C:\\Users\\alice', keys))
        self.assertTrue(paths.within_any('D:\\Temp\\x', keys))
        # found while kill-testing: 20 000 files to delete took n x n steps before the first one went
        many = {paths.key(f'C:\\data\\f{i:05d}.tmp') for i in range(20000)}
        started = time.time()
        self.assertFalse(any(paths.within_any(f'C:\\other\\f{i:05d}.tmp', many) for i in range(20000)))
        self.assertLess(time.time() - started, 2)

    def test_anonymize_uses_the_most_specific_base(self):
        self.assertEqual(paths.anonymize('C:\\Users\\alice\\AppData\\Local\\JetBrains', WIN_ENV), '%LOCALAPPDATA%\\JetBrains')
        self.assertEqual(paths.anonymize('C:\\Users\\alice\\.gradle', WIN_ENV), '%USERPROFILE%\\.gradle')
        self.assertEqual(paths.anonymize('D:\\Games', WIN_ENV), 'D:\\Games')

    def test_protection_policy(self):
        policy = paths.ProtectionPolicy(WIN_ENV, excluded=['D:\\Keep'])
        blocked = ['C:\\', 'D:\\', 'C:\\Windows\\System32\\x.dll', 'C:\\pagefile.sys', 'C:\\Users', 'C:\\Users\\alice',
                   'C:\\Users\\alice\\AppData\\Local', 'C:\\Program Files', 'C:\\ProgramData\\Microsoft\\x',
                   'D:\\Keep\\a.iso', 'relative\\path', 'C:\\System Volume Information', '\\', '/', 'C:']
        for p in blocked:
            self.assertIsNotNone(policy.reason(p), p)
        allowed = ['C:\\Users\\alice\\Downloads\\a.iso', 'C:\\Users\\alice\\AppData\\Local\\Unity', 'D:\\Old\\x.zip',
                   'C:\\Program Files\\Leftover']
        for p in allowed:
            self.assertIsNone(policy.reason(p), p)
        self.assertIsNotNone(policy.caution('C:\\Program Files\\Leftover'))
        self.assertIsNotNone(policy.caution('C:\\Users\\alice\\OneDrive\\doc.txt'))
        self.assertIsNone(policy.caution('D:\\Old\\x.zip'))

    def test_selection_containing_protected_folders_is_refused(self):
        policy = paths.ProtectionPolicy(WIN_ENV, excluded=['D:\\Photos\\Keep'])
        refused = [
            'D:\\Photos',                                          # contains an exclusion
            'C:\\Users\\alice\\AppData\\Local\\Microsoft',          # contains WindowsApps, Credentials...
            'C:\\Users\\alice\\AppData\\Local\\Packages\\Microsoft.Windows.StartMenuExperienceHost_cw5n1h2txyewy',
            'C:\\Users\\alice\\AppData\\Roaming\\Microsoft\\Protect',
            'C:\\Users\\alice\\AppData\\Roaming\\Microsoft',        # contains Protect
            'C:\\Users\\bob', 'C:\\Users\\Default\\NTUSER.DAT',
            'D:\\Windows\\System32', 'E:\\$Recycle.Bin\\S-1-5', 'C:\\Windows.old\\Users',
            '\\\\?\\C:\\Windows\\System32', '\\\\.\\C:\\x', '\\\\localhost\\C$\\Windows',
            'C:\\Windows.\\System32',
        ]
        for p in refused:
            self.assertIsNotNone(policy.reason(p), p)
        self.assertIsNone(policy.reason('D:\\Photos\\2019'))
        self.assertIsNone(policy.reason('\\\\nas\\share\\old.iso'))
        self.assertIn('本地应用数据', policy.caution('C:\\Users\\alice\\AppData\\Local\\Unity'))
        self.assertIn('其他用户', policy.caution('C:\\Users\\bob\\Downloads\\x.zip'))

    def test_other_accounts_never_reach_the_model(self):
        from panxu.knowledge import Knowledge
        k = Knowledge(WIN_ENV)
        for p in ('C:\\Users\\bob', 'C:\\Users\\bob\\AppData\\Local\\Big', 'C:\\Users\\Public'):
            self.assertEqual(k.ai_role(p), 'skip', p)
        self.assertEqual(k.ai_role('C:\\Users\\alice'), 'descend', 'your own folder is still looked into')
        self.assertEqual(k.ai_role('C:\\Users\\alice\\AppData\\Local\\Unity'), 'ask')

    def test_categories(self):
        self.assertEqual(paths.category_of('movie.MKV'), 'video')
        self.assertEqual(paths.category_of('setup.exe'), 'installer')
        self.assertEqual(paths.category_of('noext'), 'other')


class FsOpsTest(TempDirTest):
    def test_delete_matching_respects_age_pattern_and_keeps_root(self):
        old = self.make('root/a/old.tmp', 100, age_days=3)
        new = self.make('root/a/new.tmp', 100)
        other = self.make('root/keep.txt', 100, age_days=3)
        root = os.path.join(self.tmp, 'root')
        stats = fsops.delete_matching(root, lambda n: n.endswith('.tmp'), min_age_seconds=86400)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))
        self.assertTrue(os.path.exists(other))
        self.assertTrue(os.path.isdir(root))
        self.assertEqual((stats.files, stats.bytes), (1, 100))

    def test_links_are_never_followed(self):
        outside = self.make('outside/precious.txt', 50)
        tree = os.path.join(self.tmp, 'tree')
        os.makedirs(tree)
        os.symlink(os.path.dirname(outside), os.path.join(tree, 'link'))
        self.make('tree/sub/junk.bin', 10)
        stats = fsops.delete_path(tree)
        self.assertTrue(os.path.exists(outside), 'link target must survive')
        self.assertFalse(os.path.exists(tree))
        self.assertEqual(stats.failed, 0)
        # matching delete skips links entirely
        os.makedirs(tree)
        os.symlink(os.path.dirname(outside), os.path.join(tree, 'link'))
        fsops.delete_matching(tree, lambda n: True)
        self.assertTrue(os.path.exists(outside))

    def test_delete_selected_symlink_removes_only_the_link(self):
        outside = self.make('outside/precious.txt', 50)
        link = os.path.join(self.tmp, 'link')
        os.symlink(os.path.dirname(outside), link)
        fsops.delete_path(link)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(os.path.exists(outside))

    def test_path_size(self):
        self.make('d/a', 10)
        self.make('d/b/c', 20)
        self.assertEqual(fsops.path_size(os.path.join(self.tmp, 'd')), (30, 2))

    @unittest.skipIf(os.name == 'nt', 'would use the real Recycle Bin')
    def test_recycle_reports_failure_off_windows(self):
        f = self.make('x.bin', 10)
        stats, done = fsops.recycle([f])
        self.assertEqual(done, [])
        self.assertEqual(stats.failed, 1)
        self.assertTrue(os.path.exists(f))


@unittest.skipUnless(winapi.IS_WINDOWS, 'Windows file attributes')
class RecycleReceiptTest(TempDirTest):
    def test_current_account_and_matching_payload_are_both_required(self):
        # The entire bin, including both account folders, is an isolated fixture.
        from pathlib import Path
        owner = 'S-1-5-1234'
        for sid, name, exists in ((owner, 'kept', True), (owner, 'gone', False), ('S-1-5-9876', 'other', True)):
            folder = Path(self.tmp) / '$Recycle.Bin' / sid
            folder.mkdir(parents=True, exist_ok=True)
            raw = ('X:\\demo\\' + name + '\0').encode('utf-16-le')
            header = (2).to_bytes(8, 'little') + bytes(8) + (116444737000000000).to_bytes(8, 'little')
            (folder / ('$I' + name)).write_bytes(header + (len(raw) // 2).to_bytes(4, 'little') + raw)
            if exists:
                (folder / ('$R' + name)).write_bytes(b'fixture')
        with patch.object(winapi, '_recycle_owner', return_value=owner):
            self.assertEqual(winapi.recycled_since(self.tmp, 98.0), {r'X:\demo\kept'})
            self.assertEqual(winapi.recycled_since(self.tmp, 101.0), set())
        with patch.object(winapi, '_recycle_owner', return_value=None):
            self.assertIsNone(winapi.recycled_since(self.tmp, 98.0))


class RecycleInUseTest(TempDirTest):
    """fsops.recycle with stand-ins that behave as Windows does (measured on a real PC).

    The shell: a folder holding a locked file does not move at all, the call returns 124, and the items after
    it in the same call are not touched. A file a program opened while sharing deletion is not locked: the
    shell moves it. The Restart Manager names the program in both cases."""

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, 'bin')
        os.makedirs(self.bin)
        self.locked = {}     # file -> program: open, and locked against moving
        self.shared = {}     # file -> program: open, but Windows would move it
        self.calls = []
        self.manager = True  # the Restart Manager answers
        received = set()

        def shell(items, hwnd=None):
            self.calls.append(list(items))
            for n, path in enumerate(items):
                if any(paths.is_within(f, path) for f in self.locked):
                    return 124, False
                os.rename(path, os.path.join(self.bin, f'{len(self.calls)}-{n}-{os.path.basename(path)}'))
                received.add(path)
            return 0, False

        def using(files):
            if not self.manager:
                return None
            held = {**self.locked, **self.shared}
            return sorted({held[f] for f in files if f in held})
        for name, value in (('recycle_paths', shell), ('recycled_since', lambda root, since: received),
                            ('programs_using', using)):
            patcher = patch.object(winapi, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def folder(self, name):
        for rel in ('one.bin', 'sub/two.bin', 'sub/deep/three.bin'):
            self.make(f'{name}/{rel}', 1000)
        return os.path.join(self.tmp, name)

    def files_in(self, folder):
        return sorted(os.path.relpath(os.path.join(base, f), folder).replace(os.sep, '/')
                      for base, _, files in os.walk(folder) for f in files)

    def test_a_folder_a_program_uses_is_left_whole_and_costs_nothing_else(self):
        a, b, c, d = (self.folder(n) for n in 'abcd')
        self.locked[self.make('b/sub/deep/locked.bin', 1000)] = 'Cursor'
        stats, done = fsops.recycle([a, b, c, d])
        self.assertEqual(done, [a, c, d])
        self.assertEqual(stats.failed, 0)
        self.assertEqual(stats.held, {b: ['Cursor']})
        self.assertEqual(stats.partial, {})
        # nothing of b moved: a running program's cache is not emptied around the files it holds
        self.assertEqual(self.files_in(b), ['one.bin', 'sub/deep/locked.bin', 'sub/deep/three.bin', 'sub/two.bin'])
        self.assertFalse(any(b in call for call in self.calls), 'a folder in use is never handed to the shell')
        self.assertEqual((stats.files, stats.bytes, stats.in_use), (9, 9000, 1))
        self.assertEqual(stats.problems(), [])
        self.assertEqual(stats.skipped(), [{'path': b, 'left': 1, 'by': ['Cursor'], 'reason': '「Cursor」正在使用，已整个跳过'}])

    def test_files_that_are_open_but_not_locked_are_not_pulled_from_under_the_program(self):
        # Windows would move this folder without complaint; the program reading its cache would lose it
        cache = self.folder('cache')
        self.shared[os.path.join(cache, 'sub', 'two.bin')] = 'Unity'
        self.shared[os.path.join(cache, 'one.bin')] = 'Unity Hub'
        free = self.folder('free')
        stats, done = fsops.recycle([cache, free])
        self.assertEqual(done, [free])
        self.assertEqual(stats.held, {cache: ['Unity', 'Unity Hub']})
        self.assertEqual(len(self.files_in(cache)), 3)
        self.assertIn('「Unity、Unity Hub」正在使用', stats.failures[0]['reason'])

    def test_a_single_file_in_use_names_the_program(self):
        free = self.make('free.bin', 10)
        held = self.make('held.bin', 10)
        self.locked[held] = 'Word'
        stats, done = fsops.recycle([held, free])
        self.assertEqual(done, [free])
        self.assertEqual(stats.held, {held: ['Word']})
        self.assertEqual(stats.problems(), [])
        self.assertTrue(os.path.exists(held))

    def test_without_the_restart_manager_the_shell_still_decides_one_item_at_a_time(self):
        self.manager = False
        a, b, c = (self.folder(n) for n in 'abc')
        self.locked[self.make('b/locked.bin', 10)] = 'Cursor'
        stats, done = fsops.recycle([a, b, c])
        self.assertEqual(done, [a, c])           # c is after b in the batch and still goes
        self.assertEqual(stats.held, {b: []})    # in use, by whom cannot be told
        self.assertEqual(stats.failures[0]['reason'], '正在被其他程序使用，已整个跳过')
        self.assertEqual(len(self.files_in(b)), 4)

    def test_delayed_receipts_retry_only_metadata_and_share_one_wait_budget(self):
        items = [self.make(f'late/{n}.tmp', 70) for n in range(4)]
        with patch.object(winapi, 'volume_root', return_value='X:/'), \
                patch.object(winapi, 'recycled_since', side_effect=[set(), {items[0]}, set(items[1:])]) as read, \
                patch.object(fsops.time, 'sleep') as sleep, patch.object(winapi, 'IS_WINDOWS', True):
            stats, done = fsops.recycle(items, batch=1)
        self.assertEqual(self.calls, [[p] for p in items])
        self.assertEqual(done, items)
        self.assertEqual((stats.permanent, stats.unconfirmed), ([], []))
        self.assertEqual((read.call_count, sleep.call_count), (3, 2))

    def test_absent_or_unreadable_receipts_never_imply_permanent_deletion(self):
        for evidence in (None, set()):
            with self.subTest(available=evidence is not None):
                p = self.make(f'missing/{len(self.calls)}.tmp', 90)
                with patch.object(winapi, 'recycled_since', return_value=evidence) as read, \
                        patch.object(fsops.time, 'sleep'):
                    stats, done = fsops.recycle([p])
                self.assertEqual(done, [p])
                self.assertEqual((stats.permanent, stats.permanent_bytes), ([], 0))
                self.assertEqual((stats.unconfirmed, stats.unconfirmed_bytes), ([p], 90))
                self.assertNotIn('直接删除', stats.recycle_title(done))
                self.assertIn('待核实', stats.recycle_title(done))
                self.assertLessEqual(read.call_count, 4)

    def test_mixed_receipts_and_cancelled_recheck_do_not_repeat_moves(self):
        a, b = (self.make(f'volume/{x}.tmp', 120) for x in 'ab')
        import threading
        cancel = threading.Event()

        def delayed(volume, since):
            cancel.set()
            return {a} if volume == 'one' else None

        with patch.object(winapi, 'volume_root', side_effect=lambda p: 'one' if p == a else 'two'), \
                patch.object(winapi, 'recycled_since', side_effect=delayed):
            stats, done = fsops.recycle([a, b], cancel=cancel)
        self.assertEqual((done, self.calls), ([a, b], [[a, b]]))
        self.assertEqual(stats.unconfirmed, [b])
        self.assertEqual(stats.unconfirmed_bytes, 120)
        self.assertEqual(stats.permanent, [])

    def test_partial_folder_without_receipts_preserves_locked_items_and_reports_uncertainty(self):
        p = self.folder('mixed')
        self.shared[os.path.join(p, 'one.bin')] = 'Viewer'
        with patch.object(winapi, 'recycled_since', return_value=None):
            stats, done = fsops.recycle([p], piecewise={p})
        self.assertEqual(done, [])
        self.assertEqual(self.files_in(p), ['one.bin'])
        self.assertEqual((stats.unconfirmed, stats.unconfirmed_bytes), ([p], 2000))
        self.assertIn('待核实', stats.skipped()[0]['reason'])

    def test_a_mixed_bag_folder_gives_up_what_nobody_uses(self):
        # a Temp folder at the top of a drive: many programs' leftovers side by side
        temp = os.path.join(self.tmp, 'Temp')
        for rel in ('old-build/a.obj', 'old-build/b.obj', 'render/frames.bin', 'loose.tmp'):
            self.make('Temp/' + rel, 100)
        self.shared[self.make('Temp/live/session.dat', 100)] = 'Blender'
        self.make('Temp/live/other.dat', 100)
        stats, done = fsops.recycle([temp], piecewise={temp})
        self.assertEqual(done, [])
        self.assertEqual(self.files_in(temp), ['live/other.dat', 'live/session.dat'])   # the folder in use: whole
        self.assertEqual(stats.partial, {temp: {'left': 2, 'bytes': 400, 'files': 4}})
        self.assertEqual((stats.files, stats.bytes), (4, 400))
        self.assertIn('其余已移到回收站', stats.skipped()[0]['reason'])
        # the same folder without ``piecewise`` is left whole
        other = os.path.join(self.tmp, 'App')
        self.shared[self.make('App/cache/x.dat', 100)] = 'App'
        self.make('App/logs/y.log', 100)
        stats, done = fsops.recycle([other])
        self.assertEqual((done, stats.partial, stats.held), ([], {}, {other: ['App']}))
        self.assertEqual(len(self.files_in(other)), 2)

    def test_other_shell_errors_keep_their_code(self):
        with patch.object(winapi, 'recycle_paths', lambda items, hwnd=None: (1223, False)):
            file = self.make('x.bin', 10)
            stats, done = fsops.recycle([file])
        self.assertEqual(stats.failures, [{'path': file, 'reason': '移到回收站失败（代码 1223）'}])
        self.assertEqual(len(stats.problems()), 1)
        self.assertEqual(stats.skipped(), [])

    def test_the_users_cancel_in_windows_dialog_stops_everything(self):
        a, b = self.folder('a'), self.folder('b')
        with patch.object(winapi, 'recycle_paths', lambda items, hwnd=None: (1223, True)):
            stats, done = fsops.recycle([a, b])
        self.assertEqual(done, [])
        self.assertEqual({f['reason'] for f in stats.failures}, {'已取消'})

    def test_asking_about_a_folder_is_bounded_and_does_not_enter_links(self):
        folder = self.folder('big')
        asked = []
        with patch.object(winapi, 'programs_using', lambda files: asked.append(list(files)) or []):
            self.assertEqual(fsops.programs_using(folder, limit=2), [])
        self.assertEqual(sum(len(batch) for batch in asked), 2)
        self.manager = False
        self.assertIsNone(fsops.programs_using(folder))


class JobStopTest(unittest.TestCase):
    def test_closing_stops_changes_after_the_current_step(self):
        import time
        from panxu.jobs import JobManager
        jobs = JobManager()
        steps, recorded = [], []

        def cleanup(job):
            try:
                while not job.cancel.is_set():
                    steps.append(1)
                    time.sleep(0.01)
            finally:
                recorded.append(len(steps))  # what a real cleanup does: write its record on the way out

        jobs.start('delete', cleanup, group='modify')
        jobs.start('space_scan', lambda job: job.cancel.wait(5), group='space')
        time.sleep(0.1)
        self.assertEqual(len(jobs.running('modify')), 1)
        self.assertTrue(jobs.stop('modify', timeout=3))
        self.assertEqual(recorded, [len(steps)], 'it stopped and wrote its record')
        self.assertEqual(len(jobs.running('space')), 1, 'only the changes are stopped')
        jobs.stop()


class OpLogTest(TempDirTest):
    def test_a_line_cut_off_by_a_crash_does_not_take_the_next_one_along(self):
        path = os.path.join(self.tmp, 'h.jsonl')
        log = OperationLog(path)
        log.add('junk', '第一次')
        with open(path, 'ab') as fh:  # killed while writing: half a line, cut inside a Chinese character
            fh.write('{"id": "x", "title": "移到回收站'.encode('utf-8')[:-1])
        again = OperationLog(path)  # the next run
        again.add('recycle', '第二次')
        self.assertEqual([r['title'] for r in again.entries()], ['第二次', '第一次'])

    def test_a_change_cut_off_half_way_stays_on_record(self):
        path = os.path.join(self.tmp, 'h.jsonl')
        log = OperationLog(path)
        log.PROGRESS_EVERY = 0
        begun = log.begin('delete', '永久删除 300 项', items=['C:\\a', 'C:\\b'])
        log.progress(begun, freed=4096, done=120)
        self.assertEqual(log.entries()[0]['state'], 'running', 'still going in this run')
        after_restart = OperationLog(path).entries()[0]  # PanXu was killed; the next run reads the log
        self.assertEqual((after_restart['state'], after_restart['freed'], after_restart['done_count']), ('interrupted', 4096, 120))
        self.assertEqual(after_restart['items'], ['C:\\a', 'C:\\b'])
        log.add('delete', '永久删除 300 项', freed=9000, replaces=begun)  # finished normally instead
        rows = log.entries()
        self.assertEqual(len(rows), 1)
        self.assertNotIn('state', rows[0])
        dropped = log.begin('delete', '永久删除 1 项')
        log.drop(dropped)  # stopped before the first file
        self.assertEqual(len(log.entries()), 1)

    def test_killed_while_writing(self):
        import subprocess
        import sys
        import time
        path = os.path.join(self.tmp, 'h.jsonl')
        script = ('import sys; sys.path.insert(0, sys.argv[2]); from panxu.oplog import OperationLog\n'
                  'log = OperationLog(sys.argv[1]); log.PROGRESS_EVERY = 0; i = 0\n'
                  'while True:\n'
                  '    b = log.begin("delete", "永久删除 " + "很长的标题" * 50, items=["C:\\\\文件%d" % k for k in range(200)])\n'
                  '    log.progress(b, freed=i, done=i); log.add("delete", "完成", replaces=b); i += 1\n')
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.Popen([sys.executable, '-c', script, path, root])
        try:
            end = time.time() + 10
            while time.time() < end and (not os.path.exists(path) or os.path.getsize(path) < 200_000):
                time.sleep(0.02)
        finally:
            proc.kill()  # as Task Manager would
            proc.wait()
        log = OperationLog(path)
        rows = log.entries(limit=100000)  # whatever the last line looks like, reading works
        self.assertTrue(rows)
        log.add('junk', '重新打开后的第一条')
        self.assertEqual(log.entries()[0]['title'], '重新打开后的第一条')

    def test_add_mark_and_read_newest_first(self):
        log = OperationLog(os.path.join(self.tmp, 'h.jsonl'))
        a = log.add('junk', 'first', freed=5)
        b = log.add('startup', 'second', revert={'action': 'startup'})
        log.mark(b['id'], reverted=True)
        rows = log.entries()
        self.assertEqual([r['title'] for r in rows], ['second', 'first'])
        self.assertTrue(rows[0]['followup']['reverted'])
        self.assertEqual(log.get(a['id'])['freed'], 5)

    def test_corrupt_lines_are_ignored(self):
        path = os.path.join(self.tmp, 'h.jsonl')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('not json\n' + json.dumps({'id': 'x', 'time': 1, 'kind': 'ai', 'title': 't'}) + '\n')
        self.assertEqual(len(OperationLog(path).entries()), 1)


class SettingsTest(TempDirTest):
    def test_malformed_notice_does_not_break_activity_or_reset_scope(self):
        from panxu.ai_health import AIHealth
        from panxu.settings import SETTINGS_VERSION
        with open(os.path.join(self.tmp, 'settings.json'), 'w', encoding='utf-8') as fh:
            json.dump({'version': 'broken', 'ai_status_notice': False, 'ai': {'model': [], 'preset': {}},
                       'checkup': {'use_ai': False, 'selected_drives': [], 'ai_scopes': False},
                       'excluded_paths': ['keep']}, fh)
        s = Settings(self.tmp)
        h = AIHealth(s, lambda *_: self.fail('status must be local'))
        self.assertTrue(h.status()['notice_due'])
        self.assertFalse(h.acknowledge(h.status()['signature'])['notice_due'])
        s.update({'ai_status_notice': {'time': 'bad'}, 'checkup': None, 'excluded_paths': False})
        self.assertTrue(h.status()['notice_due'])
        saved = Settings(self.tmp).get()
        self.assertEqual(saved['version'], SETTINGS_VERSION)
        self.assertEqual(saved['excluded_paths'], ['keep'])
        self.assertFalse(saved['checkup']['use_ai'])
        self.assertEqual(saved['checkup']['selected_drives'], [])
        self.assertIsInstance(saved['checkup']['ai_scopes'], dict)

    def test_home_checkup_choices_default_to_full_scope_and_persist(self):
        s = Settings(self.tmp)
        self.assertTrue(s.get()['checkup']['other_drives'])
        self.assertTrue(s.get()['checkup']['apps_services'])
        choices = {'other_drives': False, 'selected_drives': [], 'duplicates': False,
                   'cross_drive_duplicates': False, 'use_ai': False, 'apps_services': False}
        s.update({'checkup': choices})
        s.update({'checkup': {'ai_scopes': {'files': False, 'startup': False, 'services': False}}})
        saved = Settings(self.tmp).get()['checkup']
        self.assertTrue(saved['space_scan'])
        for key, value in choices.items():
            self.assertEqual(saved[key], value)
        self.assertEqual(saved['ai_scopes'], {'space': True, 'files': False, 'duplicates': True, 'startup': False,
                                              'apps': True, 'services': False})
        s.update({'checkup': {'selected_drives': ['D:\\']}})
        self.assertEqual(Settings(self.tmp).get()['checkup']['selected_drives'], ['D:\\'])

    def test_merge_ignores_unknown_keys_and_persists(self):
        s = Settings(self.tmp)
        s.update({'ai': {'model': 'm1'}, 'bogus': 1})
        again = Settings(self.tmp).get()
        self.assertEqual(again['ai']['model'], 'm1')
        self.assertNotIn('bogus', again)
        self.assertEqual(again['ai']['preset'], 'deepseek')

    def test_thinking_defaults_to_low_once(self):
        with open(os.path.join(self.tmp, 'settings.json'), 'w', encoding='utf-8') as fh:
            json.dump({'ai': {'thinking': 'off'}}, fh)  # written by an earlier build, where off was the default
        s = Settings(self.tmp)
        self.assertEqual(s.get()['ai']['thinking'], 'low')
        s.update({'ai': {'thinking': 'off'}})  # now a real choice: kept
        self.assertEqual(Settings(self.tmp).get()['ai']['thinking'], 'off')

    def test_old_default_min_folder_size_is_lifted_once(self):
        # the default of the build that wrote the file is lifted; a value the user picked there is kept
        for version, old, now in ((2, 500, 0), (3, 200, 0), (3, 500, 500), (2, 200, 200), (3, 2048, 2048)):
            with open(os.path.join(self.tmp, 'settings.json'), 'w', encoding='utf-8') as fh:
                json.dump({'version': version, 'ai': {'min_dir_mb': old, 'thinking': 'off'}}, fh)
            s = Settings(self.tmp)
            self.assertEqual(s.get()['ai']['min_dir_mb'], now, (version, old))
            self.assertEqual(s.get()['ai']['thinking'], 'off', 'chosen after version 2: kept')
        s.update({'ai': {'min_dir_mb': 200}})
        self.assertEqual(Settings(self.tmp).get()['ai']['min_dir_mb'], 200, 'a later choice is kept')
        with open(os.path.join(self.tmp, 'settings.json'), 'w', encoding='utf-8') as fh:
            json.dump({'version': 3, 'ai': {'min_dir_mb': 1024}}, fh)
        self.assertEqual(Settings(self.tmp).get()['ai']['min_dir_mb'], 1024)

    def test_old_auto_select_becomes_a_threshold(self):
        with open(os.path.join(self.tmp, 'settings.json'), 'w', encoding='utf-8') as fh:
            json.dump({'checkup': {'auto_select': 'careful'}}, fh)
        self.assertEqual(Settings(self.tmp).get()['checkup']['auto_threshold'], 8)
        self.assertEqual(Settings(os.path.join(self.tmp, 'fresh')).get()['checkup']['auto_threshold'], 7)
        Settings(self.tmp).update({'checkup': {'auto_threshold': 5}})
        self.assertEqual(Settings(self.tmp).get()['checkup']['auto_threshold'], 5, 'an existing explicit choice is kept')

    def test_retired_models_are_renamed(self):
        with open(os.path.join(self.tmp, 'settings.json'), 'w', encoding='utf-8') as fh:
            json.dump({'ai': {'preset': 'deepseek', 'model': 'deepseek-chat'}}, fh)
        self.assertEqual(Settings(self.tmp).get()['ai']['model'], 'deepseek-flash')

    @unittest.skipUnless(os.name == 'nt', 'the 0.x key is protected with DPAPI')
    def test_import_legacy_key(self):
        import base64
        from panxu import winapi
        blob, _ = winapi.protect_secret(b'sk-legacy')
        old = os.path.join(self.tmp, 'old', 'model_settings.json')
        os.makedirs(os.path.dirname(old))
        with open(old, 'w', encoding='utf-8') as fh:
            json.dump({'provider': 'deepseek', 'model': 'deepseek-reasoner', 'base_url': 'https://api.deepseek.com',
                       'key_dpapi': base64.b64encode(blob).decode('ascii')}, fh)
        s = Settings(os.path.join(self.tmp, 'new'))
        self.assertEqual(s.import_legacy_key([os.path.join(self.tmp, 'missing.json'), old]), 'deepseek')
        self.assertEqual(s.get_secret('ai_key:deepseek'), 'sk-legacy')
        self.assertEqual(s.get()['ai']['model'], 'deepseek-flash')
        self.assertIsNone(s.import_legacy_key([old]), 'only when no key is configured yet')
        self.assertFalse(s.get()['ai_check_on_start'])
        self.assertFalse(s.get()['checkup']['use_ai'])
        s.set_secret('ai_key:deepseek', '')
        reopened = Settings(os.path.dirname(s.path))
        self.assertIsNone(reopened.import_legacy_key([old]))
        self.assertFalse(reopened.has_secret('ai_key:deepseek'))
        existing = Settings(os.path.join(self.tmp, 'existing'))
        existing.update({'ai': {'preset': 'local', 'base_url': 'http://127.0.0.1:8080/v1'}})
        self.assertIsNone(existing.import_legacy_key([old]))
        self.assertEqual(existing.get()['ai']['preset'], 'local')
        self.assertFalse(existing.has_secret('ai_key:deepseek'))

    def test_failed_writes_do_not_change_active_credentials_or_settings(self):
        s = Settings(self.tmp)
        s.set_secret('ai_key:deepseek', 'old')
        before = s.get()
        with patch.object(s, '_write', side_effect=OSError('disk full')):
            for value in ('new', ''):
                with self.assertRaises(OSError):
                    s.set_secret('ai_key:deepseek', value)
                self.assertEqual(s.get_secret('ai_key:deepseek'), 'old')
            with self.assertRaises(OSError):
                s.update({'ai': {'base_url': 'https://new.invalid'}})
            self.assertEqual(s.get(), before)
        self.assertEqual(Settings(self.tmp).get_secret('ai_key:deepseek'), 'old')

    def test_secret_roundtrip(self):
        s = Settings(self.tmp)
        s.set_secret('ai_key:deepseek', 'sk-123')
        self.assertEqual(Settings(self.tmp).get_secret('ai_key:deepseek'), 'sk-123')
        s.set_secret('ai_key:deepseek', '')
        self.assertFalse(s.has_secret('ai_key:deepseek'))

    def test_existing_custom_endpoint_keeps_its_encrypted_key_only_at_that_address(self):
        s = Settings(self.tmp)
        url = 'https://configured.invalid/v1'
        s.set_secret('ai_key:deepseek', 'example')
        s._write(s.path, {'version': 4, 'ai': {'preset': 'deepseek', 'base_url': url}})
        previous = Settings._read(s.secret_path)
        upgraded = Settings(self.tmp)
        self.assertEqual(upgraded.get_secret('ai_key:deepseek'), 'example')
        self.assertEqual(list(Settings._read(s.secret_path).values()), list(previous.values()))
        upgraded.update({'ai': {'base_url': 'https://api.deepseek.com'}})
        self.assertEqual(Settings(self.tmp).get_secret('ai_key:deepseek'), '')
        upgraded.update({'ai': {'base_url': url}})
        self.assertEqual(Settings(self.tmp).get_secret('ai_key:deepseek'), 'example')


class CrashReportTest(TempDirTest):
    def test_distribution_suggests_a_download_only_for_the_known_install(self):
        from panxu.api import distribution
        installed = os.path.join(self.tmp, 'Programs', 'PanXu', 'app')
        target = os.path.join(installed, 'PanXu.exe')
        marker = os.path.join(installed, 'PanXu.install')
        package = distribution(target, self.tmp, is_file=lambda p: p == marker)
        self.assertEqual(package['kind'], 'setup')
        self.assertEqual(package['guide'], os.path.join(installed, 'QuickStart.html'))
        self.assertEqual(distribution(target, self.tmp, is_file=lambda p: False)['kind'], 'portable')
        self.assertEqual(distribution(os.path.join(self.tmp, 'PanXu.exe'), self.tmp,
                                      is_file=lambda p: True)['kind'], 'portable')

    def test_packaged_failure_gives_a_repair_route_if_it_cannot_log(self):
        import io
        from contextlib import redirect_stderr
        from panxu import app
        with patch.object(app.sys, 'frozen', True, create=True), patch.object(app.winapi, 'message_box') as box, \
                patch.object(app, 'setup_logging', side_effect=OSError), redirect_stderr(io.StringIO()):
            try:
                raise RuntimeError('缺少组件')
            except RuntimeError:
                app.report_crash(self.tmp)
        message = box.call_args.args[0]
        self.assertIn('QuickStart.html', message)
        self.assertIn('WebView2', message)
        self.assertIn('无法写入日志', message)
        self.assertNotIn('pip install', message)

    def test_an_error_is_logged_and_shown_without_a_console(self):
        import io
        import logging
        from contextlib import redirect_stderr
        from unittest import mock
        from panxu import app
        root = logging.getLogger()
        before = list(root.handlers)
        shown = []
        try:
            with mock.patch.object(app.winapi, 'message_box', lambda text, title: shown.append(text)), \
                    redirect_stderr(io.StringIO()):
                try:
                    raise RuntimeError('WebView2 不可用')
                except RuntimeError:
                    app.report_crash(self.tmp)
        finally:
            for handler in [h for h in root.handlers if h not in before]:
                root.removeHandler(handler)
                handler.close()
        self.assertEqual(len(shown), 1)
        self.assertIn('WebView2 不可用', shown[0])
        log_path = os.path.join(self.tmp, 'panxu.log')
        self.assertIn(log_path, shown[0], 'says where the details are')
        with open(log_path, encoding='utf-8') as fh:
            self.assertIn('RuntimeError: WebView2 不可用', fh.read())


if __name__ == '__main__':
    unittest.main()
