"""Optional, read-only hardware temperatures. No downloads, driver or child process.

GPU readings come from WDDM. CPU package readings are available only if a
monitor is already publishing them via WMI. Never substitute an ACPI zone.
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import math
import threading
import time

from . import winapi
from .resource_metrics import _function

TEMP_KEYS = frozenset(('cpu_temp', 'gpu_temp'))


class _Adapter(ct.Structure):
    _fields_ = [('handle', wt.UINT), ('luid_low', wt.DWORD), ('luid_high', wt.LONG),
                ('sources', wt.ULONG), ('precise', wt.BOOL)]


class _Adapters(ct.Structure):
    _fields_ = [('count', wt.ULONG), ('items', ct.POINTER(_Adapter))]


class _Query(ct.Structure):
    _fields_ = [('handle', wt.UINT), ('kind', wt.UINT), ('data', ct.c_void_p), ('size', wt.UINT)]


class _Performance(ct.Structure):
    # d3dkmthk.h: D3DKMT_ADAPTER_PERFDATA (WDDM 2.4)
    _fields_ = [('physical_index', wt.UINT), ('memory', ct.c_uint64 * 5),
                ('fan', wt.ULONG), ('power', wt.ULONG), ('temperature', wt.ULONG), ('override', ct.c_ubyte)]


def _valid(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 < value <= 150


def _adapter_temperatures(enumerate_devices, read, close):
    devices = (_Adapter * 32)()
    request = _Adapters(len(devices), devices)
    result = []
    try:
        if enumerate_devices(ct.byref(request)) or request.count > len(devices):
            return result
        for device in devices[:request.count]:
            if not device.handle:
                continue
            performance = _Performance()
            query = _Query(device.handle, 62, ct.addressof(performance), ct.sizeof(performance))
            if not read(ct.byref(query)):
                value = performance.temperature / 10
                if _valid(value):
                    result.append(value)
    finally:
        for device in devices:
            if device.handle:
                close(ct.byref(wt.UINT(device.handle)))
    return result


def gpu_temperature():
    if not winapi.IS_WINDOWS or winapi.simulation() is not None:
        return None
    gdi = ct.WinDLL('gdi32')
    values = _adapter_temperatures(*(_function(gdi, 'D3DKMT' + name, wt.LONG, ct.c_void_p)
                                     for name in ('EnumAdapters2', 'QueryAdapterInfo', 'CloseAdapter')))
    return max(values, default=None)


def package_temperature(rows):
    known = {'cpu package', 'cpu package temperature', 'core (tctl/tdie)', 'core (tdie)', 'cpu (tctl/tdie)'}
    readings = [value for identity, name, value in rows
                if isinstance(identity, str) and identity.lower().startswith(('/intelcpu/', '/amdcpu/', '/cpu/'))
                and isinstance(name, str) and name.strip().lower() in known and _valid(value)]
    return max(readings, default=None)


def _wmi_rows(namespace):
    """A fixed local WQL query, forward only, bounded enumeration and no COM code generation."""
    from contextlib import ExitStack
    ole, auto = ct.WinDLL('ole32'), ct.WinDLL('oleaut32')
    p, s, d, h = ct.c_void_p, wt.LPCWSTR, wt.DWORD, wt.LONG
    class Variant(ct.Structure):
        _fields_ = [('tag', wt.WORD), ('reserved', wt.WORD * 3), ('data', ct.c_ubyte * 16)]

    alloc = _function(auto, 'SysAllocString', p, s)
    free = _function(auto, 'SysFreeString', None, p)
    clear = _function(auto, 'VariantClear', h, p)

    def method(interface, index, *params):
        table = ct.cast(interface, ct.POINTER(ct.POINTER(p))).contents
        return ct.WINFUNCTYPE(h, p, *params)(table[index])

    def release(interface):
        if interface:
            method(interface, 2)(interface)

    def field(row, name):
        value = Variant()
        try:
            if method(row, 4, s, h, p, p, p)(row, name, 0, ct.byref(value), None, None) < 0:
                return None
            if value.tag == 8:
                address = p.from_buffer(value.data).value
                return ct.wstring_at(address) if address else ''
            if value.tag in (4, 5):
                return (ct.c_float if value.tag == 4 else ct.c_double).from_buffer(value.data).value
        finally:
            clear(ct.byref(value))

    result = []
    with ExitStack() as cleanup:
        def string(value):
            address = alloc(value)
            if not address:
                raise MemoryError
            cleanup.callback(free, address)
            return address
        locator, services, iterator = p(), p(), p()
        clsid = winapi.GUID.from_string('4590F811-1D3A-11D0-891F-00AA004B2E24')
        iid = winapi.GUID.from_string('DC12A687-737F-11CF-884D-00AA004B2E24')
        create = _function(ole, 'CoCreateInstance', h, p, p, d, p, p)
        if create(ct.byref(clsid), None, 1, ct.byref(iid), ct.byref(locator)) < 0 or not locator:
            return result
        cleanup.callback(release, locator)
        connect = method(locator, 3, p, p, p, p, h, p, p, p)
        if connect(locator, string(namespace), None, None, None, 0x80, None, None, ct.byref(services)) < 0 or not services:
            return result
        cleanup.callback(release, services)
        blanket = _function(ole, 'CoSetProxyBlanket', h, p, d, d, p, d, d, p, d)
        if blanket(services, 10, 0, None, 6, 3, None, 0) < 0:
            return result
        query = string("SELECT Identifier,Name,Value FROM Sensor WHERE SensorType='Temperature'")
        execute = method(services, 20, p, p, h, p, p)
        if execute(services, string('WQL'), query, 0x30, None, ct.byref(iterator)) < 0 or not iterator:
            return result
        cleanup.callback(release, iterator)
        fetch = method(iterator, 4, h, d, p, p)
        until = time.monotonic() + .65
        while len(result) < 256 and time.monotonic() < until:
            row, count = p(), d()
            try:
                if fetch(iterator, 150, 1, ct.byref(row), ct.byref(count)) < 0 or not count.value or not row:
                    break
                result.append(tuple(field(row, key) for key in ('Identifier', 'Name', 'Value')))
            finally:
                release(row)
    return result


def cpu_temperature():
    if not winapi.IS_WINDOWS or winapi.simulation() is not None:
        return None
    ole = ct.WinDLL('ole32')
    hr = _function(ole, 'CoInitializeEx', wt.LONG, ct.c_void_p, wt.DWORD)(None, 0)
    if hr < 0:
        return None
    try:
        for name in (r'ROOT\LibreHardwareMonitor', r'ROOT\OpenHardwareMonitor'):
            value = package_temperature(_wmi_rows(name))
            if value is not None:
                return value
    finally:
        _function(ole, 'CoUninitialize', None)()
    return None


class Temperatures:
    """Never block the main sampler on a provider. Back off on missing sensors."""
    def __init__(self, cpu=cpu_temperature, gpu=gpu_temperature, clock=time.monotonic):
        self._sources = {'cpu_temp': cpu, 'gpu_temp': gpu}
        self.clock = clock
        self._cache = {}
        self._lock = threading.Lock()
        self._pending = {}  # start time, also a one-worker-per-provider gate

    def sample(self, keys):
        now = self.clock()
        result = {}
        with self._lock:
            for key in TEMP_KEYS.intersection(keys):
                at, value = self._cache.get(key, (-1e9, None))
                age = now - at
                if key not in self._pending and not 0 <= age < (5 if value is not None else 60):
                    self._pending[key] = now
                    try:
                        threading.Thread(target=self._read, args=(key,), daemon=True, name='PanXu-Sensor').start()
                    except (RuntimeError, MemoryError):
                        self._pending.pop(key, None)
                        self._cache[key] = now, None
                result[key] = value if 0 <= age <= 15 else None
                # A stalled driver must not leave a perpetual loading indicator.
                started = self._pending.get(key)
                result[key + '_pending'] = started is not None and 0 <= now - started < 8
        return result

    def _read(self, key):
        value = None
        try:
            raw = self._sources[key]()
            if _valid(raw):
                value = round(raw, 1)
        except (OSError, AttributeError, ValueError, RuntimeError, TypeError, MemoryError):
            pass
        finally:
            with self._lock:
                self._cache[key] = self.clock(), value
                self._pending.pop(key, None)
