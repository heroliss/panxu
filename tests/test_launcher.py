"""Run the checkout launcher against a fake entry point in an isolated folder."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(os.name == 'nt', 'Windows command file')
class LauncherTest(unittest.TestCase):
    def test_source_path_and_argument_quoting(self):
        with tempfile.TemporaryDirectory(prefix='PanXu launch ! ') as folder:
            work = Path(folder)
            script = Path(__file__).resolve().parents[1] / '启动盘序.cmd'
            shutil.copyfile(script, work / script.name)
            for name in ('webview', 'psutil', 'cryptography'):
                (work / f'{name}.py').touch()
            (work / 'jwt.py').write_text(
                "class algorithms:\n    def get_default_algorithms(): return {'RS256': 1}\n", encoding='ascii')
            (work / 'run.py').write_text(
                "import json, sys, pathlib\n"
                "pathlib.Path('args.tmp').write_text(json.dumps([sys.executable, *sys.argv[1:]]))\n"
                "pathlib.Path('args.tmp').rename('args.json')\n", encoding='ascii')
            directory = Path(sys.executable).parent
            env = os.environ.copy()
            env.pop('PYTHONPATH', None)
            env['PATH'] = os.pathsep.join((str(directory), str(Path(env['SYSTEMROOT']) / 'System32')))
            command = f'"{env["COMSPEC"]}" /d /s /c "call {script.name} --sandbox "test sample !""'
            result = subprocess.run(command, cwd=work, env=env, timeout=15, input=b'y', capture_output=True)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            sent = work / 'args.json'
            deadline = time.monotonic() + 8
            while not sent.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(sent.exists(), 'launcher did not invoke the test entry point')
            executable, *args = json.loads(sent.read_text())
            windowed = directory / 'pythonw.exe'
            self.assertEqual(Path(executable), windowed if windowed.exists() else Path(sys.executable))
            self.assertEqual(args, ['--sandbox', 'test sample !'])
