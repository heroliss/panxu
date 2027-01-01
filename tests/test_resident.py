"""The native resident and optional sensors, without opening a desktop or querying a device."""
from __future__ import annotations

import ctypes as ct
import json
import math
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from helpers import TempDirTest
from panxu import resident, resource_thermal as thermal, sandbox
from panxu.api import Backend
from panxu.jobs import UserError
from panxu.meter_styles import (EXAMPLE, FIELDS, PALETTES, SIDES, STYLES, dimensions, example,
                                formatted, free_text, pressure, reading, scene, short_number, tray_slots)
from panxu.native_tray import NativeTray, _Icon
from panxu.resource_meter import NativeMeter, drop_position, layout
from panxu.resource_monitor import ResourceMonitor, WindowsSource
from panxu.settings import MONITOR_DEFAULTS, Settings, monitor_setting
from panxu.windowing import WindowControls


class MeterSettingsTest(TempDirTest):
    def test_defaults_and_existing_preferences(self):
        settings = Settings(self.tmp)
        self.assertTrue(settings.get()['close_to_tray'])
        self.assertFalse(settings.get()['minimize_to_tray'])
        self.assertTrue(settings.get()['monitor']['widget'])
        self.assertFalse(settings.get()['monitor']['start_light'])
        self.assertEqual(settings.get()['monitor']['metrics'], ['ram', 'cpu', 'gpu'])
        for compact, x, visible, expected in [(False, 1000, False, True), (True, 1000, False, False),
                                               (False, 500, False, False), (True, 700, True, True)]:
            old = dict(widget=visible, start_light=False, compact=compact, interval=2, idle=60,
                       fullscreen=True, adapt=True, screen=-1, x=x, y=1000)
            with open(settings.path, 'w', encoding='utf-8') as f:
                json.dump({'version': 6, 'monitor': old}, f)
            after = Settings(self.tmp).get()['monitor']
            self.assertEqual(after['widget'], expected)
            self.assertEqual(after['metrics'], ['ram'] if compact else ['ram', 'cpu', 'gpu'])
            self.assertEqual(after['x'], x)
            self.assertNotIn('compact', after)
        settings.update({'close_to_tray': False, 'monitor': {'widget': False, 'metrics': ['gpu_temp', 'cpu']}})
        stored = Settings(self.tmp).get()
        self.assertFalse(stored['monitor']['widget'])
        self.assertFalse(stored['close_to_tray'])
        self.assertEqual(stored['monitor']['metrics'], ['gpu_temp', 'cpu'])
        stored['monitor']['metrics'].clear()
        self.assertEqual(MONITOR_DEFAULTS['metrics'], ['ram', 'cpu', 'gpu'])

    def test_settings_layout_and_preview_do_not_read_sensors(self):
        factory = Mock(side_effect=AssertionError('counter access'))
        backend = Backend(self.tmp, env={}, resources=factory)
        self.addCleanup(backend.meter.close)
        with self.assertRaises(UserError):
            backend.m_resource_layout('tray', ['cpu'], 'left', False)
        self.assertEqual(len(backend.m_resource_layout('tray', ['gpu', 'cpu'], 'left', 4)['icons']), 2)
        for k, bad in [('tray_count', 0), ('tray_count', 5), ('scale', True), ('locked', 1),
                       ('style', 'compact'), ('palette', {}), ('side', 'corner'), ('metrics', []),
                       ('metrics', ['ram', 'ram']), ('metrics', [['ram']]), ('metrics', ['path']),
                       ('metrics', list(FIELDS) + ['ram']), ('app', 'x')]:
            with self.subTest(k=k, bad=bad):
                self.assertFalse(monitor_setting(k, bad))
                with self.assertRaises(UserError):
                    backend.m_resource_settings({k: bad})
        self.assertTrue(monitor_setting('metrics', list(FIELDS)))
        factory.assert_not_called()

    def test_all_layouts_stay_inside_work_area_and_keep_order(self):
        for side in SIDES:
            for style in STYLES:
                for keys in ([k] for k in FIELDS):
                    prefs = dict(MONITOR_DEFAULTS, style=style, side=side, metrics=keys)
                    self.assertTrue(example(prefs))
                    for data in ({}, EXAMPLE):
                        w, h, _ = dimensions(prefs)
                        for op in scene(prefs, data):
                            if op[0] == 'text':
                                _, _, x, y = op[:4]
                                self.assertTrue(0 <= x <= w and 0 <= y <= h, (prefs, op))
                            if op[0] == 'line':
                                self.assertTrue(all(0 <= x <= w and 0 <= y <= h for x, y in op[3]))
                for count in range(1, len(FIELDS) + 1):
                    keys = list(FIELDS)[:count][::-1]
                    prefs = dict(MONITOR_DEFAULTS, style=style, side=side, scale=150, metrics=keys)
                    for area in [(-1280, -16, 0, 700), (0, 0, 840, 425), (0, 0, 200, 95)]:
                        x, y, w, h = layout(area, 192, prefs)
                        left, top, right, bottom = area
                        self.assertTrue(left <= x < x+w <= right and top <= y < y+h <= bottom)
                        if style == 'edge':
                            self.assertTrue(dict(top=y == top, left=x == left, bottom=y+h == bottom,
                                                 right=x+w == right)[side])
                    self.assertEqual(keys, list(FIELDS)[:count][::-1])
                    self.assertTrue(scene(prefs, EXAMPLE))

    def test_dragging_to_new_edge_or_overflow_never_resets_axis_without_reason(self):
        area = (-1920, 40, 0, 1080)
        prefs = dict(MONITOR_DEFAULTS, style='edge', x=721, y=250)
        for pt, side in [((-1928, 520), 'left'), ((-450, 65), 'top'),
                         ((-690, 1120), 'bottom'), ((-40, 416), 'right')]:
            change = drop_position(area, 144, prefs, -1110, 702, pt)
            self.assertEqual(change['side'], side)
            axis = 'y' if side in ('top', 'bottom') else 'x'
            self.assertEqual(change[axis], prefs[axis])

    def test_measurements_and_icons_are_readable_even_at_extremes(self):
        self.assertEqual(reading(EXAMPLE, 'disk'), EXAMPLE['read'] + EXAMPLE['write'])
        self.assertEqual(reading(EXAMPLE, 'used'), EXAMPLE['total'] - EXAMPLE['available'])
        self.assertIsNone(reading({'commit': 2, 'limit': 0}, 'commit_pct'))
        self.assertIsNone(reading({'read': 0}, 'disk'))
        self.assertEqual(formatted({'gpu_temp_pending': True}, 'gpu_temp'), '…')
        self.assertEqual(formatted({'battery': 0}, 'battery'), '0%')
        self.assertEqual(free_text({'available': 99}), '<1 MB')
        self.assertEqual(pressure({'level': 'watch', 'load': 'GPU 繁忙'}), ('GPU 繁忙', 'watch'))
        for value in (0, .1, .5, 1, 99.5, 100, 101, 1023, 1024, 65535, 10**9, 2**63):
            for key in ('available', 'send', 'processes'):
                self.assertIn(len(short_number({key: value}, key)), (1, 2, 3))
        self.assertEqual(short_number({'cpu': 100}, 'cpu'), '100')
        self.assertEqual(short_number({'read': 768000}, 'read'), '<1M')
        self.assertEqual(short_number({'processes': 1200}, 'processes'), '1k')
        prefs = dict(MONITOR_DEFAULTS, style='tray', metrics=list(FIELDS), tray_count=4)
        slots = list(tray_slots(prefs))
        self.assertEqual([p['metrics'][0] for p in slots], list(FIELDS)[:4])
        for i, slot in enumerate(slots, 1):
            self.assertEqual(sum(op[0] == 'line' for op in scene(slot, EXAMPLE)), i)
        self.assertEqual(len(example(prefs)['icons']), 4)

    def test_skin_contrast_for_actual_text(self):
        def luminance(color):
            def linear(start):
                n = int(color[start:start+2], 16) / 255
                return n / 12.92 if n <= .04045 else ((n + .055) / 1.055) ** 2.4
            return sum(weight * linear(i) for weight, i in zip((.2126, .7152, .0722), (0, 2, 4)))
        for name, bg, _, ink, sub, _, *accent in PALETTES.values():
            for value in (ink, sub, *accent):
                l, h = sorted((luminance(bg), luminance(value)))
                self.assertGreaterEqual((h + .05) / (l + .05), 4.5, (name, value))


class TrayTests(unittest.TestCase):
    def tray(self):
        tray = NativeTray.__new__(NativeTray)
        tray.item = _Icon(icon=123)
        tray.name, tray.brand, tray.appearance = '盘序', 123, None
        tray.notify = Mock(return_value=True)
        tray.release = Mock()
        tray.modern = True
        return tray

    def test_numeric_icons_reuse_handles_and_free_all_generations(self):
        tray, drawing = self.tray(), Mock()
        drawing.number_icon.side_effect = [201, 202]
        prefs = dict(MONITOR_DEFAULTS, style='tray')
        tray.reading(prefs, EXAMPLE, '测试', drawing)
        tray.reading(prefs, EXAMPLE, '测试', drawing)
        self.assertEqual(tray.notify.call_count, 1)
        tray.reading(prefs, EXAMPLE, '变化 ' + ' · '.join(['0'] * 180), drawing)
        self.assertLessEqual(len(tray.item.tip), 127)
        self.assertEqual(drawing.number_icon.call_count, 1)
        tray.reading(prefs, dict(EXAMPLE, ram=37), '内存 37%', drawing)
        tray.release.assert_called_once_with(201)
        tray.reset('已隐藏')
        tray.close()
        tray.close()
        self.assertEqual([c.args[0] for c in tray.release.call_args_list], [201, 202, 123])
        self.assertFalse(tray.item.icon)

    def test_recovery_when_explorer_disappears(self):
        tray = self.tray()
        tray.describe('模拟', 204)
        tray.notify.side_effect = [False, False, True]
        with self.assertRaises(OSError):
            tray.describe('新读数', 205)
        tray.close()
        self.assertEqual([c.args[0] for c in tray.release.call_args_list], [204, 205, 123])

    def test_versioned_notifications_and_fallback(self):
        tray = self.tray()
        self.assertEqual(tray.action(0x30400), 'open')
        self.assertEqual(tray.action(0x10401), 'open')
        self.assertEqual(tray.action(0x2007B), 'menu')
        self.assertEqual(tray.action(0x202), '')
        tray.modern = False
        self.assertEqual(tray.action(0x202), 'open')
        self.assertEqual(tray.action(0x205), 'menu')
        self.assertEqual(tray.action(0x200), '')

    def test_style_switch_reuses_primary_and_closes_spares(self):
        meter = NativeMeter(Mock(), demo=True, on_open=Mock())
        icons = [Mock() for _ in range(4)]
        meter._new_icon = Mock(side_effect=icons)
        meter._tray(4)
        self.assertIs(meter.tray, icons[0])
        meter._tray(1)
        meter._tray(1)
        self.assertFalse(meter._extra)
        icons[0].close.assert_not_called()
        meter._tray(0)
        for icon in icons:
            icon.close.assert_called_once()

    def test_normal_x_and_true_exit_are_distinct(self):
        controls = WindowControls()
        controls.tray = tray = Mock(visible=True, quitting=False)
        controls.confirm_exit = Mock(return_value=False)
        controls.close_to_tray = lambda: True
        event = SimpleNamespace(CloseReason='UserClosing', Cancel=False)
        controls._form_closing(Mock(), event)
        self.assertTrue(event.Cancel)
        tray.hide.assert_called_once()
        controls.confirm_exit.assert_not_called()
        for reason, quitting, reserved, hide in [('WindowsShutDown', False, False, True),
                                                  ('UserClosing', True, False, True),
                                                  ('UserClosing', False, True, True),
                                                  ('UserClosing', False, False, False)]:
            event = SimpleNamespace(CloseReason=reason, Cancel=False)
            tray.quitting = quitting
            controls.exiting = lambda: reserved
            controls.close_to_tray = lambda: hide
            controls._form_closing(Mock(), event)
            self.assertTrue(event.Cancel)
        self.assertEqual(controls.confirm_exit.call_count, 4)
        self.assertEqual(tray.restore.call_count, 4)
        tray.hide.assert_called_once()


class SensorTests(unittest.TestCase):
    def test_package_temperature_names_and_identity_must_agree(self):
        inputs = [('/intelcpu/0', 'CPU Package', 51), ('/amdcpu/0', 'Core (Tctl/Tdie)', 71.5),
                  ('/gpu/0', 'CPU Package', 99), ('/cpu/0', 'Motherboard', 91)]
        self.assertEqual(thermal.package_temperature(inputs), 71.5)
        self.assertIsNone(thermal.package_temperature(inputs[2:]))
        for x in [math.nan, math.inf, '81', True, None, -1, 0, 150.1]:
            self.assertIsNone(thermal.package_temperature([('/intelcpu/0', 'CPU Package', x)]))

    def test_graphics_closes_every_adapter_on_partial_read_and_failed_enumeration(self):
        def devices(p):
            p._obj.count = 4
            for i in range(4):
                p._obj.items[i].handle = i + 1
            return 0
        def read(p):
            self.assertEqual(p._obj.kind, 62)
            self.assertEqual(p._obj.size, ct.sizeof(thermal._Performance))
            info = thermal._Performance.from_address(p._obj.data)
            info.temperature = {1: 685, 2: 0, 3: 1510, 4: 492}[p._obj.handle]
            return int(p._obj.handle == 4)
        def closed(p):
            taken.append(p._obj.value)
        taken = []
        self.assertEqual(thermal._adapter_temperatures(devices, read, closed), [68.5])
        self.assertEqual(taken, [1, 2, 3, 4])
        taken.clear()
        self.assertFalse(thermal._adapter_temperatures(lambda p: devices(p) or 1, read, closed))
        self.assertEqual(taken, [1, 2, 3, 4])
        taken.clear()
        with self.assertRaises(OSError):
            thermal._adapter_temperatures(devices, Mock(side_effect=OSError), closed)
        self.assertEqual(taken, [1, 2, 3, 4])

    def test_stalled_or_unstartable_sensor_stops_spinning_and_does_not_fan_out(self):
        now = [200]
        sensors = thermal.Temperatures(clock=lambda: now[0])
        with patch.object(thermal.threading, 'Thread') as thread:
            self.assertTrue(sensors.sample({'cpu_temp'})['cpu_temp_pending'])
            now[0] += 8
            self.assertEqual(sensors.sample({'cpu_temp'}), {'cpu_temp': None, 'cpu_temp_pending': False})
            now[0] += 90
            self.assertFalse(sensors.sample({'cpu_temp'})['cpu_temp_pending'])
            thread.assert_called_once()
            thread.return_value.start.side_effect = RuntimeError('No thread')
            for _ in range(3):
                self.assertFalse(sensors.sample({'gpu_temp'})['gpu_temp_pending'])
            self.assertEqual(thread.call_count, 2)

    def test_on_demand_slow_or_absent_provider_does_not_overlap_or_block_others(self):
        now = [100]
        release = threading.Event()
        self.addCleanup(release.set)
        cpu = Mock(side_effect=lambda: release.wait(2) and None)
        gpu = Mock(side_effect=[64.7, OSError('failed')])
        source = thermal.Temperatures(cpu=cpu, gpu=gpu, clock=lambda: now[0])
        self.assertEqual(source.sample({'ram'}), {})
        cpu.assert_not_called()
        gpu.assert_not_called()
        self.assertTrue(source.sample({'cpu_temp'})['cpu_temp_pending'])
        for _ in range(10):
            source.sample({'cpu_temp', 'gpu_temp'})
        release.set()
        def wait():
            for _ in range(200):
                if not source._pending:
                    return
                time.sleep(.005)
            self.fail('sensor did not complete')
        wait()
        cpu.assert_called_once()
        gpu.assert_called_once()
        now[0] += 4
        self.assertEqual(source.sample({'gpu_temp'})['gpu_temp'], 64.7)
        self.assertIsNone(source.sample({'cpu_temp'})['cpu_temp'])
        now[0] += 12
        self.assertIsNone(source.sample({'gpu_temp'})['gpu_temp'])
        wait()
        source.sample({'cpu_temp', 'gpu_temp'})
        self.assertEqual(gpu.call_count, 2)
        cpu.assert_called_once()
        now[0] += 44
        source.sample({'cpu_temp', 'gpu_temp'})
        wait()
        self.assertEqual(cpu.call_count, 2)
        self.assertEqual(gpu.call_count, 2)


class ResidentTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.backend = b = Backend(self.tmp, env={'USERPROFILE': self.tmp}, resident_launcher=Mock())
        self.addCleanup(b.meter.close)
        b.meter.enabled = True
        b.window_controls.tray = self.tray = Mock(idle_ticket='test')
        b.window_controls._is_hidden = lambda: True
        b.window_controls.complete_transfer = self.close = Mock(return_value=True)

    def test_no_bridge_call_can_hide_a_visible_window(self):
        b = self.backend
        with patch('panxu.resident.prepare') as launch:
            self.assertFalse(b.m_window_idle('other', 'home', True))
            self.assertFalse(b.m_window_idle('test', 'files', True))
            self.assertFalse(b.m_window_idle('test', 'home', 1))
            b.window_controls._is_hidden = lambda: False
            self.assertFalse(b.m_window_idle('test', 'home', True))
            launch.assert_not_called()
            self.close.assert_not_called()

    def test_keep_state_with_a_session_permission_or_previous_results(self):
        b = self.backend
        with patch('panxu.resident.prepare') as launch:
            for attribute in ('scan', 'plan', 'insights', 'junk_rows', 'dups'):
                setattr(b, attribute, {})
                self.assertFalse(b.m_window_idle('test', 'home', True))
                setattr(b, attribute, None)
            with patch.object(b.resources, 'can_release', return_value=False):
                self.assertFalse(b.m_window_idle('test', 'resources', True))
            with patch.object(b.settings, 'has_session_secrets', return_value=True):
                self.assertFalse(b.m_window_idle('test', 'settings', True))
            launch.assert_not_called()
            self.assertEqual(self.tray.rest.call_count, 7)

    def test_short_update_check_defers_handoff_ready_download_stays_visible_on_restore(self):
        b = self.backend
        with patch('panxu.resident.prepare') as launch, patch.object(b.update_service, 'status') as status:
            for state, phase in [('checking', 'idle'), ('available', 'preparing')]:
                status.return_value = {'state': state, 'automatic': {'phase': phase}}
                self.assertFalse(b.m_window_idle('test', 'home', True))
            self.tray.rest.assert_not_called()
            status.return_value = {'state': 'available', 'automatic': {'phase': 'ready'}}
            self.assertFalse(b.m_window_idle('test', 'home', True))
            self.tray.rest.assert_called_once()
            launch.assert_not_called()

    def test_child_start_failure_does_not_close_and_late_restore_cancels_transfer(self):
        b = self.backend
        self.assertTrue(b._disposable())
        with patch('panxu.resident.prepare', side_effect=OSError), self.assertLogs('panxu.api', level='WARNING'):
            self.assertFalse(b.m_window_idle('test', 'home', True))
        self.close.assert_not_called()
        with patch('panxu.resident.prepare') as launch:
            self.close.return_value = False
            self.assertFalse(b.m_window_idle('test', 'home', True))
            self.close.assert_called_once_with('test')
            launch.return_value.finish.assert_called_once_with(False)
            self.assertFalse(b.jobs.exiting)
            self.assertIsNone(b.transfer)
            self.assertFalse(b.update_service._parking)
            self.close.return_value = True
            self.assertTrue(b.m_window_idle('test', 'home', True))
            self.assertIs(b.transfer, launch.return_value)
            self.assertTrue(b.jobs.exiting)
            self.assertTrue(b.update_service._parking)
            launch.return_value.finish.assert_called_once_with(False)

    def test_reopened_during_launch_does_not_get_closed(self):
        prepared = Mock()
        def launch(*args):
            self.tray.idle_ticket = 'different'
            return prepared
        with patch('panxu.resident.prepare', side_effect=launch):
            self.assertFalse(self.backend.m_window_idle('test', 'resources', True))
        self.close.assert_not_called()
        prepared.finish.assert_called_once_with(False)
        self.tray.rest.assert_not_called()

    def test_restore_uses_numeric_allowlist_with_size_range_monotonic_and_age_checks(self):
        data = dict(EXAMPLE, path='private.txt', app='not attached', grant='blocked', pid=999, commit=None)
        binary = resident.encode('resources', [(t, data) for t in [1, 900, 980, 985, 989]])
        self.assertNotIn(b'private', binary)
        page, result = resident.decode(binary, 1000)
        self.assertEqual(page, 'resources')
        self.assertEqual([point[0] for point in result], [980, 985, 989])
        self.assertNotIn('app', result[0][1])
        self.assertNotIn('commit', result[-1][1])
        self.assertFalse(self.backend.resources._latest)
        for k, bad in [('cpu', 200), ('total', 0), ('ram', -1), ('gpu', True),
                       ('battery', 101), ('gpu_temp', 800), ('dedicated', 'data')]:
            with self.subTest(k=k):
                payload = resident.encode('settings', [(905, {**EXAMPLE, k: bad})])
                self.assertEqual(resident.decode(payload, 1000), ('home', []))
        for bad in [b'xxx', b'[1, null]', b'[-1, []]', b'[true, []]', b'[1, [[1]]]', b'\xff',
                    resident.encode('settings', [(950, EXAMPLE), (920, EXAMPLE)])]:
            self.assertEqual(resident.decode(bad, 1000), ('home', []))
        self.assertIsNone(resident.receive('a/' + '0' * 32))
        self.assertIsNone(resident.receive(None))

    @unittest.skipUnless(os.name == 'nt', 'Windows named mapping')
    def test_short_lived_graph_mapping_commits_or_aborts_without_files(self):
        for commit in (True, False):
            rows, threads = [], []
            def launch(ticket):
                t = threading.Thread(target=lambda: rows.append(resident.receive(ticket)), daemon=True)
                t.start()
                threads.append(t)
            transfer = resident.prepare(launch, 'resources', [(time.monotonic(), EXAMPLE)], lambda: True)
            self.assertFalse(rows)
            transfer.finish(commit)
            transfer.finish(not commit)
            threads[-1].join(3)
            self.assertFalse(threads[-1].is_alive())
            if commit:
                self.assertEqual(rows[0][0], 'resources')
                self.assertEqual(rows[0][1][0][1]['ram'], EXAMPLE['ram'])
            else:
                self.assertEqual(rows, [None])


class InsightTests(TempDirTest):
    def setUp(self):
        super().setUp()
        self.now = 300
        self.monitor = m = ResourceMonitor(Settings(self.tmp), sandbox.DemoResources, lambda: self.now)
        self.addCleanup(m.stop)
        m.configure({'metrics': ['ram', 'gpu_temp', 'cpu_temp']})
        for at in range(0, 301, 5):
            m._reading(at, dict(EXAMPLE, cpu=10 if at < 240 else 20,
                                gpu=None if at == 290 else 50, path='private', pid=8712))

    def test_only_selected_current_chart_and_relevant_temperature(self):
        m = self.monitor
        small = m.preview('cpu', 60)['about']
        large = m.preview('gpu', 300)['about']
        self.assertEqual(small['最近观测时长'], '60 秒')
        self.assertEqual(small['CPU 样本均值'], '20.0%')
        self.assertIn('CPU 封装温度', small)
        self.assertNotIn('可读 GPU 最高主温度', small)
        self.assertEqual(large['图表范围'], '近 5 分钟')
        self.assertEqual(large['该项有效采样'], '60 / 61 次')
        self.assertEqual(large['GPU 样本均值'], '50.0%')
        self.assertNotIn('该项最近 3 次', large)
        self.assertIn('可读 GPU 最高主温度', large)
        self.assertNotIn('private', str(large))
        self.assertNotIn('8712', str(large))
        m.configure({'metrics': ['ram']})
        self.assertNotIn('可读 GPU 最高主温度', m.preview('gpu', 300)['about'])
        self.assertEqual(m.preview('disk', 60)['about']['磁盘读写 样本均值'], '30.00 MiB/s')
        self.assertEqual(m.preview('net', 60)['about']['网络收发 样本均值'], '6.50 MiB/s')
        for key, span in [('cpu', 59), ('gpu', True), ('cpu', 60.0), ('name', 60), ([], 300)]:
            with self.assertRaises(UserError):
                m.preview(key, span)

    def test_icon_fallback_does_not_probe_incomplete_or_remote_process_paths(self):
        with patch('panxu.winapi.drive_type') as drive:
            for path in (None, '', 1000, r'\\server\share\app.exe', r'd:app.exe', r'c:\test.exe:stream.exe'):
                self.assertIsNone(WindowsSource.icon_path(SimpleNamespace(image=path, protected='')))
            self.assertIsNone(WindowsSource.icon_path(SimpleNamespace(image=r'C:\test.exe', protected='identity')))
        drive.assert_not_called()

    def test_icons_only_accept_live_tokens_and_skip_restricted_paths(self):
        monitor = self.monitor
        monitor._start = lambda: None
        monitor.status()
        monitor._tick(self.now, True)
        row = monitor.status()['apps'][0]
        source, extract = monitor._source, Mock(return_value='data:image/png;base64,ok')
        self.assertEqual(monitor.icons([row['token']], extract), {})
        source.icon_path = Mock(return_value=None)
        self.assertEqual(monitor.icons(['fake', row['token']], extract), {})
        source.icon_path.assert_called_once()
        extract.assert_not_called()
        source.icon_path.return_value = 'local-fixture'
        self.assertEqual(list(monitor.icons([row['token'], row['token']], extract)), [row['token']])
        extract.assert_called_once_with('local-fixture')
        with self.assertRaises(UserError):
            monitor.icons(['a'] * 17, extract)
        with self.assertRaises(UserError):
            monitor.icons([{}], extract)
        monitor.leave()
        self.assertEqual(monitor.icons([row['token']], extract), {})
