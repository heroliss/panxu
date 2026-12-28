"""Non-blocking signed update check, independent of file scans and cleanup jobs."""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = 'heroliss/panxu'
RELEASES_URL = f'https://github.com/{REPO}/releases'
LATEST_RELEASE_URL = f'{RELEASES_URL}/latest'
LATEST_API_URL = f'https://api.github.com/repos/{REPO}/releases/latest'
CLOUD_BASE = 'https://panxu-dl.lumaliss.com/'
STABLE_URL = CLOUD_BASE + 'stable.json'
SITE_FEED_URL = 'https://heroliss.github.io/liss-works/updates/panxu/stable.json'
STABLE_PUBLIC_KEY = '8717536da97c38e365edb9da2c73ce17384c49ef23b4fda9078eb23c3e96e30e'
NUMBER = r'[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}'
ASSET_RE = re.compile(rf'PanXu(?:-v?({NUMBER}))?-(?:Windows|win)-x64\.zip', re.IGNORECASE | re.ASCII)
VERSION_RE = re.compile(rf'^[vV]?({NUMBER})$')
RELEASE_PATH = re.compile(rf'/{REPO}/releases(?:/?|/latest|/tag/v?{NUMBER}|/download/v?{NUMBER}/[A-Za-z0-9_.-]+)',
                          re.IGNORECASE | re.ASCII)
DIGEST_RE = re.compile(r'[0-9a-f]{64}')
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
AUTO_CHECK_INTERVAL = 12 * 3600
FAILURE_INTERVAL = 30 * 60
MANUAL_INTERVAL = 60
REFRESH_MARKER = re.compile(r'<!-- panxu-refresh-v1 sha256=([0-9a-f]{64}) -->')
MAX_RESPONSE_BYTES = 512 * 1024


class UpdateError(Exception):
    """Localized update check error safe to display in the UI."""

    def __init__(self, message, *, retry_at=0):
        super().__init__(message)
        self.retry_at = retry_at


def _timestamp(value) -> float:
    return float(value) if type(value) in (int, float) and 0 < value < 10**11 else 0


def _clean_package(asset, tag, version):
    if not isinstance(asset, dict) or asset.get('state') != 'uploaded':
        return None
    name, size = asset.get('name'), asset.get('size')
    if not isinstance(name, str) or type(size) is not int or not 0 < size <= MAX_PACKAGE_BYTES:
        return None
    if name == f'PanXu-{version}-setup-x64.exe':
        kind = 'setup'
    else:
        m = ASSET_RE.fullmatch(name)
        if not m or m.group(1) not in (None, version):
            return None
        kind = 'portable'
    url = f'{RELEASES_URL}/download/{tag}/{name}'
    if safe_github_url(asset.get('browser_download_url')) != url:
        return None
    digest = str(asset.get('digest') or '').lower()
    sha = digest[7:] if digest.startswith('sha256:') and DIGEST_RE.fullmatch(digest[7:]) else ''
    return {'kind': kind, 'name': name, 'size': size, 'size_label': format_size(size), 'url': url, 'sha256': sha}


def _packages(assets, tag, version):
    if not isinstance(assets, list) or not version or clean_version(tag) != version:
        return []
    found = {}
    for asset in assets:
        package = _clean_package(asset, tag, version)
        if package:
            kind = package['kind']
            found[kind] = None if kind in found else package
    return [found[k] for k in ('setup', 'portable') if found.get(k)]


def _cached_packages(rows, tag, version):
    if not isinstance(rows, list):
        return []
    # Cached descriptors can only be used for display. Download authorization
    # comes from a verified response in this process, never from settings.json or the UI.
    return _packages([{'state': 'uploaded', 'name': row.get('name'), 'size': row.get('size'),
                       'browser_download_url': row.get('url'), 'digest': 'sha256:' + str(row.get('sha256') or '')}
                      for row in rows[:3] if isinstance(row, dict)], tag, version)


def stable_fields(release: object) -> dict:
    """Normalize the two Windows artifacts. Only these signed fields ever reach the client."""
    if (not isinstance(release, dict) or release.get('draft') is not False or release.get('prerelease') is not False
            or not isinstance(release.get('tag_name'), str)
            or not re.fullmatch(r'v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}', release['tag_name'])
            or not isinstance(release.get('published_at'), str)
            or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', release['published_at'])
            or not isinstance(release.get('assets'), list)):
        raise UpdateError('正式版清单格式异常')
    tag = release['tag_name']
    assets = []
    for suffix in ('setup-x64.exe', 'win-x64.zip'):
        name = f'PanXu-{tag[1:]}-{suffix}'
        matches = [a for a in release['assets'] if isinstance(a, dict) and a.get('name') == name]
        row = matches[0] if len(matches) == 1 else None
        if (not row or not _clean_package(row, tag, tag[1:]) or not isinstance(row.get('digest'), str)
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', row['digest'])):
            raise UpdateError('正式版的文件、来源或校验信息不完整')
        assets.append({key: row[key] for key in ('name', 'size', 'digest', 'browser_download_url', 'state')})
    body = release.get('body')
    return {'schema': 1, 'repository': REPO, 'draft': False, 'prerelease': False, 'tag_name': tag,
            'published_at': release['published_at'], 'body': body[:4096] if isinstance(body, str) else '', 'assets': assets}


def stable_bytes(fields: dict) -> bytes:
    return b'PanXu stable v1\n' + json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def verify_stable(payload: object) -> dict:
    """Verify a public mirror without trusting its advertised hosts, extras or local settings."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if (not isinstance(payload, dict) or type(payload.get('schema')) is not int or payload['schema'] != 1
            or payload.get('repository') != REPO or not isinstance(payload.get('signature'), str)
            or not re.fullmatch('[0-9a-f]{128}', payload['signature'])):
        raise UpdateError('无法验证正式版清单的来源')
    fields = stable_fields(payload)
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(STABLE_PUBLIC_KEY))
        key.verify(bytes.fromhex(payload['signature']), stable_bytes(fields))
    except (ValueError, InvalidSignature):
        raise UpdateError('正式版清单签名不符') from None
    return fields


class _VerifiedRelease(dict):
    """Only the in-process verifier can mark a response as ready for mirror downloads."""

    def __init__(self, fields, source, signature=''):
        super().__init__(fields)
        self.source = source
        self.signature = signature


def parse_version(text: str) -> tuple[int, ...] | None:
    m = VERSION_RE.match(str(text or '').strip())
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split('.')]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def clean_version(text: str) -> str:
    m = VERSION_RE.match(str(text or '').strip())
    return m.group(1) if m else ''


def is_newer(candidate: str, current: str) -> bool:
    cand = parse_version(candidate)
    curr = parse_version(current)
    if cand is None or curr is None:
        return False
    return cand > curr


def format_size(size: int) -> str:
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        return ''
    if size < 1024:
        return f'{size} B'
    if size < 1024 ** 2:
        return f'{size / 1024:.0f} KB'
    if size < 1024 ** 3:
        mb = size / (1024 ** 2)
        return f'{mb:.0f} MB' if mb >= 100 else f'{mb:.1f} MB'
    return f'{size / (1024 ** 3):.1f} GB'


def safe_github_url(url: object) -> str:
    """Allow only official https://github.com/heroliss/panxu/releases... URLs."""
    if not isinstance(url, str) or len(url) > 320 or not url.isascii() or not url.isprintable() or '?' in url or '#' in url:
        return ''
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ''
    if parsed.scheme != 'https' or parsed.netloc.lower() != 'github.com' or url.strip() != url:
        return ''
    return url if RELEASE_PATH.fullmatch(parsed.path) and '..' not in parsed.path else ''


def extract_notes(body: object, limit: int = 6) -> list[str]:
    """Pull up to ``limit`` clean Chinese/plain-text highlights from a GitHub Release body."""
    if not isinstance(body, str) or not body.strip():
        return []
    notes: list[str] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith(('```', '---', '>')):
            continue
        if REFRESH_MARKER.fullmatch(line) or line.startswith('#'):
            continue
        if 'sha256' in line.lower() or line.lower().startswith('checksum'):
            continue
        bullet = re.sub(r'^[-*+]\s+|^\d+\.\s+', '', line).strip()
        if not bullet:
            continue
        bullet = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', bullet)
        bullet = bullet.replace('**', '').replace('__', '').strip()
        if len(bullet) > 140:
            bullet = bullet[:139].rstrip() + '…'
        notes.append(bullet)
        if len(notes) >= limit:
            break
    return notes


def parse_release_payload(payload: object, current_version: str) -> dict:
    if not isinstance(payload, dict):
        raise UpdateError('版本信息格式异常，请稍后再试')
    if payload.get('draft') is not False or payload.get('prerelease') is not False:
        raise UpdateError('暂未找到公开的正式版发布信息')
    tag_name = str(payload.get('tag_name') or '').strip()
    latest = clean_version(tag_name)
    if not latest:
        raise UpdateError('远端版本号格式无法识别')
    release_url = f'{RELEASES_URL}/tag/{tag_name}'
    packages = _packages(payload.get('assets'), tag_name, latest)
    portable = next((p for p in packages if p['kind'] == 'portable'), {})
    asset_size = portable.get('size', 0)
    published_at = str(payload.get('published_at') or '')[:10]
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', published_at):
        published_at = ''
    return {
        'source': payload.source if isinstance(payload, _VerifiedRelease) else 'github',
        'latest_version': latest,
        'tag_name': tag_name,
        'has_update': is_newer(latest, current_version),
        'release_url': release_url,
        'download_url': portable.get('url', release_url),
        'asset_name': portable.get('name', ''),
        'packages': packages,
        'asset_size': asset_size,
        'size_label': format_size(asset_size),
        'published_at': published_at,
        'notes': extract_notes(payload.get('body')),
    }


class _FixedAPI(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise UpdateError('版本查询地址已改变，请从官方发布页检查')


def fetch_latest_payload(current_version: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(
        LATEST_API_URL,
        headers={
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2026-03-10',
            'User-Agent': f'PanXu/{current_version}',
        },
        method='GET',
    )
    try:
        with urllib.request.build_opener(_FixedAPI).open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise UpdateError('版本信息响应过大，已中止读取')
            return json.loads(raw.decode('utf-8'))
    except urllib.error.HTTPError as exc:
        exc.close()
        headers = exc.headers or {}
        if exc.code == 429 or (exc.code == 403 and (headers.get('X-RateLimit-Remaining') == '0'
                                                   or headers.get('Retry-After'))):
            now = time.time()
            reset = headers.get('X-RateLimit-Reset') or ''
            delay = headers.get('Retry-After') or ''
            at = int(reset) if headers.get('X-RateLimit-Remaining') == '0' and re.fullmatch('[0-9]{10}', reset) else 0
            if re.fullmatch('[0-9]{1,5}', delay):
                at = max(at, now + int(delay))
            if not now < at <= now + 86400:
                at = now + MANUAL_INTERVAL
            raise UpdateError(_limited_until(at), retry_at=at) from None
        if exc.code == 403:
            raise UpdateError('GitHub 拒绝了本次查询，可直接查看官方发布页') from None
        if exc.code == 404:
            raise UpdateError('暂未找到公开的正式版发布信息') from None
        raise UpdateError(f'无法获取版本信息（状态码 {exc.code}）') from None
    except TimeoutError as exc:
        raise UpdateError('连接 GitHub 超时，请稍后再试') from exc
    except urllib.error.URLError as exc:
        if isinstance(getattr(exc, 'reason', None), TimeoutError):
            raise UpdateError('连接 GitHub 超时，请稍后再试') from None
        raise UpdateError('无法连接 GitHub 检查更新，请检查网络后重试') from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise UpdateError('版本信息格式异常，请稍后再试') from None
    except OSError:
        raise UpdateError('网络暂时不可用，请稍后再试') from None


def _mirror_payload(url: str, source: str, timeout: float, current: str):
    req = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'PanXu-Updater'})
    with urllib.request.build_opener(_FixedAPI).open(req, timeout=timeout) as resp:
        if resp.status != 200 or resp.url != url:
            raise UpdateError('无法确认更新源')
        raw = resp.read(65537)
    if not raw or len(raw) > 65536:
        raise UpdateError('版本清单大小不正确')
    data = json.loads(raw.decode('utf-8'))
    verified = verify_stable(data)
    if is_newer(current, verified['tag_name']):
        raise UpdateError('更新源正在同步')
    if source == 'site':
        # Snapshot age only controls fallback. The signature covers the release itself.
        if not -300 <= time.time() - _timestamp(data.get('generated_at')) <= 48 * 3600:
            raise UpdateError('备用版本清单已过期')
    return _VerifiedRelease(verified, source, data['signature'])


def fetch_stable(current_version: str) -> dict:
    """One bounded try per origin. Only the last resort uses the anonymous REST API."""
    for url, source, timeout in ((STABLE_URL, 'cloud', 4.0), (SITE_FEED_URL, 'site', 3.0)):
        try:
            return _mirror_payload(url, source, timeout, current_version)
        except urllib.error.HTTPError as exc:
            exc.close()
        except (UpdateError, OSError, ValueError, RecursionError, http.client.HTTPException):
            pass
    return fetch_latest_payload(current_version)


def reconfirm_cached(current_version: str, *, budget=2.0):
    """Bound the wait before normal startup even if DNS does not respect socket timeouts.

    Only for an already prepared release older than 48 hours. No settings writes, GitHub API,
    package downloads or late callbacks. Regular checking resumes in the application.
    """
    done = threading.Event()
    deadline = time.monotonic() + budget
    result = None

    def check():
        nonlocal result
        try:
            for url, source in ((STABLE_URL, 'cloud'), (SITE_FEED_URL, 'site')):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    release = _mirror_payload(url, source, min(1.3, remaining), current_version)
                    result = dict(release, signature=release.signature)
                    break
                except urllib.error.HTTPError as exc:
                    exc.close()
                except (UpdateError, OSError, ValueError, RecursionError, http.client.HTTPException):
                    continue
        finally:
            done.set()

    threading.Thread(target=check, daemon=True, name='panxu-confirm-ready').start()
    if done.wait(budget):
        return result
    return None


def _limited_until(at):
    return '更新源暂时限流，预计 ' + time.strftime('%H:%M:%S', time.localtime(at)) + ' 后可重试'


class UpdateChecker:
    """Thread-safe, cached, non-blocking release checker."""

    def __init__(self, settings, current_version: str, probe=fetch_stable, clock=time.time):
        self.settings = settings
        self.current_version = current_version
        self.probe = probe
        self.clock = clock
        self._lock = threading.RLock()
        self._running = False
        self._error = ''
        self._verified = None
        self._signed = None
        self._limited = 0
        self._done = threading.Condition(self._lock)

    def _stored(self) -> dict:
        raw = self.settings.get().get('update_state')
        return dict(raw) if isinstance(raw, dict) else {}

    def _cooldown(self, stored, now):
        # Respect explicit server backoff even for downloads and manual retries.
        limit = max(self._limited, _timestamp(stored.get('limited_until')))
        return limit if now < limit <= now + 86400 else 0

    def status(self) -> dict:
        stored = self._stored()
        with self._lock:
            running = self._running
            error = self._error
        latest = clean_version(stored.get('latest_version', ''))
        checked_at = _timestamp(stored.get('checked_at'))
        failed_at = _timestamp(stored.get('failed_at'))
        retry_at = _timestamp(stored.get('retry_at'))
        now = self.clock()
        limited = self._cooldown(stored, now)
        source = stored.get('source')
        if limited:
            error = _limited_until(limited)
        elif (not error or '限流' in error) and failed_at > checked_at:
            error = '上次检查未成功，可手动重试或查看官方发布页'
        has_update = bool(latest and is_newer(latest, self.current_version))
        ignored_ver = clean_version(stored.get('ignored_version', ''))
        ignored = bool(has_update and ignored_ver == latest)
        tag_name = str(stored.get('tag_name') or '')
        if not latest or clean_version(tag_name) != latest or tag_name != tag_name.strip():
            tag_name = f'v{latest}' if latest else ''
        release_url = f'{RELEASES_URL}/tag/{tag_name}' if latest else LATEST_RELEASE_URL
        packages = _cached_packages(stored.get('packages'), tag_name, latest)
        portable = next((p for p in packages if p['kind'] == 'portable'), {})
        asset_size = portable.get('size', 0)
        size_label = format_size(asset_size)
        published_at = str(stored.get('published_at') or '')[:10]
        notes = [x[:140] for x in stored.get('notes', [])[:6] if isinstance(x, str)] if isinstance(stored.get('notes'), list) else []

        if running:
            state = 'checking'
            message = '正在检查新版本…'
        elif error:
            state = 'error'
            message = error
        elif has_update:
            state = 'available'
            message = f'发现新版本 v{latest}' + (f'（{size_label}）' if size_label else '')
        elif checked_at > 0 and latest:
            state = 'up_to_date'
            message = f'当前已是最新版本 v{self.current_version}'
        else:
            state = 'idle'
            message = f'当前版本 v{self.current_version}'

        return {
            'state': state,
            'current_version': self.current_version,
            'latest_version': latest,
            'tag_name': tag_name,
            'has_update': has_update,
            'ignored': ignored,
            'checked_at': checked_at if checked_at > 0 else None,
            'retry_at': retry_at or None,
            'limited_until': limited or None,
            'source': source if source in ('cloud', 'site', 'github') else '',
            'release_url': release_url,
            'download_url': portable.get('url', release_url),
            'asset_name': portable.get('name', ''),
            'packages': packages,
            'asset_size': asset_size,
            'size_label': size_label,
            'published_at': published_at,
            'notes': notes,
            'message': message,
        }

    def next_check(self, now=None) -> float:
        """Earliest automatic check. A backward wall-clock change must not freeze checks."""
        now = self.clock() if now is None else now
        stored = self._stored()
        last = _timestamp(stored.get('checked_at'))
        retry = _timestamp(stored.get('retry_at'))
        failed = _timestamp(stored.get('failed_at'))
        return max(now, last + AUTO_CHECK_INTERVAL if 0 < last <= now and not last < failed <= now else 0,
                   retry if now < retry <= now + 86400 else 0, self._cooldown(stored, now))

    def signed_release(self):
        """Only an authenticated, recent, in-memory response can start a background transfer."""
        with self._lock:
            if self._signed and not self._running and not self._error:
                at, document = self._signed
                if 0 <= self.clock() - at < AUTO_CHECK_INTERVAL:
                    return dict(document)
        return None

    def check(self, force: bool = False) -> dict:
        stored = self._stored()
        checked_at = _timestamp(stored.get('checked_at'))
        retry_at = _timestamp(stored.get('retry_at'))
        now = self.clock()
        interval = MANUAL_INTERVAL if force else AUTO_CHECK_INTERVAL
        failed = _timestamp(stored.get('failed_at'))
        if (self._cooldown(stored, now) or (checked_at > 0 and 0 <= now - checked_at < interval
                                           and not checked_at < failed <= now)
                or (not force and now < retry_at <= now + 86400)):
            return self.status()
        with self._lock:
            if self._running:
                return self.status()
            self._running = True
            self._error = ''
            threading.Thread(target=self._run, daemon=True, name='panxu-update-check').start()
        return self.status()

    def _run(self) -> None:
        err = ''
        parsed = None
        retry_at = 0
        try:
            payload = self.probe(self.current_version)
            parsed = parse_release_payload(payload, self.current_version)
        except UpdateError as exc:
            err = str(exc)
            retry_at = exc.retry_at
        except Exception:  # noqa: BLE001 - never surface raw network/OS tracebacks
            err = '暂时无法检查更新，请稍后再试或查看官方发布页'
        if parsed is not None:
            with self._lock:
                self._verified = (self.clock(), parsed)
                self._signed = ((self.clock(), dict(payload, signature=payload.signature))
                                if isinstance(payload, _VerifiedRelease) and payload.signature else None)
                self._limited = 0
            prev = self._stored()
            ignored_ver = clean_version(prev.get('ignored_version', ''))
            if ignored_ver and is_newer(parsed['latest_version'], ignored_ver):
                ignored_ver = ''
            try:
                self.settings.update({'update_state': {
                    'checked_at': self.clock(), 'limited_until': 0, 'source': parsed['source'],
                    'latest_version': parsed['latest_version'],
                    'tag_name': parsed['tag_name'],
                    'release_url': parsed['release_url'],
                    'download_url': parsed['download_url'],
                    'asset_name': parsed['asset_name'],
                    'asset_size': parsed['asset_size'],
                    'packages': parsed['packages'],
                    'failed_at': 0, 'retry_at': 0, 'failures': 0,
                    'size_label': parsed['size_label'],
                    'published_at': parsed['published_at'],
                    'notes': parsed['notes'],
                    'ignored_version': ignored_ver,
                }})
            except OSError:
                err = '查询成功，但无法保存版本信息，请检查数据文件夹权限'
        else:
            with self._lock:
                self._verified = None
                self._signed = None
                self._limited = retry_at
            try:
                now = self.clock()
                previous = self._stored().get('failures')
                count = min(6, previous + 1) if type(previous) is int and previous >= 0 else 1
                delay = min(AUTO_CHECK_INTERVAL, FAILURE_INTERVAL * 2 ** (count - 1))
                self.settings.update({'update_state': {'failed_at': now, 'limited_until': retry_at, 'failures': count,
                                                       'retry_at': retry_at or now + delay}})
            except OSError:
                pass
        with self._lock:
            self._error = err
            self._running = False
            self._done.notify_all()

    def package(self, version, kind, sha256):
        """Pin a confirmed choice to fresh, in-memory metadata from a trusted source."""
        if kind not in ('portable', 'setup') or not isinstance(version, str) or not is_newer(version, self.current_version):
            raise UpdateError('请选择比现有版本更新的正式版')
        with self._lock:
            verified = self._verified
            if self._running:
                raise UpdateError('正在检查更新，请稍后再下载')
        if verified and 0 <= self.clock() - verified[0] <= 15 * 60:
            parsed = verified[1]
        else:
            until = self._cooldown(self._stored(), self.clock())
            if until:
                raise UpdateError(_limited_until(until), retry_at=until)
            try:
                parsed = parse_release_payload(self.probe(self.current_version), self.current_version)
            except UpdateError as exc:
                if exc.retry_at:
                    self._limited = exc.retry_at
                    try:
                        self.settings.update({'update_state': {'failed_at': self.clock(), 'limited_until': exc.retry_at,
                                                               'retry_at': exc.retry_at}})
                    except OSError:
                        pass
                raise
            with self._lock:
                self._verified = (self.clock(), parsed)
        if parsed['latest_version'] == version:
            for package in parsed['packages']:
                if package['kind'] == kind and package['sha256'] and package['sha256'] == sha256:
                    return dict(package, mirror=True) if parsed['source'] in ('cloud', 'site') else dict(package)
        raise UpdateError('正式版信息有变化或缺少校验值，请重新检查更新')

    def wait(self, timeout: float = 15.0) -> dict:
        with self._done:
            self._done.wait_for(lambda: not self._running, timeout=timeout)
        return self.status()

    def ignore(self, version: str = '') -> dict:
        prev = self._stored()
        ver = clean_version(version) or clean_version(prev.get('latest_version', ''))
        if ver:
            self.settings.update({'update_state': {**prev, 'ignored_version': ver}})
        return self.status()
