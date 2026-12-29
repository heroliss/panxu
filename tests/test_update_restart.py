"""Only an idempotent Explorer lookup can repeat. Never replay an update request."""
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from panxu import update_restart as restart
from panxu.updater import UpdateError


class DesktopRestartTest(unittest.TestCase):
    def setUp(self):
        self.exe = Path('test copy') / 'PanXu.exe'
        self.args = '--apply-update ' + 'a' * 32 + '.' + 'b' * 32
        self.store = SimpleNamespace(elevated=lambda: True, installation=SimpleNamespace(root=self.exe.parent))
        self.pending = SimpleNamespace(token='b' * 32)
        self.lookup = self.enterContext(patch.object(restart, '_desktop_application'))
        self.execute = self.enterContext(patch.object(restart, '_member'))
        self.pause = self.enterContext(patch.object(restart.time, 'sleep'))
        self.signal = self.enterContext(patch.object(restart, '_Signal'))
        self.go = self.signal.return_value

    def test_cold_desktop_then_found_launches_exactly_once(self):
        shell = object()
        self.lookup.side_effect = [restart._DesktopUnavailable(1), shell]
        restart._desktop_start(self.exe, self.args)
        self.assertEqual(self.lookup.call_count, 2)
        self.pause.assert_called_once_with(.15)
        self.execute.assert_called_once_with(shell, 'ShellExecute', str(self.exe), self.args,
                                             str(self.exe.parent), 'open', 1)

    def test_eventual_ready_and_missing_dispatch_are_bounded(self):
        self.lookup.side_effect = [restart._DesktopUnavailable(c) for c in (0, -2147483638, 0x8001010A)] + [object()]
        restart._desktop_start(self.exe, self.args)
        self.assertEqual(self.pause.call_args_list, [call(delay) for delay in restart._DESKTOP_DELAYS])
        self.assertLess(sum(restart._DESKTOP_DELAYS), 2)
        self.execute.assert_called_once()

    def _offer(self):
        with patch.object(restart.sys, 'frozen', True, create=True), patch.object(
                restart.sys, 'executable', str(self.exe)), patch.object(restart.winapi, 'simulation', return_value=None):
            return restart.offer(self.store, self.pending)

    def test_desktop_remains_unavailable_keeps_the_window_and_drops_the_signal(self):
        self.lookup.side_effect = restart._DesktopUnavailable(1)
        with self.assertLogs(restart.log, logging.WARNING) as logged, self.assertRaisesRegex(UpdateError, '资源管理器'):
            self._offer()
        self.assertIn('0x00000001', logged.output[0])
        self.assertEqual(self.lookup.call_count, 4)
        self.assertEqual(self.pause.call_count, 3)
        self.execute.assert_not_called()
        self.go.close.assert_called_once()
        self.go.send.assert_not_called()

    def test_access_denied_and_missing_interface_never_retry(self):
        for code in (0x80070005, 0x80004002):
            self.lookup.side_effect = restart._DesktopUnavailable(code)
            with self.assertRaises(restart._DesktopUnavailable):
                restart._desktop_start(self.exe, self.args)
        self.assertEqual(self.lookup.call_count, 2)
        self.pause.assert_not_called()
        self.execute.assert_not_called()

    def test_launch_exception_cannot_replay_command_or_log_ticket(self):
        self.execute.side_effect = OSError(self.args)
        with self.assertLogs(restart.log, logging.WARNING) as logged, self.assertRaisesRegex(UpdateError, '未能启动更新进程'):
            self._offer()
        self.assertNotIn(self.pending.token, ''.join(logged.output))
        self.lookup.assert_called_once()
        self.execute.assert_called_once()
        self.pause.assert_not_called()
        self.go.close.assert_called_once()

    def test_unacknowledged_launch_is_distinct_and_does_not_retry(self):
        start = Mock()
        with self.assertLogs(restart.log, logging.WARNING), self.assertRaisesRegex(UpdateError, '未及时确认'):
            restart.offer(self.store, self.pending, start=start, timeout=0)
        start.assert_called_once()
        self.go.close.assert_called_once()
        self.go.send.assert_not_called()

    def test_non_elevated_window_uses_one_normal_launch(self):
        self.store.elevated = lambda: False
        self.go.wait.return_value = True
        with patch.object(restart.winapi, 'shell_execute', return_value=True) as launch:
            self.assertIs(self._offer(), self.go)
        launch.assert_called_once()
        self.lookup.assert_not_called()
        self.execute.assert_not_called()
