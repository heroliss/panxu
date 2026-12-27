"""Administrator check-up policies, using only a temporary Windows layout."""
import os
from unittest.mock import patch

from helpers import TempDirTest
from panxu import checkup, junk, paths
from panxu.knowledge import Knowledge
from panxu.scanner import SpaceScan


class AdminReviewTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.env = self.posix_env()
        self.engine = junk.JunkEngine(self.env, admin=True, processes=set())
        self.policy = paths.ProtectionPolicy(self.env, allowed_roots=[self.tmp], drive_roots=[self.tmp])
        self.delivery = 'Windows/ServiceProfiles/NetworkService/AppData/Local/Microsoft/Windows/DeliveryOptimization/Cache/'

    def test_windows_update_is_explained_and_has_no_delete_rule(self):
        package = self.make('Windows/SoftwareDistribution/Download/pending/update.msu', 100, 12)
        self.assertNotIn('wu_download', junk.RULES_BY_ID)
        scan = SpaceScan(self.tmp).run()
        plan = checkup.PlanBuilder(self.policy, Knowledge(self.env))
        plan.add_info(scan, self.env)
        info = next(it for it in plan.items if it['title'] == 'Windows 更新下载')
        self.assertEqual((info['action'], info['group'], info['selected'], info['size']), ('none', 'info', False, 100))
        self.assertEqual(info['actions'][0]['arg'], 'storage')
        self.assertEqual(self.engine.clean(['wu_download'])['freed'], 0)
        self.assertTrue(os.path.isfile(package))

    def test_windows_reports_and_cbs_logs_never_include_queued_or_unrelated_data(self):
        wer = 'ProgramData/Microsoft/Windows/WER/'
        cbs = 'Windows/Logs/CBS/'
        keep = [self.make(wer + n, 120, 30) for n in (
            'ReportQueue/r/Report.wer', 'Temp/pending.wer', 'ReportArchive/p/dump.dmp', 'ReportArchive/p/info.xml')]
        keep.append(self.make(wer + 'ReportArchive/p/fresh.wer', 20, 2))
        keep.extend(self.make(cbs + n, 53, 30) for n in (
            'CBS.log', 'CbsPersist_notes.log', 'CbsPersist_20260901093011.txt', 'CbsPersist_20260901093011.log.bak'))
        old = [self.make(wer + 'ReportArchive/p/Report.wer', 19, 15),
               self.make(cbs + 'CbsPersist_20260901093011.cab', 17, 15),
               self.make(cbs + 'cbspersist_20260901093012.LOG', 15, 15)]
        rows = self.engine.scan(['wer', 'cbs_logs'])
        self.assertEqual({x['id']: x['size'] for x in rows}, {'wer': 19, 'cbs_logs': 32})
        self.assertEqual(self.engine.clean(['wer', 'cbs_logs'])['freed'], 51)
        self.assertTrue(all(os.path.isfile(p) for p in keep))
        self.assertTrue(all(not os.path.exists(p) for p in old))

    def test_os_managed_folders_are_read_only_and_need_actual_measurements(self):
        self.env['SystemDrive'] = self.tmp
        for folder in ('Windows/Installer', 'Windows/System32/DriverStore', 'Recovery',
                       '$WinREAgent', 'ProgramData/Package Cache'):
            self.make(folder + '/storage.dat', 120, 40)
        plan = checkup.PlanBuilder(self.policy, Knowledge(self.env), threshold=0)
        with patch.object(checkup, 'INFO_MIN', 50):
            plan.add_info(None, self.env)
            self.assertFalse(plan.items)
            plan.add_info(SpaceScan(self.tmp).run(), self.env)
        self.assertEqual({i['title'] for i in plan.items},
                         {'安装程序缓存', '驱动程序库', '系统恢复环境', '恢复环境更新临时目录', '安装包缓存'})
        for it in plan.items:
            self.assertEqual((it['group'], it['action'], it['selected']), ('info', 'none', False))
            self.assertTrue(it['advice'])
            self.assertTrue(all(a.get('arg') == 'apps' for a in it['actions']))

    def test_diagnostic_and_system_tools_are_manual_even_at_zero_threshold(self):
        system_tools = {r.id for r in junk.RULES if r.mode != 'files'}
        self.assertLessEqual(system_tools, checkup.NEVER_AUTO_RULES)
        for rid in ('wer', 'cbs_logs', 'delivery_opt', 'upgrade_leftovers', 'gradle', 'browser_downloads'):
            with self.subTest(rid=rid):
                row = {'id': rid, 'size': 100, 'available': True, 'stale_bytes': 100}
                builder = checkup.PlanBuilder(self.policy, threshold=0)
                builder.add_junk([row])
                it = builder.items[0]
                self.assertFalse(it['eligible'] or it['selected'])
                self.assertTrue(it['hold_reason'])
                self.assertFalse(junk.RULES_BY_ID[rid].default)

    def test_empty_delivery_cache_is_not_an_executable_saving(self):
        row = self.engine.scan(['delivery_opt'])[0]
        self.assertFalse(row['available'])
        with patch.object(self.engine, '_run_command') as run:
            result = self.engine.clean(['delivery_opt'])
        self.assertTrue(result['rules'][0]['skipped'])
        run.assert_not_called()

    def test_delivery_cache_command_requires_current_unchanged_review(self):
        self.make(self.delivery + 'one/a', 52, 3)
        with patch.object(self.engine, '_run_command') as run, patch('panxu.junk.disk_free', return_value=0):
            self.assertTrue(self.engine.clean(['delivery_opt'])['rules'][0]['skipped'])
            row = self.engine.scan(['delivery_opt'])[0]
            self.assertTrue(row['available'])
            self.make(self.delivery + 'one/added', 18)
            self.assertTrue(self.engine.clean(['delivery_opt'])['rules'][0]['skipped'])
            run.assert_not_called()
            self.engine.scan(['delivery_opt'])
            folder = os.path.join(self.tmp, self.delivery, 'one')
            os.rename(os.path.join(folder, 'added'), os.path.join(folder, 'replaced'))
            self.assertTrue(self.engine.clean(['delivery_opt'])['rules'][0]['rescan'])
            run.assert_not_called()
            self.engine.scan(['delivery_opt'])
            self.assertFalse(self.engine.clean(['delivery_opt'])['rules'][0]['skipped'])
            run.assert_called_once()
