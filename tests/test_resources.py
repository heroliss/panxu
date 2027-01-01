"""No real process is inspected or modified. The desktop API tests use disposable fake handles."""
from __future__ import annotations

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
from panxu.jobs import Job, UserError
from panxu.resource_apps import DesktopApps, protected_image
from panxu.resource_meter import NativeMeter, layout, position
from panxu.resource_metrics import WindowsMetrics, gpu_load, own_memory, rates
from panxu.resource_monitor import ResourceMonitor
from panxu.resource_policy import App, AppPolicy, MIB, activity, memory_advice
from panxu.settings import MONITOR_DEFAULTS, Settings

SAMPLE = App(321, 123, r'C:\Program Files\Sample\Picture.exe', 160 * MIB, 200 * MIB, 1.0, 120, True)


class MetricTests(unittest.TestCase):
    def test_own_memory_counts_only_resident_private_pages_in_our_renderer_tree(self):
        ps = Mock(Error=OSError)
        host, web, other, exited, failed = (Mock() for _ in range(5))
        ps.Process.return_value = host
        host.children.return_value = [web, other, exited, failed]
        host.memory_footprint = None
        host.memory_full_info.return_value.uss = 123
        for child in (web, exited, failed):
            child.name.return_value = 'msedgewebview2.exe'
            child.memory_footprint.return_value.uss = 42
        other.name.return_value = 'different.exe'
        failed.name.side_effect = OSError('gone')
        exited.is_running.return_value = False
        self.assertEqual(own_memory(ps), dict(host=123, views=42, count=1, partial=True))
        ps.Process.assert_called_once_with()
        host.children.assert_called_once_with(recursive=True)
        other.memory_footprint.assert_not_called()
        host.children.return_value = [web]
        self.assertFalse(own_memory(ps)['partial'])

    def test_memory_only_closes_gpu_and_resets_rates_before_resuming(self):
        metrics = WindowsMetrics.__new__(WindowsMetrics)
        query = metrics.gpu = Mock()
        metrics.before = {'cpu': (0, 1)}
        metrics.by_pid = {999: 3}
        metrics.memory = Mock(return_value={'available': 45})
        self.assertEqual(metrics.ram_only(), {'available': 45})
        metrics.ram_only()
        query.close.assert_called_once()
        self.assertIsNone(metrics.before)
        self.assertEqual(metrics.by_pid, {})
        self.assertEqual(metrics.graphics, (None, None, None))

    def test_busiest_engine_is_a_sum_per_physical_engine_across_apps(self):
        def item(pid, adapter, engine, value):
            return f'pid_{pid}_luid_0x00000000_0x1111_phys_{adapter}_eng_{engine}_engtype_3D', value
        total, per_pid = gpu_load([item(10, 0, 1, 19), item(20, 0, 1, 56), item(30, 0, 2, 44),
                                   item(40, 1, 1, 69), ('_Total', 188), item(30, 0, 0, float('nan'))])
        self.assertEqual(total, 75)
        self.assertEqual(per_pid[30], 44)
        self.assertEqual(gpu_load([]), (None, {}))
        self.assertEqual(gpu_load([item(1, 2, 3, 0)]), (0, {}))
        self.assertEqual(gpu_load([item(1, 2, 3, 101)])[0], 100)

    def test_deltas_reset_and_suspend_do_not_forge_zero_or_negative_readings(self):
        a = dict(at=3, cpu=(10, 20), read=10, write=30, send=20, receive=120)
        b = dict(at=5, cpu=(11, 23), read=12, write=1, send=None, receive=120)
        self.assertEqual(rates(a, b), dict(cpu=25, read=1, write=None, send=None, receive=0))
        for earlier in (None, b, dict(a, at=-20), dict(a, at=10)):
            self.assertTrue(all(v is None for v in rates(earlier, b).values()))

    def test_memory_advice_counts_reusable_memory_once_and_distinguishes_commit(self):
        s = dict(total=16 * 1024 * MIB, available=5 * 1024 * MIB, cache=6 * 1024 * MIB)
        low = dict(s, available=1200 * MIB)
        self.assertEqual(memory_advice([s])[0], 'normal')
        self.assertEqual(memory_advice([s, low, low])[0], 'watch')
        self.assertEqual(memory_advice([low] * 3)[0], 'low')
        self.assertEqual(memory_advice([dict(s, limit=100, commit=91)])[0], 'commit')

    def test_advice_distinguishes_sustained_cpu_gpu_and_transient_load(self):
        point = dict(total=32 * 1024 * MIB, available=6 * 1024 * MIB, cpu=96, gpu=97)
        self.assertEqual(memory_advice([point] * 2)[0], 'normal')
        self.assertIn('CPU 和 GPU', memory_advice([point] * 3)[1])
        self.assertIn('按 CPU 排序', memory_advice([point, dict(point, gpu=None), point])[2])
        self.assertIn('GPU', memory_advice([dict(point, cpu=65)] * 3)[1])
        self.assertEqual(memory_advice([dict(point, cpu=40, gpu=None)] * 3)[0], 'normal')
        self.assertEqual(memory_advice([dict(point, available=1024 * MIB)] * 3)[0], 'low')
        self.assertEqual(memory_advice([dict(point, limit=100, commit=90)] * 3)[0], 'commit')

    def test_widget_clamps_to_work_area_and_restores_position_across_dpi_changes(self):
        for area in [(0, 0, 1920, 1032), (-2560, -42, 0, 1360), (0, 0, 136, 40)]:
            for dpi in [96, 120, 144, 192, 240]:
                for style in ['strip', 'pill', 'orb', 'board', 'edge']:
                    prefs = dict(MONITOR_DEFAULTS, style=style)
                    for point in [(-5000, -5000), (240, 602), (9999, 9999)]:
                        data = position(area, dpi, prefs, *point)
                        x, y, w, h = layout(area, dpi, {**prefs, **data})
                        self.assertTrue(area[0] <= x < x+w <= area[2] and area[1] <= y < y+h <= area[3])
                        # With no room to move, several relative positions represent the same pixel.
                        again = position(area, dpi, prefs, x, y)
                        self.assertEqual(layout(area, dpi, {**prefs, **again}), (x, y, w, h))


class MeterInputTests(unittest.TestCase):
    """Drive the meter's controller without a real desktop, handles or mouse events."""
    def meter(self, light=False):
        monitor = Mock(prefs=dict(MONITOR_DEFAULTS, widget=True))
        monitor.meter.return_value = dict(ram=42)
        meter = NativeMeter(monitor, demo=True, on_open=None if light else Mock(), on_command=Mock())
        meter.hwnd = 99
        for name in ('destroy', 'release', 'move', '_update', 'focus', 'addmenu', 'post', 'rmmenu'):
            setattr(meter, name, Mock())
        meter._pointer = Mock(return_value=(22, 22))
        meter.drag, meter.dragged = (20, 20, 12, 10), False
        return meter

    def test_click_light_transfers_trend_full_opens_without_destroy(self):
        light = self.meter(light=True)
        light.monitor.trend.return_value = [(100, {'ram': 42})]
        light._event(light.hwnd, 0x202, 0, 0)
        self.assertTrue(light.open_detail)
        self.assertEqual(light.trend, [(100, {'ram': 42})])
        light.destroy.assert_called_once_with(99)
        full = self.meter()
        full._event(full.hwnd, 0x202, 0, 0)
        full.on_open.assert_called_once_with()
        full.destroy.assert_not_called()
        full.monitor.configure.assert_not_called()

    def test_drag_stays_on_destination_screen_and_never_opens_details(self):
        meter = self.meter()
        left = (-1280, 0, 0, 1000)
        meter.displays = [(1, (0, 0, 1920, 1080), (0, 0, 1920, 1032), 96), (2, left, left, 144)]
        meter._pointer.return_value = (-1100, 750)
        meter._event(99, 0x200, 0, 0)
        meter.move.assert_called_once()
        meter.monitor.configure.assert_not_called()
        meter._event(99, 0x202, 0, 0)
        meter.monitor.configure.assert_called_once_with(
            dict(screen=1, **position(left, 144, meter.monitor.prefs, -1108, 740)))
        meter.release.assert_called_once()
        meter.on_open.assert_not_called()
        self.assertIsNone(meter.drag)

    def test_context_menu_only_changes_display_or_navigates(self):
        for choice, change in [(0, None), (1, None), (2, {'locked': True}), (3, {'fullscreen': False}),
                               (4, {'screen': -1, 'x': 1000, 'y': 1000}), (5, {'widget': False}),
                               (6, None), (7, None), (8, None), (9, None),
                               (24, {'style': 'edge', 'widget': True}), (25, {'style': 'tray', 'widget': True}),
                               (41, {'palette': 'frost'}), (61, {'metrics': ['ram', 'gpu'], 'widget': True}),
                               (80, {'side': 'bottom', 'widget': True}), (93, {'tray_count': 4, 'widget': True})]:
            for light in (False, True):
                with self.subTest(choice=choice, light=light):
                    meter = self.meter(light)
                    meter.mkmenu = Mock(return_value=25)
                    meter.track = Mock(return_value=choice)
                    meter._event(99, 0x205, 0, 0)
                    meter.rmmenu.assert_called_once_with(25)
                    self.assertEqual(meter.destroy.called, light and choice in (1, 6, 7, 8, 9))
                    if light:
                        self.assertEqual(meter.open_detail, choice in (1, 7, 8, 9))
                    else:
                        self.assertEqual(meter.on_open.called, choice == 1)
                        if choice in (6, 7, 8, 9):
                            meter.on_command.assert_called_once_with(
                                {6: 'quit', 7: 'options', 8: 'restore', 9: 'advice'}[choice])
                        else:
                            meter.on_command.assert_not_called()
                    if change:
                        meter.monitor.configure.assert_called_once_with(change)
                    else:
                        meter.monitor.configure.assert_not_called()
                    self.assertLessEqual({name for name, *_ in meter.monitor.method_calls}, {'trend', 'configure', 'meter'})


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = AppPolicy()

    def observe(self, sample=SAMPLE, now=100):
        self.policy.observe([sample], now, True)
        return next(iter(self.policy.entries.values()))

    def test_host_its_children_windows_and_security_tools_are_never_eligible(self):
        for pid, name, reason in [(20, 'Python.exe', 'panxu'), (21, 'helper.exe', 'panxu'),
                                  (22, 'PanXu.exe', 'panxu'), (23, 'msedgewebview2.exe', 'panxu'),
                                  (24, 'SecurityHealthSystray.exe', 'system'), (25, 'system32\\foo.exe', 'system')]:
            base = 'C:\\Windows\\' if pid == 25 else 'C:\\bin\\'
            self.assertEqual(protected_image(pid, base+name, 20, {21}, 'C:\\Windows'), reason)
            row = self.observe(replace(SAMPLE, protected=reason))
            with self.assertRaises(UserError):
                self.policy.allow(row.token, True, 100)
        self.assertEqual(protected_image(26, 'C:\\WindowsDemo\\app.exe', 20, {21}, 'C:\\Windows'), '')

    def test_pid_reuse_name_change_and_disappearance_cancel_permission(self):
        for other in (replace(SAMPLE, born=124), replace(SAMPLE, image='C:\\new.exe')):
            a = self.observe()
            self.policy.allow(a.token, True, 100)
            b = self.observe(other, 105)
            self.assertFalse(b.allowed)
            self.assertNotEqual(a.token, b.token)
        self.policy.observe([], 106, True)
        self.assertFalse(self.policy.entries)

    def test_allowing_an_instance_is_separate_from_its_live_eligibility(self):
        row = self.observe()
        self.policy.allow(row.token, True, 100)
        for seconds in range(5, 60, 5):
            self.observe(now=100 + seconds)
            self.assertEqual(row.public(100 + seconds, MONITOR_DEFAULTS, 1)['grant'], '')
        self.observe(now=160)
        self.assertTrue(row.public(160, MONITOR_DEFAULTS, 1)['grant'])
        self.assertEqual(row.reason(180, 60, True), 'stale')
        self.observe(now=180)
        self.assertEqual(row.reason(180, 60, True), 'observing')
        self.assertEqual(self.observe(replace(SAMPLE, foreground=True), 185).reason(185, 60, True), 'foreground')
        for t in range(190, 265, 5):
            self.observe(now=t)
        self.assertEqual(row.reason(260, 60, True), 'recent')
        self.assertEqual(row.reason(260, 60, False), '')
        self.policy.forget_observations()
        self.assertEqual(row.reason(260, 60, True), '')

    def test_cpu_io_gpu_and_windows_have_independent_guards(self):
        for change, expected in ((dict(cpu_time=1.2), 'busy'), (dict(io=MIB), 'busy'), (dict(gpu=5), 'busy'),
                                 (dict(minimized=False), 'visible'), (dict(working=3 * MIB), 'small'),
                                 (dict(io=0), 'changed'), (dict(born=42), 'changed'),
                                 (dict(protected='panxu'), 'panxu'), (dict(foreground=True), 'foreground')):
            self.assertEqual(activity(SAMPLE, replace(SAMPLE, **change), 4), expected)
        self.assertEqual(activity(SAMPLE, SAMPLE, 30), 'stale')

    def test_rebound_only_tightens_and_never_grants(self):
        row = self.observe()
        self.policy.allow(row.token, True, 100)
        row.result(100, 160*MIB, 70*MIB)
        self.observe(now=104)
        self.assertEqual(row.reason(104, 30, True), 'rebound')
        self.assertEqual(row.reason(104, 30, False), 'cooldown')
        self.policy.allow(row.token, False, 104)
        self.assertFalse(row.rebound)
        self.assertFalse(row.allowed)

    def test_handle_bound_recheck_and_no_fallback_trim(self):
        api = DesktopApps.__new__(DesktopApps)
        api.host, api.windows = 20, 'C:\\Windows'
        api._family = Mock(return_value=set())
        api._windows = Mock(return_value={321: True})
        api._pid = Mock(return_value=33)
        api.foreground = Mock()
        api.open = Mock(return_value=888)
        api.close = Mock()
        api._trim = Mock(return_value=True)
        api._memory = Mock(return_value=Mock(working=80*MIB))
        with patch('panxu.resource_apps.winapi.simulation', return_value=None), \
                patch('panxu.resource_apps.paths.is_foreign_user', return_value=False):
            for change in (dict(born=5678), dict(cpu_time=4), dict(foreground=True), dict(protected='system')):
                api._inspect = Mock(return_value=replace(SAMPLE, **change))
                self.assertNotEqual(api.trim(SAMPLE, time.monotonic() - 2)[0], 'ok')
                api._trim.assert_not_called()
            api._inspect = Mock(return_value=SAMPLE)
            self.assertEqual(api.trim(SAMPLE, time.monotonic() - 2), ('ok', SAMPLE.working, 80*MIB))
            self.assertEqual(api.open.call_args.args[0], 0x1100)
            self.assertEqual(api._inspect.call_args.args[0], 888)
            api._trim.assert_called_once_with(888)
            self.assertEqual(api.close.call_count, 5)
            api._windows.side_effect = [{321: True}, {321: False}]
            self.assertEqual(api.trim(SAMPLE, time.monotonic() - 1)[0], 'visible')
            api._trim.assert_called_once()
            api.host = SAMPLE.pid
            self.assertEqual(api.trim(SAMPLE, time.monotonic())[0], 'identity')
            api._trim.assert_called_once()


class MonitorTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.clock = 1000
        self.settings = Settings(self.tmp)
        self.source = sandbox.DemoResources(lambda: self.clock)
        self.monitor = ResourceMonitor(self.settings, lambda: self.source, lambda: self.clock)
        self.addCleanup(self.monitor.stop)
        self.monitor._start = lambda: None  # deterministic test clock
        self.monitor.status()
        self.monitor._tick(self.clock, True)
        self.job = Job('resource_tidy', None)

    def choose(self, pid=2096):
        row = next(item for item in self.monitor.status()['apps'] if item['pid'] == pid)
        self.monitor.allow(row['token'], True)
        return next(item for item in self.monitor.status()['apps'] if item['pid'] == pid)

    def test_settings_are_narrow_and_application_consent_is_never_persisted(self):
        self.monitor.configure({'idle': 30, 'interval': 5, 'start_light': True})
        self.monitor.configure({'style': 'pill', 'metrics': ['ram']})
        self.assertTrue(self.monitor.prefs['start_light'])
        self.choose()
        for changes in [{'widget': 'true'}, {'idle': 0}, {'interval': True}, {'allow': ['exe']}, {'screen': 120}]:
            with self.assertRaises(UserError):
                self.monitor.configure(changes)
        with open(self.settings.path, encoding='utf-8') as f:
            stored = json.load(f)['monitor']
        self.assertEqual(set(stored), set(MONITOR_DEFAULTS))
        self.assertNotIn('exe', json.dumps(stored))
        self.assertEqual(Settings(self.tmp).get()['monitor']['metrics'], ['ram'])

    def test_one_click_is_exactly_the_displayed_subset_and_never_a_pid(self):
        one = self.choose()
        two = self.choose(4008)
        self.assertTrue(one['grant'])
        self.assertTrue(two['grant'])
        for wrong in (None, 2096, [], [''], [one['token']], [one['grant']] * 2, [one['grant'], 'x'*32]):
            with self.assertRaises(UserError):
                self.monitor.order(wrong)
        request = self.monitor.order([one['grant']])
        result = self.monitor.tidy(self.job, request)
        self.assertEqual(result['done'], 1)
        self.assertGreater(result['after'], result['before'])
        self.assertEqual(self.source.working[4008], 442)
        self.assertEqual(self.source.working[5712], 196)
        self.assertFalse(next(row for row in self.monitor.status()['apps'] if row['pid'] == 2096)['grant'])

    def test_revoke_and_reallow_invalidate_a_prepared_operation(self):
        row = self.choose()
        order = self.monitor.order([row['grant']])
        self.monitor.revoke_all()
        new = self.choose()
        self.assertNotEqual(new['grant'], row['grant'])
        self.assertEqual(self.monitor.tidy(self.job, order)['done'], 0)
        self.assertEqual(self.source.trimmed, 0)

    def test_stale_page_and_failed_read_disable_action(self):
        row = self.choose()
        self.monitor.leave()
        with self.assertRaises(UserError):
            self.monitor.order([row['grant']])
        self.clock += 15
        self.monitor.status()
        with patch.object(self.source, 'apps', side_effect=OSError('private path')):
            self.monitor._tick(self.clock, True)
        status = self.monitor.status()
        self.assertTrue(status['app_error'])
        self.assertFalse(any(r['grant'] for r in status['apps']))
        self.assertNotIn('private path', json.dumps(status))
        with self.assertRaises(UserError):
            self.monitor.order([row['grant']])
        self.monitor.revoke_all()

    def test_meter_only_does_not_inventory_unapproved_apps(self):
        self.monitor.leave()
        self.clock += 5
        self.source.apps = Mock(wraps=self.source.apps)
        self.monitor._tick(self.clock, False)
        self.source.apps.assert_not_called()
        self.monitor.status()
        self.monitor._tick(self.clock, True)
        self.choose()
        self.monitor.leave()
        self.clock += 5
        self.monitor._tick(self.clock, False)
        self.source.apps.assert_called_with({2096})

    def test_one_ram_field_saves_counters_but_never_bypasses_activity_checks(self):
        self.monitor.configure({'style': 'pill', 'metrics': ['ram']})
        self.source.ram_only = Mock(wraps=self.source.memory)
        self.monitor.leave()
        self.clock += 5
        self.monitor._tick(self.clock, False)
        self.assertNotIn('gpu', self.monitor._latest)
        self.monitor.status()
        self.monitor._tick(self.clock, True)
        self.assertIn('gpu', self.monitor._latest)
        self.choose()
        self.clock += 5
        self.monitor._tick(self.clock, False)
        self.assertIn('gpu', self.monitor._latest)
        self.source.ram_only.assert_called_once()

    def test_light_handoff_moves_readings_only_and_disallows_stale_actions(self):
        row = self.choose()
        history = self.monitor.trend()
        self.assertNotIn(row['token'], json.dumps(history))
        copy = ResourceMonitor(self.settings, lambda: self.source, lambda: self.clock)
        copy._start = lambda: None
        self.addCleanup(copy.stop)
        copy.restore_trend([(self.clock - 301, self.source.sample())] + history)
        first = copy.status()
        self.assertEqual(len(first['history']), len(history))
        self.assertFalse(first['sample'] or first['apps'])
        for invoke in (copy.preview, copy.own_memory, lambda: copy.order([row['grant']])):
            with self.assertRaises(UserError):
                invoke()
        self.clock += 3
        copy._tick(self.clock, True)
        live = copy.status()
        self.assertGreater(len(live['history']), len(history))
        self.assertFalse(any(r['allowed'] for r in live['apps']))
        self.assertEqual(copy.own_memory(), self.source.own_memory())
        copy.leave()
        with self.assertRaises(UserError):
            copy.own_memory()

    def test_adviser_receives_only_previewed_system_numbers_and_expired_is_refused(self):
        self.choose()
        snap = self.monitor.preview()
        original = self.monitor.facts(snap['token'])
        self.assertEqual(original, dict(type='性能快照', **snap['about']))
        self.assertFalse(any(s in json.dumps(original, ensure_ascii=False) for s in ['2096', '.exe', '\\', '隐私']))
        self.monitor._latest['available'] = 1
        self.assertEqual(self.monitor.facts(snap['token']), original)
        for _ in range(6):
            self.monitor.preview()
        with self.assertRaises(UserError):
            self.monitor.facts(snap['token'])
        now = self.monitor.preview()
        self.clock += 601
        with self.assertRaises(UserError):
            self.monitor.facts(now['token'])

    def test_history_is_bounded_same_revision_is_small(self):
        for _ in range(400):
            self.clock += 1
            self.monitor._tick(self.clock, False)
        first = self.monitor.status()
        self.assertLessEqual(len(first['history']), 301)
        self.assertEqual(self.monitor.status(first['revision']), {'same': True})
        self.monitor._reading(self.clock + 100, self.source.sample())
        self.assertEqual(len(self.monitor._history), 1)


class ResourceBridgeTests(TempDirTest):
    def test_numeric_advisor_uses_performance_prompt_and_never_caches(self):
        backend = Backend(self.tmp, env={'USERPROFILE': self.tmp})
        self.addCleanup(backend.meter.close)
        client = Mock(model='demo', cache_scope='test')
        client.chat.return_value = '先看可用内存。'
        client.usage.as_dict.return_value = {'requests': 1}
        context = {'about': {'type': '性能快照', '可用内存': '111 MiB'}}
        with patch.object(backend.cache, 'get', side_effect=AssertionError('cache read')), \
                patch.object(backend.cache, 'put', side_effect=AssertionError('cache write')):
            reply = backend.analyst.ask(client, context, [{'role': 'user', 'content': '需要整理吗？'}])
        self.assertFalse(reply['cached'])
        system, turns = client.chat.call_args.args
        self.assertIn('Windows 性能顾问', system)
        self.assertIn('111 MiB', system)
        self.assertNotIn('可以删除', system)
        self.assertEqual(turns, [{'role': 'user', 'content': '需要整理吗？'}])

    def test_real_bridge_simulated_host_and_ai_never_query_machine_or_other_data(self):
        with patch('panxu.api.WindowsSource', side_effect=AssertionError('host access')):
            self.addCleanup(sandbox.deactivate)
            sb, data = app.prepare_sandbox(os.path.join(self.tmp, 'sb'))
            backend = Backend(data, sandbox=sb)
            self.addCleanup(backend.meter.close)
            bridge = Bridge(backend)
            def call(method, **params):
                reply = bridge.call(method, params)
                self.assertTrue(reply['ok'], reply.get('error'))
                return reply['data']

            def wait(ident):
                for _ in range(150):
                    job = call('job', job_id=ident)
                    if job['status'] != 'running':
                        self.assertEqual(job['status'], 'done', job.get('error'))
                        return job['result']
                    time.sleep(.02)
                self.fail('job did not finish')

            self.assertFalse(bridge.call('resource_tidy', {'grants': [5712]})['ok'])
            for _ in range(100):
                status = call('resource_status')
                if status['apps']:
                    break
                time.sleep(.01)
            by_pid = {row['pid']: row for row in status['apps']}
            self.assertEqual(call('resource_own_memory')['count'], 6)
            with self.assertRaises(TypeError):
                backend.m_resource_own_memory(pid=2096)
            self.assertFalse(bridge.call('resource_allow', {'token': by_pid[5712]['token'], 'allowed': True})['ok'])
            call('resource_allow', token=by_pid[2096]['token'], allowed=True)
            row = next(r for r in call('resource_status')['apps'] if r['allowed'])
            self.assertEqual(wait(call('resource_tidy', grants=[row['grant']]))['done'], 1)
            call('resource_revoke')
            self.assertFalse(any(r['allowed'] for r in call('resource_status')['apps']))
            for _ in range(100):
                if not call('resource_status')['error']:
                    break
                time.sleep(.01)
            snap = call('resource_preview')
            target = {'type': 'performance', 'token': snap['token'], 'path': 'Do not send'}
            with patch.object(backend, '_global_context', side_effect=AssertionError('disk summary')):
                self.assertEqual(backend._ask_context(target, 'page', True),
                                 {'about': {'type': '性能快照', **snap['about']}})
                answer = wait(call('ai_ask', target=target, messages=[{'role': 'user', 'content': '内存？'}]))
                self.assertIn('可用内存', str(answer))
                self.assertNotIn('Do not send', str(answer))
                for metric, text in [('cpu', 'CPU 使用率'), ('gpu', '最忙 GPU 引擎'),
                                     ('disk', '磁盘读写'), ('net', '网络收发')]:
                    snap = call('resource_preview', metric=metric, seconds=300)
                    reply = wait(call('ai_ask', target={'type': 'performance', 'token': snap['token']},
                                      messages=[{'role': 'user', 'content': '温度怎样看？'}]))
                    self.assertIn(text, reply['answer'])
                    self.assertNotIn('当前可用内存为', reply['answer'])
                    if metric in ('cpu', 'gpu'):
                        self.assertIn('没有对应的温度', reply['answer'])
            call('resource_leave')

    def test_non_desktop_backend_declines_host_counters_and_light_restart(self):
        b = Backend(self.tmp, env={'USERPROFILE': self.tmp})
        bridge = Bridge(b)
        self.assertFalse(bridge.call('resource_status')['ok'])
        self.assertFalse(bridge.call('resource_light', {'confirm': True})['ok'])
        b.m_settings_save({'monitor': {'widget': False}})
        self.assertTrue(b.settings.get()['monitor']['widget'])

    def test_hidden_native_window_ends_page_lease_even_if_renderer_keeps_polling(self):
        factory = Mock(side_effect=AssertionError('must not open desktop counters'))
        b = Backend(self.tmp, env={'USERPROFILE': self.tmp}, resources=factory)
        self.addCleanup(b.meter.close)
        b.resources._page_until = time.monotonic() + 12
        b.window_controls._is_hidden = lambda: True
        self.assertTrue(b.m_activity()['meter']['background'])
        self.assertEqual(b.m_resource_status(), {'background': True})
        self.assertIsNone(b.resources._page_until)
        factory.assert_not_called()
        b.window_controls._is_hidden = lambda: False
        self.assertFalse(b.m_activity()['meter']['background'])

    def test_resident_transfer_cannot_overlap_or_discard_a_job(self):
        signal = threading.Event()
        launcher, window = Mock(), Mock()
        b = Backend(self.tmp, env={'USERPROFILE': self.tmp}, window_provider=lambda: window,
                    resident_launcher=launcher)
        b.meter.enabled = True
        b.window_controls._is_hidden = lambda: True
        b.window_controls.tray = tray = Mock(idle_ticket='hidden')
        self.addCleanup(signal.set)
        self.addCleanup(b.meter.close)
        b.jobs.start('ai_ask', lambda job: signal.wait(2))
        self.assertFalse(b.m_window_idle('hidden', 'home', True))
        tray.rest.assert_not_called()
        signal.set()
        b.jobs.stop(timeout=1)
        self.assertFalse(b.m_window_idle('hidden', 'home', True))
        tray.rest.assert_called_once_with('hidden')
        window.destroy.assert_not_called()
        launcher.assert_not_called()
        self.assertFalse(b.jobs.exiting)

    def test_only_meter_does_not_initialize_webview_updates_ai_or_uac(self):
        for invalid in (['--monitor', '--apply-update', 'bad'], ['--monitor', '--finish-update'],
                        ['--after-window'], ['--monitor', '--elevated'], ['--monitor', '--resume', 'ticket']):
            self.assertEqual(app.main(invalid), 1)
        with patch.object(app.winapi, 'IS_WINDOWS', True), patch.object(app.winapi, 'SingleInstance'), \
                patch.object(app, 'default_data_dir', return_value=self.tmp), \
                patch.object(app, 'auto_elevate', side_effect=AssertionError('UAC')), \
                patch('panxu.api.Backend', side_effect=AssertionError('full backend')), \
                patch.object(app, '_light_mode', return_value=False) as light:
            self.assertEqual(app.main(['--monitor']), 0)
            light.assert_called_once()
            Settings(self.tmp).update({'monitor': {'start_light': True}})
            self.assertEqual(app.main([]), 0)
            self.assertEqual(light.call_count, 2)
