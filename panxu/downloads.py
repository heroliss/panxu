"""Explicit, verified release downloads. Never unpack, install or run the result."""
from __future__ import annotations

import hashlib
import http.client
import os
import re
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import fsops
from .updater import CLOUD_BASE, DIGEST_RE, MAX_PACKAGE_BYTES, NUMBER, UpdateError, safe_github_url

_NAME = re.compile(rf'PanXu-{NUMBER}-(?:win-x64\.zip|setup-x64\.exe)')
_CHUNK = 256 * 1024
_ASSET_HOST = 'release-assets.githubusercontent.com'
_BLOCKED = '下载目录包含链接、云端占位符或无法访问，请改用官方发布页'


def _destination(url):
    """GitHub sends short-lived signed links. Never persist, log or show the query string."""
    if not isinstance(url, str) or len(url) > 16384 or not url.isascii() or not url.isprintable() or '\\' in url:
        return False
    try:
        target = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return (target.scheme == 'https' and target.netloc == _ASSET_HOST and not target.fragment
            and bool(re.fullmatch('/github-production-release-asset/[0-9]+/[a-zA-Z0-9-]+', target.path)))


class _AssetRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 2

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _destination(newurl):
            fp.close()
            raise UpdateError('更新下载跳转到未知地址，已停止')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Unavailable(UpdateError):
    """Retry only transport failures. Never retry a trust, disk or cancellation error."""


class _NoMirrorRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise UpdateError('盘序下载站跳转到了其他地址，已停止')


def _open(url):
    cloud = isinstance(url, str) and url.startswith(CLOUD_BASE) and _NAME.fullmatch(url[len(CLOUD_BASE):])
    if not cloud and not safe_github_url(url):
        raise UpdateError('更新下载地址不正确')
    req = urllib.request.Request(url, headers={'User-Agent': 'PanXu-Updater', 'Accept': 'application/octet-stream'})
    try:
        stream = urllib.request.build_opener(_NoMirrorRedirect if cloud else _AssetRedirect).open(req, timeout=8 if cloud else 12)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise _Unavailable(f'下载失败（状态码 {exc.code}），请重新检查版本或访问发布页') from None
    except (OSError, http.client.HTTPException, ValueError):
        raise _Unavailable('无法连接更新下载站，请稍后再试') from None
    if stream.status != 200 or not (stream.url == url or (not cloud and _destination(stream.url))):
        stream.close()
        raise UpdateError('下载来源或响应异常，已停止')
    return stream


def _folder(base, name):
    if fsops.has_reparse_ancestor(str(base)):
        raise UpdateError(_BLOCKED)
    folder = base / name
    folder.mkdir(exist_ok=True)
    if fsops.has_reparse_ancestor(str(folder)):
        raise UpdateError(_BLOCKED)
    return folder


def _regular(path):
    if fsops.has_reparse_ancestor(str(path)):
        return None
    st = path.lstat()
    return st if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= MAX_PACKAGE_BYTES else None


def _content_matches(path, size, sha, cancel=None):
    st = _regular(path)
    if not st or size != st.st_size:
        return False
    digest = hashlib.sha256()
    with path.open('rb') as src:
        if not os.path.samestat(st, os.fstat(src.fileno())):
            return False
        while chunk := src.read(_CHUNK):
            fsops.check_cancel(cancel)
            digest.update(chunk)
    latest = _regular(path)
    return (latest and os.path.samestat(st, latest) and st.st_mtime_ns == latest.st_mtime_ns
            and digest.hexdigest() == sha)


def _mark_download(path):
    if os.name == 'nt':
        # Preserve Windows' Internet zone and SmartScreen checks just like a browser.
        with open(str(path) + ':Zone.Identifier', 'x', encoding='ascii', newline='') as mark:
            mark.write('[ZoneTransfer]\r\nZoneId=3\r\n')


def _marked(path):
    if os.name != 'nt':
        return True
    try:
        with open(str(path) + ':Zone.Identifier', 'rb') as mark:
            return b'ZoneId=3' in mark.read(1024).splitlines()
    except OSError:
        return False


def _publish(tmp, target):
    if os.name == 'nt':
        os.rename(tmp, target)  # never replace a file supplied by someone else
    else:
        os.link(tmp, target)


def _temporary(folder, token):
    if token is None:
        return tempfile.NamedTemporaryFile(dir=folder, prefix='panxu-', suffix='.part', delete=False)
    if not isinstance(token, str) or not re.fullmatch('[0-9a-f]{32}', token):
        raise UpdateError('临时更新标识无效')
    return (folder / f'panxu-{token}.part').open('xb')


def _receive(package, folder, target, job, opener, *, cloud=False):
    tmp = None
    try:
        expected, sha = package['size'], package['sha256']
        count = 0
        deadline = time.monotonic() + 600
        url = CLOUD_BASE + package['name'] if cloud else package['url']
        stage_label = '盘序下载站' if cloud else 'GitHub'
        job.update(stage='connect', stage_label='正在连接' + stage_label, received=0, total=expected)
        with opener(url) as src:
            length = getattr(src, 'headers', {}).get('Content-Length')
            if length is not None and length != str(expected):
                raise UpdateError('下载大小与正式版记录不符，已停止')
            fsops.check_cancel(job.cancel)
            with _temporary(folder, package.get('_refresh_token')) as dest:
                tmp = Path(dest.name)
                while True:
                    fsops.check_cancel(job.cancel)
                    if time.monotonic() > deadline:
                        raise UpdateError('本次下载耗时过长，已停止，请稍后再试')
                    try:
                        block = src.read(_CHUNK)
                    except (OSError, http.client.HTTPException):
                        raise _Unavailable('下载连接中断，请检查网络后重试') from None
                    if not block:
                        break
                    count += len(block)
                    if count > expected:
                        raise UpdateError('下载超过正式版大小，已停止')
                    dest.write(block)
                    job.update(stage='transfer', stage_label=stage_label, received=count, total=expected)
                dest.flush()
                os.fsync(dest.fileno())
        fsops.check_cancel(job.cancel)
        job.update(stage='verify', stage_label='核对文件大小与 SHA-256')
        if count != expected or not _content_matches(tmp, expected, sha, job.cancel):
            raise UpdateError('文件不完整或 SHA-256 与正式版不符，未保存安装文件')
        _mark_download(tmp)
        fsops.check_cancel(job.cancel)
        if fsops.has_reparse_ancestor(str(tmp)) or not _marked(tmp):
            raise UpdateError('无法确认文件来源标记，未保存安装文件')
        _publish(tmp, target)
        if os.name == 'nt':
            tmp = None
    finally:
        if tmp and not fsops.has_reparse_ancestor(str(tmp)):
            fsops.remove_file(str(tmp), fsops.DeleteStats())


def download(data_dir, package, job, opener=_open):
    name, size, sha = package['name'], package['size'], package['sha256']
    if (not _NAME.fullmatch(name) or not DIGEST_RE.fullmatch(sha) or type(size) is not int
            or not 0 < size <= MAX_PACKAGE_BYTES or not safe_github_url(package['url'])
            or not package['url'].endswith('/' + name)):
        raise UpdateError('这份更新无法自动核对，请查看官方发布页')
    fsops.check_cancel(job.cancel)
    folder = None
    try:
        folder = _folder(_folder(Path(data_dir), 'updates'), sha)
        target = folder / name
        job.update(stage='prepare', stage_label='检查已有更新文件', total=size, received=0)
        reused = os.path.lexists(target)
        if reused:
            if not _content_matches(target, size, sha, job.cancel) or not _marked(target):
                raise UpdateError('同名文件已变动或来源标记缺失，已保留原文件。请到官方发布页重新下载')
        else:
            if package.get('mirror') is True:
                try:
                    _receive(package, folder, target, job, opener, cloud=True)
                except _Unavailable:
                    fsops.check_cancel(job.cancel)
                    job.update(fallback=True, stage='fallback', stage_label='下载站暂不可用，改用 GitHub', received=0)
                    _receive(package, folder, target, job, opener)
            else:
                _receive(package, folder, target, job, opener)
        return {'kind': package['kind'], 'name': name, 'path': str(target), 'size': size, 'sha256': sha,
                'reused': reused}
    except (OSError, http.client.HTTPException):
        raise UpdateError('无法保存更新，请检查可用空间、NTFS 文件夹权限或改用发布页') from None
    finally:
        if folder and not fsops.has_reparse_ancestor(str(folder)) and _empty(folder):
            fsops.remove_dir(str(folder))


def _empty(folder):
    try:
        return next(folder.iterdir(), None) is None
    except OSError:
        return False


def inventory(data_dir):
    """No recursive cleanup. Only exact package names below a digest in our own update store."""
    root = Path(data_dir) / 'updates'
    packages = []
    if fsops.has_reparse_ancestor(str(root)):
        return packages
    try:
        for folder in root.iterdir():
            if not DIGEST_RE.fullmatch(folder.name) or fsops.has_reparse_ancestor(str(folder)) or not folder.is_dir():
                continue
            for p in folder.iterdir():
                if not _NAME.fullmatch(p.name):
                    continue
                st = _regular(p)
                if st and _marked(p):
                    packages.append({'name': p.name, 'size': st.st_size, 'sha256': folder.name, 'path': str(p)})
                    if len(packages) >= 50:
                        return packages
    except OSError:
        pass
    return packages


def discard(data_dir, sha, name):
    for row in inventory(data_dir):
        if row['sha256'] == sha and row['name'] == name:
            target = Path(row['path'])
            try:
                if _content_matches(target, row['size'], sha) and _marked(target):
                    if fsops.remove_file(str(target), fsops.DeleteStats(), row['size']):
                        if not fsops.has_reparse_ancestor(str(target.parent)) and _empty(target.parent):
                            fsops.remove_dir(str(target.parent))
                        return row['size']
            except OSError:
                break
    raise UpdateError('更新文件已变动、正在使用或无法核验，未移除')
