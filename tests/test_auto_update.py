"""Exercise real signatures and filesystem operations with fixtures, never a user's installation."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from panxu import downloads, fsops, updater, winapi
from panxu.auto_update import AutoUpdate, apply_ready
from panxu.installation import Installation
from panxu.jobs import Job
from panxu.refresh import MAX_AGE, RefreshStore, signed_package
from panxu.settings import Settings
from panxu.updater import UpdateChecker, UpdateError
from tools.release_files import manifest

DATA = b'This test file is not an executable.'
SHA = hashlib.sha256(DATA).hexdigest()
CURRENT, NEXT = '2.7.0', '2.7.1'


MARKER = '<!-- panxu-refresh-v1 sha256=' + 'c' * 64 + ' -->'


def release(key, version=NEXT, marker=MARKER):
    tag = 'v' + version
    assets = []
    for kind in ('setup-x64.exe', 'win-x64.zip'):
        name = f'PanXu-{version}-{kind}'
        assets.append({'state': 'uploaded', 'size': len(DATA), 'name': name, 'digest': 'sha256:' + SHA,
                       'browser_download_url': f'{updater.RELEASES_URL}/download/{tag}/{name}'})
    fields = updater.stable_fields({'draft': False, 'prerelease': False, 'tag_name': tag, 'assets': assets,
                                    'published_at': '2026-12-28T12:00:00Z', 'body': '改进更新\n' + marker})
    return dict(fields, signature=key.sign(updater.stable_bytes(fields)).hex())


def stage(folder, portable=False):
    folder.mkdir(parents=True)
    for name in ('PanXu.exe', 'PanXu.exe.config', 'QuickStart.html', 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md',
                 '_internal/some.dll', 'licenses/test.txt'):
        target = folder / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(name.encode('ascii'))
    manifest(folder, CURRENT)
    if not portable:
        (folder / 'PanXu.install').write_text('[PanXu]\nProduct=heroliss.panxu.1\nVersion=' + CURRENT, 'ascii')
        (folder / 'Uninstall.exe').write_bytes(DATA)
    return Installation(folder, portable)


class RefreshTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.profile = self.base / 'PanXu'
        self.setup = stage(self.base / 'Programs/PanXu/app')
        self.settings = Settings(str(self.profile))
        self.key = Ed25519PrivateKey.generate()
        key = patch.object(updater, 'STABLE_PUBLIC_KEY', self.key.public_key().public_bytes_raw().hex())
        key.start()
        self.addCleanup(key.stop)
        self.now = 2100000000
        self.doc = release(self.key)
        self.probe = Mock(side_effect=lambda _: updater._VerifiedRelease(
            updater.verify_stable(self.doc), 'cloud', self.doc['signature']))
        self.checker = UpdateChecker(self.settings, CURRENT, self.probe, lambda: self.now)
        self.launch = Mock(return_value=True)
        self.transfer = Mock(side_effect=lambda root, package, job:
                             downloads.download(root, package, job, opener=lambda _: io.BytesIO(DATA)))
        self.store = RefreshStore(self.profile, self.setup, CURRENT, clock=lambda: self.now, transfer=self.transfer,
                                  launch=self.launch, hold=lambda _: contextlib.nullcontext(), elevated=lambda: False,
                                  space=lambda _: SimpleNamespace(free=2 << 30))
        self.service = AutoUpdate(self.checker, store=self.store, clock=lambda: self.now,
                                  network=lambda: True, jitter=lambda a, b: a)
        self.job = Job('update_download', 'update')

    def check(self):
        self.checker.check()
        self.assertEqual(self.checker.wait()['state'], 'available')

    def ready(self):
        self.check()
        self.service.tick()
        self.service.tick()
        pending = self.store.read()
        self.assertEqual(pending.stage, 'ready')
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        return pending

    def assert_clean(self):
        self.assertFalse(os.path.lexists(self.profile / 'refresh'))

    def restart_service(self, installation=None, *, continuing=False, **options):
        self.settings = Settings(str(self.profile))
        self.checker = UpdateChecker(self.settings, CURRENT, self.probe, lambda: self.now, continuing=continuing)
        self.store = RefreshStore(self.profile, installation or self.setup, CURRENT, clock=lambda: self.now,
                                  transfer=self.transfer, launch=self.launch, hold=lambda _: contextlib.nullcontext(),
                                  elevated=lambda: False, space=lambda _: SimpleNamespace(free=2 << 30))
        self.service = AutoUpdate(self.checker, store=self.store, clock=lambda: self.now,
                                  network=lambda: True, jitter=lambda a, b: a, **options)

    def test_one_click_manual_scope_and_ticket_must_match(self):
        self.settings.update({'update_mode': 'manual'})
        self.check()
        with self.assertRaises(UpdateError):
            self.service.prepare_now('9.9.9')
        self.assertEqual(self.service.prepare_now(NEXT)['automatic']['phase'], 'waiting')
        self.service.tick()
        pending = self.store.read()
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        self.assertEqual(self.settings.get()['update_mode'], 'manual')
        self.service.prepare_now(NEXT)
        self.service.tick()
        self.assertEqual(self.transfer.call_count, 1)
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True, ticket='bad'))
        self.assertFalse(apply_ready(self.settings, self.store, reopen=False, ticket=pending.token))
        self.launch.assert_not_called()
        signal = Mock()
        self.service.restart(NEXT, lambda store, receipt: signal)
        self.assertEqual(self.service.status()['automatic']['phase'], 'restarting')
        self.service.tick()
        self.assertTrue(self.service.stop())
        signal.send.assert_not_called()
        self.assertTrue(self.service.finish_restart(commit=True))
        self.assertFalse(self.service.finish_restart(commit=True))
        signal.send.assert_called_once()
        signal.close.assert_called_once()
        self.assertTrue(apply_ready(self.settings, self.store, reopen=True, ticket=pending.token))
        self.assertIn('/PXOPEN=1', self.launch.call_args.args[1])

    def test_one_click_keeps_metered_guard_and_respects_skip_and_busy(self):
        self.settings.update({'update_mode': 'notify'})
        self.check()
        self.service.network = lambda: False
        self.service.prepare_now(NEXT)
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'metered')
        self.transfer.assert_not_called()
        self.service.prepare_now(NEXT, metered=True)
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        self.service.busy = lambda: True
        offer = Mock()
        with self.assertRaises(UpdateError):
            self.service.restart(NEXT, offer)
        self.service.busy = lambda: False
        self.checker.ignore(NEXT)
        self.service.changed()
        for action in (lambda: self.service.prepare_now(NEXT), lambda: self.service.restart(NEXT, offer)):
            with self.assertRaises(UpdateError):
                action()
        self.service.tick()
        self.assert_clean()
        self.launch.assert_not_called()
        offer.assert_not_called()

    def test_prepare_during_transfer_joins_and_is_cleared_on_normal_exit(self):
        self.settings.update({'update_mode': 'notify'})
        self.check()
        self.service.prepare_now(NEXT)
        original = self.transfer.side_effect

        def joining(root, package, job):
            self.assertEqual(self.service.prepare_now(NEXT)['automatic']['phase'], 'preparing')
            return original(root, package, job)

        self.transfer.side_effect = joining
        self.service.tick()
        self.service.tick()
        self.assertTrue(self.service.status()['automatic']['once'])
        self.service.stop()
        self.assert_clean()
        self.assertEqual(self.transfer.call_count, 1)
        self.launch.assert_not_called()

    def test_restart_preflight_preserves_window_when_the_package_changed(self):
        pending = self.ready()
        self.store._target(pending).write_bytes(b'changed')
        offer = Mock()
        with self.assertRaises(UpdateError):
            self.service.restart(NEXT, offer)
        offer.assert_not_called()
        self.launch.assert_not_called()
        self.assertEqual(self.store.read(), pending)

    def test_restart_failure_and_closed_window_do_not_commit(self):
        pending = self.ready()
        with self.assertRaises(UpdateError):
            self.service.restart(NEXT, Mock(side_effect=UpdateError('no desktop')))
        self.assertEqual(self.store.read(), pending)
        signal = Mock()
        self.service.restart(NEXT, Mock(return_value=signal))
        self.service.finish_restart(commit=False)
        signal.close.assert_called_once()
        signal.send.assert_not_called()
        self.service.tick()
        self.assertEqual(self.store.read(), pending)
        self.now += MAX_AGE
        with self.assertRaises(UpdateError):
            self.service.restart(NEXT, Mock())
        self.launch.assert_not_called()

    @unittest.skipUnless(winapi.IS_WINDOWS, 'Windows named event handshake')
    def test_restart_requires_desktop_ack_and_explicit_release(self):
        from panxu import update_restart as restart
        import threading
        pending = self.ready()
        accepted, threads = [], []

        def start(store, ticket):
            self.assertFalse(restart.accept(store, 'wrong'))
            self.assertFalse(restart.accept(store, ticket.split('.')[0] + '.' + '0' * 32, timeout_ms=1))
            store.elevated = lambda: True
            self.assertFalse(restart.accept(store, ticket, timeout_ms=1))
            store.elevated = lambda: False
            threads.append(threading.Thread(target=lambda: accepted.append(
                restart.accept(store, ticket, timeout_ms=3000))))
            threads[-1].start()

        with self.assertRaises(UpdateError):
            restart.offer(self.store, pending, start=lambda *_: None, timeout=.01)
        go = restart.offer(self.store, pending, start=start)
        try:
            self.assertEqual(accepted, [])
            go.send()
            threads[-1].join(5)
            self.assertEqual(accepted, [pending.token])
        finally:
            go.close()
        self.launch.assert_not_called()

    def test_weekly_admin_user_reconfirms_before_elevation_without_redownloading(self):
        self.service.admin = True
        self.store.elevated = lambda: True
        self.ready()
        self.assertTrue(self.service.stop())
        self.now += 7 * 86400
        self.restart_service()
        confirm = Mock(return_value=self.doc)
        self.assertTrue(apply_ready(self.settings, self.store, reopen=True, confirm=confirm))
        confirm.assert_called_once_with(CURRENT)
        self.assertEqual(self.transfer.call_count, 1)
        self.assertEqual(self.launch.call_count, 1)
        self.assertIn('/PXOPEN=1', self.launch.call_args.args[1])

    def test_stale_package_waits_for_fresh_signature_and_obeys_backoff(self):
        pending = self.ready()
        self.now += MAX_AGE
        confirm = Mock(return_value=self.doc)
        for pref in ({'update_state': {'limited_until': self.now + 90}},
                     {'update_state': {'limited_until': 0, 'retry_at': self.now + 500}},
                     {'update_state': {'retry_at': 0, 'ignored_version': NEXT}},
                     {'update_state': {'ignored_version': ''}, 'update_mode': 'manual'}):
            self.settings.update(pref)
            self.assertFalse(apply_ready(self.settings, self.store, reopen=True, confirm=confirm))
        confirm.assert_not_called()
        self.settings.update({'update_mode': 'auto'})
        for doc in (None, dict(self.doc, signature='0' * 128), release(self.key, version='2.7.2'),
                    release(self.key, marker=MARKER.replace('c' * 64, '1' * 64))):
            with self.subTest(doc=doc is None):
                self.assertFalse(apply_ready(self.settings, self.store, reopen=True, confirm=lambda _: doc))
                self.assertTrue(self.store._target(pending).is_file())
        self.launch.assert_not_called()
        self.restart_service()
        self.probe.side_effect = UpdateError('offline')
        self.now += 30
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'waiting')
        self.assertTrue(self.service.stop())
        self.assertTrue(self.store._target(pending).is_file())
        self.assertEqual(self.transfer.call_count, 1)
        self.now += 31 * 86400
        self.restart_service()
        self.service.tick()
        self.assert_clean()

    def test_reconfirmed_in_background_can_apply_on_exit(self):
        self.ready()
        self.now += MAX_AGE + 1
        self.restart_service()
        self.now += 60
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        self.assertTrue(self.service.stop())
        self.assertTrue(apply_ready(self.settings, self.store, reopen=False,
                                    confirm=lambda _: self.checker.signed_release()))
        self.assertEqual(self.transfer.call_count, 1)

    def test_metered_to_wifi_after_restart_checks_once_and_prepares(self):
        self.check()
        self.service.network = lambda: False
        self.service.tick()
        self.assertTrue(self.service.stop())
        self.now += 300
        self.restart_service()
        self.service.tick()
        self.assertEqual(self.probe.call_count, 1)
        self.now += 15
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.transfer.call_count, 1)

    def test_transfer_recheck_is_bounded_and_waits_for_network_and_cooldown(self):
        self.check()
        self.restart_service()
        self.now += 13
        self.service.tick()
        self.assertEqual(self.probe.call_count, 1)
        self.now += 50
        self.service.network = lambda: False
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'metered')
        self.settings.update({'update_state': {'limited_until': self.now + 150}})
        self.service.network = lambda: True
        self.service.tick()
        self.assertEqual(self.probe.call_count, 1)
        self.now += 151
        self.probe.side_effect = UpdateError('offline')
        self.service.tick()
        self.checker.wait()
        for _ in range(10):
            self.service.tick()
            self.now += 90
        self.assertEqual(self.probe.call_count, 2)
        self.transfer.assert_not_called()
        self.now += 901
        self.probe.side_effect = lambda _: updater._VerifiedRelease(
            updater.verify_stable(self.doc), 'cloud', self.doc['signature'])
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        self.assertEqual(self.probe.call_count, 3)

    def test_retry_during_minute_cooldown_is_not_lost_or_replayed_after_consent_expires(self):
        self.check()
        self.restart_service()
        self.now += 30
        self.service.network = lambda: False
        self.service.retry(NEXT)
        self.service.tick()
        self.probe.assert_called_once()
        self.assertEqual(self.service.status()['automatic']['retry_at'], self.now + 30)
        self.now += 30
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.transfer.call_count, 1)
        self.store.discard(self.store.read())
        self.restart_service()
        self.settings.update({'update_state': {'limited_until': self.now + 300}})
        self.service.network = lambda: False
        self.service.retry(NEXT)
        self.service.tick()
        self.now += 301
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.transfer.call_count, 1)
        self.assertEqual(self.service.status()['automatic']['phase'], 'metered')

    def test_superseded_stale_download_never_runs_and_respects_user_opt_out(self):
        pending = self.ready()
        self.now += 7 * 86400
        self.doc = release(self.key, version='2.7.2')
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True, confirm=lambda _: self.doc))
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.service.tick()
        self.assertFalse(self.store._target(pending).exists())
        self.assertEqual(self.store.read().version, '2.7.2')
        self.settings.update({'update_mode': 'manual'})
        self.service.stop()
        self.assert_clean()
        self.launch.assert_not_called()

    def test_moved_portable_recovers_verified_package_without_extra_download(self):
        portable = stage(self.base / 'before' / 'PanXu', portable=True)
        self.settings.update({'portable_update_mode': 'auto'})
        self.restart_service(portable, admin=True)
        pending = self.ready()
        old = self.store.root
        self.assertTrue(self.service.stop())
        moved = self.base / '新 位置' / 'PanXu'
        moved.parent.mkdir()
        portable.root.rename(moved)
        self.now += 72 * 3600
        self.restart_service(Installation(moved, True))
        self.assertTrue(apply_ready(self.settings, self.store, reopen=True, confirm=lambda _: self.doc))
        self.assertFalse(old.exists())
        self.assertEqual(self.transfer.call_count, 1)
        self.assertIn(f'/PXPORTABLE="{moved}"', self.launch.call_args.args[1])
        self.assertEqual(self.store.read().package, pending.package)
        self.store.current = NEXT
        self.assertTrue(self.store.finish(attempts=1))
        self.assert_clean()

    def test_unrelated_portable_keeps_its_package_until_retention_deadline(self):
        portable = stage(self.base / 'before' / 'PanXu', portable=True)
        self.settings.update({'portable_update_mode': 'auto'})
        self.restart_service(portable)
        pending = self.ready()
        old = self.store
        extra = old.root / 'keep.txt'
        extra.write_bytes(b'keep')
        self.restart_service(stage(self.base / 'after' / 'PanXu', portable=True))
        self.service.tick()
        self.assertTrue(old._target(pending).is_file())
        self.assertIsNone(self.store.read())
        self.now += 31 * 86400
        self.restart_service()
        self.service.tick()
        self.assertFalse(old._target(pending).exists())
        self.assertEqual(extra.read_bytes(), b'keep')
        self.launch.assert_not_called()

    def test_other_cache_never_adopts_changed_content_or_discards_inflight_switch(self):
        portable = stage(self.base / 'before' / 'PanXu', portable=True)
        self.settings.update({'portable_update_mode': 'auto'})
        self.restart_service(portable)
        pending = self.ready()
        old = self.store
        moved = self.base / 'after' / 'PanXu'
        moved.parent.mkdir()
        portable.root.rename(moved)
        old._target(pending).write_bytes(b'changed')
        self.restart_service(Installation(moved, True))
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.assertEqual(old._target(pending).read_bytes(), b'changed')
        self.assertIsNone(self.store.read())
        old._target(pending).write_bytes(DATA)
        old._move(pending, 'applying')
        self.now += 31 * 86400
        self.restart_service()
        self.service.tick()
        self.assertEqual(old.read().stage, 'applying')
        self.assertTrue(old._target(pending).is_file())
        self.launch.assert_not_called()

    def test_installed_handoff_checks_signature_and_removes_only_its_own_package(self):
        manual = self.profile / 'updates' / SHA
        manual.mkdir(parents=True)
        for path in (manual / 'keep.exe', self.profile / 'history.jsonl', self.profile / 'chatgpt.dpapi'):
            path.write_bytes(b'keep')
        pending = self.ready()
        self.assertEqual(self.checker.status()['notes'], ['改进更新'])
        self.assertEqual(self.transfer.call_count, 1)
        self.assertEqual(self.transfer.call_args.args[1]['kind'], 'setup')
        self.assertTrue(self.transfer.call_args.args[1]['mirror'])
        self.assertTrue(apply_ready(self.settings, self.store, reopen=False))
        self.assertFalse(apply_ready(self.settings, self.store, reopen=False))
        self.launch.assert_called_once()
        path, params = self.launch.call_args.args
        self.assertEqual(path, str(self.store._target(pending)))
        self.assertIn('/PXUPDATE=2.7.0 /PXCOUNT=9', params)
        self.assertIn('/PXOPEN=0 /PXKIND=setup', params)
        self.assertFalse(self.store.finish())
        self.store.current = NEXT
        self.assertTrue(self.store.finish())
        self.assert_clean()
        for path in (manual / 'keep.exe', self.profile / 'history.jsonl', self.profile / 'chatgpt.dpapi'):
            self.assertEqual(path.read_bytes(), b'keep')

    def test_portable_is_opt_in_and_uses_its_own_cache(self):
        original = self.store.root
        portable = stage(self.base / '含 空格' / 'PanXu', portable=True)
        self.store = RefreshStore(self.profile, portable, CURRENT, clock=lambda: self.now, transfer=self.transfer,
                                  launch=self.launch, hold=lambda _: contextlib.nullcontext(), elevated=lambda: False,
                                  space=lambda _: SimpleNamespace(free=1 << 30))
        self.service.store = self.store
        self.check()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['mode'], 'notify')
        self.transfer.assert_not_called()
        self.settings.update({'portable_update_mode': 'auto'})
        self.service.changed()
        self.service.tick()
        self.assertNotEqual(original, self.store.root)
        self.assertTrue(apply_ready(self.settings, self.store, reopen=True))
        self.assertIn('/PXOPEN=1 /PXKIND=portable /PXID=', self.launch.call_args.args[1])
        self.assertIn(f'/PXPORTABLE="{portable.root}"', self.launch.call_args.args[1])
        self.assertFalse((portable.root / 'PanXu.install').exists())

    def test_transaction_paths_are_checked_before_downloading(self):
        # Equal Python string lengths, but a supplementary character needs two UTF-16 units.
        width = 125 - len(str(self.base).encode('utf-16-le')) // 2 - 1
        self.assertGreater(width, 0)
        short = stage(self.base / ('x' * width) / 'PanXu', portable=True)
        self.assertGreater(short.verify(CURRENT), 0)
        long = stage(self.base / ('x' * (width - 1) + '\U0001f4c1') / 'PanXu', portable=True)
        self.assertEqual(len(str(short.root)), len(str(long.root)))
        store = RefreshStore(self.profile, long, CURRENT, transfer=self.transfer, clock=lambda: self.now,
                             space=lambda _: SimpleNamespace(free=2 << 30))
        with self.assertRaisesRegex(UpdateError, '程序路径过长.*整个 PanXu 文件夹'):
            store.prepare(self.doc, self.job)
        self.transfer.assert_not_called()
        self.assert_clean()
        with self.assertRaisesRegex(UpdateError, '程序路径过长.*免安装版'):
            Installation(long.root, False).verify(CURRENT)

    def test_refuses_unknown_directories_changed_files_hardlinks_and_new_files(self):
        folder = self.setup.root
        (folder / 'notes').mkdir()
        with self.assertRaises(UpdateError):
            self.setup.verify(CURRENT)
        (folder / 'notes').rmdir()
        saved = self.base / 'old'
        os.link(folder / 'NOTICE', saved)
        with self.assertRaises(UpdateError):
            self.setup.verify(CURRENT)
        saved.unlink()
        (folder / 'NOTICE').write_bytes(b'NOTXCE')
        with self.assertRaises(UpdateError):
            self.setup.verify(CURRENT)
        (folder / 'NOTICE').write_bytes(b'NOTICE')
        self.ready()
        (folder / '自己的资料.txt').write_text('保留', encoding='utf-8')
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.launch.assert_not_called()
        self.assert_clean()
        self.assertEqual((folder / '自己的资料.txt').read_text('utf-8'), '保留')
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'blocked')

    def test_forged_unsigned_legacy_wrong_version_and_replayed_feed_cannot_prepare(self):
        for doc in (release(self.key, marker=''), release(self.key, marker='prefix' + MARKER),
                    release(self.key, version=CURRENT), release(self.key, version='2.6.1'),
                    dict(self.doc, signature='0' * 128), dict(self.doc, body='tampered')):
            with self.subTest(doc=doc['body']), self.assertRaises(UpdateError):
                signed_package(doc, CURRENT)
        self.probe.side_effect = None
        self.probe.return_value = self.doc
        self.check()
        self.service.tick()
        self.assertIsNone(self.checker.signed_release())
        self.transfer.assert_not_called()
        self.assert_clean()

    def test_cached_or_forged_receipt_never_authorizes_a_launch(self):
        pending = self.ready()
        receipt = self.store._receipt('ready')
        raw = json.loads(receipt.read_bytes())
        raw['release']['assets'][0]['digest'] = 'sha256:' + 'e' * 64
        receipt.write_text(json.dumps(raw), 'utf-8')
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.assertTrue(receipt.exists())
        self.launch.assert_not_called()
        self.assertTrue(self.store._target(pending).exists())

    def test_retry_without_a_signed_source_cannot_loop_or_override_metering_later(self):
        self.probe.side_effect = None
        self.probe.return_value = self.doc
        self.check()
        self.now += 61
        self.service.retry(NEXT)
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        for _ in range(8):
            self.now += 300
            self.service.tick()
        self.assertEqual(self.probe.call_count, 2)
        self.transfer.assert_not_called()

    def test_missing_zone_never_executes_and_exact_signed_cache_can_still_be_disposed(self):
        self.ready()
        with patch.object(downloads, '_marked', return_value=False):
            self.assertFalse(apply_ready(self.settings, self.store, reopen=False))
        self.launch.assert_not_called()
        self.assert_clean()

    def test_tampered_download_is_preserved_and_never_launched(self):
        pending = self.ready()
        target = self.store._target(pending)
        target.write_bytes(b'x' * len(DATA))
        self.assertFalse(apply_ready(self.settings, self.store, reopen=False))
        self.assertEqual(target.read_bytes(), b'x' * len(DATA))
        self.launch.assert_not_called()

    def test_cancel_corrupt_download_and_abrupt_shutdown_leave_no_partial_data(self):
        class Crash(BaseException):
            pass

        for failure in (fsops.Cancelled, Crash):
            class Stream(io.BytesIO):
                def read(self, *args):
                    if self.tell():
                        raise failure()
                    return super().read(7)
            self.store.transfer = lambda root, pkg, job: downloads.download(root, pkg, job, lambda _: Stream(DATA))
            # An abrupt process loss does not run the low-level finally block either.
            lost = patch.object(fsops, 'remove_file', return_value=False) if failure is Crash else contextlib.nullcontext()
            with lost, self.assertRaises(failure):
                self.store.prepare(self.doc, self.job)
            if failure is Crash:
                self.assertEqual(self.store.read().stage, 'preparing')
                self.assertEqual(len(list(self.store.root.rglob('*.part'))), 1)
                self.service.tick()
            self.assert_clean()
        self.store.transfer = lambda root, pkg, job: downloads.download(root, pkg, job, lambda _: io.BytesIO(b'z' * len(DATA)))
        with self.assertRaises(UpdateError):
            self.store.prepare(self.doc, self.job)
        self.assert_clean()

    def _next_release(self):
        directory = self.base / 'signed-new'
        stage(directory, portable=True)
        index = directory / 'PanXu.files.json'
        data = json.loads(index.read_bytes())
        data['version'] = NEXT
        index.write_text(json.dumps(data), encoding='utf-8')
        digest = hashlib.sha256(index.read_bytes()).hexdigest()
        self.doc = release(self.key, marker=MARKER.replace('c' * 64, digest))
        return directory

    def test_abandoned_transaction_recovers_only_verified_files_from_exact_directory(self):
        staged = self._next_release()
        pending = self.ready()
        self.assertTrue(apply_ready(self.settings, self.store, reopen=False))
        incoming = self.setup.root.parent / ('PanXu-incoming-' + pending.token)
        staged.rename(incoming)
        other = incoming.parent / 'PanXu-incoming-unrelated'
        other.mkdir()
        (incoming / 'personal.txt').write_bytes(b'KEEP')
        with self.assertRaises(UpdateError):
            self.store.discard(self.store.read())
        self.assertTrue((incoming / 'PanXu.exe').exists())
        self.assertEqual((incoming / 'personal.txt').read_bytes(), b'KEEP')
        (incoming / 'personal.txt').unlink()
        (incoming / 'NOTICE').write_bytes(b'REPLACED')
        with self.assertRaises(UpdateError):
            self.store.discard(self.store.read())
        self.assertEqual((incoming / 'NOTICE').read_bytes(), b'REPLACED')
        (incoming / 'NOTICE').write_bytes(b'NOTICE')
        self.service.tick()
        self.assertFalse(incoming.exists())
        self.assertTrue(other.exists())
        self.assert_clean()

    def test_post_swap_recovery_requires_the_actual_old_directory_and_a_matching_new_index(self):
        staged = self._next_release()
        pending = self.ready()
        self.assertTrue(apply_ready(self.settings, self.store, reopen=False))
        old = self.setup.root.parent / ('PanXu-previous-' + pending.token)
        self.setup.root.rename(old)
        staged.rename(self.setup.root)
        self.store.current = NEXT
        impostor = self.base / 'retained-original'
        old.rename(impostor)
        old.mkdir()
        (old / 'NOTICE').write_bytes(b'NOTICE')
        self.assertFalse(self.store.finish(attempts=1))
        self.assertTrue((old / 'NOTICE').exists())
        (old / 'NOTICE').unlink()
        old.rmdir()
        impostor.rename(old)
        self.assertTrue(self.store.finish(attempts=1))
        self.assertFalse(old.exists())
        self.assertTrue((self.setup.root / 'NOTICE').exists())
        self.assert_clean()

    def test_retains_unrelated_part_file(self):
        pending = self.ready()
        note = self.store._folder(pending) / ('panxu-' + '1' * 32 + '.part')
        note.write_bytes(b'personal note')
        self.store.discard(pending)
        self.assertEqual(note.read_bytes(), b'personal note')
        self.assertFalse(self.store._target(pending).exists())

    def test_elevation_scans_metering_or_low_space_defer(self):
        self.check()
        self.service.busy = lambda: True
        self.service.tick()
        self.transfer.assert_not_called()
        self.service.busy = lambda: False
        self.service.network = lambda: False
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'metered')
        self.transfer.assert_not_called()
        self.service.retry(NEXT)
        self.service.tick()
        self.store.elevated = lambda: True
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.assertEqual(self.store.read().stage, 'ready')
        self.store.elevated = lambda: False
        self.store.space = lambda _: SimpleNamespace(free=1234)
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.assert_clean()
        self.launch.assert_not_called()

    def test_disable_ignore_expiry_and_new_version_clean_the_superseded_package(self):
        self.ready()
        for change in ({'update_mode': 'notify'}, {'update_mode': 'manual'},
                       {'update_state': {'ignored_version': NEXT}}, {'update_state': {'latest_version': '2.7.2'}}):
            self.settings.update(change)
            self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
            self.service.tick()
            self.assert_clean()
            self.settings.update({'update_mode': 'auto', 'update_state': {'ignored_version': '', 'latest_version': NEXT}})
            self.store.prepare(self.doc, self.job)
        self.now += MAX_AGE
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.settings.update({'update_mode': 'manual'})
        self.service.tick()
        self.assert_clean()
        self.launch.assert_not_called()

    def test_cancelled_launch_or_failed_swap_does_not_loop(self):
        self.ready()
        self.launch.return_value = False
        self.assertFalse(apply_ready(self.settings, self.store, reopen=True))
        self.assert_clean()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'blocked')
        self.assertEqual(self.transfer.call_count, 1)
        self.launch.return_value = True
        self.service.retry(NEXT)
        self.service.tick()
        self.assertTrue(apply_ready(self.settings, self.store, reopen=True))
        self.service.tick()  # still running the previous version
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'blocked')
        self.assert_clean()
        self.assertEqual(self.transfer.call_count, 2)

    def test_manual_opt_out_and_no_background_transfer_for_unmanaged_copies(self):
        self.settings.update({'update_mode': 'manual', 'portable_update_mode': 'auto'})
        self.assertEqual(Settings(os.path.dirname(self.settings.path)).get()['update_mode'], 'manual')
        self.now += 100
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['mode'], 'manual')
        self.probe.assert_not_called()
        self.check()
        self.service.tick()
        self.transfer.assert_not_called()
        self.settings.update({'update_mode': 'auto'})
        self.service.store = None
        self.assertEqual(self.service.status()['automatic']['mode'], 'notify')
        self.service.tick()
        self.transfer.assert_not_called()

    def test_reopening_with_an_hour_old_success_finds_the_new_release_once(self):
        self.settings.update({'update_mode': 'notify',
                              'update_state': {'checked_at': self.now - 3600, 'latest_version': CURRENT}})
        self.restart_service()
        self.service.tick()
        self.assertEqual(self.service.status()['check_id'], 0)
        self.assertEqual(self.service.status()['automatic']['next_check'], self.now + 3)
        self.now += 2
        self.service.tick()
        self.probe.assert_not_called()
        self.now += 1
        self.service.tick()
        self.assertTrue(self.checker.wait()['has_update'])
        self.service.tick()
        self.assertEqual(self.service.status()['check_id'], 1)
        self.assertEqual(self.service.status()['automatic']['next_check'], self.now + 43200)
        self.probe.assert_called_once()
        self.transfer.assert_not_called()

    def test_repeated_launch_reuses_success_without_resetting_the_five_minute_clock(self):
        self.settings.update({'update_mode': 'notify'})
        self.check()
        checked = self.now
        for age in (0, 1, 60, 200, 296):
            self.now = checked + age
            self.restart_service()
            self.service.tick()
            self.assertEqual(self.service.status()['automatic']['next_check'], checked + 300)
            self.probe.assert_called_once()
        self.now = checked + 300
        self.service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.checker.next_check(), self.now + 43200)

    def test_switching_between_native_monitor_and_window_keeps_the_periodic_deadline(self):
        self.settings.update({'update_mode': 'notify'})
        self.check()
        checked = self.now
        for elapsed in (10, 300, 1800, 43194):
            self.now = checked + elapsed
            self.restart_service(continuing=True)
            self.service.tick()
            self.assertEqual(self.service.status()['automatic']['next_check'], checked + 43200)
            self.probe.assert_called_once()
        self.now = checked + 43200
        self.service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.checker.next_check(), self.now + 43200)
        self.now += 60
        self.restart_service(continuing=True)
        self.service.check(force=True)
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 3)

    def test_startup_never_adds_periodic_jitter_and_keeps_the_manual_interval(self):
        self.settings.update({'update_mode': 'notify'})
        self.check()
        self.now += 30
        self.restart_service()
        self.service.check(force=True)
        self.assertEqual(self.service.status()['check_id'], 0)
        self.probe.assert_called_once()
        self.now += 30
        self.service.check(force=True)
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.service.status()['check_id'], 1)
        self.now += 600
        service = AutoUpdate(self.checker, clock=lambda: self.now, jitter=lambda a, b: b)
        service.tick()
        self.assertEqual(service.status()['automatic']['next_check'], self.now - 600 + 43200 + 300)
        self.restart_service()
        service = AutoUpdate(self.checker, clock=lambda: self.now, jitter=lambda a, b: b)
        service.tick()
        self.assertEqual(service.status()['automatic']['next_check'], self.now + 8)
        self.now += 9
        service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 3)

    def test_reopen_while_limited_or_offline_never_shortens_backoff(self):
        self.settings.update({'update_mode': 'notify'})
        for server_limit in (False, True):
            limit = self.now + (75 if server_limit else 1800)
            self.probe.side_effect = UpdateError('retry', retry_at=limit if server_limit else 0)
            self.service.check(force=True)
            self.checker.wait()
            self.service.tick()
            self.assertEqual(self.service.status()['automatic']['next_check'], limit)
            self.now += 10
            self.restart_service()
            self.service.tick()
            self.assertEqual(self.service.status()['automatic']['next_check'], limit)
            before = self.probe.call_count
            if server_limit:
                self.service.check(force=True)
            self.now = limit - 1
            self.service.tick()
            self.assertEqual(self.probe.call_count, before)
            self.probe.side_effect = lambda _: updater._VerifiedRelease(
                updater.verify_stable(self.doc), 'cloud', self.doc['signature'])
            self.now = limit
            self.service.tick()
            self.checker.wait()
            self.assertEqual(self.probe.call_count, before + 1)
            self.assertEqual(self.checker.status()['state'], 'available')
            self.now += 90

    def test_startup_disabled_manual_until_opt_in_and_backwards_clock_does_not_stall(self):
        self.settings.update({'update_mode': 'manual'})
        self.service.tick()
        self.now += 600
        self.service.tick()
        self.assertIsNone(self.service.status()['automatic']['next_check'])
        self.probe.assert_not_called()
        self.settings.update({'update_mode': 'notify'})
        self.service.changed()
        self.service.tick()
        self.checker.wait()
        self.probe.assert_called_once()
        self.restart_service()
        self.service.tick()
        self.now -= 3600
        self.service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 2)

    def test_startup_failure_to_persist_cannot_create_a_probe_loop(self):
        self.settings.update({'update_mode': 'notify'})
        self.settings.update({'update_state': {'checked_at': self.now - 3600, 'latest_version': CURRENT}})
        self.now += 10
        with patch.object(self.settings, 'update', side_effect=OSError('read-only')):
            self.service.tick()
            self.assertEqual(self.checker.wait()['state'], 'error')
            for _ in range(10):
                self.now += 10
                self.service.tick()
        self.probe.assert_called_once()
        self.now += 1700
        self.service.tick()
        self.assertEqual(self.checker.wait()['state'], 'available')
        self.assertEqual(self.probe.call_count, 2)

    def test_waiting_for_fresh_signature_preserves_one_shot_only_on_local_cooldown(self):
        self.settings.update({'update_mode': 'manual'})
        self.check()
        self.now += 10
        self.restart_service()
        self.service.prepare_now(NEXT)
        self.service.tick()
        info = self.service.status()['automatic']
        self.assertEqual((info['phase'], info['reason'], info['retry_at']), ('waiting', 'starting', self.now + 50))
        self.probe.assert_called_once()
        self.now += 50
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.service.status()['automatic']['phase'], 'ready')
        self.transfer.assert_called_once()
        self.store.discard(self.store.read())
        self.restart_service()
        self.settings.update({'update_state': {'limited_until': self.now + 60}})
        self.service.prepare_now(NEXT)
        self.service.tick()
        self.assertNotEqual(self.service.status()['automatic']['reason'], 'starting')

    def test_scheduling_grace_and_periodic_checks_while_running(self):
        self.settings.update({'update_mode': 'notify'})
        self.service.tick()
        self.probe.assert_not_called()
        self.assertEqual(self.service.status()['automatic']['next_check'], self.now + 3)
        self.now += 3
        self.service.tick()
        self.checker.wait()
        self.service.tick()
        self.assertEqual(self.probe.call_count, 1)
        self.assertEqual(self.service.status()['automatic']['next_check'], self.now + 43200)
        self.now += 43199
        self.service.tick()
        self.assertEqual(self.probe.call_count, 1)
        self.now += 1
        self.service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 2)

    def test_time_advances_between_worker_and_checker_calls_without_postponing_due_check(self):
        self.settings.update({'update_mode': 'notify'})
        self.checker.clock = lambda: self.now + 0.003
        self.service._jitter = lambda a, b: b
        self.service.tick()
        self.now += 13
        self.service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 1)
        self.service.tick()
        self.now += 43200 + 301
        self.service.tick()
        self.checker.wait()
        self.assertEqual(self.probe.call_count, 2)

    def test_exit_immediately_after_changing_mode_does_not_keep_a_ready_package(self):
        self.ready()
        self.settings.update({'update_mode': 'manual'})
        self.service.changed()
        self.assertTrue(self.service.stop())
        self.assert_clean()
        self.launch.assert_not_called()

    def test_failures_back_off_through_restarts_respect_server_then_reset(self):
        self.probe.side_effect = UpdateError('offline')
        for seconds in (1800, 3600, 7200, 14400, 28800, 43200, 43200):
            checker = UpdateChecker(self.settings, CURRENT, self.probe, lambda: self.now)
            checker.check()
            checker.wait()
            self.assertEqual(checker.next_check(), self.now + seconds)
            self.now += seconds
        limit = self.now + 4000
        self.probe.side_effect = UpdateError('wait', retry_at=limit)
        self.checker.check()
        self.checker.wait()
        self.probe.side_effect = None
        self.probe.return_value = self.doc
        self.checker.check(force=True)
        self.assertEqual(self.checker.next_check(), limit)
        self.assertEqual(self.probe.call_count, 8)
        self.now = limit
        self.check()
        self.assertEqual(self.settings.get()['update_state']['failures'], 0)
        self.now -= 86400
        self.assertEqual(self.checker.next_check(), self.now)

    def test_transient_transfer_retries_are_bounded_across_windows(self):
        self.check()
        self.transfer.side_effect = downloads._Unavailable('network error')
        for i, wait in enumerate((1800, 7200, 0), 1):
            self.service.tick()
            self.assert_clean()
            self.assertEqual(self.transfer.call_count, i)
            self.service.tick()
            self.assertEqual(self.transfer.call_count, i)
            self.now += wait
        self.assertEqual(self.service.status()['automatic']['phase'], 'blocked')
        self.assertTrue(self.settings.get()['update_prepare']['blocked'])

    @unittest.skipUnless(winapi.IS_WINDOWS, 'Windows file sharing')
    def test_windows_hold_allows_verification_and_denies_overwrite_until_handoff(self):
        file = self.base / 'harmless.dat'
        file.write_bytes(DATA)
        with patch.object(winapi, '_sim', None), winapi.hold_update(str(file)):
            self.assertTrue(downloads._content_matches(file, len(DATA), SHA))
            with self.assertRaises(PermissionError):
                file.write_bytes(b'changed')
        file.write_bytes(b'no longer held')
