"""Observe local free space separately from the bytes accounted for by a cleanup.

Only drive letters and readings are serialised. A missing reading, a swapped
volume or an unsupported location cannot turn into an invented gain.
"""
from __future__ import annotations

import ntpath
import os

from . import paths, winapi


def _local_letters():
    import psutil
    return {ntpath.splitdrive(p.mountpoint)[0].upper() for p in psutil.disk_partitions(all=False)
            if p.fstype and 'cdrom' not in (p.opts or '') and 'remote' not in (p.opts or '')}


def _reading(root, simulated):
    try:
        if not simulated and winapi.drive_type(root) not in (
                winapi.DRIVE_FIXED, winapi.DRIVE_REMOVABLE, winapi.DRIVE_RAMDISK):
            return None
        token = winapi.volume_id(root)
        if not token:
            return None
        free = winapi.disk_usage(root).free
        return (token, free) if type(free) is int and free >= 0 else None
    except (OSError, ValueError, OverflowError):
        return None


class SpaceWatch:
    """One before/after pair per local volume in a single operation."""

    def __init__(self, targets, *, all_drives=False, read=None):
        self.partial = False
        self.drives = []
        sim = winapi.simulation()
        roots = {}
        if sim is not None:
            for root in sim.drive_roots:
                if all_drives or any(paths.is_within(path, root) for path in targets):
                    roots[os.path.basename(root).upper() + ':'] = root
        else:
            letters = set()
            if all_drives:
                try:
                    letters.update(_local_letters())
                    if not letters:
                        self.partial = True
                except Exception:  # a failed partition query must never prevent cleanup
                    self.partial = True
            for path in targets:
                letters.add(ntpath.splitdrive(path)[0].upper())
            for letter in sorted(letters):
                if len(letter) == 2 and letter[0] in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' and letter[1] == ':':
                    roots[letter] = letter + '\\'
                else:
                    self.partial = True  # no probes of UNC paths or arbitrary device names
        self.read = read or (lambda root: _reading(root, sim is not None))
        volumes = set()
        for label, root in roots.items():
            before = self.read(root)
            if before:
                if before[0] in volumes:
                    continue
                volumes.add(before[0])
            self.drives.append((label, root, before))

    def finish(self, estimates=None, *, system=False):
        rows = []
        complete = bool(self.drives) and not self.partial
        for label, root, start in self.drives:
            before = start[1] if start else None
            end = self.read(root) if start else None
            after = end[1] if end and end[0] == start[0] else None
            delta = after - before if after is not None else None
            if delta is None:
                complete = False
            rows.append({'drive': label, 'before': before, 'after': after, 'delta': delta})
        change = {'drives': rows, 'delta': sum(r['delta'] for r in rows) if complete else None, 'system': system}
        if estimates:
            known = [n for n in estimates if type(n) is int and n >= 0]
            change.update(estimate=sum(known), unknown=len(estimates) - len(known))
        return change
