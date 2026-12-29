"""Read-only, on-demand reconciliation of a single recorded Recycle Bin operation."""
from __future__ import annotations

import collections
import math
import ntpath
import re
import time

from . import paths, winapi
from .oplog import MAX_ITEMS_PER_ENTRY


def _interval(entry):
    window = entry['details'].get('receipt_interval')
    if not isinstance(window, (list, tuple)) or len(window) != 2:
        return None
    start, end = window
    if not all(type(x) in (int, float) and 0 < x < 100_000_000_000 and math.isfinite(x)
               for x in (start, end, entry.get('time'))):
        return None
    if not start <= end <= entry['time']:
        return None
    return start, end


def _drive(path: str, sandbox):
    if sandbox is not None:
        return next((root for root in sandbox.drive_roots if paths.is_within(path, root)), None)
    # A record does not grant authority to probe a network share, original
    # path, device, mounted subdirectory or the Recycle Bin of another SID.
    if (not re.fullmatch(r'[A-Za-z]:\\[^:\x00]+', path) or ntpath.normpath(path) != path
            or path[3:].split('\\', 1)[0].casefold() == '$recycle.bin'):
        return None
    return path[:3].upper()


def inspect_batch(entry: dict, sandbox=None) -> dict:
    """Absence is inconclusive. Only return paths already present in this operation."""
    details = entry.get('details') or {}
    items = entry.get('items') or []
    rows, wanted = [], collections.defaultdict(dict)
    outcomes = details.get('outcomes', '')
    window = _interval(entry) if details and not entry.get('state') else None
    permanent = set(details.get('permanent') or [])
    uncertain = set(details.get('unconfirmed') or [])
    incomplete = len(permanent) < details.get('permanent_count', 0)
    for index, item in enumerate(items[:MAX_ITEMS_PER_ENTRY]):
        path = item.get('path') if isinstance(item, dict) else item
        if not isinstance(path, str) or not path:
            continue
        code = outcomes[index] if isinstance(outcomes, str) and index < len(outcomes) else ''
        row = {'path': path, 'status': 'manual', 'uncertain': code == '?' or path in uncertain}
        rows.append(row)
        if path in permanent or code == 'p':
            row['status'] = 'permanent'
        elif code == 's':
            row['status'] = 'split'
        elif window and (code or not incomplete):
            drive = _drive(path, sandbox)
            if not drive:
                row['status'] = 'unavailable'
                continue
            wanted[drive].setdefault(paths.key(path), []).append(row)

    deadline = time.monotonic() + 2.5
    read = sandbox.recovery_records if sandbox is not None else winapi.recovery_records
    for root, group in wanted.items():
        hits = {}
        try:
            if time.monotonic() >= deadline:
                raise TimeoutError
            for original, when, token in read(root, *window, deadline):
                key = paths.key(original)
                if key in group and window[0] - .005 <= when <= window[1]:
                    hits[key] = (when, token) if key not in hits else None
        except (OSError, ValueError) as exc:
            for matches in group.values():
                for row in matches:
                    row['status'] = 'limited' if isinstance(exc, TimeoutError) else 'unavailable'
            continue
        for key, matches in group.items():
            for row in matches:
                if key not in hits:
                    row['status'] = 'missing'
                elif hits[key] is None or len(matches) != 1:
                    row['status'] = 'ambiguous'
                else:
                    when, token = hits[key]
                    row.update(status='found', deleted_at=when)
                    if sandbox is not None:
                        if token is None:
                            row['status'] = 'restored'
                        else:
                            row['sandbox_id'] = token
    return {'id': entry['id'], 'time': entry['time'], 'state': entry.get('state'), 'items': rows,
            'total': max(len(rows), entry.get('item_count', 0)), 'checked_at': time.time(),
            'counts': dict(collections.Counter(r['status'] for r in rows))}
