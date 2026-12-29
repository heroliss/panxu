"""First-page PDF thumbnails. The short-lived Windows renderer only receives in-memory bytes over pipes."""
from __future__ import annotations

import base64
import ctypes
import math
import os
import struct
import subprocess
import sys
import time

MAX_INPUT = 32 * 1024 * 1024
_MAX_OUTPUT = 2 * 1024 * 1024
_PNG = b'\x89PNG\r\n\x1a\n'
_FLAG = '--render-pdf-cover'
_REQUEST = struct.Struct('<4sI')


def first_page(data):
    from .jobs import UserError
    refused = '未能显示 PDF 首页。文档可能加密、损坏，或系统渲染组件不可用。'
    if os.name != 'nt' or not data.startswith(b'%PDF-') or len(data) > MAX_INPUT:
        raise UserError(refused)
    # A frozen windowed build has no Python stdio. The helper uses only the inherited pipe handles.
    args = [sys.executable]
    if not getattr(sys, 'frozen', False):
        args.extend(['-I', '-B', os.path.abspath(__file__)])
    try:
        payload = _REQUEST.pack(b'PX01', len(data)) + data
        result = subprocess.run([*args, _FLAG], input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=8, check=True)
    except subprocess.TimeoutExpired:
        raise UserError('PDF 首页渲染超时，已停止本次预览。') from None
    except (OSError, subprocess.SubprocessError):
        raise UserError(refused) from None
    if len(result.stdout) < 8:
        raise UserError(refused)
    pages, small = struct.unpack_from('<II', result.stdout)
    if not pages:
        raise UserError(refused)

    def image(png, edge, limit):
        if not (24 <= len(png) <= limit and png.startswith(_PNG) and png[12:16] == b'IHDR'):
            raise UserError(refused)
        w, h = struct.unpack_from('>II', png, 16)
        if min(w, h) < 1 or max(w, h) > edge:
            raise UserError(refused)
        return {'kind': 'image', 'width': w, 'height': h, 'pages': pages,
                'data': 'data:image/png;base64,' + base64.b64encode(png).decode('ascii')}

    thumb = image(result.stdout[8:8 + small], 192, 128 * 1024)
    return {**image(result.stdout[8 + small:], 1200, _MAX_OUTPUT), 'thumb': thumb}


def _limit_process(kernel):
    """Fail closed if the renderer cannot be put under a per-process commit limit."""
    from ctypes import c_size_t, c_uint32, c_uint64, c_void_p

    class Limits(ctypes.Structure):
        _fields_ = [('time', c_uint64 * 2), ('flags', c_uint32), ('working_set', c_size_t * 2),
                    ('process_count', c_uint32), ('affinity', c_size_t), ('priority', c_uint32 * 2),
                    ('io', c_uint64 * 6), ('process_memory', c_size_t), ('remaining', c_size_t * 3)]

    kernel.CreateJobObjectW.restype = c_void_p
    job = c_void_p(kernel.CreateJobObjectW(None, None))
    limits = Limits(flags=0x100, process_memory=512 * 1024 * 1024)  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    if not (job and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, c_void_p(-1))):
        raise OSError
    # The job handle stays alive only for this one-shot renderer, which exits immediately after writing.


def _render(raw):
    import clr
    clr.AddReference('System.Runtime.WindowsRuntime')
    from System import Activator, Array, Byte, IntPtr, Type
    from System.IO import MemoryStream, WindowsRuntimeStreamExtensions as Bridge
    from System.Runtime.InteropServices import Marshal

    def runtime(name):
        return Type.GetType(name + ', ' + name.rsplit('.', 1)[0] + ', ContentType=WindowsRuntime', True)

    def finish(job):
        while int(job.Status) == 0:  # Parent enforces a hard wall-clock deadline.
            time.sleep(.005)
        if int(job.Status) != 1:
            raise ValueError
        return job.GetResults()

    runtime('Windows.Data.Pdf.PdfDocument')
    options = Activator.CreateInstance(runtime('Windows.Data.Pdf.PdfPageRenderOptions'))
    stream_type = runtime('Windows.Storage.Streams.InMemoryRandomAccessStream')
    from Windows.Data.Pdf import PdfDocument
    buf = Array.CreateInstance(Byte, len(raw))
    Marshal.Copy(IntPtr(ctypes.cast(ctypes.c_char_p(raw), ctypes.c_void_p).value), buf, 0, len(raw))
    source = Bridge.AsRandomAccessStream(MemoryStream(buf, False))
    doc = finish(PdfDocument.LoadFromStreamAsync(source))
    if doc.IsPasswordProtected or not doc.PageCount:
        raise ValueError
    page = doc.GetPage(0)
    w, h = float(page.Size.Width), float(page.Size.Height)
    if not (math.isfinite(w) and math.isfinite(h) and min(w, h) > 0):
        raise ValueError
    # Reuse one document and one process for both sizes. Only one size ever crosses the UI bridge.
    def render(edge, limit):
        scale = edge / max(w, h)
        options.DestinationWidth = max(1, round(w * scale))
        options.DestinationHeight = max(1, round(h * scale))
        output = Activator.CreateInstance(stream_type)
        finish(page.RenderToStreamAsync(output, options))
        size = int(output.Size)
        if 0 < size <= limit:
            output.Seek(0)
            result = Array.CreateInstance(Byte, size)
            stream = Bridge.AsStreamForRead(output)
            offset = 0
            while offset < size:
                n = stream.Read(result, offset, size - offset)
                if not n:
                    raise ValueError
                offset += n
            return bytes(result)
        output.Dispose()
        return None

    small = render(192, 128 * 1024) or render(128, 128 * 1024)
    large = render(1200, _MAX_OUTPUT) or render(600, _MAX_OUTPUT)
    if not small or not large:
        raise ValueError
    return struct.pack('<II', int(doc.PageCount), len(small)) + small + large


def worker():
    """No GUI, logging, application settings, file argument or PDF viewer."""
    try:
        import msvcrt
        kernel = ctypes.windll.kernel32
        kernel.SetErrorMode(0x0001 | 0x0002 | 0x8000)
        kernel.GetStdHandle.restype = ctypes.c_void_p
        src, dst = (kernel.GetStdHandle(n) for n in (-10, -11))
        if not all(h and kernel.GetFileType(ctypes.c_void_p(h)) == 3 for h in (src, dst)):
            return 1
        _limit_process(kernel)
        with os.fdopen(msvcrt.open_osfhandle(src, os.O_RDONLY | os.O_BINARY), 'rb') as pipe:
            magic, length = _REQUEST.unpack(pipe.read(_REQUEST.size))
            if magic != b'PX01' or not 0 < length <= MAX_INPUT:
                return 1
            raw = pipe.read(length)
            if len(raw) != length or not raw.startswith(b'%PDF-'):
                return 1
        with os.fdopen(msvcrt.open_osfhandle(dst, os.O_WRONLY | os.O_BINARY), 'wb') as pipe:
            pipe.write(_render(raw))
        return 0
    except Exception:
        return 1


if __name__ == '__main__' and sys.argv[1:] == [_FLAG]:
    sys.exit(worker())
