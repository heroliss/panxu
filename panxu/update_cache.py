"""Recognise portable folder renames and age out abandoned automatic downloads."""
from __future__ import annotations

import copy
import itertools
import json
import logging
import os
import re

from . import downloads, fsops
from .installation import read_small
from .refresh import RETENTION
from .updater import UpdateError

log = logging.getLogger(__name__)


def _relocate(store, old, pending):
    """Only the original directory may take its download. Do not guess an old filesystem path."""
    if (not store.installation.portable or pending.stage != 'ready' or pending.previous != store.current
            or fsops.has_reparse_ancestor(str(store.installation.root)) or store.read() is not None):
        return False
    row = json.loads(read_small(old._receipt('ready')))
    snapshot = row['previous_files']
    st = store.installation.root.lstat()
    if (not st.st_ino or not isinstance(snapshot, dict) or snapshot.get('volume') != st.st_dev
            or snapshot.get('directory') != st.st_ino or snapshot != store.installation.snapshot()):
        return False
    source = old._target(pending)
    package = pending.package
    if (not pending.confirmed(row['release']) or old.read() != pending
            or not downloads._content_matches(source, package['size'], package['sha256'])
            or not downloads._marked(source)):
        return False

    # The two folders are under the same local profile. Keep the original age, write a receipt
    # before moving anything and preserve the Internet zone. Never transfer a command or a path.
    new = store._begin(row['release'], pending.prepared, snapshot)
    try:
        downloads._folder(downloads._folder(store.root, 'updates'), package['sha256'])
        if (new.package != package or old.read() != pending or fsops.has_reparse_ancestor(str(source))
                or os.path.lexists(store._target(new))):
            raise UpdateError('自动更新文件已变化')
        source.rename(store._target(new))
        store._move(new, 'ready')
    except Exception:
        store.discard(new)
        raise
    old.discard(pending)
    return True


def maintain(store):
    """One bounded pass over PanXu's private cache. Unknown or applying transactions stay intact."""
    parent = store.root.parent
    if fsops.has_reparse_ancestor(str(parent)):
        return
    try:
        with os.scandir(parent) as entries:
            roots = [parent / e.name for e in itertools.islice(entries, 64)
                     if re.fullmatch('[0-9a-f]{24}', e.name) and e.name != store.root.name]
    except OSError:
        return
    for root in roots:
        try:
            # The key supplies a cache scope only. It cannot select an installation or an executable.
            other = copy.copy(store)
            other.root = root
            pending = other.read()
            if not pending or pending.stage == 'applying':
                continue
            if _relocate(store, other, pending):
                continue
            if store.clock() - pending.prepared >= RETENTION:
                other.discard(pending)
        except (OSError, ValueError, TypeError, KeyError, RecursionError, UpdateError):
            # An independent copy must not prevent this one from updating.
            log.info('Retained an unverifiable or busy automatic download')
