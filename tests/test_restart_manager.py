"""Windows integration on a disposable file, without using any app data."""
import subprocess
import sys
import unittest

from helpers import TempDirTest
from panxu import winapi


@unittest.skipUnless(winapi.IS_WINDOWS, 'Windows Restart Manager')
class RestartManagerTest(TempDirTest):
    def test_repeated_queries_with_a_live_handle(self):
        path = self.make('cache/index', 32)
        code = ('import sys\n'
                'with open(sys.argv[1], "rb"):\n'
                '    print("ready", flush=True)\n'
                '    sys.stdin.read(1)\n')
        with subprocess.Popen([sys.executable, '-I', '-c', code, path],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              creationflags=winapi.CREATE_NO_WINDOW) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), 'ready')
                self.assertIs(winapi.can_open_exclusive(path), False)
                first = winapi.programs_using([path])
                if first is None:
                    self.skipTest('Restart Manager unavailable on this host')
                self.assertTrue(first)
                self.assertEqual(winapi.programs_using([path]), first)
            finally:
                proc.communicate('x', timeout=15)
        self.assertTrue(winapi.can_open_exclusive(path))
