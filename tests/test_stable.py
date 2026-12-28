"""Offline update-source trust, fallback and throttling tests."""
import copy
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from panxu import downloads, fsops, updater as u
from panxu.jobs import Job
from panxu.settings import Settings
from tools.sign_stable import sign, signing_key
from tools.verify_download import verify_files


DATA = b'synthetic, not a program'
SHA = hashlib.sha256(DATA).hexdigest()


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.status = 200
        self.url = url


class StableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.settings = Settings(tmp.name)
        self.key = Ed25519PrivateKey.generate()
        key = patch.object(u, 'STABLE_PUBLIC_KEY', self.key.public_key().public_bytes_raw().hex())
        key.start()
        self.addCleanup(key.stop)
        self.release = {'tag_name': 'v8.6.2', 'published_at': '2026-12-01T00:00:00Z', 'draft': False,
                        'prerelease': False, 'assets': [], 'body': '改进 • 下载 🤝\n- 说明'}
        for suffix in ('win-x64.zip', 'setup-x64.exe'):
            name = 'PanXu-8.6.2-' + suffix
            (self.folder / name).write_bytes(DATA)
            self.release['assets'].append({'name': name, 'size': len(DATA), 'digest': 'sha256:' + SHA,
                                           'state': 'uploaded', 'browser_download_url': f'{u.RELEASES_URL}/download/v8.6.2/{name}'})
        self.feed = sign(self.release, self.folder, self.key)
        self.feed['generated_at'] = int(time.time())
        self.urls = []
        self.job = Job('update_download', 'update')

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI signing identity')
    def test_signer_still_checks_its_local_directory_and_never_overwrites_an_identity(self):
        with patch.dict(os.environ, {'LOCALAPPDATA': str(self.folder)}), \
                patch('tools.sign_stable.winapi.protect_secret', return_value=(b'fixture', 'dpapi')), \
                patch('tools.sign_stable.winapi.unprotect_secret', return_value=self.key.private_bytes_raw()):
            with self.assertRaisesRegex(RuntimeError, 'Missing'):
                signing_key()
            self.assertEqual(signing_key(create=True).public_key().public_bytes_raw(),
                             self.key.public_key().public_bytes_raw())
            with self.assertRaises(FileExistsError):
                signing_key(create=True)
            self.assertEqual((self.folder / 'PanXuRelease' / 'stable-ed25519.dpapi').read_bytes(), b'fixture')

    def test_offline_check_accepts_either_file_or_both_without_the_private_key(self):
        manifest = self.folder / 'stable.json'
        manifest.write_text(json.dumps(self.feed), encoding='utf-8-sig')
        paths = [self.folder / asset['name'] for asset in self.feed['assets']]
        with patch('tools.sign_stable.signing_key', side_effect=AssertionError), \
                patch('urllib.request.build_opener', side_effect=AssertionError):
            for selected in (paths, paths[:1], paths[1:]):
                verified = verify_files(manifest, '8.6.2', selected)
                self.assertEqual([a['name'] for a in verified], [p.name for p in selected])
            for selected in ([], paths * 2, paths[:1] * 2, [manifest]):
                with self.assertRaises(ValueError):
                    verify_files(manifest, '8.6.2', selected)
            with self.assertRaisesRegex(ValueError, 'version'):
                verify_files(manifest, '8.6.3', paths)
            paths[1].write_bytes(DATA[:-1] + b'!')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                verify_files(manifest, 'v8.6.2', paths)
            paths[1].write_bytes(DATA[:-1])
            with self.assertRaisesRegex(ValueError, 'size'):
                verify_files(manifest, '8.6.2', paths)

    def test_offline_check_authenticates_the_manifest_before_opening_any_package(self):
        manifest = self.folder / 'stable.json'
        paths = [self.folder / a['name'] for a in self.feed['assets']]
        with patch('tools.verify_download.check_package', side_effect=AssertionError):
            for change in ({'body': 'altered'}, {'signature': None}, {'signature': '1' * 128}):
                manifest.write_text(json.dumps({**self.feed, **change}), encoding='utf-8')
                with self.assertRaises(u.UpdateError):
                    verify_files(manifest, '8.6.2', paths)
            manifest.write_bytes(b' ' * 65537)
            with self.assertRaisesRegex(ValueError, 'too large'):
                verify_files(manifest, '8.6.2', paths)

    def using(self, responses):
        def fetch(req, timeout):
            self.urls.append(req.full_url)
            self.assertLessEqual(timeout, 12 if req.full_url.startswith(u.RELEASES_URL) else 8)
            self.assertNotIn('Authorization', req.headers)
            item = responses[req.full_url]
            if isinstance(item, Exception):
                raise item
            data = item if isinstance(item, bytes) else json.dumps(item).encode('utf-8')
            return Response(data, req.full_url)
        return patch('urllib.request.build_opener', return_value=Mock(open=fetch))

    def test_cloud_and_backup_verify_independently_before_using_github(self):
        with self.using({u.STABLE_URL: self.feed}):
            checker = u.UpdateChecker(self.settings, '2.6.0')
            checker.check()
            view = checker.wait()
            self.assertEqual(view['source'], 'cloud')
            self.assertTrue(checker.package('8.6.2', 'setup', SHA)['mirror'])
            self.assertEqual(self.urls, [u.STABLE_URL])
        with self.using({u.STABLE_URL: TimeoutError(), u.SITE_FEED_URL: self.feed}):
            p = u.fetch_stable('2.6.0')
            self.assertEqual(p.source, 'site')
            self.assertEqual(self.urls[-2:], [u.STABLE_URL, u.SITE_FEED_URL])
        with self.using({u.STABLE_URL: b'wrong', u.SITE_FEED_URL: {**self.feed, 'generated_at': 1},
                         u.LATEST_API_URL: {**self.release, 'source': 'cloud', 'mirror': True}}):
            p = u.fetch_stable('2.6.0')
            self.assertEqual(u.parse_release_payload(p, '2.6.0')['source'], 'github')
            self.assertEqual(self.urls[-3:], [u.STABLE_URL, u.SITE_FEED_URL, u.LATEST_API_URL])

    def test_corrupt_and_old_cloud_data_cannot_authorize_mirrors(self):
        for bad in ({'repository': 'someone/else'}, {'body': 'oops'}, {'draft': True}, {'schema': True},
                    {'tag_name': 'v9.9.9'}, {'signature': 'f' * 128}, {'assets': self.feed['assets'][:1]},
                    {'assets': self.feed['assets'] * 2}, {'prerelease': True}):
            with self.assertRaises(u.UpdateError):
                u.verify_stable({**self.feed, **bad})
        for key, value in [('size', 3), ('digest', 'sha256:' + 'a' * 64),
                           ('browser_download_url', 'https://not-an-official-source.invalid/'), ('state', 'new')]:
            bad = copy.deepcopy(self.feed)
            bad['assets'][0][key] = value
            with self.assertRaises(u.UpdateError):
                u.verify_stable(bad)
        with self.using({u.STABLE_URL: self.feed, u.SITE_FEED_URL: b' ' * 65537, u.LATEST_API_URL: self.release}):
            self.assertEqual(u.parse_release_payload(u.fetch_stable('8.6.3'), '8.6.3')['source'], 'github')
        (self.folder / self.feed['assets'][0]['name']).write_bytes(b'?' * len(DATA))
        with self.assertRaises(ValueError):
            sign(self.release, self.folder, self.key)

    def test_startup_confirmation_only_accepts_signed_sources_and_has_a_deadline(self):
        with self.using({u.STABLE_URL: self.feed}):
            self.assertEqual(u.verify_stable(u.reconfirm_cached('8.6.1')), u.verify_stable(self.feed))
        with self.using({u.STABLE_URL: TimeoutError(), u.SITE_FEED_URL: self.feed}):
            self.assertEqual(u.verify_stable(u.reconfirm_cached('8.6.1')), u.verify_stable(self.feed))
        with self.using({u.STABLE_URL: dict(self.feed, body='changed'), u.SITE_FEED_URL: b'bad'}):
            self.assertIsNone(u.reconfirm_cached('8.6.1'))
        self.assertNotIn(u.LATEST_API_URL, self.urls)
        started, finish, exited = threading.Event(), threading.Event(), threading.Event()

        def stalled(*args):
            started.set()
            finish.wait(3)
            exited.set()
            raise TimeoutError

        with patch.object(u, '_mirror_payload', side_effect=stalled):
            try:
                begin = time.monotonic()
                self.assertIsNone(u.reconfirm_cached('8.6.1', budget=0.15))
                self.assertTrue(started.is_set())
                self.assertLess(time.monotonic() - begin, 1.5)
            finally:
                finish.set()
                self.assertTrue(exited.wait(1))

    def test_transport_fallback_is_bounded_and_verifies_the_same_artifact(self):
        item = dict(u.parse_release_payload(self.release, '1.0')['packages'][0], mirror=True)
        mirror_url = u.CLOUD_BASE + item['name']
        with self.using({mirror_url: TimeoutError(), item['url']: DATA}):
            result = downloads.download(self.folder, item, self.job)
        self.assertEqual(Path(result['path']).read_bytes(), DATA)
        self.assertTrue(self.job.progress['fallback'])
        self.assertEqual(self.urls, [mirror_url, item['url']])
        self.assertFalse(list(self.folder.rglob('*.part')))

    def test_no_fallback_on_corruption_invalid_path_or_cancellation(self):
        item = dict(u.parse_release_payload(self.release, '1.0')['packages'][0], mirror=True)
        url = u.CLOUD_BASE + item['name']
        with self.using({url: DATA[::-1]}):
            with self.assertRaisesRegex(u.UpdateError, 'SHA-256'):
                downloads.download(self.folder, item, self.job)
        with self.assertRaises(u.UpdateError):
            downloads._NoMirrorRedirect().redirect_request(None, io.BytesIO(), 302, '', {}, item['url'])
        for wrong in (url + '?q', url + '#wrong', u.CLOUD_BASE + '../' + item['name'],
                      u.CLOUD_BASE.replace('.com/', '.com.other.org/') + item['name']):
            with self.using({}), self.assertRaises(u.UpdateError):
                downloads._open(wrong)
        def abort(_):
            self.job.cancel.set()
            raise downloads._Unavailable('offline')
        with self.assertRaises(fsops.Cancelled):
            downloads.download(self.folder, item, self.job, abort)
        self.assertFalse(list(self.folder.rglob('*.part')))
        self.assertEqual(self.urls, [url])

    def test_real_limits_survive_restart_and_manual_force_does_not_hammer(self):
        now = [1750000000.0]
        def check():
            return u.UpdateChecker(self.settings, '1.0', u.fetch_latest_payload, lambda: now[0])

        error = urllib.error.HTTPError(u.LATEST_API_URL, 403, '', {
            'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '1750000121'}, io.BytesIO())
        with self.using({u.LATEST_API_URL: error}), patch.object(u.time, 'time', side_effect=lambda: now[0]):
            checker = check()
            checker.check(force=True)
            self.assertEqual(checker.wait()['limited_until'], now[0] + 121)
            for client in (checker, check()):
                self.assertIn('限流', client.check(force=True)['message'])
                with self.assertRaisesRegex(u.UpdateError, '限流'):
                    client.package('8.6.2', 'setup', SHA)
            self.assertEqual(self.urls, [u.LATEST_API_URL])
        now[0] += 125
        with self.using({u.LATEST_API_URL: self.release}):
            checker.check(force=True)
            self.assertEqual(checker.wait()['state'], 'available')
            self.assertIsNone(checker.status()['limited_until'])
            checker.check(force=True)
            checker.wait()
            self.assertEqual(len(self.urls), 2)

    def test_plain_403_is_not_reported_as_rate_limiting(self):
        error = urllib.error.HTTPError(u.LATEST_API_URL, 403, '', {
            'X-RateLimit-Remaining': '37', 'X-RateLimit-Reset': str(int(time.time()) + 100)}, io.BytesIO())
        with self.using({u.LATEST_API_URL: error}), self.assertRaisesRegex(u.UpdateError, '拒绝') as got:
            u.fetch_latest_payload('1.0')
        self.assertFalse(got.exception.retry_at)
        self.assertNotIn('限流', str(got.exception))
