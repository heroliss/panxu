"""Regressions from multi-volume Windows workstations. All paths are fixtures."""
import os
from types import SimpleNamespace
from unittest.mock import patch

from helpers import TempDirTest
from panxu import checkup, devcache, fsops, junk, paths, winapi
from panxu.knowledge import Knowledge
from panxu.scanner import SpaceScan


class FieldCleanupTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.env = self.posix_env()
        self.home = 'Users/alice/AppData/Local/'
        self.temp = self.home + 'Temp/'

    def path(self, s):
        return os.path.join(self.tmp, *s.split('/'))

    def engine(self, processes=(), excluded=None):
        return junk.JunkEngine(self.env, admin=False, processes=set(processes), excluded=excluded)

    def test_temp_never_picks_old_members_of_working_trees(self):
        # A build output can be anywhere, including under %TEMP%, with older crates alongside live files.
        keep = [self.make(self.temp + rel, 45, 8) for rel in (
            'work/.rustc_info.json', 'work/debug/.cargo-lock', 'work/debug/build/pkg/out/app.pdb',
            'work/debug/incremental/abc/dep-graph.bin', 'source/.git/config', 'source/note.txt',
            'env/pyvenv.cfg', 'env/Lib/site-packages/data.dat', 'site/ProjectSettings/ProjectVersion.txt',
            'site/Assets/scene.unity', 'cache/CACHEDIR.TAG', 'cache/other.bin')]
        old = self.make(self.temp + 'setup/ordinary.tmp', 35, 5)
        fresh = self.make(self.temp + 'setup/new.tmp', 10, 0)
        eng = self.engine()
        row = eng.scan(['user_temp'])[0]
        self.assertEqual((row['size'], row['count']), (35, 1))
        self.assertEqual(eng.clean(['user_temp'])['freed'], 35)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(all(os.path.exists(f) for f in keep + [fresh]))

    def test_temp_marker_created_after_scan_and_nested_cache(self):
        p = self.make(self.temp + 'staging/nested/d.bin', 10, 7)
        eng = self.engine()
        self.assertEqual(eng.scan(['user_temp'])[0]['size'], 10)
        self.make(self.temp + 'staging/Cargo.toml', 15)
        self.assertEqual(eng.clean(['user_temp'])['freed'], 0)
        self.assertTrue(os.path.isfile(p))

    def test_other_sandboxes_and_portable_tool_payloads_in_temp_are_not_junk(self):
        # A second instance of the test suite can be creating deliberately old
        # files in a disposable sandbox while this machine is being scanned.
        keep = [self.make(self.temp + rel, 64, 90) for rel in (
            'unrelated/' + paths.SANDBOX_MARKER, 'unrelated/C/Windows/a.tmp',
            'panxu-test-fixture/sb/C/data/cache', 'tool.lock', 'image.svg', 'worker.pid',
            'session.dat', 'project.map', 'compiler.rsp', 'sqlite.lck',
            'unrelated/D/game/archive.pak', 'portable/Tool.EXE', 'portable/data/part.bin',
            'portable.pdb', 'standalone.dll', 'model.ort', 'weights.safetensors',
            'book.zip.crdownload', 'plugin.vsix', 'samples.tar.xz')]
        tmp = self.make(self.temp + 'cleanup.tmp', 7, 12)
        eng = self.engine()
        self.assertEqual(eng.scan(['user_temp'])[0]['count'], 1)
        self.assertEqual(eng.clean(['user_temp'])['freed'], 7)
        self.assertFalse(os.path.exists(tmp))
        self.assertTrue(all(os.path.isfile(p) for p in keep))

    def test_busy_temporary_files_and_probe_failures_do_not_block_idle_files(self):
        files = [self.make(self.temp + name + '.tmp', 12, 30) for name in ('held', 'late', 'unreadable', 'ok')]
        status = {'held.tmp': False, 'unreadable.tmp': None}
        eng = self.engine()
        with patch.object(winapi, 'can_open_exclusive', side_effect=lambda p: status.get(os.path.basename(p), True)):
            scan = eng.scan(['user_temp'])[0]
            self.assertEqual((scan['busy_files'], scan['unreadable'], scan['size']), (1, 1, 24))
            self.assertFalse(checkup.rule_assessment(scan)['eligible'])
            # The first two omissions are still excluded after their locks go
            # away. Only a *new* lock is a failure during actual cleanup.
            status.clear()
            status['late.tmp'] = False
            row = self.engine().clean(['user_temp'], reviews={'user_temp': scan['review']})['rules'][0]
        self.assertEqual((row['freed'], row['in_use'], row['failed']), (12, 1, 1))
        self.assertTrue(all(os.path.exists(p) for p in files[:3]))
        self.assertFalse(os.path.exists(files[3]))

    def test_vanished_child_is_not_a_permission_error_and_cannot_rejoin_the_clean(self):
        old = self.make(self.temp + 'ok.tmp', 19, 30)
        missed = self.make(self.temp + 'session-private/scratch.tmp', 16, 30)
        original = os.scandir

        def transient(p):
            if os.path.basename(p) == 'session-private':
                raise FileNotFoundError
            return original(p)

        with patch('os.scandir', side_effect=transient):
            row = self.engine().scan(['user_temp'])[0]
        self.assertEqual((row['size'], row['vanished'], row['unreadable'], row['error']), (19, 1, 1, ''))
        self.assertIn('已不存在', row['size_note'])
        self.assertFalse(checkup.rule_assessment(row)['eligible'])
        self.assertNotIn('session-private', str(row['review']))
        # A fresh engine (e.g. after elevation) still respects the omitted subtree.
        result = self.engine().clean(['user_temp'], reviews={'user_temp': row['review']})
        self.assertEqual(result['freed'], 19)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.isfile(missed))

    def test_real_read_failure_stays_visible_alongside_a_transient_omission(self):
        for folder in ('private', 'gone'):
            self.make(self.temp + folder + '/content.tmp', 8, 3)
        old = self.make(self.temp + 'old.tmp', 5, 30)
        original = os.scandir

        def unavailable(p):
            name = os.path.basename(p)
            if name == 'private':
                raise PermissionError
            if name == 'gone':
                raise FileNotFoundError
            return original(p)

        engine = self.engine()
        with patch('os.scandir', side_effect=unavailable):
            row = engine.scan(['user_temp'])[0]
            self.assertEqual((row['vanished'], row['unreadable']), (1, 2))
            self.assertIn('无法读取', row['error'])
            self.assertIn('已不存在', row['size_note'])
            self.assertFalse(checkup.rule_assessment(row)['eligible'])
            with patch.object(junk, 'MAX_OMISSIONS', 1):
                over = engine.scan(['user_temp'])[0]
        self.assertTrue(over['scope_blocked'])
        self.assertFalse(over['available'])
        self.assertEqual(engine.clean(['user_temp'])['freed'], 0)
        self.assertTrue(os.path.isfile(old))

    def test_temp_preserves_test_profiles_databases_and_unrelated_documents(self):
        keep = [self.make(self.temp + rel, 18, 10) for rel in (
            'profile/Local State', 'profile/Default/Cache/a.bin', 'other/Preferences',
            'other/Network/Cookies', 'other/Code Cache/js/index', 'qa/db/Notes.sqlite-wal',
            'qa/db/pages.dat', 'qa/images/state.PNG', 'project/.env.production', 'unlock.pfx',
            'secrets.KEY', 'design.PsD', 'book.docx', 'takeout.7z', 'report.db', 'notes.txt',
            'backup.mrimg', 'test.qcow2', 'report.vdi', 'notes.eml', 'my.vsix', 'failure.mdmp',
            'report.mjs', 'data.json', 'index.tsx', 'config.toml', 'client.yaml', 'state.ini')]
        old = self.make(self.temp + 'other.tmp', 45, 8)
        eng = self.engine(excluded=[keep[0]])  # excluding a marker must still protect its siblings
        self.assertEqual(eng.scan(['user_temp'])[0]['count'], 1)
        self.assertEqual(eng.clean(['user_temp'])['freed'], 45)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(all(os.path.exists(p) for p in keep))

    def test_temp_keeps_recent_diagnostics_longer_than_disposable_files(self):
        keep = self.make(self.temp + 'component.log', 200, 6)
        dump = self.make(self.home + 'CrashDumps/notes.txt', 18, 36)
        stale = self.make(self.temp + 'older.LOG', 18, 8)
        tmp = self.make(self.temp + 'once.tmp', 36, 2)
        engine = self.engine()
        self.assertEqual(engine.scan(['user_temp'])[0]['size'], 54)
        self.assertEqual(engine.clean(['user_temp', 'crash_dumps'])['freed'], 54)
        self.assertTrue(os.path.isfile(keep) and os.path.isfile(dump))
        self.assertFalse(os.path.exists(stale) or os.path.exists(tmp))

    def test_crash_evidence_and_offline_crates_are_manual_even_at_threshold_zero(self):
        self.make(self.home + 'CrashDumps/editor.exe.123.dmp', 31, 20)
        crate = self.make('Users/alice/.cargo/registry/cache/feed/foo.crate', 20, 70)
        eng = self.engine()
        plan = checkup.PlanBuilder(paths.ProtectionPolicy(self.env), threshold=0)
        plan.add_junk(eng.scan(['crash_dumps', 'cargo']))
        self.assertEqual(len(plan.items), 2)
        self.assertFalse(any(i['eligible'] or i['selected'] for i in plan.items))
        self.assertEqual(self.engine({'rustc.exe'}).clean(['cargo'])['freed'], 0)
        self.assertTrue(os.path.exists(crate))

    def test_developer_folders_are_explained_once_and_cannot_be_repackaged(self):
        self.env.update(UV_CACHE_DIR=self.path('tools/uv'), NUGET_PACKAGES=self.path('tools/packages'),
                        UPM_CACHE_ROOT=self.path('tools/unity'))
        for rel in ('tools/uv/CACHEDIR.TAG', 'tools/uv/archive-v1/data.dll', 'tools/packages/pkg/1.2/.nupkg.metadata',
                    'tools/unity/db/cache.bin', 'rust/Cargo.toml', 'rust/target/.rustc_info.json',
                    'rust/target/CACHEDIR.TAG', 'rust/target/debug/.cargo-lock', 'rust/target/debug/deps/data.rlib',
                    'loose/.rustc_info.json',
                    'loose/debug/.cargo-lock', 'loose/debug/incremental/db.bin', 'game/Assets/scene.unity',
                    'game/ProjectSettings/ProjectVersion.txt', 'game/Library/Artifacts/chunk',
                    'other/Library/Artifacts/data', 'other/debug/deps/app.exe'):
            self.make(rel, 15, 10)
        scan = SpaceScan(self.tmp).run()
        expected = {'tools/uv', 'tools/packages', 'tools/unity', 'rust/target/debug', 'loose/debug', 'game/Library'}
        for name in expected:
            scan.find(self.path(name)).size = 200 * 1024**2
        policy = paths.ProtectionPolicy(self.env)
        b = checkup.PlanBuilder(policy, Knowledge(self.env), threshold=0)
        b.add_developer_info(scan, self.env)
        self.assertEqual({i['location'] for i in b.items}, {self.path(n) for n in expected})
        self.assertTrue(all(i['action'] == 'none' and not i['selected'] and i['group'] == 'info' for i in b.items))
        self.assertFalse(b.add({'paths': [self.path('rust')], 'score': 100, 'eligible': True}))
        self.assertFalse(b.add({'paths': [self.path('tools/uv/archive-v1')], 'score': 100, 'eligible': True}))
        self.assertEqual(devcache.build_kind(self.path('other/debug')), '')
        self.assertEqual(devcache.build_kind(self.path('other/Library')), '')
        skip = checkup.system_skip(self.env, policy)
        self.assertTrue(all(skip(self.path(k)) for k in expected))
        self.assertFalse(skip(self.path('other/Library')))
        self.assertIn('uv', b.knowledge.annotate(self.path('tools/uv'))['label'])
        self.assertEqual([a['arg'] for i in b.items for a in i['actions'] if a['kind'] == 'copy'
                          and 'cargo' in a['arg']], ['cargo clean --profile dev --target-dir target --dry-run --offline -v'])
        os.unlink(self.path('rust/target/CACHEDIR.TAG'))
        self.assertEqual(devcache.build_kind(self.path('rust/target/debug')), 'external_cargo')

    def test_unity_bee_library_is_managed_even_without_legacy_artifacts(self):
        from panxu.duplicates import find_duplicates
        for game in ('One', 'Two'):
            for rel in ('Assets/Ship.prefab', 'ProjectSettings/ProjectVersion.txt', 'Library/Bee/artifacts/tool.dll',
                        'Library/ArtifactDB', 'Library/SourceAssetDB', 'Library/DataStore/state.db'):
                self.make(game + '/' + rel, 160 if '/Library/' in '/' + rel else 10)
        libraries = [self.path(name + '/Library') for name in ('One', 'Two')]
        policy = paths.ProtectionPolicy(self.env)
        self.assertEqual([devcache.build_kind(p) for p in libraries], ['unity', 'unity'])
        # No need to probe the live DB, even if the user opens its nested output folder.
        child = self.path('One/Library/DataStore')
        self.assertTrue(checkup.system_skip(self.env, policy, [child])(child))
        found = find_duplicates([self.tmp], min_size=100, skip=checkup.system_skip(self.env, policy, [self.tmp]))
        self.assertEqual(found['stats']['managed_build_counts'], {'unity': 2})
        self.assertEqual((found['stats']['candidates'], found['stats']['read_errors']), (0, 0))
        scan = SpaceScan(self.tmp).run()
        for root in libraries:
            scan.find(root).size = 200 * 1024 ** 2
        b = checkup.PlanBuilder(policy, Knowledge(self.env), threshold=0)
        b.add_developer_info(scan, self.env)
        self.assertEqual({i['location'] for i in b.items}, set(libraries))
        self.assertTrue(all(not i['selected'] and i['action'] == 'none' for i in b.items))
        self.assertFalse(b.add({'paths': [child], 'score': 100, 'eligible': True}))
        # Assets and a coincidental folder called Library are not build evidence.
        self.assertFalse(checkup.system_skip(self.env, policy)(self.path('Two/Assets')))
        os.unlink(self.path('Two/Library/SourceAssetDB'))
        self.assertEqual(devcache.build_kind(libraries[1]), '')
        plain = devcache._plain
        with patch('panxu.devcache._plain', side_effect=lambda path, **kw: not path.endswith('Bee') and plain(path, **kw)) as probe:
            self.assertEqual(devcache.build_kind(libraries[0]), '')
            self.assertFalse(any('Bee' + os.sep + 'artifacts' in c.args[0] for c in probe.call_args_list))

    def test_development_environments_are_pruned_and_reported_once_without_recommending_deletion(self):
        from panxu.duplicates import find_duplicates
        expected = {'py/.venv': 'venv', 'py/venv-3.13': 'venv', 'docs/env': 'venv',
                    'web/node_modules': 'node', 'app/node_modules': 'node'}
        for rel in ('py/.venv/pyvenv.cfg', 'py/.venv/Scripts/python.exe', 'py/.venv/Lib/site-packages/p/demo.py',
                    'py/venv-3.13/pyvenv.cfg', 'py/venv-3.13/Lib/site-packages/p/example.py',
                    'docs/env/pyvenv.cfg', 'docs/env/bin/activate', 'docs/env/lib/python3/site-packages/lib.py',
                    'web/package.json', 'web/pnpm-lock.yaml', 'web/node_modules/pkg/main.js',
                    'web/node_modules/pkg/node_modules/.package-lock.json', 'web/node_modules/pkg/node_modules/a/file.js',
                    'app/node_modules/.modules.yaml', 'app/node_modules/lib/common.js'):
            self.make(rel, 211 if rel.endswith(('.js', '.py')) else 10)
        policy = paths.ProtectionPolicy(self.env)
        for folder, kind in expected.items():
            path = self.path(folder)
            self.assertEqual(devcache.build_kind(path), kind)
            skip = checkup.system_skip(self.env, policy, [path])
            self.assertTrue(skip(path))
            self.assertEqual(skip.explain_exclusion(path), 'managed_path')
        for rel in ('py/.venv/Lib/site-packages/p', 'web/node_modules/pkg'):
            child = self.path(rel)
            self.assertTrue(checkup.system_skip(self.env, policy, [child])(child))
        found = find_duplicates([self.tmp], min_size=200, skip=checkup.system_skip(self.env, policy, [self.tmp]))
        self.assertEqual(found['stats']['managed_build_counts'], {'venv': 3, 'node': 2})
        self.assertEqual((found['stats']['candidates'], found['stats']['read_errors']), (0, 0))
        scan = SpaceScan(self.tmp).run()
        for rel in (*expected, 'web/node_modules/pkg/node_modules'):
            scan.find(self.path(rel)).size = 140 * 1024**2
        with patch.object(devcache, 'build_kind', wraps=devcache.build_kind) as probe:
            b = checkup.PlanBuilder(policy, Knowledge(self.env), threshold=0)
            b.add_developer_info(scan, self.env)
        self.assertNotIn(self.path('web/node_modules/pkg/node_modules'), [c.args[0] for c in probe.call_args_list])
        self.assertEqual({i['location'] for i in b.items}, {self.path(rel) for rel in expected})
        self.assertTrue(all(i['action'] == 'none' and not i['selected'] and i['group'] == 'info' for i in b.items))
        for rel in ('web', 'web/node_modules/pkg', 'py/.venv/Lib', 'docs/env'):
            self.assertFalse(b.add({'paths': [self.path(rel)], 'score': 10, 'eligible': True}))
        self.assertTrue(b.add({'paths': [self.path('web/package.json')], 'score': 0, 'eligible': False}))

    def test_developer_markers_require_evidence_and_do_not_descend_through_unsafe_parents(self):
        for rel in ('web/package.json', 'web/node_modules/image.png', 'docs/env/story.txt',
                    'stuff/.venv/pyvenv.cfg', 'project/venv/Scripts/python.exe'):
            self.make(rel)
        for rel in ('web/node_modules', 'docs/env', 'stuff/.venv', 'project/venv'):
            path = self.path(rel)
            self.assertFalse(devcache.build_kind(path))
            self.assertFalse(checkup.system_skip(self.env, paths.ProtectionPolicy(self.env), [path])(path))
        self.make('web/package-lock.json')
        self.make('project/venv/pyvenv.cfg')
        with patch.object(fsops, 'has_reparse_ancestor', return_value=True), \
                patch.object(devcache, '_plain', side_effect=AssertionError('probed through link')):
            self.assertFalse(devcache.build_kind(self.path('web/node_modules')))
            self.assertFalse(devcache.build_kind(self.path('project/venv')))
        plain = devcache._plain
        with patch.object(devcache, '_plain', side_effect=lambda path, **kw: not path.endswith('Scripts')
                          and plain(path, **kw)) as probe:
            self.assertFalse(devcache.build_kind(self.path('project/venv')))
            self.assertFalse(any(c.args[0].endswith('python.exe') for c in probe.call_args_list))

    def test_uv_is_tool_managed_even_in_aggressive_mode(self):
        cache = self.make(self.home + 'uv/cache/archive-v0/package/a.dll', 18, 60)
        self.make(self.home + 'uv/cache/CACHEDIR.TAG', 20, 60)
        self.assertEqual(self.engine().clean(['uv'])['freed'], 0)
        self.assertTrue(os.path.isfile(cache))
        self.assertNotIn('uv', junk.RULES_BY_ID)

    def test_remove_shared_link_counts_only_last_name(self):
        first = self.make('scratch/a.bin', 97)
        second = self.path('scratch/b.bin')
        os.link(first, second)
        stats = fsops.DeleteStats()
        self.assertTrue(fsops.remove_file(first, stats, 97))
        self.assertEqual((stats.files, stats.bytes), (1, 0))
        self.assertEqual(os.path.getsize(second), 97)
        self.assertTrue(fsops.remove_file(second, stats, 97))
        self.assertEqual((stats.files, stats.bytes), (2, 97))

    def test_relocated_downloads_are_narrow_and_exclusions_rechecked(self):
        roots = dict(PIP_CACHE_DIR='Tools/pip', NPM_CONFIG_CACHE='Tools/npm',
                     NUGET_HTTP_CACHE_PATH='Tools/nuget/http', NUGET_PACKAGES='Tools/nuget/packages')
        self.env.update({k: self.path(p) for k, p in roots.items()})
        url = 'a/b/c/d/e/abcde' + '0' * 51
        feed = '8' * 40 + '$example.org_v3_index.json/'
        wanted = {
            'pip': ['Tools/pip/http-v2/' + url + '.body', 'Tools/pip/http/' + url],
            'npm': ['Tools/npm/_cacache/content-v2/sha512/aa/bb/' + '0' * 124,
                    'Tools/npm/_cacache/index-v5/aa/bb/' + '0' * 60],
            'nuget': ['Tools/nuget/http/' + feed + 'nupkg_example.1.0.dat']}
        files = {rule: [self.make(p, 62, 13) for p in names] for rule, names in wanted.items()}
        keep = [self.make(p, 80, 20) for p in (
            'Tools/pip/http-v2/notes.docx', 'Tools/pip/http-v2/' + url.replace('abcde', 'xxxxx'),
            'Tools/pip/wheels/local-package.whl', 'Tools/npm/project.json', 'Tools/npm/_npx/demo/cli.js',
            'Tools/npm/_cacache/index-v5/app.js', 'Tools/nuget/http/custom/file.dat',
            'Tools/nuget/http/' + feed + 'settings.dat', 'Tools/nuget/packages/test/pkg.dll')]
        keep.append(self.make('Tools/pip/http-v2/' + url, 42))  # fresh
        excluded = []
        eng = self.engine(excluded=lambda: excluded)
        rows = eng.scan(list(wanted))
        self.assertEqual([(row['id'], row['size']) for row in rows], [('pip', 124), ('npm', 124), ('nuget', 62)])
        excluded.append(self.path('Tools/pip/http-v2'))
        self.assertEqual(eng.clean(list(wanted))['freed'], 248)
        self.assertTrue(all(os.path.exists(f) for f in keep + files['pip'][:1]))
        self.assertEqual(eng.scan(['pip'])[0]['size'], 0)

    def test_untrusted_settings_cannot_retarget_or_duplicate_a_rule(self):
        self.make('work/portfolio/data.dat', 43, 8)
        self.env.update(NUGET_PACKAGES=self.path('work/portfolio'), NUGET_HTTP_CACHE_PATH=self.path('work'),
                        UV_CACHE_DIR=self.path('work'), UPM_CACHE_ROOT=self.path('work'))
        self.assertFalse(list(devcache.managed(self.env)))
        self.assertEqual(self.engine().scan(['nuget'])[0]['locations'], [])
        self.assertFalse(checkup.system_skip(self.env, paths.ProtectionPolicy(self.env))(self.path('work/portfolio')))
        url = '/http-v2/a/b/c/d/e/abcde' + '1' * 51
        for path in ['Windows', 'Users/alice/AppData/Local/Temp', 'Users/alice/.ssh', 'Users/bob']:
            f = self.make(path + url, 44, 7)
            self.env['PIP_CACHE_DIR'] = self.path(path)
            eng = self.engine()
            self.assertEqual(eng.scan(['pip'])[0]['size'], 0, path)
            self.assertEqual(eng.clean(['pip'])['freed'], 0, path)
            self.assertTrue(os.path.exists(f))
        for name in ['.', '..', 'C:relative', r'\\server\share', 'C:\\', 'C:\\*\\a', self.path('Tools/../other')]:
            self.env['PIP_CACHE_DIR'] = name
            self.assertEqual(self.engine().scan(['pip'])[0]['size'], 0)
        self.env['PIP_CACHE_DIR'] = self.path(self.home + 'pip/cache')
        self.make(self.home + 'pip/cache' + url, 67, 10)
        row = self.engine().scan(['pip'])[0]
        self.assertEqual((row['count'], row['size'], len(row['locations'])), (1, 67, 1))
        eng = self.engine(processes={'pip.exe'})
        eng.scan(['pip'])
        self.assertIn('先关闭', eng.clean(['pip'])['rules'][0]['skipped'])

    def test_custom_directory_link_not_followed(self):
        f = self.make('other/http-v2/a/b/c/d/e/abcde' + 'a' * 51, 55, 14)
        link = self.path('proxy')
        try:
            os.symlink(self.path('other'), link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('no symlink support')
        self.env['PIP_CACHE_DIR'] = link
        eng = self.engine()
        self.assertEqual(eng.scan(['pip'])[0]['size'], 0)
        self.assertEqual(eng.clean(['pip'])['freed'], 0)
        self.assertTrue(os.path.exists(f))

    def test_editor_ignores_manual_packages_and_unfinished_recent_downloads(self):
        base = 'Users/alice/AppData/Roaming/Code/CachedExtensionVSIXs/'
        wanted = [self.make(base + n, 23, 8) for n in ('example.dev-tools-1.4.3-win32-x64',
                  '.17b842d2-65a3-4992-86d5-48ccd1729e12')]
        keep = [self.make(base + n, 32, 33) for n in ('mine.vsix', 'manual.docx', 'notes.txt',
                'backup/example.tools-1.2.3', 'example.tools-1.2.3.vsix')]
        keep.append(self.make(base + 'example.dev-tools-1.4.4', 108, 2))
        eng = self.engine()
        self.assertEqual(eng.scan(['vscode'])[0]['count'], 2)
        self.assertEqual(eng.clean(['vscode'])['freed'], 46)
        self.assertTrue(all(os.path.isfile(f) for f in keep))
        self.assertFalse(any(os.path.exists(f) for f in wanted))

    def test_package_launchers_are_distinguished_from_unrelated_runtimes(self):
        def process(executable, *args):
            return SimpleNamespace(info={'name': executable}, cmdline=lambda: [executable, *args])
        workers = [process('node.exe', 'app.js'), process('python.exe', '-m', 'unittest')]
        with patch('psutil.process_iter', return_value=workers):
            self.assertEqual(junk.running_process_names(), {'node.exe', 'python.exe'})
            workers.extend([process('node.exe', r'C:\Tools\npm-cli.js', 'install'),
                            process('node.exe', r'C:\Tools\npx-cli.js', 'test'),
                            process('python.exe', '-I', '-m', 'pip', 'install')])
            self.assertTrue({'npm.exe', 'npx.exe', 'pip.exe'} <= junk.running_process_names())

    def test_reviewed_download_roots_survive_handoff_without_adding_new_targets(self):
        url = '/http-v2/1/2/3/4/5/12345' + 'a' * 51
        self.env['PIP_CACHE_DIR'] = self.path('cache-a')
        first = self.make('cache-a' + url, 42, 20)
        row = self.engine().scan(['pip'])[0]
        self.env['PIP_CACHE_DIR'] = self.path('cache-b')
        second = self.make('cache-b' + url, 42, 20)
        later = self.engine()
        self.assertEqual(later.clean(['pip'], reviews={'pip': row['review']})['freed'], 0)
        self.assertTrue(later.clean(['pip'], reviews={})['rules'][0]['skipped'])
        self.assertTrue(os.path.exists(first) and os.path.exists(second))

    def test_new_profiles_and_redirected_temp_are_outside_the_review(self):
        before = self.make(self.home + 'Google/Chrome/User Data/Default/Cache/a.tmp', 11)
        old = self.make(self.temp + 'one.tmp', 55, 5)
        eng = self.engine()
        reviews = {row['id']: row['review'] for row in eng.scan(['chrome', 'user_temp'])}
        new = self.make(self.home + 'Google/Chrome/User Data/Profile 2/Cache/a.tmp', 22)
        redirected = self.make('other/Temp/two.tmp', 66, 5)
        self.env['TEMP'] = self.path('other/Temp')
        result = self.engine().clean(['chrome', 'user_temp', 'wer'], reviews=reviews)
        self.assertEqual(result['freed'], 11)
        self.assertTrue(result['rules'][1]['rescan'] and result['rules'][2]['rescan'])
        self.assertFalse(os.path.exists(before))
        self.assertTrue(all(os.path.exists(p) for p in (new, old, redirected)))

    def test_glob_cannot_come_from_environment_or_descend_into_a_profile_link(self):
        root = self.home + 'Google/Chrome/User Data/'
        old = self.make(root + 'Default/Cache/a.tmp', 11)
        eng = self.engine()
        eng.env['LOCALAPPDATA'] = self.path('Users/*/AppData/Local')
        self.assertEqual(eng.clean(['chrome'])['freed'], 0)
        self.assertTrue(os.path.exists(old))
        eng.env['LOCALAPPDATA'] = self.path(self.home)
        self.make(root + 'Linked/Cache/data', 39)
        link = paths.key(self.path(root + 'Linked'))
        original = os.lstat

        def traced(path, *args, **kwargs):
            self.assertFalse(paths.key(path).startswith(link + '\\'), 'a child of the link was probed')
            return original(path, *args, **kwargs)

        with patch.object(fsops, 'is_link', side_effect=lambda e: e.name == 'Linked'), \
                patch.object(os, 'lstat', side_effect=traced):
            self.assertEqual(eng.scan(['chrome'])[0]['size'], 11)
