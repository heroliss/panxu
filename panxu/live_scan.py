"""Bounded, display-only summaries. Never pass a live result, path, id or action to a preview."""
from __future__ import annotations

import heapq
import ntpath
import time
import unicodedata

from . import paths

ROWS = 5
INTERVAL = 1.2


def _label(text):
    name = str(text).strip()
    name = ''.join(c for c in name if unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    return (name[:44] + '…' + name[-20:] if len(name) > 65 else name) or '未命名'


class ReferencePreview:
    """First few filename mentions, not a verdict or a count of confirmed dependencies."""
    def __init__(self):
        self.names = []
        self.published = ()
        self.until = 0

    def add(self, basename):
        if len(self.names) < 3:
            label = _label(basename)
            if label not in self.names:
                self.names.append(label)

    def snapshot(self, now):
        if now >= self.until and len(self.names) != len(self.published):
            self.published = tuple(self.names)
            self.until = now + INTERVAL
        return self.published


class LiveScan:
    """One producer per job. Copy at most five examples per section, once per interval."""
    def __init__(self, job, clock=time.monotonic):
        self.job = job
        self.clock = clock
        self.sections = {}
        self.until = {}
        self.seq = 0
        self._best = {}
        self._items = {}
        self._types = {}
        self._offset = 0

    def _due(self, kind, force):
        return force or self.clock() >= self.until.get(kind, 0)

    def _send(self, kind, count, size, rows):
        self.until[kind] = self.clock() + INTERVAL
        group = {'kind': kind, 'count': count, 'size': size, 'rows': [
            {'name': _label(ntpath.basename(name) if kind in ('space', 'dups') else name), 'size': number, 'count': copies}
            for number, name, copies in rows[:ROWS]]}
        if self.sections.get(kind) == group or not rows and kind not in self.sections:
            return
        self.sections[kind] = group
        self.seq += 1
        self.job.update(preview={'seq': self.seq, 'sections': list(self.sections.values())})

    def space(self, states, *, force=False):
        if not self._due('space', force):
            return
        # Copy each worker's bounded heap in one operation. Never walk the directory tree again.
        largest = heapq.nlargest(ROWS, (row for state in states for row in state.top.copy() if row[0] > 0))
        self._send('space', len(largest), sum(row[0] for row in largest),
                   [(size, path, 1) for size, path, *_ in largest])

    def personal(self, records, *, reset=False, force=False):
        if reset:
            self._types.clear()
            self._offset = 0
        if not self._due('mine', force):
            return
        for index in range(self._offset, len(records)):
            file = records[index]
            bucket = self._types.setdefault(file.category, [0, 0])
            bucket[0] += file.disk_size
            bucket[1] += 1
        self._offset = len(records)
        rows = sorted(((size, paths.category_label(cat), n) for cat, (size, n) in self._types.items()), reverse=True)
        self._send('mine', len(records), sum(row[0] for row in rows), rows)

    def _add(self, kind, name, size, count=1):
        if size is None or size < 0:
            return
        totals = self._items.setdefault(kind, [0, 0])
        totals[0] += 1
        totals[1] += size
        best = self._best.setdefault(kind, [])
        if len(best) < ROWS:
            heapq.heappush(best, (size, name, count))
        elif best[0][0] < size:
            heapq.heapreplace(best, (size, name, count))

    def flush(self, kind, *, force=True):
        if kind in self._items and self._due(kind, force):
            self._send(kind, *self._items[kind], sorted(self._best[kind], reverse=True))

    def junk(self, name, result):
        if result.size and result.size > 0 and not result.scope_blocked and not result.error:
            self._add('junk', name, result.size)
        self.flush('junk', force=False)

    def duplicates(self, confirmed):
        for group in confirmed:
            files = group['files']
            self._add('dups', files[0]['path'], group['wasted'], len(files))
        self.flush('dups', force=False)

    def app(self, name, size):
        self._add('apps', name, size)
        self.flush('apps', force=False)
