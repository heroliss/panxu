"""Switch an idle desktop to its native notification icon.

The child starts first. A short-lived, pagefile-backed section lets the old
window cancel the transfer if the user reopens it. No files, named pipes,
window handles, permissions, model identifiers or credentials are handed off.
The normal single-instance lock still gates all profile and UI access.
"""
from __future__ import annotations

import ctypes as ct
import json
import math
import mmap
import re
import secrets
import time
from ctypes import wintypes as wt

# Only graph samples. Never restore an actionable reading from the other process.
KEYS = ('total', 'available', 'ram', 'cpu', 'gpu', 'read', 'write', 'receive', 'send',
        'dedicated', 'commit', 'limit', 'processes', 'battery', 'cpu_temp', 'gpu_temp')
PAGES = ('home', 'resources', 'settings')
CAPACITY = 128 * 1024
READY, COMMIT, ABORT = 1, 2, 3


def _name(ticket):
    return 'Local\\PanXu-Resident-' + ticket


def _number(value):
    return type(value) in (int, float) and 0 <= value < 2**63 and math.isfinite(value)


def encode(page, trend):
    rows = [[at, *(data.get(key) for key in KEYS)] for at, data in trend[-301:]]
    return json.dumps([PAGES.index(page), rows], separators=(',', ':'), allow_nan=False).encode('ascii')


def decode(payload, now):
    """An invalid or expired graph is disposable. Never import arbitrary fields."""
    try:
        index, rows = json.loads(payload)
        if type(index) is not int or not 0 <= index < len(PAGES) or type(rows) is not list or len(rows) > 301:
            raise ValueError
        result = []
        for row in rows:
            if type(row) is not list or len(row) != len(KEYS) + 1:
                raise ValueError
            at, *values = row
            if not _number(at) or (result and at <= result[-1][0]):
                raise ValueError
            if any(v is not None and not _number(v) for v in values):
                raise ValueError
            if None in values[:3] or not 0 <= values[1] <= values[0] or not values[0]:
                raise ValueError
            data = {k: v for k, v in zip(KEYS, values) if v is not None}
            if (any(data.get(key, 0) > 100 for key in ('ram', 'cpu', 'gpu', 'battery'))
                    or any(not 0 < data.get(key, 1) <= 150 for key in ('cpu_temp', 'gpu_temp'))):
                raise ValueError
            if 0 <= now - at <= 300:
                if result and at - result[-1][0] > 15:
                    result.clear()
                result.append((at, data))
        return PAGES[index], result
    except (ValueError, TypeError, OverflowError, RecursionError):
        return 'home', []


def _existing(name):
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    kernel.OpenFileMappingW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel.OpenFileMappingW(6, False, name)  # FILE_MAP_READ | FILE_MAP_WRITE
    if not handle:
        return None
    try:
        return mmap.mmap(-1, CAPACITY, tagname=name)
    finally:
        kernel.CloseHandle(handle)


class Transfer:
    def __init__(self, block):
        self.block = block

    def finish(self, success):
        if self.block is not None:
            self.block[0] = COMMIT if success else ABORT
            self.block.close()
            self.block = None


def prepare(launch, page, trend, valid):
    """Called on a worker. A failed launch leaves the current tray and work intact."""
    ticket = secrets.token_hex(16)
    payload = encode(page, trend)
    if len(payload) + 5 > CAPACITY:
        raise ValueError('Unexpected monitor data')
    launch(ticket)
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        block = _existing(_name(ticket))
        if block is not None:
            if block[0] == READY:
                result = Transfer(block)
                if not valid():
                    result.finish(False)
                    return None
                block[1:5] = len(payload).to_bytes(4, 'little')
                block[5:5 + len(payload)] = payload
                return result
            block.close()
        time.sleep(.06)
    raise OSError('The resident window did not start')


def receive(ticket):
    if not isinstance(ticket, str) or not re.fullmatch('[0-9a-f]{32}', ticket):
        return None
    # A child running with normal desktop permissions owns the section. An elevated
    # parent may open it, but reads only the one-byte readiness flag.
    try:
        mapping = mmap.mmap(-1, CAPACITY, tagname=_name(ticket))
    except (OSError, ValueError):
        return None
    with mapping as block:
        if block[0]:
            return None
        block[0] = READY
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if block[0] == ABORT:
                break
            if block[0] == COMMIT:
                size = int.from_bytes(block[1:5], 'little')
                return decode(block[5:5 + min(size, CAPACITY - 5)], time.monotonic())
            time.sleep(.06)
    return None
