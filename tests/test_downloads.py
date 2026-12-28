"""Fictional release metadata and local byte streams. No network or installed files."""
import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from panxu import downloads, fsops, sandbox, updater
from panxu.api import Backend, Bridge
from panxu.jobs import Job
from panxu.settings import Settings
from panxu.updater import UpdateChecker, UpdateError, parse_release_payload


DATA = b'a fictional, non-executable PanXu package'
SHA = hashlib.sha256(DATA).hexdigest()


def payload():
    files = []
    for suffix in ('win-x64.zip', 'setup-x64.exe'):
        name = f'PanXu-9.0.1-{suffix}'
        files.append({'name': name, 'state': 'uploaded', 'digest': 'sha256:' + SHA, 'size': len(DATA),
                      'browser_download_url': f'{updater.RELEASES_URL}/download/v9.0.1/{name}'})
    return {'draft': False, 'prerelease': False, 'tag_name': 'v9.0.1', 'assets': files}


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.settings = Settings(temp.name)
        self.probe = Mock(return_value=payload())
        self.now = 10000
        self.checker = UpdateChecker(self.settings, '2.6.0', probe=self.probe, clock=lambda: self.now)
        self.package = parse_release_payload(payload(), '2.6.0')['packages'][0]
        self.job = Job('update_download', 'update')

    def test_ambiguous_or_mismatched_asset_and_bad_urls_are_not_downloaded(self):
        info = payload()
        info['assets'].append(info['assets'][0])
        self.assertEqual(parse_release_payload(info, '2.6.0')['packages'], [self.package])
        for bad in ('/../other', '/download/v1.2.0/%2e%2e', '/tag/v2.6.0?query',
                    '/tag/v2.6.0#', '/tag/v2.6.0\n', '/download/v1.0/x\\file.exe'):
            self.assertFalse(updater.safe_github_url(updater.RELEASES_URL + bad))
        for host in ('github.com:bad', 'github.com:443', 'github.com@other.org', 'other.com', 'github.com.'):
            self.assertFalse(updater.safe_github_url(updater.LATEST_RELEASE_URL.replace('github.com', host)))
        self.assertIsNone(updater.parse_version('2.' + '2' * 5000))
        info = payload()
        info['assets'][0]['name'] = 'PanXu-9.0.2-win-x64.zip'
        info['assets'][0]['browser_download_url'] = info['assets'][0]['browser_download_url'].replace('-9.0.1-', '-9.0.2-')
        info['assets'][1]['digest'] = 'sha256:bad'
        choices = parse_release_payload(info, '2.6.0')['packages']
        self.assertEqual([p['kind'] for p in choices], ['setup'])
        self.assertFalse(choices[0]['sha256'])

    def test_downloads_are_tied_to_current_api_data_never_edited_settings(self):
        self.checker.check()
        expected = self.checker.wait()['packages']
        self.assertEqual([p['kind'] for p in expected], ['setup', 'portable'])
        self.assertEqual(self.checker.package('9.0.1', 'setup', SHA), self.package)
        expected[0]['sha256'] = 'f' * 64
        self.settings.update({'update_state': {'packages': expected}})
        for args in (('9.0.1', 'setup', 'f' * 64), ('9.0.1', 'unknown', SHA),
                     ('9.0.2', 'setup', SHA), ('2.5.0', 'portable', SHA)):
            with self.assertRaises(UpdateError):
                self.checker.package(*args)
        self.assertEqual(self.probe.call_count, 1)
        self.now += 901
        self.probe.return_value['assets'][1]['digest'] = 'sha256:' + 'd' * 64
        with self.assertRaises(UpdateError):
            self.checker.package('9.0.1', 'setup', SHA)
        self.assertEqual(self.probe.call_count, 2)
        fresh = UpdateChecker(self.settings, '2.6.0', self.probe)
        with self.assertRaises(UpdateError):
            fresh.package('9.0.1', 'setup', 'f' * 64)
        self.assertEqual(self.probe.call_count, 3)

    def test_rate_limit_hint_and_last_success_survive_temporary_failure(self):
        self.checker.check()
        self.checker.wait()
        self.now += updater.AUTO_CHECK_INTERVAL + 1
        opener = Mock()
        opener.open.side_effect = HTTPError('https://example.invalid', 403, '', {'Retry-After': '120'}, io.BytesIO())
        self.checker.probe = updater.fetch_latest_payload
        with patch('urllib.request.build_opener', return_value=opener), patch('panxu.updater.time.time', return_value=self.now):
            self.checker.check()
            state = self.checker.wait()
            self.assertEqual(state['state'], 'error')
            self.assertIn('后可重试', state['message'])
            self.assertEqual(state['retry_at'], self.now + 120)
            self.assertEqual(state['checked_at'], 10000)
            self.assertTrue(state['has_update'])
            self.now += 30
            self.checker.check()
            self.checker.wait()
            self.assertEqual(opener.open.call_count, 1)
        self.checker.probe = self.probe
        self.now += 91
        self.checker.check()
        self.assertIsNone(self.checker.wait()['retry_at'])

    def test_only_github_asset_server_is_allowed(self):
        url = 'https://release-assets.githubusercontent.com/github-production-release-asset/123/abb-ccd?key=sample'
        self.assertTrue(downloads._destination(url))
        for bad in (url.replace('https:', 'http:'), url.replace('.com/', '.com.evil/'),
                    url.replace('.com/', '.com@host/'), url.replace('/123/', '/../'), url + '#bad',
                    '//other.host/', 'file:///C:/any.exe', 'https://127.0.0.1/'):
            stream = io.BytesIO()
            with self.assertRaises(UpdateError):
                downloads._AssetRedirect().redirect_request(None, stream, 302, '', {}, bad)
            self.assertTrue(stream.closed)

    def save(self, data=DATA):
        return downloads.download(self.data, self.package, self.job, lambda url: io.BytesIO(data))

    def test_verified_reuse_and_explicit_removal_only_of_the_right_bytes(self):
        result = self.save()
        path = Path(result['path'])
        self.assertFalse(result['reused'])
        self.assertEqual(path.read_bytes(), DATA)
        self.assertTrue(downloads._marked(path))
        cached = downloads.download(self.data, self.package, self.job, lambda url: self.fail('duplicate request'))
        self.assertTrue(cached['reused'])
        self.assertEqual([r['name'] for r in downloads.inventory(self.data)], [path.name])
        other = path.with_name('user.txt')
        other.write_bytes(b'keep')
        with self.assertRaises(UpdateError):
            downloads.discard(self.data, SHA, other.name)
        self.assertEqual(downloads.discard(self.data, SHA, path.name), len(DATA))
        self.assertFalse(path.exists())
        self.assertTrue(other.exists())

    def test_modified_file_is_neither_overwritten_nor_removed(self):
        path = Path(self.save()['path'])
        changed = DATA[::-1]
        path.write_bytes(changed)
        with self.assertRaises(UpdateError):
            self.save()
        with self.assertRaises(UpdateError):
            downloads.discard(self.data, SHA, path.name)
        self.assertEqual(path.read_bytes(), changed)

    def test_incomplete_oversized_wrong_digest_missing_mark_and_cancel(self):
        for blob in (DATA[:-1], DATA + DATA, DATA[::-1]):
            with self.assertRaises(UpdateError):
                self.save(blob)
        with patch('panxu.downloads._mark_download', side_effect=PermissionError):
            with self.assertRaises(UpdateError):
                self.save()

        class Abort(io.BytesIO):
            def read(stream, n):
                self.job.cancel.set()
                return stream.getvalue()
        with self.assertRaises(fsops.Cancelled):
            downloads.download(self.data, self.package, self.job, lambda url: Abort(DATA))
        self.assertFalse(list((self.data / 'updates').rglob('*')))

    def test_blocked_path_bad_name_and_injected_url_fail_before_the_network(self):
        with patch('panxu.downloads.fsops.has_reparse_ancestor', return_value=True):
            with self.assertRaises(UpdateError):
                self.save()
        for extras in ({'url': 'https://external.invalid/update.exe'}, {'name': '../file.exe'},
                       {'sha256': '../folder'}, {'size': 2**31}):
            with self.assertRaises(UpdateError):
                downloads.download(self.data, {**self.package, **extras}, self.job, lambda url: self.fail())
        self.assertFalse((self.data / 'updates').exists())

    def test_interrupted_response_and_short_content_length_leave_no_partial_file(self):
        class Interrupted(io.BytesIO):
            def read(self, n):
                raise ConnectionResetError()
        short = io.BytesIO(DATA)
        short.headers = {'Content-Length': '1'}
        for stream in (Interrupted(), short):
            with self.assertRaises(UpdateError):
                downloads.download(self.data, self.package, self.job, lambda url: stream)
            self.assertTrue(stream.closed)
        self.assertFalse(list((self.data / 'updates').rglob('*')))

    def test_hard_link_replacement_is_never_touched(self):
        path = Path(self.save()['path'])
        other = self.data / 'important'
        os.link(path, other)
        self.assertEqual(downloads.inventory(self.data), [])
        with self.assertRaises(UpdateError):
            downloads.discard(self.data, SHA, path.name)
        self.assertTrue(path.exists() and other.exists())

    def test_sandbox_sends_no_real_requests_and_creates_no_packages(self):
        sb = sandbox.Sandbox(str(self.data / 'demo'))
        sandbox.activate(sb)
        self.addCleanup(sandbox.deactivate)
        sb.state['update_payload'] = payload()
        backend = Backend(str(self.data / 'data'), sandbox=sb)
        bridge = Bridge(backend)
        with patch('panxu.downloads.download', side_effect=AssertionError('network')):
            result = bridge.call('update_download', {'version': '9.0.1', 'sha256': SHA, 'kind': 'setup'})
            self.assertTrue(result['ok'])
            job = backend.jobs.get(result['data'])
            for _ in range(60):
                if job.status != 'running':
                    break
                job.cancel.wait(.05)
            self.assertEqual(job.status, 'done')
            self.assertTrue(job.result['simulated'])
            self.assertEqual(bridge.call('update_files')['data'], [])
            self.assertFalse((self.data / 'data' / 'updates').exists())
