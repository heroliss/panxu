import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

WIN_ENV = {
    'SystemDrive': 'C:', 'SystemRoot': 'C:\\Windows', 'ProgramFiles': 'C:\\Program Files',
    'ProgramFiles(x86)': 'C:\\Program Files (x86)', 'ProgramData': 'C:\\ProgramData',
    'USERPROFILE': 'C:\\Users\\alice', 'LOCALAPPDATA': 'C:\\Users\\alice\\AppData\\Local',
    'APPDATA': 'C:\\Users\\alice\\AppData\\Roaming', 'TEMP': 'C:\\Users\\alice\\AppData\\Local\\Temp',
    'LOCALLOW': 'C:\\Users\\alice\\AppData\\LocalLow', 'PUBLIC': 'C:\\Users\\Public',
}


def age(path, days):
    """Make a file look ``days`` old (on Windows the creation time counts too, see fsops.age_time)."""
    from panxu import winapi
    t = time.time() - days * 86400
    winapi.set_file_times(path, created=t, modified=t, accessed=t)


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='panxu-test-')
        # Registered first, run last, after each test's jobs and patches have stopped.
        self.addCleanup(self._remove_fixture, self.tmp, os.lstat(self.tmp))

    @staticmethod
    def _remove_fixture(root, identity):
        from panxu import fsops
        # Windows indexers can briefly hold a sparse file during teardown.
        for delay in (0, 0.05, 0.2):
            if not os.path.lexists(root):
                return
            if delay:
                time.sleep(delay)
            if (not os.path.basename(root).startswith('panxu-test-') or fsops.path_is_link(root)
                    or os.path.dirname(os.path.realpath(root)) != os.path.realpath(tempfile.gettempdir())
                    or not os.path.samestat(identity, os.lstat(root))):
                raise RuntimeError('test directory changed during cleanup')
            if delay:
                fsops.delete_path(root)
            else:
                shutil.rmtree(root, ignore_errors=True)
        if os.path.lexists(root):
            raise RuntimeError('test directory is still in use: ' + root)

    def make(self, rel, size=10, age_days=0):
        path = os.path.join(self.tmp, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(b'x' * size)
        if age_days:
            age(path, age_days)
        return path

    def posix_env(self):
        """An environment whose bases live in the temp dir (as Windows-style strings for paths.expand)."""
        home = os.path.join(self.tmp, 'Users', 'alice')
        return {
            'SystemDrive': self.tmp, 'SystemRoot': os.path.join(self.tmp, 'Windows'),
            'ProgramData': os.path.join(self.tmp, 'ProgramData'), 'USERPROFILE': home,
            'LOCALAPPDATA': os.path.join(home, 'AppData', 'Local'), 'APPDATA': os.path.join(home, 'AppData', 'Roaming'),
            'TEMP': os.path.join(home, 'AppData', 'Local', 'Temp'), 'LOCALLOW': os.path.join(home, 'AppData', 'LocalLow'),
        }
