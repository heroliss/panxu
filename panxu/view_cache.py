"""Per-window WebView2 storage, unrelated to account credentials and browser profiles."""
from __future__ import annotations

import os
import re
import stat
import time
import uuid
from contextlib import contextmanager

from . import fsops

_OWNER = '.panxu-private-view'
_AGE = 24 * 3600


def _marker(name):
    return ('PanXu private WebView2 session v1\n' + name + '\n').encode('ascii')


def _remove(folder):
    """Only clean a recognisable, dedicated session left over from a crash."""
    owner = os.path.join(folder, _OWNER)
    if fsops.has_reparse_ancestor(owner):
        return
    st = os.lstat(owner)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return
    with open(owner, 'rb') as fh:
        if fh.read(128) != _marker(os.path.basename(folder)):
            return
    if set(os.listdir(folder)) - {_OWNER, 'profile'}:
        return
    profile = os.path.join(folder, 'profile')
    if os.path.lexists(profile):
        if (fsops.has_reparse_ancestor(profile) or not os.path.isdir(profile)
                or set(os.listdir(profile)) - {'EBWebView'}):
            return
        engine = os.path.join(profile, 'EBWebView')
        if os.path.lexists(engine):
            if fsops.has_reparse_ancestor(engine) or not os.path.isdir(engine):
                return
            fsops.delete_path(engine)
        if not fsops.remove_dir(profile):
            return
    if fsops.remove_file(owner, fsops.DeleteStats()):
        fsops.remove_dir(folder)


def sweep(data_dir, admin, now=None):
    if fsops.has_reparse_ancestor(data_dir):
        return
    prefix = 'view-admin-' if admin else 'view-user-'
    now = time.time() if now is None else now
    try:
        with os.scandir(data_dir) as entries:
            for item in entries:
                if not re.fullmatch(prefix + r'[0-9a-f]{32}', item.name):
                    continue
                try:
                    if not fsops.is_link(item) and now - item.stat(follow_symlinks=False).st_mtime > _AGE:
                        _remove(item.path)
                except OSError:
                    continue
    except OSError:
        pass


@contextmanager
def private_storage(data_dir, admin):
    """pywebview removes its user-data folder on close. Never give it a pre-existing folder."""
    if fsops.has_reparse_ancestor(data_dir):
        # Private mode with no storage_path makes pywebview create its own temp directory.
        yield None
        return
    sweep(data_dir, admin)
    name = ('view-admin-' if admin else 'view-user-') + uuid.uuid4().hex
    folder = os.path.join(data_dir, name)
    os.mkdir(folder)
    try:
        with open(os.path.join(folder, _OWNER), 'xb') as fh:
            fh.write(_marker(name))
        profile = os.path.join(folder, 'profile')
        os.mkdir(profile)
        yield profile
    finally:
        # The normal private-mode shutdown already removed profile. Leave any
        # remaining browser files alone while renderer processes are closing.
        try:
            if not os.path.lexists(os.path.join(folder, 'profile')) or (
                    not fsops.has_reparse_ancestor(os.path.join(folder, 'profile'))
                    and not os.listdir(os.path.join(folder, 'profile'))):
                _remove(folder)
        except OSError:
            pass
