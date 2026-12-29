"""Synthetic large-directory and file-review workloads; run in separate fresh processes.

    python -B -m tools.benchmark_workspace folder
    python -B -m tools.benchmark_workspace inventory

No real file listing, file content or user profile is required. Timings measure
in-process work on generated metadata. They do not predict disk scan time.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import psutil

from panxu import file_review, scanner


class Entry:
    __slots__ = ('name', 'meta')

    def __init__(self, i):
        self.name = f'sample-{i:07d}.bin'
        self.meta = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=i % 1024, st_mtime=1700000000.)

    def stat(self, *, follow_symlinks):
        assert not follow_symlinks
        return self.meta


def folder(count, sample):
    @contextmanager
    def fake_entries(_):
        def generate():
            for i in range(count):
                if i % 10_000 == 0:
                    sample()
                yield Entry(i)
        yield generate()

    with tempfile.TemporaryDirectory(prefix='panxu-bench-') as home:
        scan = scanner.SpaceScan(home)
        with patch.object(scanner.os, 'scandir', fake_entries):
            rows, total, rest = scan.own_files(scan.root, limit=200)
    expected = []
    for size in reversed(range(1024)):
        for i in range(size, count, 1024):
            expected.append(Entry(i).name)
            if len(expected) == 200:
                break
        if len(expected) == 200:
            break
    assert total == count and [r['name'] for r in rows] == expected
    assert rest + sum(r['size'] for r in rows) == count // 1024 * sum(range(1024)) + sum(range(count % 1024))
    return {'returned': len(rows), 'remaining_bytes': rest}


def inventory(count, sample):
    index = file_review.Inventory()
    meta = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=766, st_birthtime_ns=1231231230,
                           st_ctime_ns=1231231230, st_mtime_ns=3216540099, st_dev=1)

    def path(i):
        return f'D:\\Sample\\WebCache\\{i // 2000:04d}\\cache-v1\\{i:010d}.bin'

    for i in range(count):
        meta.st_ino = i + 1
        if not index.add(path(i), meta):
            raise ValueError('unexpected duplicate or missing file')
        if i % 10_000 == 0:
            sample()
    sample()
    review = index.finish({'roots': [r'd:\sample\webcache']})
    assert len(review.packed) == file_review.WIDTH * count
    sample()
    wire = len(json.dumps(review))
    assert wire < 256
    checks = range(0, count, 5)
    for i in checks:
        meta.st_ino = i + 1
        assert review.allows(path(i), meta)
        meta.st_ino = i + 2
        assert not review.allows(path(i), meta)
    return {'packed_bytes': len(review.packed), 'webview_bytes': wire, 'lookups': 2 * len(checks)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=('folder', 'inventory'))
    parser.add_argument('--items', type=int, default=file_review.MAX_FILES)
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions required, omit -O')
    if not 1 <= args.items <= file_review.MAX_FILES:
        parser.error('item count outside the review limit')
    proc = psutil.Process(os.getpid())
    baseline = peak = proc.memory_info().rss

    def sample():
        nonlocal peak
        info = proc.memory_info()
        peak = max(peak, info.rss, getattr(info, 'peak_wset', 0))

    start = time.perf_counter()
    result = (folder if args.case == 'folder' else inventory)(args.items, sample)
    sample()
    print(json.dumps({'case': args.case, 'simulated': True, 'items': args.items, **result,
                      'seconds': round(time.perf_counter() - start, 3),
                      'peak_above_start_mib': round((peak - baseline) / 1024 ** 2, 2)}))


if __name__ == '__main__':
    main()
