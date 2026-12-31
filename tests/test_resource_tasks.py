"""Desktop task decisions on fake windows and handles only. No live process access."""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from helpers import TempDirTest
from panxu import app, sandbox
from panxu.api import Backend, Bridge
from panxu.jobs import UserError
from panxu.resource_apps import DesktopApps, protected_image
from panxu.resource_monitor import ResourceMonitor
from panxu.resource_policy import App, MIB
from panxu.resource_tasks import guidance
from panxu.settings import Settings

PICTURE = App(381, 130, r'C:\Tools\Picture.exe', 160 * MIB, 200 * MIB, 1.0, 120, True)
WINDOW = (141, 17)


class TaskTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.at = 1200
        self.source = sandbox.DemoResources(lambda: self.at)
        self.monitor = ResourceMonitor(Settings(self.tmp), lambda: self.source, lambda: self.at)
        self.addCleanup(self.monitor.stop)
        self.monitor._start = lambda: None
        self.tick(0)
        self.by_pid = {r.app.pid: r for r in self.monitor._policy.entries.values()}
        self.token = self.by_pid[2096].token

    def tick(self, seconds=4):
        self.at += seconds
        self.monitor.status()
        self.monitor._tick(self.at, True)

    def view(self):
        return self.monitor.detail(self.token)

    def close(self):
        page = self.view()
        self.assertEqual(page['action'], 'close')
        result = self.monitor.control(self.token, page['ticket'], 'close', True)
        self.assertEqual(result, {'operation': 'close', 'exited': False})

    def test_advice_is_not_a_trust_signal_and_never_exposes_metadata_to_the_model(self):
        self.assertIn('待核实', guidance(PICTURE)[0])
        self.assertEqual(guidance(replace(PICTURE, image=r'C:\Test\CHROME.exe'))[0], '浏览器')
        self.assertIn('受保护', guidance(replace(PICTURE, image=r'C:\Test\CHROME.exe', protected='system'))[0])
        original = self.source.inspect_desktop
        with patch.object(self.source, 'inspect_desktop',
                          side_effect=lambda a: dict(original(a), company='INJECTED', product='private document')):
            page = self.view()
        self.assertEqual(page['children'][0]['pid'], 9712)
        self.assertEqual(page['company'], 'INJECTED')
        self.assertTrue(page['path'].endswith(page['name']))
        self.assertNotIn('window', page)
        snap = self.monitor.detail_preview(self.token, page['ticket'])
        self.assertEqual(page['about'], snap['about'])
        about = self.monitor.facts(snap['token'], '进程快照')
        self.assertEqual(about['本地推测类别'], '浏览器')
        self.assertIn('工作集', about)
        for phrase in ['INJECTED', 'private document', 'Demo', '.exe', 'PID', page['ticket'], self.token]:
            self.assertNotIn(phrase, json.dumps(about, ensure_ascii=False))
        with self.assertRaises(UserError):
            self.monitor.facts(snap['token'])
        with self.assertRaises(UserError):
            self.monitor.control(self.token, snap['token'], 'close', True)
        self.at += 601
        with self.assertRaises(UserError):
            self.monitor.facts(snap['token'], '进程快照')

    def test_no_pid_no_unconfirmed_action_no_cross_instance_and_no_replay(self):
        for args in [('force', True, True), ('close', False), ('close', 1), ('close', True, True),
                     ('kill', True), ('close', True, 0), ([], True)]:
            ticket = self.view()['ticket']
            with self.assertRaises(UserError):
                self.monitor.control(self.token, ticket, *args)
            with self.assertRaises(UserError):
                self.monitor.control(self.token, ticket, 'close', True)
        ticket = self.view()['ticket']
        for invalid in (2096, '', None, [self.token], self.by_pid[4008].token):
            with self.assertRaises(UserError):
                self.monitor.control(invalid, ticket, 'close', True)
        self.assertIsNone(self.by_pid[2096].close_at)
        self.assertFalse(self.source.exited)

    def test_force_only_after_normal_close_on_the_same_live_window_with_a_second_confirmation(self):
        self.monitor.allow(self.token, True)
        row = self.by_pid[2096]
        grant = row.grant
        self.close()
        self.assertFalse(row.allowed or row.grant)
        with self.assertRaises(UserError):
            self.monitor.allow(self.token, True)
        with self.assertRaises(UserError):
            self.monitor.order([grant])
        self.assertEqual(self.view()['wait'], 8)
        self.tick(7.99)
        early = self.view()
        self.assertEqual(early['action'], '')
        self.at += .01
        with self.assertRaises(UserError):
            self.monitor.control(self.token, early['ticket'], 'force', True, True)
        self.assertEqual(self.view()['action'], 'force')
        self.assertFalse(self.source.exited)
        for yes, risk in [(False, True), (True, False), (True, 1), (1, True)]:
            with self.assertRaises(UserError):
                self.monitor.control(self.token, self.view()['ticket'], 'force', yes, risk)
        ticket = self.view()['ticket']
        self.assertTrue(self.monitor.control(self.token, ticket, 'force', True, True)['exited'])
        self.assertEqual(self.source.exited, {2096})
        self.assertNotIn(self.token, self.monitor._policy.entries)
        with self.assertRaises(UserError):
            self.monitor.control(self.token, ticket, 'force', True, True)

    def test_normal_close_verified_exit_returns_receipt_and_removes_row(self):
        row = self.by_pid[4008]
        page = self.monitor.detail(row.token)
        result = self.monitor.control(row.token, page['ticket'], 'close', True)
        self.assertTrue(result['exited'])
        self.assertEqual(self.source.exited, {4008})
        self.assertNotIn(row.token, self.monitor._policy.entries)
        with self.assertRaises(UserError):
            self.monitor.detail(row.token)

    def watch_close(self, outcome):
        handle = Mock()
        handle.poll.return_value = outcome
        page = self.view()
        with patch.object(self.source, 'inspect_desktop', return_value=dict(exited=False, watch=handle)):
            self.monitor.control(self.token, page['ticket'], 'close', True)
        return handle

    def test_slow_exit_is_confirmed_after_window_disappears_without_any_new_action(self):
        handle = self.watch_close(False)
        self.source.exited.add(2096)
        self.tick()
        self.assertEqual(self.view(), {'outcome': 'background', 'wait': 4})
        self.assertIn('ticket', self.monitor.detail(self.by_pid[4008].token))
        handle.poll.return_value = True
        self.assertEqual(self.view(), {'outcome': 'exited'})
        handle.close.assert_called_once_with()
        with self.assertRaises(UserError):
            self.monitor.control(self.token, '', 'force', True, True)

    def test_unavailable_receipt_never_claims_success_or_allows_escalation(self):
        handle = self.watch_close(None)
        self.tick(9)
        with patch.object(self.source, 'inspect_desktop', side_effect=OSError('vanished')):
            self.assertEqual(self.view(), {'outcome': 'unknown', 'wait': 0})
        self.assertEqual(self.view()['action'], 'close')
        self.monitor.leave()
        handle.close.assert_called_once_with()
        self.monitor.stop()
        handle.close.assert_called_once_with()

    def test_wait_only_handle_does_not_survive_renewed_request_or_expiration(self):
        handle = self.watch_close(False)
        self.tick(9)
        page = self.view()
        other = Mock()
        other.poll.return_value = False
        with patch.object(self.source, 'inspect_desktop', return_value=dict(exited=False, watch=other)):
            self.monitor.control(self.token, page['ticket'], 'force', True, True)
        handle.close.assert_called_once_with()
        self.assertEqual(self.view()['outcome'], 'running')
        for _ in range(30):
            self.tick()
        other.close.assert_called_once_with()

    def test_changed_window_or_save_dialog_invalidates_the_old_close(self):
        for window, block in [((2096, 2), ''), (None, '有保存提示'), ((2096, 1), '暂时无法访问')]:
            self.close()
            self.tick(9)
            info = self.source.inspect_desktop(self.by_pid[2096].app)
            with patch.object(self.source, 'inspect_desktop', return_value=dict(info, window=window, block=block)):
                self.assertEqual(self.view()['action'], '')
            self.assertEqual(self.view()['action'], 'close')
        self.assertFalse(self.source.exited)

    def test_force_native_recheck_failure_requires_a_new_normal_close(self):
        self.close()
        self.tick(9)
        ticket = self.view()['ticket']
        with patch.object(self.source, 'inspect_desktop', side_effect=OSError('save prompt')):
            with self.assertRaises(UserError):
                self.monitor.control(self.token, ticket, 'force', True, True)
        self.assertEqual(self.view()['action'], 'close')

    def test_protected_or_foreground_demo_instances_never_accept_an_action(self):
        for pid in (5712, 6232, 1104):
            row = self.by_pid[pid]
            page = self.monitor.detail(row.token)
            self.assertTrue(page['note'])
            self.assertFalse(page['action'])
            with self.assertRaises(UserError):
                self.monitor.control(row.token, page['ticket'], 'close', True)
        self.assertFalse(self.source.exited)

    def test_expired_replaced_or_background_ticket_never_authorises_a_request(self):
        ticket = self.view()['ticket']
        self.monitor.detail(self.by_pid[4008].token)
        with self.assertRaises(UserError):
            self.monitor.control(self.token, ticket, 'close', True)
        self.close()
        self.tick(8)
        ticket = self.view()['ticket']
        self.monitor.leave()
        with self.assertRaises(UserError):
            self.monitor.control(self.token, ticket, 'force', True, True)
        self.tick()
        self.assertEqual(self.view()['action'], 'close')
        self.close()
        self.tick(8)
        ticket = self.view()['ticket']
        for _ in range(16):
            self.tick()
        with self.assertRaises(UserError):
            self.monitor.control(self.token, ticket, 'force', True, True)
        for _ in range(12):
            self.tick()
        self.assertEqual(self.view()['action'], 'close')
        self.close()
        self.tick(15)
        self.assertEqual(self.view()['action'], 'close')

    def test_identity_reuse_and_activity_trend(self):
        self.tick()
        self.tick()
        self.source.working[2096] += 640
        self.tick()
        page = self.view()
        self.assertEqual(page['delta'], 640 * MIB)
        self.assertIn('增长不能判定内存泄漏', ''.join(page['signals']))
        self.at += 4
        self.monitor._policy.observe([replace(self.by_pid[2096].app, born=1)], self.at, True)
        with self.assertRaises(UserError):
            self.monitor.control(self.token, page['ticket'], 'close', True)
        self.assertFalse(self.source.exited)


class WindowGuardTests(unittest.TestCase):
    def setUp(self):
        self.api = api = DesktopApps.__new__(DesktopApps)
        api.host, api.windows = 20, 'C:\\Windows'
        api.open, api.close = Mock(return_value=888), Mock()
        api._related = Mock(return_value=({63}, 1, [], 0))
        api._inspect = Mock(return_value=PICTURE)
        api.foreground = Mock(return_value=195)
        api._pid = Mock(side_effect=lambda hwnd: api.host if hwnd == 195 else PICTURE.pid)
        api.pid = Mock(return_value=17)
        api.enabled, api.visible = Mock(return_value=True), Mock(return_value=True)
        api._main_window = Mock(return_value=(WINDOW, 1, ''))
        api.wait = Mock(side_effect=lambda h, ms: 0 if ms else 258)
        api.end_one, api.send_close = Mock(return_value=True), Mock(return_value=True)
        for name in ('winapi.simulation', 'paths.is_foreign_user'):
            p = patch('panxu.resource_apps.' + name, return_value=None)
            p.start()
            self.addCleanup(p.stop)

    def test_terminate_right_used_only_for_exact_force_handle(self):
        api = self.api
        api._details = Mock(return_value={})
        api.inspect_desktop(PICTURE)
        api.open.assert_called_once_with(0x1000, False, PICTURE.pid)
        api.end_one.assert_not_called()
        self.assertTrue(api.inspect_desktop(PICTURE, 'close', WINDOW)['exited'])
        api.open.assert_called_with(0x101000, False, PICTURE.pid)
        api.send_close.assert_called_once_with(141, 0x10, 0, 0)
        api.end_one.assert_not_called()
        self.assertTrue(api.inspect_desktop(PICTURE, 'force', WINDOW)['exited'])
        api.open.assert_called_with(0x101001, False, PICTURE.pid)
        api.end_one.assert_called_once_with(888, 1)
        self.assertEqual(api.close.call_count, 3)

    def test_delayed_exit_watch_cannot_query_or_modify_a_process(self):
        api = self.api
        api.wait.side_effect = None
        api.wait.return_value = 258

        def duplicate(source, handle, target, ref, rights, inherit, flags):
            self.assertEqual(handle, 888)
            self.assertEqual((rights, inherit, flags), (0x100000, False, 0))
            ref._obj.value = 999
            return True

        api.duplicate = duplicate
        watch = api.inspect_desktop(PICTURE, 'force', WINDOW)['watch']
        api.close.assert_called_once_with(888)
        for code, expected in [(258, False), (0, True), (0xffffffff, None)]:
            api.wait.return_value = code
            self.assertIs(watch.poll(), expected)
            self.assertEqual(api.wait.call_args.args[0].value, 999)
        watch.close()
        self.assertIsNone(watch.poll())
        self.assertEqual(api.close.call_count, 2)

    def test_reject_changed_instance_foreground_protection_thread_or_window(self):
        api = self.api
        for change in (dict(born=500), dict(image=r'C:\Test\Picture.exe'), dict(foreground=True),
                       dict(protected='system'), dict(protected='identity'), dict(protected='panxu')):
            api._inspect.return_value = replace(PICTURE, **change)
            with self.assertRaises(OSError):
                api.inspect_desktop(PICTURE, 'force', WINDOW)
        api._inspect.return_value = PICTURE
        for name, value in [('pid', 44), ('visible', False), ('enabled', False), ('wait', 0),
                            ('_related', ({PICTURE.pid}, 1, [], 0)), ('foreground', 42),
                            ('_main_window', (WINDOW, 1, 'dialog')), ('_main_window', ((33, 17), 1, ''))]:
            with patch.object(api, name, return_value=value):
                with self.assertRaises(OSError):
                    api.inspect_desktop(PICTURE, 'force', WINDOW)
        api.end_one.assert_not_called()
        api.send_close.assert_not_called()

    def test_multiple_windows_owner_tool_and_popup_block_control(self):
        api = self.api
        del api._main_window
        windows = [141]
        api.visit = lambda fn: fn
        api.enum = lambda fn, arg: all(fn(hwnd, arg) for hwnd in windows)
        api.popup, api.parent = Mock(return_value=141), Mock(return_value=None)
        api.style = lambda hwnd, index: 0 if index == -20 else 0x80000
        self.assertEqual(api._main_window(PICTURE.pid), (WINDOW, 1, ''))
        for name, value in [('enabled', False), ('popup', 15), ('popup', 0), ('parent', 45),
                            ('style', 0x80), ('style', 0), ('pid', 0)]:
            with patch.object(api, name, return_value=value):
                self.assertFalse(api._main_window(PICTURE.pid)[0])
        windows.append(24)
        self.assertEqual(api._main_window(PICTURE.pid)[1], 2)
        with patch.object(api, 'enabled', side_effect=lambda w: w != 141):
            self.assertIn('保存提示', api._main_window(PICTURE.pid)[2])
        windows.clear()
        self.assertEqual(api._main_window(PICTURE.pid)[1], 0)

    def test_guarded_images_never_reach_an_open_handle(self):
        for name in (r'C:\Windows\notepad.exe', r'C:\Tools\PanXu.exe', r'C:\Apps\Defender\app.exe',
                     r'C:\Tools\msedgewebview2.exe', r'C:\Apps\Microsoft Security\foo.exe',
                     r'C:\Apps\Huorong\client.exe', 'C:\\Tools\\\u202efdp.exe', r'\\host\Tools\app.exe'):
            self.assertTrue(protected_image(PICTURE.pid, name, 20, (), 'C:\\Windows'))
            with self.assertRaises(OSError):
                self.api.inspect_desktop(replace(PICTURE, image=name), 'force', WINDOW)
        self.api.open.assert_not_called()

    def test_one_relation_table_covers_host_descendants_and_direct_children_only(self):
        api = self.api
        del api._related
        api.snapshot = Mock(return_value=662)

        def table():
            rows = iter([(20, 1), (63, 20), (65, 63), (381, 77), (400, 381), (600, 400)])

            def visit(handle, entry):
                row = next(rows, None)
                if row is None:
                    return False
                self.assertEqual(handle, 662)
                ptr = entry._obj
                self.assertEqual(ptr.size, ctypes.sizeof(ptr))
                ptr.process, ptr.parent = row
                ptr.threads = 5
                return True

            api.first = api.next = visit

        table()
        with patch.object(ctypes, 'get_last_error', return_value=18, create=True):
            family, threads, children, cutoff = api._related(381)
        self.assertEqual((family, threads, children), ({63, 65}, 5, [400]))
        self.assertGreater(cutoff, 0)
        api.close.assert_called_once_with(662)
        table()
        with patch.object(ctypes, 'get_last_error', return_value=5, create=True), self.assertRaises(OSError):
            api._related(381)
        self.assertEqual(api.close.call_count, 2)

    def test_children_bound_to_owner_time_and_display_limits(self):
        api = self.api
        owner = ctypes.create_string_buffer(ctypes.sizeof(ctypes.c_void_p))
        api.owner, api.session = owner, 1
        api._owner = lambda handle: (owner, 2 if handle == 401 else 1, False)
        api.equal = lambda *args: True
        api.drive_type = lambda drive: 0
        api.handles = Mock(return_value=False)
        api.open.side_effect = lambda rights, inherit, pid: pid
        api._memory = lambda h: Mock(working=h * MIB)

        def times(h, born, exited, *_):
            born._obj.value = {402: 120, 403: 222}.get(h, 150)
            exited._obj.value = 1 if h == 404 else 0
            return True

        def image(h, _kind, name, _size):
            name.value = r'C:\Demo\child.exe'
            return True

        api.times, api.image = times, image
        result = api._details(888, PICTURE, 9, [401, 402, 403, 404, 405], 200)
        self.assertEqual(result['threads'], 9)
        self.assertEqual(result['omitted'], 4)
        self.assertEqual([x['pid'] for x in result['children']], [405])
        result = api._details(888, PICTURE, 9, list(range(500, 620)), 200)
        self.assertEqual(result['omitted'], 112)
        self.assertEqual([x['pid'] for x in result['children']], list(range(563, 555, -1)))
        self.assertEqual(api.open.call_count, 5 + 64)
        self.assertEqual(api.close.call_count, 5 + 64)


class BridgeTests(TempDirTest):
    def test_simulation_ai_and_process_control_remain_separate(self):
        with patch('panxu.api.WindowsSource', side_effect=AssertionError('host access')):
            self.addCleanup(sandbox.deactivate)
            sb, data = app.prepare_sandbox(os.path.join(self.tmp, 'sb'))
            backend = Backend(data, sandbox=sb)
            self.addCleanup(backend.meter.close)
            bridge = Bridge(backend)

            def call(method, **kwargs):
                response = bridge.call(method, kwargs)
                self.assertTrue(response['ok'], response)
                return response['data']

            for _ in range(150):
                rows = call('resource_status')['apps']
                if rows:
                    break
                time.sleep(.01)
            token = next(r['token'] for r in rows if r['pid'] == 4008)
            self.assertFalse(bridge.call('resource_detail', {'token': 4008})['ok'])
            detail = call('resource_detail', token=token)
            snap = call('resource_detail_preview', token=token, ticket=detail['ticket'])
            params = dict(token=token, ticket=detail['ticket'], operation='close', confirm=True)
            self.assertFalse(bridge.call('resource_control', params)['ok'])  # no desktop host
            target = {'type': 'process', 'token': snap['token'], 'path': 'Do not send', 'pid': 4008}
            with patch.object(backend, '_global_context', side_effect=AssertionError('disk summary')):
                self.assertEqual(backend._ask_context(target, 'page', True),
                                 {'about': {'type': '进程快照', **snap['about']}})
                job_id = call('ai_ask', target=target, messages=[{'role': 'user', 'content': '用途？'}])
                for _ in range(150):
                    result = call('job', job_id=job_id)
                    if result['status'] != 'running':
                        break
                    time.sleep(.01)
                self.assertEqual(result['status'], 'done')
                self.assertIn('本地推测', str(result['result']))
                self.assertNotIn('Do not send', str(result['result']))
            backend.meter.enabled = True
            hold = threading.Event()
            self.addCleanup(hold.set)
            job_id = backend.jobs.start('resource_tidy', lambda job: hold.wait(3))
            try:
                self.assertFalse(bridge.call('resource_control', params)['ok'])
            finally:
                hold.set()
            for _ in range(100):
                if call('job', job_id=job_id)['status'] != 'running':
                    break
                time.sleep(.01)
            with patch.object(backend.window_controls, 'background', return_value=True):
                self.assertFalse(bridge.call('resource_control', params)['ok'])
            self.assertTrue(call('resource_control', **params)['exited'])
            self.assertFalse(bridge.call('resource_control', params)['ok'])
