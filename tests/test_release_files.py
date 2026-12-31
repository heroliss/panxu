import os
from pathlib import Path
import tempfile
import unittest

from panxu import installation
from tools import release_audit as audit, release_files as release


class ReleaseInventoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.source = root / 'frozen'
        self.package = root / 'out'
        self.out = root / 'payload.nsh'
        for name in ('PanXu.exe', 'PanXu.exe.config', 'QuickStart.html', 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md',
                     '_internal/pythonnet/runtime/Python.Runtime.dll', '_internal/webview/lib/WebView2Loader.dll',
                     '_internal/pythonnet/runtime/System.Buffers.dll', '_internal/pythonnet/runtime/netstandard.dll',
                     '_internal/pythonnet/runtime/Microsoft.Win32.Primitives.dll', '_internal/VCRUNTIME140.dll',
                     '_internal/webview/lib/pywebview-android.jar', '_internal/webview/lib/WebBrowserInterop.x86.dll',
                     '_internal/clr_loader/ffi/dlls/x86/ClrLoader.dll', '_internal/clr_loader/ffi/dlls/amd64/ClrLoader.dll',
                     '_internal/webview/lib/runtimes/win-x86/native/WebView2Loader.dll',
                     '_internal/ucrtbase.dll', '_internal/api-ms-win-test.dll', 'licenses/example/LICENSE.txt'):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('example', encoding='utf-8')

    def test_exact_inventory_is_shared_by_setup_and_uninstall(self):
        release.stage(self.source, self.package)
        release.inventory(self.package, self.out)
        script = self.out.read_text('utf-8-sig')
        self.assertIn(f'!define PX_SWAP_LIMIT {installation.SWAP_DIR_UNITS}\n', script)
        for name in ('System.Buffers.dll', 'netstandard.dll', 'Microsoft.Win32.Primitives.dll',
                     'api-ms-win-test.dll', 'ucrtbase.dll', 'pywebview-android.jar', 'WebBrowserInterop.x86.dll',
                     'x86\\ClrLoader.dll'):
            self.assertNotIn(name, script)
        for name in ('VCRUNTIME140.dll', 'Python.Runtime.dll', 'WebView2Loader.dll', 'LICENSE.txt', 'QuickStart.html'):
            self.assertIn(name, script)
        count = len(list(release.files(self.package)))
        self.assertEqual(script.count('  File "'), count)
        self.assertEqual(script.count('  Delete "'), count)
        self.assertEqual(script.count('  !insertmacro PXGuardFile "'), count)
        self.assertEqual(script.count('  !insertmacro PXCheckLength "'), count)
        self.assertIn('!insertmacro PXCheckLength "$Stage\\QuickStart.html" 7', script)
        self.assertNotIn('RMDir /', script)
        self.assertNotIn('*', script)
        self.assertIn('File "${PX_PAYLOAD}\\PanXu.exe"', script)
        self.assertIn('amd64\\ClrLoader.dll', script)
        self.assertIn('win-x86\\native\\WebView2Loader.dll', script)
        self.assertLess(script.index('RMDir "$Work\\_internal\\pythonnet\\runtime"'),
                        script.index('RMDir "$Work\\_internal"'))
        with self.assertRaises(ValueError):
            release.stage(self.source, self.package)

    def test_automatic_update_requires_coverage_without_adopting_previous_files(self):
        previous = self.source.parent / 'previous'
        release.stage(self.source, previous)
        marker = Path('_internal/example.dist-info/REQUESTED')
        (previous / marker).parent.mkdir()
        (previous / marker).touch()
        release.manifest(previous, '2.14.1')
        release.stage(self.source, self.package)
        (self.package / 'feature.js').write_text('new')
        release.manifest(self.package, '2.15.0')
        with self.assertRaisesRegex(ValueError, 'Automatic update would reject.*REQUESTED'):
            release.inventory(self.package, self.out, previous)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.package / marker).exists())
        (self.package / marker).parent.mkdir()
        (self.package / marker).touch()
        (self.package / 'PanXu.files.json').unlink()
        release.manifest(self.package, '2.15.0')
        release.inventory(self.package, self.out, previous)
        self.assertIn('feature.js', self.out.read_text('utf-8-sig'))
        self.assertEqual(self.out.read_text('utf-8-sig').count('  Delete "'), len(list(release.files(self.package))))

    def test_preflight_rejects_missing_or_modified_reference_inventory(self):
        previous = self.source.parent / 'previous'
        release.stage(self.source, previous)
        release.stage(self.source, self.package)
        with self.assertRaisesRegex(ValueError, 'previous official ZIP'):
            release.inventory(self.package, self.out, previous)
        release.manifest(previous, '2.14.1')
        (previous / 'extra.txt').write_text('user data')
        with self.assertRaisesRegex(ValueError, 'complete indexed portable'):
            release.inventory(self.package, self.out, previous)
        self.assertFalse(self.out.exists())

    def test_future_payloads_must_fit_the_rollback_path_budget(self):
        release.stage(self.source, self.package)
        for relative in ['x' * 86, ('x' * 74) + '/x']:
            with self.subTest(relative=relative):
                extra = self.package / relative
                extra.parent.mkdir(exist_ok=True)
                extra.write_bytes(b'x')
                with self.assertRaisesRegex(ValueError, 'path too long'):
                    release.inventory(self.package, self.out)
                self.assertFalse(self.out.exists())
                extra.unlink()

    def test_missing_offline_guide_is_incomplete(self):
        release.stage(self.source, self.package)
        (self.package / 'QuickStart.html').unlink()
        with self.assertRaisesRegex(ValueError, 'Incomplete application'):
            release.inventory(self.package, self.out)

    def test_no_data_or_nsis_macros_in_source_names(self):
        for name in ('chatgpt.dpapi', 'settings.json', 'secrets.json', '$INSTDIR', 'a!b.nsi', 'panxu.log',
                     'Duplicate-Index-v1.bin', 'px-dup-incomplete.part'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                source = Path(folder).resolve()
                (source / name).write_bytes(b'no')
                with self.assertRaisesRegex(ValueError, 'Unexpected package file name'):
                    list(release.files(source))

    def test_no_hardlinks_and_no_folder_overlap(self):
        with self.assertRaises(ValueError):
            release.stage(self.source, self.source / 'app')
        os.link(self.source / 'LICENSE', self.source / 'alias.txt')
        with self.assertRaises(ValueError):
            release.stage(self.source, self.package)

    def test_notice_audit_rejects_undeclared_duplicate_and_changed_bytes(self):
        paths = list(release.files(self.source))
        path = self.source / 'licenses/example/LICENSE.txt'
        entry = {'path': 'licenses/example/LICENSE.txt', 'bytes': path.stat().st_size, 'sha256': audit.digest(path)}
        audit.verify_notices(self.source, paths, {'files': [entry]})
        for records in ([], [entry, entry], [entry, dict(entry, path='licenses/unknown')]):
            with self.subTest(count=len(records)), self.assertRaises(ValueError):
                audit.verify_notices(self.source, paths, {'files': records})
        path.write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'notice changed'):
            audit.verify_notices(self.source, paths, {'files': [entry]})

    def test_checked_in_license_inventory_matches_each_notice(self):
        import json
        root = Path(__file__).resolve().parents[1]
        paths = [p.relative_to(root) for p in (root / 'licenses').rglob('*') if p.is_file()]
        manifest = json.loads((root / audit.MANIFEST).read_text('utf-8'))
        audit.verify_notices(root, paths, manifest)
        self.assertTrue(manifest['binary_inventory'])
        for binary in manifest['binary_inventory']:
            self.assertFalse(release.omit(Path(binary['path'])))
