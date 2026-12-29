"""The end-user demo must be useful without the developer stress dataset."""
import hashlib
import os
from pathlib import Path
from unittest.mock import patch

from helpers import TempDirTest
from panxu import sandbox
from panxu.api import Backend, Bridge
from panxu.app import prepare_sandbox
from tools.sandbox_e2e import Run


class DesktopDemoTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.addCleanup(sandbox.deactivate)
        self.root = Path(self.tmp, '体验文件夹')
        self.sb, data = prepare_sandbox(str(self.root))
        self.backend = Backend(data, sandbox=self.sb)
        self.addCleanup(self.backend.jobs.stop)
        self.run_demo = Run(Bridge(self.backend))

    def assert_bounded(self):
        files = [f for d in self.sb.drive_roots for f in Path(d).rglob('*') if f.is_file()]
        self.assertGreater(len(files), 20)
        self.assertLessEqual(sum(p.stat().st_size for p in files), 48 * sandbox.MB)
        self.assertLessEqual(max(p.stat().st_size for p in files), 9 * sandbox.MB)
        self.assertFalse({f.suffix.lower() for f in files} & {
            '.exe', '.dll', '.sys', '.msi', '.msu', '.bat', '.cmd', '.js', '.ps1', '.vbs', '.jar', '.lnk'})
        return {str(p.relative_to(self.root)) for p in files}

    def test_desktop_samples_and_rebuild_need_no_sparse_files_or_programs(self):
        expected = self.assert_bounded()
        startup = {r['name']: r for r in self.run_demo.call('startup_list')}
        self.assertTrue(startup['QuickViewHelper']['exists'])
        self.assertFalse(os.path.isfile(startup['QuickViewHelper']['exe']))
        self.assertFalse(self.sb.has_program(os.path.join(self.tmp, 'QuickView.exe')))
        self.assertTrue(startup['QuickViewHelper']['publisher'].startswith('Fastview'))
        with patch('panxu.winapi.make_sparse', side_effect=AssertionError('disk image created')):
            self.run_demo.call('sandbox_reset')
        self.assertEqual(expected, self.assert_bounded())
        with self.assertRaisesRegex(RuntimeError, '休眠文件'):
            self.sb.set_hibernate(True)
        self.assertFalse(Path(self.sb.native('C/hiberfil.sys')).exists())

    def test_local_checkup_of_different_names_has_one_protected_copy_and_a_verifiable_digest(self):
        with patch('panxu.ai_client.send', side_effect=AssertionError('unexpected network request')):
            plan = self.run_demo.wait('checkup', options={'use_ai': False})
        self.assertFalse(any(item['selected'] and item.get('personal') for item in plan['items']))
        group = next(i for i in plan['items'] if len(i.get('dup_files', [])) == 3)
        self.assertFalse(group['selected'])
        self.assertTrue(group['keep'].endswith('封面.png'))
        self.assertNotIn(group['keep'], group['paths'])
        for member in group['dup_files']:
            content = Path(member['path']).read_bytes()
            self.assertEqual(len(content), round(8.4 * sandbox.MB))
            self.assertEqual(hashlib.blake2b(content, digest_size=20).hexdigest(), group['content_id'])
            if member['path'] == group['keep']:
                self.assertEqual(2, member['refs']['count'])
        self.assertEqual(0, plan['coverage']['duplicates']['deferred_files'])

    def test_demo_can_uninstall_and_restore_virtual_apps_without_program_files(self):
        item = next(i for i in self.run_demo.call('apps_list')['apps'] if i['name'] == '快看图大师')
        action = self.run_demo.call('app_uninstall', app_id=item['id'])
        self.assertTrue(action['simulated'])
        self.assertFalse(any(i['id'] == item['id'] for i in self.run_demo.call('apps_list', fresh=True)['apps']))
        self.run_demo.call('sandbox_reset')
        self.assertTrue(any(i['id'] == item['id'] for i in self.run_demo.call('apps_list', fresh=True)['apps']))
        self.assert_bounded()
