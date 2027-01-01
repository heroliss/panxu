"""Local system counters. One reader per active monitor; no background service or WMI process."""
from __future__ import annotations

import ctypes as ct
import math
import re
import time
from collections import defaultdict
from ctypes import wintypes as wt

from . import winapi


class _Performance(ct.Structure):
    _fields_ = [('cb', wt.DWORD)] + [
        (field, ct.c_size_t) for field in (
            'commit', 'limit', 'peak', 'total', 'available', 'cache', 'kernel',
            'paged', 'nonpaged', 'page_size')
    ] + [(field, wt.DWORD) for field in ('handles', 'processes', 'threads')]


class _Value(ct.Structure):
    _fields_ = [('status', wt.DWORD), ('number', ct.c_double)]


class _Item(ct.Structure):
    _fields_ = [('name', wt.LPWSTR), ('value', _Value)]


def _function(module, name, result, *args):
    f = getattr(module, name)
    f.argtypes = args
    f.restype = result
    return f


# Sum processes sharing an engine, then take the busiest engine across adapters.
# A single overall percentage must never sum multiple concurrently running engines.
_ENGINE = re.compile(r'pid_(\d+)_(luid_0x[\da-f]+_0x[\da-f]+_phys_\d+_eng_\d+)_engtype_', re.I)


def gpu_load(items):
    engines, apps = defaultdict(float), defaultdict(float)
    for name, load in items:
        match = _ENGINE.match(name)
        if match and math.isfinite(load) and load >= 0:
            engines[match[2].lower()] += load
            if load:
                apps[int(match[1])] += load
    return (round(min(100.0, max(engines.values())), 1) if engines else None), dict(apps)


class _Gpu:
    """PDH supports localized Windows installations via English counter paths."""
    def __init__(self):
        pdh = ct.WinDLL('pdh')
        handle, ptr, dword = wt.HANDLE, ct.c_void_p, wt.DWORD
        open_query = _function(pdh, 'PdhOpenQueryW', dword, wt.LPCWSTR, ct.c_size_t, ptr)
        add = _function(pdh, 'PdhAddEnglishCounterW', dword, handle, wt.LPCWSTR, ct.c_size_t, ptr)
        self.collect = _function(pdh, 'PdhCollectQueryData', dword, handle)
        self.array = _function(pdh, 'PdhGetFormattedCounterArrayW', dword, handle, dword, ptr, ptr, ptr)
        self._close = _function(pdh, 'PdhCloseQuery', dword, handle)
        self.query = handle()
        if open_query(None, 0, ct.byref(self.query)):
            raise OSError('PDH unavailable')
        self.counters = {}
        for key, path in [('load', r'\GPU Engine(*)\Utilization Percentage'),
                          ('dedicated', r'\GPU Adapter Memory(*)\Dedicated Usage'),
                          ('shared', r'\GPU Adapter Memory(*)\Shared Usage')]:
            counter = handle()
            if not add(self.query, path, 0, ct.byref(counter)):
                self.counters[key] = counter
        self.warm = False

    def _values(self, key):
        counter = self.counters.get(key)
        if not counter:
            return
        size, count = wt.DWORD(), wt.DWORD()
        args = (counter, 0x200, ct.byref(size), ct.byref(count))  # PDH_FMT_DOUBLE
        # Counter instances come and go. Never interpret an incomplete buffer.
        if self.array(*args, None) != 0x800007D2 or not 0 < size.value <= 8 * 1024 * 1024:
            return
        data = ct.create_string_buffer(size.value)
        if self.array(*args, data) or count.value * ct.sizeof(_Item) > len(data):
            return
        for item in (_Item * count.value).from_buffer(data):
            value = item.value
            if value.status in (0, 1) and math.isfinite(value.number) and value.number >= 0 and item.name:
                yield item.name, value.number

    def read(self):
        if self.collect(self.query):
            self.warm = False
            return None, None, None, {}
        load, by_pid = gpu_load(self._values('load')) if self.warm else (None, {})
        self.warm = True

        def memory(key):
            values = [number for label, number in self._values(key) if label.lower().startswith('luid_')]
            return round(sum(values)) if values else None

        return load, memory('dedicated'), memory('shared'), by_pid

    def close(self):
        if self.query:
            self._close(self.query)
            self.query = None


def rates(prev, current):
    """First sample, counter reset, suspend or device changes have no trustworthy rate."""
    diff = {key: None for key in ('cpu', 'read', 'write', 'send', 'receive')}
    if not prev or not 0 < (dt := current['at'] - prev['at']) <= 15:
        return diff
    if current['cpu'] and prev['cpu']:
        busy = current['cpu'][0] - prev['cpu'][0]
        idle = current['cpu'][1] - prev['cpu'][1]
        if min(busy, idle) >= 0 and busy + idle > 0:
            diff['cpu'] = round(100 * busy / (busy + idle), 1)
    for key in ('read', 'write', 'send', 'receive'):
        a, b = prev[key], current[key]
        if a is not None and b is not None and b >= a:
            diff[key] = round((b - a) / dt)
    return diff


def own_memory(ps):
    """One explicit, read-only USS snapshot of this app and its own renderer children."""
    host = ps.Process()
    missing = 0
    errors = (ps.Error, OSError, AttributeError, NotImplementedError)

    def unique(process):
        # psutil 6 and 7 call this memory_full_info. Never mix USS with RSS or commit.
        footprint = getattr(process, 'memory_footprint', None) or process.memory_full_info
        return footprint().uss

    try:
        app = unique(host)
        children = host.children(recursive=True)
    except errors:
        raise OSError('Private memory unavailable') from None
    views = count = 0
    for child in children:
        try:
            if child.name().casefold() != 'msedgewebview2.exe':
                continue
            amount = unique(child)
            if not child.is_running():
                missing += 1
                continue
            views += amount
            count += 1
        except errors:
            missing += 1
    return dict(host=app, views=views, count=count, partial=bool(missing or not count))


class WindowsMetrics:
    def __init__(self):
        if not winapi.IS_WINDOWS or winapi.simulation() is not None:
            raise OSError('Desktop counters unavailable')
        import psutil
        self.ps = psutil
        self.info = _function(ct.WinDLL('psapi'), 'GetPerformanceInfo', wt.BOOL,
                              ct.POINTER(_Performance), wt.DWORD)
        self.before = None
        self.gpu = None
        self.by_pid = {}
        self.gpu_at = 0
        self.graphics = (None, None, None)
        self._next_gpu = 0
        self._sensors = None

    def own_memory(self):
        return own_memory(self.ps)

    def memory(self):
        s = _Performance()
        if not self.info(ct.byref(s), ct.sizeof(s)) or not s.page_size or not s.total:
            m = self.ps.virtual_memory()
            return {'total': m.total, 'available': m.available}
        result = {key: getattr(s, key) * s.page_size
                  for key in ('total', 'available', 'commit', 'limit', 'cache', 'nonpaged')}
        return dict(result, processes=s.processes, threads=s.threads)

    def _graphics(self, now):
        if now < self._next_gpu:
            return
        self._next_gpu = now + 1.8
        try:
            if self.gpu is None:
                self.gpu = _Gpu()
            percent, dedicated, shared, self.by_pid = self.gpu.read()
            self.graphics = percent, dedicated, shared
            self.gpu_at = now
        except (OSError, AttributeError, ValueError):
            self.close()
            self._next_gpu = now + 60
            self.graphics, self.by_pid = (None, None, None), {}

    def ram_only(self):
        """An idle, compact widget needs neither PDH nor network/disk enumeration."""
        if self.before is not None or self.gpu is not None:
            self.close()
            self.before = None
            self.graphics, self.by_pid = (None, None, None), {}
            self.gpu_at = self._next_gpu = 0
        return self.memory()

    def extras(self, keys):
        more = {}
        if keys.intersection(('cpu_temp', 'gpu_temp')):
            if self._sensors is None:
                from .resource_thermal import Temperatures
                self._sensors = Temperatures()
            more.update(self._sensors.sample(keys))
        if 'battery' in keys:
            try:
                battery = self.ps.sensors_battery()
                more['battery'] = battery.percent if battery and 0 <= battery.percent <= 100 else None
            except (OSError, AttributeError, RuntimeError, self.ps.Error, NotImplementedError):
                more['battery'] = None
        return more

    def sample(self):
        return self.selected({'cpu', 'gpu', 'network', 'disk'})

    def selected(self, keys):
        def optional(get):
            try:
                return get()
            except (OSError, RuntimeError, self.ps.Error, NotImplementedError):
                return None
        now = time.monotonic()
        cpu = optional(self.ps.cpu_times) if 'cpu' in keys else None
        disk = optional(lambda: self.ps.disk_io_counters(nowrap=False)) if keys & {'disk', 'read', 'write'} else None
        net = optional(lambda: self.ps.net_io_counters(nowrap=False)) if keys & {'network', 'receive', 'send'} else None
        raw = dict(at=now, cpu=(cpu.user + cpu.system, cpu.idle) if cpu else None,
                   read=disk.read_bytes if disk else None, write=disk.write_bytes if disk else None,
                   send=net.bytes_sent if net else None, receive=net.bytes_recv if net else None)
        velocity = rates(self.before, raw)
        if keys.intersection(('gpu', 'dedicated')):
            if self.before is not None:
                self._graphics(now)
        else:
            self.close()
            self.graphics, self.by_pid = (None, None, None), {}
            self.gpu_at = self._next_gpu = 0
        self.before = raw
        gpu, dedicated, shared = self.graphics
        return dict(self.memory(), **velocity, gpu=gpu, dedicated=dedicated, shared=shared)

    def close(self):
        if self.gpu is not None:
            self.gpu.close()
            self.gpu = None
