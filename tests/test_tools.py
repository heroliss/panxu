import importlib.util
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from helpers import ROOT, WIN_ENV, TempDirTest

_spec = importlib.util.spec_from_file_location('real_check', os.path.join(ROOT, 'tools', 'real_check.py'))
real_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_check)

LOCAL = WIN_ENV['LOCALAPPDATA']
HOME = WIN_ENV['USERPROFILE']


def item(**kw):
    base = {'id': 'x', 'title': 't', 'group': 'review', 'category': 'c', 'kind': 'paths', 'action': 'recycle',
            'selected': False, 'paths': [], 'size': 0, 'blocked': None, 'score': 50, 'basis': ['b']}
    return {**base, **kw}


class PackageTest(TempDirTest):
    def test_download_smoke_requires_the_actual_window_and_unchanged_files(self):
        from pathlib import Path
        from tools.package_smoke import WINDOW_TITLE, digest, ready
        folder = Path(self.tmp)
        program, other = folder / 'PanXu.exe', folder / 'Readme.txt'
        for p in (program, other):
            p.write_bytes(b'only a fixture')
        hashes = {p.name: digest(p) for p in (program, other)}
        self.assertTrue(ready([WINDOW_TITLE], folder, hashes))
        for titles in ([], ['盘序'], ['dialog: ' + WINDOW_TITLE], [WINDOW_TITLE, 'dialog: 盘序']):
            self.assertFalse(ready(titles, folder, hashes))
        other.write_bytes(b'altered')
        self.assertFalse(ready([WINDOW_TITLE], folder, hashes))
        program.unlink()
        with self.assertRaises(FileNotFoundError):
            ready([WINDOW_TITLE], folder, hashes)

    def test_the_package_ships_the_config_that_lets_a_downloaded_copy_start(self):
        # 2.2.0 started from the build folder but not from the downloaded zip: its files carry the
        # "from the internet" mark, and .NET then refuses to load Python.Runtime.dll without this setting
        with open(os.path.join(ROOT, 'assets', 'PanXu.exe.config'), encoding='utf-8') as fh:
            self.assertIn('<loadFromRemoteSources enabled="true"/>', fh.read())
        with open(os.path.join(ROOT, 'build.ps1'), encoding='utf-8') as fh:
            script = fh.read()
        self.assertIn("'assets\\PanXu.exe.config'", script)
        self.assertIn("'PanXu.exe.config'", script)


class CheckPlanTest(unittest.TestCase):
    def levels(self, items, **kw):
        return [(f['level'], f['text']) for f in real_check.check_plan({'items': items}, WIN_ENV, **kw)]

    def test_space_chart_and_bounded_problem_examples_match_the_scan(self):
        tree = {'id': 0, 'size': 15, 'children': [{'id': 1, 'size': 10},
                {'id': None, 'kind': 'direct', 'count': 1, 'size': 2},
                {'id': None, 'kind': 'folded', 'count': 2, 'size': 3}]}
        stats = {'bytes': 15, 'read_issues': {'denied': 65, 'missing': 1}, 'denied': 66}
        samples = [{'reason': 'denied', 'folder': f'private-{i}'} for i in range(real_check.ISSUE_SAMPLES)]
        samples.append({'reason': 'missing', 'folder': 'private-other'})
        issues = {'counts': stats['read_issues'], 'items': samples}
        self.assertEqual(real_check.check_space(tree, stats, issues), [])
        tree['children'][1]['size'] += 1
        samples[-1]['folder'] = samples[0]['folder']
        problems = real_check.check_space(tree, stats, issues)
        self.assertEqual([p['level'] for p in problems], ['severe', 'severe'])
        self.assertNotIn('private-', str(problems))
        tree['children'][1]['size'] -= 1
        tree['children'][0]['id'] = 0
        samples.pop()
        self.assertEqual(len(real_check.check_space(tree, stats, issues)), 2)

    def test_a_clean_plan_has_no_findings(self):
        items = [item(selected=True, group='safe', paths=[LOCAL + '\\Unity']),
                 item(personal=True, paths=[HOME + '\\Downloads\\a.zip']),
                 item(kind='rule', action='delete', selected=True, group='safe', paths=[])]
        self.assertEqual(self.levels(items), [])

    def test_broken_promises_are_severe(self):
        found = self.levels([
            item(personal=True, selected=True, paths=[HOME + '\\Documents\\thesis.docx'], title='thesis'),
            item(selected=True, paths=['D:\\Projects\\big'], title='big'),
            item(paths=['C:\\Users\\bob\\Downloads\\x.iso'], title='bob'),
            item(personal=True, paths=[HOME + '\\Documents\\WXWork\\Cache\\data_1'], title='cache')])
        self.assertEqual([lvl for lvl, _ in found], ['severe'] * 4)

    def test_public_files_are_not_another_account_but_sibling_profiles_still_are(self):
        self.assertEqual(self.levels([item(personal=True, paths=[WIN_ENV['PUBLIC'] + '\\Documents\\report.pdf'])]), [])
        self.assertEqual([level for level, _ in self.levels([
            item(personal=True, paths=['C:\\Users\\bob\\Documents\\report.pdf'])])], ['severe'])

    def test_incomplete_personal_scan_is_reported(self):
        found = self.levels([], insights={'findings': [], 'stats': {'truncated': True, 'limit': 400000}})
        self.assertEqual(found[0][0], 'warn')
        self.assertIn('没有全部扫完', found[0][1])
        self.assertIn('400,000', found[0][1])

    def test_warnings(self):
        found = self.levels([item(title='temp', size=130 * 1024 ** 3, kind='rule', paths=[]),
                             item(blocked='这是 Windows 系统目录或其中的内容', paths=['C:\\Windows\\x'])]
                            + [item(category='多', paths=[]) for _ in range(101)],
                            junk_rows=[{'id': 'chrome', 'error': 'boom'}])
        texts = ' '.join(t for _, t in found)
        self.assertEqual({lvl for lvl, _ in found}, {'warn'})
        for part in ('异常大', '受保护的位置', '「多」有 101 项', 'chrome'):
            self.assertIn(part, texts)

    def test_running_and_admin_blocks_are_normal(self):
        self.assertEqual(self.levels([item(blocked='请先关闭 chrome.exe', kind='rule', paths=[]),
                                      item(blocked='需要管理员权限', kind='rule', paths=[])]), [])

    def test_manual_rules_and_info_cards_cannot_be_silently_promoted(self):
        levels = self.levels([item(kind='rule', rule='crash_dumps', eligible=True),
                              item(kind='rule', rule='recycle_bin', selected=True),
                              item(kind='info', group='info', action='delete'),
                              item(kind='info', group='info', action='none')])
        self.assertEqual([level for level, _ in levels], ['severe'] * 3)
        warning, = self.levels([item(title='disk.GHO', personal=True, size=30 * real_check.GB)])
        self.assertIn('备份链', warning[1])
        sample = item(kind='dup', category='重复文件', personal=True, eligible=False, selected=False,
                      paths=['D:\\art.tga'], dup_files=[{'path': 'D:\\art.tga', 'manual_reason': '素材'}])
        self.assertIn('重复文件的手动选择保护失效', self.levels([sample])[0][1])
        self.assertFalse(self.levels([{**sample, 'manual_only': True}]))

    def test_content_budget_and_reference_coverage_are_distinct(self):
        stats = {'truncated': True, 'deferred_files': 1234, 'references_complete': False}
        warnings = real_check.check_plan({'coverage': {'duplicates': stats}}, WIN_ENV)
        self.assertIn('1,234', warnings[0]['text'])
        self.assertIn('工程引用', warnings[1]['text'])
        stats.update(reference_files=1453, reference_completed=2, reference_locations=5,
                     reused_digests=1221, saved_reads=3 * real_check.GB, managed_build_counts={'node': 4, 'venv': 1},
                     reference_exclusions={'dot_path': 2, 'managed_path': 3, 'nonexistent': 1})
        text = real_check.render({'items': [], 'coverage': {'duplicates': stats}}, warnings, WIN_ENV,
                                 0, False, None, False)
        self.assertIn('复用 1,221 条摘要，少读 3.00 GiB', text)
        self.assertIn('单独保护 1 个 Python 虚拟环境、4 个 Node.js 依赖目录', text)
        self.assertIn('核对工程引用，查阅了 1,453 个文件，已完成 2 / 5 个位置', text)
        self.assertIn('点号开头的文件或目录 2 个，工具或应用管理的位置 3 个', text)
        self.assertNotIn('nonexistent', text)
        errors = real_check.check_plan({'coverage': {'duplicates': {'read_errors': 3}}}, WIN_ENV)
        self.assertIn('3 处无法读取', errors[0]['text'])

    def test_inconsistent_candidate_counts_fail_and_saved_counters_omit_private_queue(self):
        stats = {'checked_files': 3, 'deferred_files': 7, 'candidates': 11,
                 'continuation_id': 'private', 'roots': ['private'], 'deferred_scopes': ['private']}
        plan = {'items': [], 'coverage': {'duplicates': stats}}
        self.assertEqual(real_check.check_plan(plan, WIN_ENV)[0]['level'], 'severe')
        self.assertNotIn('private', json.dumps(real_check.summary(plan)))

    def test_compare(self):
        old = {'categories': {'review/重复文件': {'count': 10, 'size': 1}, 'review/空文件夹': {'count': 1, 'size': 0}},
               'auto': ['rule:a A']}
        new = {'categories': {'review/重复文件': {'count': 40, 'size': 1}, 'review/版本': {'count': 3, 'size': 0}},
               'auto': ['rule:a A', 'dir:b B']}
        text = '\n'.join(real_check.compare(old, new))
        for part in ('变化很大：review/重复文件 10 → 40', '新出现：review/版本', '消失了：review/空文件夹', '新加入自动勾选：B'):
            self.assertIn(part, text)


class SandboxRunTest(TempDirTest):
    def test_large_text_followup_uses_original_and_reviewed_locations_and_shares_the_round_limit(self):
        from panxu import references, sandbox
        from panxu.api import Backend, Bridge
        sb = sandbox.Sandbox(os.path.join(self.tmp, 'sb'))
        sandbox.activate(sb)
        try:
            backend = Backend(os.path.join(self.tmp, 'data'), sandbox=sb)
            rows, roots = [], []
            for key in ('initial', 'resumed'):
                root = os.path.join(sb.drive_roots[0], 'PrivateRoot-' + key)
                os.makedirs(root)
                roots.append(root)
                for name, text in (('index.js', b'other'), ('levels.json', b'font.bin' + b' ' * references.REF_MAX_FILE)):
                    with open(os.path.join(root, name), 'wb') as fh:
                        fh.write(text)
                row = {'path': os.path.join(root, 'font.bin'), 'ref_key': key, 'place': 'project',
                       'place_root': root, 'refs': {'complete': False, 'issues': ['timeout']}}
                if key == 'initial':
                    scan = references.ReferenceScan({key: [row]})
                    scan.advance()
                    row['refs'] = scan.evidence(key, row['path'])
                rows.append(row)
            groups = [{'files': rows}]
            backend.dups = {'groups': groups, 'stats': {'roots': roots}}
            baseline = json.dumps(groups, sort_keys=True)
            bridge = Bridge(backend)
            log = io.StringIO()
            with redirect_stderr(log):
                standard = real_check.follow_references(bridge, groups)
                short = real_check.follow_references(bridge, groups, 1, include_large=True)
                both = real_check.follow_references(bridge, groups, 2, include_large=True)
            self.assertNotIn('larger', standard)
            self.assertEqual((short['passes'], short['larger']['passes'], short['larger']['pending']), (1, 0, 2))
            self.assertEqual((both['requested'], both['partial'], both['complete']), (1, 1, 0))
            larger = both['larger']
            self.assertEqual((larger['passes'], larger['files'], larger['complete'], larger['pending']), (1, 2, 2, 0))
            self.assertEqual(larger['added_hits'], 2)
            self.assertEqual(json.dumps(groups, sort_keys=True), baseline)
            self.assertNotIn('PrivateRoot', repr(both) + log.getvalue())
            self.assertNotIn('font.bin', repr(both) + log.getvalue())
        finally:
            sandbox.deactivate()

    def test_reference_review_counts_only_final_snapshots_and_keeps_private_paths_out(self):
        from panxu import sandbox
        from panxu.api import Backend, Bridge
        sb = sandbox.Sandbox(os.path.join(self.tmp, 'sb'))
        sandbox.activate(sb)
        try:
            backend = Backend(os.path.join(self.tmp, 'data'), sandbox=sb)
            root = os.path.join(sb.drive_roots[0], 'PrivateWorkspace')
            os.makedirs(root)
            for n in range(5):
                with open(os.path.join(root, f'{n}.js'), 'w') as fh:
                    fh.write('font.bin')
            row = {'path': os.path.join(root, 'font.bin'), 'ref_key': 'tok', 'place': 'project', 'place_root': root,
                   'refs': {'complete': False, 'issues': ['timeout']}}
            backend.dups = {'groups': [{'files': [row]}], 'stats': {'roots': [root]}}
            with patch('panxu.api.REF_MAX_FILES', 2), redirect_stderr(io.StringIO()):
                summary = real_check.follow_references(Bridge(backend), backend.dups['groups'])
            self.assertEqual(summary['requested'], 1)
            self.assertEqual(summary['passes'], 3)
            self.assertEqual(summary['files'], 5)
            self.assertEqual(summary['hits'], 1)
            self.assertEqual(summary['complete'], 1)
            self.assertEqual(summary['pending'], 0)
            self.assertNotIn('PrivateWorkspace', repr(summary))
            with patch('panxu.api.REF_MAX_FILES', 1), redirect_stderr(io.StringIO()):
                short = real_check.follow_references(Bridge(backend), backend.dups['groups'], max_passes=2)
            self.assertEqual((short['passes'], short['files'], short['pending']), (2, 2, 1))
            self.assertEqual(short['stop_reason'], 'round_limit')
            # A productive first round must not hide a later stall or trigger another job.
            from panxu.references import ReferenceScan
            advance = ReferenceScan.advance

            def stall_after_one(scan, **kw):
                kw['max_files'] = 0 if scan.passes else 1
                return advance(scan, **kw)

            with patch.object(ReferenceScan, 'advance', stall_after_one), redirect_stderr(io.StringIO()):
                stalled = real_check.follow_references(Bridge(backend), backend.dups['groups'])
            self.assertEqual(stalled['stop_reason'], 'stalled')
            self.assertEqual((stalled['passes'], stalled['files'], stalled['pending']), (2, 1, 1))
            for limit in (0, False, -1, 241):
                with self.assertRaises(ValueError):
                    real_check.follow_references(Bridge(backend), backend.dups['groups'], max_passes=limit)
        finally:
            sandbox.deactivate()

    def test_deep_read_continues_the_same_session_and_preserves_selection(self):
        out, err = io.StringIO(), io.StringIO()
        save = os.path.join(self.tmp, 'deep.json')
        with redirect_stdout(out), redirect_stderr(err), patch.dict('panxu.checkup.DUP_BOUNDS', max_hash_bytes=0):
            code = real_check.main(['--sandbox', os.path.join(self.tmp, 'deep'), '--save', save,
                                    '--continue-duplicates', '--continue-references', '--large-references'])
        self.assertIn(code, (0, 1), err.getvalue())
        with open(save, encoding='utf-8') as fh:
            stats = json.load(fh)['duplicates']
        self.assertEqual(stats['deferred_files'], 0)
        self.assertIn('reference_review', stats)
        self.assertIn('larger', stats['reference_review'])
        self.assertEqual(stats['initial_pending'], stats['candidates'])
        self.assertGreater(stats['supplemental_groups'], 0)
        self.assertIn('保持原方案勾选', out.getvalue())

    def test_report_on_a_simulated_pc(self):
        out, err = io.StringIO(), io.StringIO()
        save = os.path.join(self.tmp, 'base.json')
        with redirect_stdout(out), redirect_stderr(err):
            code = real_check.main(['--sandbox', os.path.join(self.tmp, 'sb'), '--save', save,
                                    '--compare-space', '--out', os.path.join(self.tmp, 'r.txt')])
        report = out.getvalue()
        self.assertIn('空间复查 2/2 个范围', err.getvalue())
        self.assertIn(code, (0, 1), report)
        self.assertNotIn('严重', report)
        self.assertNotIn('NTUSER', report.upper())
        for part in ('会自动勾选', '建议你看看', '仅供了解', '值得注意', '没有删除、移动或修改任何东西', '勾选门槛：7 分', '[10分]'):
            self.assertIn(part, report)
        # With the stricter default the summary may contain no app-data paths. Check redaction with
        # an explicit fixture instead of relying on which folder the current threshold selects.
        path_report = real_check.render({'items': [item(group='safe', selected=True, paths=[LOCAL + '\\cache'])]},
                                        [], WIN_ENV, 0, False, None, False)
        self.assertIn('%LOCALAPPDATA%', path_report)
        self.assertNotIn(HOME, path_report)
        with open(save, encoding='utf-8') as fh:
            self.assertTrue(json.load(fh)['auto'])
        with redirect_stdout(io.StringIO()) as again, redirect_stderr(io.StringIO()):
            real_check.main(['--sandbox', os.path.join(self.tmp, 'sb'), '--compare', save, '--no-dups', '--no-space',
                             '--threshold', '8'])
        self.assertIn('和上次相比', again.getvalue())
        self.assertIn('勾选门槛：8 分', again.getvalue())
        self.assertTrue(os.path.exists(os.path.join(self.tmp, 'sb', 'C', 'Users', 'demo', 'Downloads', '发票.pdf')),
                        'nothing was deleted')


if __name__ == '__main__':
    unittest.main()
