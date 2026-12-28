from pathlib import Path
import time
from unittest.mock import patch

from helpers import TempDirTest
from panxu import view_cache


class PrivateStorageTest(TempDirTest):
    def test_blank_session_clean_shutdown_and_existing_data_untouched(self):
        old = Path(self.tmp) / 'webview-admin'
        old.mkdir()
        example = old / 'keep.txt'
        example.write_bytes(b'preserve')
        with view_cache.private_storage(self.tmp, True) as p:
            active = Path(p)
            self.assertTrue(active.is_dir())
            self.assertNotEqual(active, old)
            with view_cache.private_storage(self.tmp, False) as other:
                self.assertNotEqual(p, other)
            self.assertFalse(Path(other).parent.exists())
        self.assertFalse(active.parent.exists())
        view_cache.sweep(self.tmp, True, time.time() + 100000)
        self.assertEqual(example.read_bytes(), b'preserve')

    def test_expire_only_same_privilege_crashed_session_with_matching_owner(self):
        with view_cache.private_storage(self.tmp, False) as path:
            p = Path(path)
            (p / 'EBWebView').mkdir()
            (p / 'EBWebView' / 'cache.dat').write_bytes(b'test browser cache')
        later = time.time() + 100000
        view_cache.sweep(self.tmp, False)
        view_cache.sweep(self.tmp, True, later)
        self.assertTrue(p.is_dir())
        view_cache.sweep(self.tmp, False, later)
        self.assertFalse(p.parent.exists())

    def test_unknown_or_redirected_directories_are_kept(self):
        for location in ('folder', 'profile', 'owner'):
            with view_cache.private_storage(self.tmp, False) as path:
                p = Path(path)
                (p / 'EBWebView').mkdir()
                doc = {'folder': p.parent / 'keep', 'profile': p / 'keep',
                       'owner': p.parent / '.panxu-private-view'}[location]
                doc.write_bytes(b'not cache')
            view_cache.sweep(self.tmp, False, time.time() + 100000)
            self.assertEqual(doc.read_bytes(), b'not cache')
        with patch('panxu.view_cache.fsops.has_reparse_ancestor', return_value=True):
            with view_cache.private_storage(self.tmp, False) as path:
                self.assertIsNone(path)
