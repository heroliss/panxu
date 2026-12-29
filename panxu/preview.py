"""Bounded local previews of one verified duplicate. Never open a viewer or pass a path to the UI codec."""
from __future__ import annotations

import codecs
from collections import OrderedDict
import ctypes
import hashlib
import io
import ntpath
import os
import re
import stat
import threading
import time

from . import fsops, winapi
from .duplicates import EDGE, FULL_BYTES, SAMPLE_BYTES
from .jobs import UserError
from .pdf_preview import MAX_INPUT as PDF_LIMIT, first_page
from .preview_media import MEDIA, metadata
from .preview_formats import (BIDI as _BIDI, LISTING, OFFICE, archive as _archive,
                              directory_snapshot, first_gif_frame, largest_icon, waveform)

MB = 1024 * 1024
PREFETCH_LIMIT = 12 * MB
SCRATCH_LIMIT = 16 * MB
SOURCE_LIMIT = 64 * MB
IMAGE = frozenset('jpg jpeg jpe jfif jif jfi png apng bmp gif webp tif tiff avif heic heif ico jxr wdp hdp'.split())
TEXT = frozenset(('txt md markdown log csv tsv srt vtt lrc json jsonl xml yaml yml toml ini html htm css js ts '
                  'jsx tsx py rs c cpp h hpp cs java go sql vue tex ass ssa sub sbv ndjson jsonc geojson cfg '
                  'conf properties gradle kotlin kt kts dart swift php rb lua r m mm cc cxx hxx cjs mjs less '
                  'scss sass styl svelte astro graphql proto cmake makefile csproj fsproj sln xaml shader glsl '
                  'hlsl vert frag diff patch rst adoc org typ sh zsh fish ps1 bat cmd').split())
FORMATS = {**dict.fromkeys(IMAGE, 'image'), **dict.fromkeys(TEXT, 'text'), **dict.fromkeys(LISTING, 'listing'),
           **dict.fromkeys(OFFICE, 'office'), **dict.fromkeys(MEDIA, 'media'), 'wav': 'wave', 'pdf': 'pdf', 'svg': 'source'}
# Long text and classic ZIP directories can use the scanner's validated full digest for a short read.
LIMITS = {'text': 4096, 'listing': 4096, 'media': 8 * 1024 * 1024, 'pdf': PDF_LIMIT // MB, 'source': 8}
_UNAVAILABLE = '这份文件受保护、已排除或不在本地，未读取内容。'
_CHANGED = '文件或查重结果已变化，请重新扫描后查看。'
_UNSUPPORTED = '无法生成预览。文件可能损坏，或本机缺少对应的图像解码器。'
_PRIVATE_NAME = re.compile(r'(?:^|[._ -])(?:passwords?|passwd|secrets?|credentials?|tokens?|api[._ -]?keys?|private[._ -]?keys?|id_rsa|id_ed25519|cookies?|env|私钥|密码|密钥|凭据)(?:[._ -]|$)', re.I)
# One native decoder at a time, even during rapid scrolling or a detail request.
_SLOTS = threading.BoundedSemaphore(2)
_DECODER = threading.Lock()
_PDF = threading.Lock()
_SCRATCH = None  # Reused only under _DECODER, cleared before releasing the lock.
_DECODED_PIXELS = 0


def _limit_mb(ext, kind):
    return 32 if ext == 'gif' else LIMITS.get(kind, SOURCE_LIMIT // MB)


def client_policy():
    """The bundled list, viewer and native reader all use exactly the same limits and extensions."""
    return {'types': {ext: (kind, _limit_mb(ext, kind)) for ext, kind in FORMATS.items()},
            'fingerprint': {'smallLimit': 2 * EDGE, 'smallBits': SAMPLE_BYTES * 8, 'largeBits': FULL_BYTES * 8},
            'prefetch': PREFETCH_LIMIT, 'privateName': _PRIVATE_NAME.pattern}


class PreviewCache:
    """Per window. Only sanitised results, no source buffers or on-disk thumbnails."""

    def __init__(self, limit=12 * MB, count=64, clock=time.monotonic):
        self.limit, self.count, self.clock = limit, count, clock
        self.entries = OrderedDict()
        self.size = self.generation = 0
        self.scan = None
        self.lock = threading.Lock()

    def clear(self):
        global _SCRATCH
        with self.lock:
            self._reset(None)
        # Do not wait on the native codec when leaving the page. Its local reference is still valid.
        _SCRATCH = None

    def _reset(self, scan):
        self.generation += 1
        self.scan = scan
        self.entries.clear()
        self.size = 0

    def begin(self, scan):
        with self.lock:
            if scan != self.scan:
                self._reset(scan)
            return self.generation

    def lookup(self, generation, key):
        with self.lock:
            if self.generation != generation:
                raise UserError(_CHANGED)
            item = self.entries.pop(key, None)
            if item:
                row, weight, valid_until = item
                if self.clock() < valid_until:
                    self.entries[key] = item
                    return row
                self.size -= weight
            return None

    def store(self, generation, key, row):
        with self.lock:
            if self.generation != generation:
                raise UserError(_CHANGED)
            if key is None:
                return
            # JPEG/PNG data URLs are ASCII. Reserve four bytes per Unicode character elsewhere.
            weight = 1024 + len(row.get('peaks', ())) * 40 + len(row.get('data', '')) + 4 * (len(row.get('text', '')) +
                     sum(len(e['name']) + 100 for e in row.get('entries', ())))
            weight += 4 * len(row.get('title', '')) + len(row.get('thumb', {}).get('data', ''))
            if weight > self.limit:
                return
            old = self.entries.pop(key, None)
            self.size += weight - (old[1] if old else 0)
            self.entries[key] = (row, weight, self.clock() + 180)
            while len(self.entries) > self.count or self.size > self.limit:
                self.size -= self.entries.popitem(last=False)[1][1]


def _raster(data, ext):
    if ext in ('jpg', 'jpeg', 'jpe', 'jfif', 'jif', 'jfi'):
        return data.startswith(b'\xff\xd8\xff')
    if ext in ('tif', 'tiff'):
        return data.startswith((b'II*\0', b'MM\0*'))
    if ext in ('heic', 'heif', 'avif'):
        return data[4:8] == b'ftyp' and data[8:12] in (
            b'heic', b'heix', b'mif1', b'msf1', b'avif', b'avis')
    if ext == 'webp':
        return data.startswith(b'RIFF') and data[8:12] == b'WEBP'
    if ext == 'gif':
        return data.startswith((b'GIF87a', b'GIF89a')) and len(data) >= 14
    if ext == 'ico':
        return data.startswith(b'\0\0\1\0') and 0 < int.from_bytes(data[4:6], 'little') <= 64
    if ext in ('jxr', 'hdp', 'wdp'):
        return data.startswith(b'II\xbc\x01')
    return ((ext in ('png', 'apng') and data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR') or
            (ext == 'bmp' and data.startswith(b'BM')))


def _windows_image(data: bytes, detail: bool) -> dict:
    """Use the existing .NET runtime and Windows Imaging Component, with memory streams only."""
    import clr
    for name in ('WindowsBase', 'PresentationCore'):
        clr.AddReference(name + ', Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35')
    from System import Array, Byte, Convert, GC, GCCollectionMode, IntPtr
    from System.IO import MemoryStream
    from System.Runtime.InteropServices import Marshal
    from System.Windows.Media import MatrixTransform
    from System.Windows.Media.Imaging import (BitmapCacheOption, BitmapCreateOptions, BitmapDecoder,
                                              BitmapFrame, BitmapImage, JpegBitmapEncoder, PngBitmapEncoder,
                                              TransformedBitmap)

    global _SCRATCH, _DECODED_PIXELS
    if not 0 < len(data) <= SOURCE_LIMIT:
        raise UserError(_UNSUPPORTED)
    buf = _SCRATCH
    if len(data) > SCRATCH_LIMIT:
        # Large inputs get one exact-size buffer. Do not retain a high-water allocation after scrolling.
        buf = Array.CreateInstance(Byte, len(data))
    elif buf is None or len(buf) < len(data):
        buf = Array.CreateInstance(Byte, min(SCRATCH_LIMIT, 1 << (len(data) - 1).bit_length()))
        _SCRATCH = buf
    stream = MemoryStream(buf, 0, len(data), False, False)
    output = MemoryStream()
    try:
        # Copy once and expose only this file's bytes to WIC, even when the buffer is larger.
        Marshal.Copy(IntPtr(ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p).value), buf, 0, len(data))
        options = BitmapCreateOptions.IgnoreColorProfile
        decoder = BitmapDecoder.Create(stream, options, getattr(BitmapCacheOption, 'None'))
        frame = decoder.Frames[0]
        w, h = int(frame.PixelWidth), int(frame.PixelHeight)
        jpeg = data[:2] == b'\xff\xd8'
        # Native JPEG downscaling is cheap. Budget other formats by their decoded pixel depth too.
        max_pixels = 100_000_000 if jpeg else min(36_000_000, (160 * MB * 8) // max(32, frame.Format.BitsPerPixel))
        if min(w, h) < 1 or max(w, h) > 32768 or w * h > max_pixels:
            raise UserError('图片像素过多，为控制内存占用，未生成预览。')
        # WIC can retain native surfaces even when managed allocations are small.
        # After a large batch, let the runtime decide if a background collection is useful.
        if _DECODED_PIXELS >= 40_000_000:
            GC.Collect(2, GCCollectionMode.Optimized, False)
            _DECODED_PIXELS = 0
        _DECODED_PIXELS += w * h
        orientation = 1
        if jpeg:
            try:
                orientation = int(frame.Metadata.GetQuery('/app1/ifd/{ushort=274}') or 1)
            except Exception:  # A missing EXIF directory is normal.
                pass
        stream.Position = 0
        img = BitmapImage()
        img.BeginInit()
        img.CacheOption = BitmapCacheOption.OnLoad
        img.CreateOptions = options
        img.StreamSource = stream
        edge = 1440 if detail else 192
        if w >= h:
            img.DecodePixelWidth = min(w, edge)
        else:
            img.DecodePixelHeight = min(h, edge)
        img.EndInit()
        img.Freeze()
        rotations = {2: (-1, 0, 0, 1), 3: (-1, 0, 0, -1), 4: (1, 0, 0, -1),
                     5: (0, 1, 1, 0), 6: (0, 1, -1, 0), 7: (0, -1, -1, 0), 8: (0, -1, 1, 0)}
        if orientation in rotations:
            img = TransformedBitmap(img, MatrixTransform(*rotations[orientation], 0, 0))
            if orientation >= 5:
                w, h = h, w
        if img.PixelWidth > edge or img.PixelHeight > edge:
            raise UserError(_UNSUPPORTED)
        # Encode a new frame without original metadata, color profile, animation or embedded thumbnails.
        as_jpeg = detail and jpeg
        encoder = JpegBitmapEncoder() if as_jpeg else PngBitmapEncoder()
        if as_jpeg:
            encoder.QualityLevel = 87
        encoder.Frames.Add(BitmapFrame.Create(img, None, None, None))
        encoder.Save(output)
        if output.Length > (2 * MB if detail else 128 * 1024):
            # High-entropy RGBA files can exceed the bridge budget. Keep transparency and reduce dimensions.
            output.SetLength(0)
            output.Position = 0
            fallback_edge = (700 if detail else 172) if img.Format.BitsPerPixel <= 32 else (480 if detail else 112)
            factor = min(1, fallback_edge / max(img.PixelWidth, img.PixelHeight))
            small = TransformedBitmap(img, MatrixTransform(factor, 0, 0, factor, 0, 0))
            encoder = PngBitmapEncoder()
            encoder.Frames.Add(BitmapFrame.Create(small, None, None, None))
            encoder.Save(output)
            if output.Length > (2 * MB if detail else 128 * 1024):
                raise UserError(_UNSUPPORTED)
            as_jpeg = False
        mime = 'jpeg' if as_jpeg else 'png'
        return {'kind': 'image', 'width': w, 'height': h, 'data': f'data:image/{mime};base64,'
                + Convert.ToBase64String(output.GetBuffer(), 0, int(output.Length))}
    finally:
        Array.Clear(buf, 0, len(data))
        output.Dispose()
        stream.Dispose()


def _text(data, *, has_more=False):
    sample = data[:16384]
    encodings = ('utf-16',) if sample.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)) else ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            value = codecs.getincrementaldecoder(encoding)().decode(sample, final=not has_more and len(sample) == len(data))
        except UnicodeError:
            continue
        if not value.strip() or re.search(r'[\0-\x08\x0b\x0e-\x1f\x7f]', value):
            break
        return {'kind': 'text', 'text': _BIDI.sub('', value[:3000]), 'truncated': has_more or len(value) > 3000 or len(data) > len(sample)}
    raise UserError('没有识别出可读的纯文本。')


def _snapshot(filename):
    before = os.lstat(filename)
    attrs = getattr(before, 'st_file_attributes', 0)
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or fsops.st_is_link(before)
            or attrs & (winapi.CLOUD_ATTRIBUTES | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)):
        raise UserError(_UNAVAILABLE)
    return before


def _verify_snapshot(filename, previous, revision=None):
    """Check the actual file again after slow decoding, without holding the source open meanwhile."""
    try:
        after = _snapshot(filename)
        if (not os.path.samestat(previous, after) or after.st_mtime_ns != previous.st_mtime_ns
                or after.st_size != previous.st_size):
            raise UserError(_CHANGED)
        if revision:
            with open(filename, 'rb') as fh:
                last = os.fstat(fh.fileno())
                if not os.path.samestat(previous, last) or winapi.file_revision(fh, last) != revision:
                    raise UserError(_CHANGED)
    except OSError:
        raise UserError(_CHANGED) from None


def _read(path, group, item, kind, cache, generation, detail, index):
    size = group['size']
    filename = fsops.long_path(path)
    before = _snapshot(filename)
    if before.st_size != size or before.st_mtime != item.get('mtime'):
        raise UserError(_CHANGED)
    digest = hashlib.blake2b(digest_size=SAMPLE_BYTES if size <= 2 * EDGE else FULL_BYTES)
    with open(filename, 'rb') as fh:
        opened = os.fstat(fh.fileno())
        if not os.path.samestat(before, opened) or opened.st_size != size or opened.st_mtime_ns != before.st_mtime_ns:
            raise UserError(_CHANGED)
        revision = winapi.file_revision(fh, opened)
        key = (group['id'], group['content_id'], path, before.st_dev, before.st_ino, size, before.st_mtime_ns,
               revision, kind, detail and kind == 'image') if cache and revision else None
        cached = cache.lookup(generation, key) if key else None
        indexed = (cached is None and kind in ('listing', 'text', 'media') and index is not None
                   and index.confirms_full_read(opened, revision, group['content_id']))
        if cached is not None:
            chunk = None
        elif indexed and kind == 'media':
            chunk = metadata(fh, size, ntpath.splitext(path)[1][1:].lower())
        elif indexed:
            chunk = directory_snapshot(fh, size) if kind == 'listing' else fh.read(min(size, 16384))
        elif size > SOURCE_LIMIT:
            raise UserError('缺少本次文件版本的完整比对记录。请重新查重后再预览大文件。')
        elif kind in ('text', 'source'):
            chunk = fh.read(min(size, 16384))
            digest.update(chunk)
            while tail := fh.read(min(256 * 1024, size - fh.tell() + 1)):
                if fh.tell() > size:
                    raise UserError(_CHANGED)
                digest.update(tail)
        else:
            chunk = fh.read(size)
            digest.update(chunk)
        end = os.fstat(fh.fileno())
        if (end.st_size != size or end.st_mtime_ns != before.st_mtime_ns or end.st_nlink != 1
                or (cached is None and not indexed and (fh.tell() != size or digest.hexdigest() != group.get('content_id')))
                or revision and revision != winapi.file_revision(fh, end)):
            raise UserError(_CHANGED)
    return chunk, cached, key, before, revision


def _media(data, ext, decode):
    summary, art = metadata(io.BytesIO(data), len(data), ext) if isinstance(data, bytes) else data
    if art and (_raster(art, 'jpg') or _raster(art, 'png')):
        try:
            with _DECODER:
                summary['data'] = (decode or _windows_image)(art, False)['data']
        except Exception:
            pass  # A missing or unsupported picture should not discard usable tags.
    if not any(summary.get(k) for k in ('title', 'text', 'data')):
        raise UserError('没有可显示的媒体信息。未播放文件。')
    return summary


def preview(backend, scan_id, group_id, content_id, index, detail=False, *, decode=None, warm=False):
    """Only a current group member may be read. No client paths, codec names or requested sizes."""
    result = backend.dups
    if (not result or not isinstance(scan_id, str) or not scan_id or result['stats'].get('scan_id') != scan_id
            or not isinstance(content_id, str) or not content_id or type(detail) is not bool or type(warm) is not bool
            or type(group_id) is not int or group_id < 0 or type(index) is not int or index < 0):
        raise UserError(_CHANGED)
    rows = result['groups']
    group = rows[group_id] if group_id < len(rows) and rows[group_id]['id'] == group_id else next(
        (g for g in rows if g['id'] == group_id), None)
    if (not group or group.get('content_id') != content_id or len(group['files']) < 2
            or index >= len(group['files'])):
        raise UserError(_CHANGED)
    item = group['files'][index]
    path = item['path']
    name = ntpath.basename(path)
    ext = ntpath.splitext(name)[1][1:].lower()
    kind = FORMATS.get(ext)
    if not kind:
        raise UserError('此类型不自动读取内容。')
    if not detail or warm:
        mode = backend.settings.get()['duplicates']['preview_mode']
        if mode == 'manual':
            raise UserError('自动预览已关闭。')
        if mode != 'rich' and (mode != 'images' or kind != 'image'):
            raise UserError('此类型不自动读取内容。')
    if warm and (not detail or kind == 'pdf' or group['size'] > PREFETCH_LIMIT):
        raise UserError('不预取这份文件。')
    limit_mb = _limit_mb(ext, kind)
    if not 0 < group['size'] <= limit_mb * MB:
        raise UserError('文件超过预览上限，可点开核对详细信息。')
    if (item.get('account') or item.get('blocked') or path.startswith(('\\\\', '//')) or _PRIVATE_NAME.search(name)
            or not backend.local_preview_drive(path) or fsops.has_reparse_ancestor(path)):
        raise UserError(_UNAVAILABLE)
    if backend.policy().reason(path) or backend._other_account_file(path):
        raise UserError(_UNAVAILABLE)
    if not _SLOTS.acquire(blocking=False):
        raise UserError('正在载入其他预览，请稍后点开查看。')
    pdf_locked = False
    try:
        cache = getattr(backend, 'preview_cache', None)
        generation = cache.begin(scan_id) if cache else None
        if kind == 'pdf':
            # A click while the same cover is still loading should reuse its validated result.
            pdf_locked = _PDF.acquire()
        data, cached, key, before, revision = _read(path, group, item, kind, cache, generation, detail,
                                                    getattr(backend, 'dup_index', None))
        if cached is not None:
            result_row = cached
        elif kind in ('text', 'source'):
            result_row = _text(data, has_more=len(data) < group['size'])
            if kind == 'source':
                if not re.search(r'<svg(?:\s|>)', result_row['text']):
                    raise UserError('未能识别 SVG 源码。')
                result_row['label'] = 'SVG 源码'
        elif kind in ('listing', 'office'):
            result_row = _archive(data, ext)
        elif kind == 'pdf':
            result_row = first_page(data)
        elif kind == 'media':
            result_row = _media(data, ext, decode)
        elif kind == 'wave':
            result_row = waveform(data)
        else:
            if not _raster(data, ext):
                raise UserError(_UNSUPPORTED)
            with _DECODER:
                if ext == 'gif':
                    data = first_gif_frame(data)
                elif ext == 'ico':
                    data = largest_icon(data)
                result_row = (decode or _windows_image)(data, detail)
        if (backend.dups is not result or result['stats'].get('scan_id') != scan_id
                or index >= len(group['files']) or group['files'][index] is not item
                or len(group['files']) < 2 or item.get('blocked') or item.get('account')
                or backend.policy().reason(path) or fsops.has_reparse_ancestor(path)):
            raise UserError(_CHANGED)
        _verify_snapshot(fsops.long_path(path), before, revision)
        if cache:
            cache.store(generation, key if cached is None else None, result_row)
        if warm:
            return {'prepared': bool(key)}
        if kind == 'pdf':
            return ({k: v for k, v in result_row.items() if k != 'thumb'} if detail else result_row['thumb'])
        if not detail and result_row['kind'] == 'text':
            return {**result_row, 'text': result_row['text'][:240]}
        if not detail and result_row['kind'] == 'zip':
            return {**result_row, 'entries': result_row['entries'][:2]}
        return result_row
    except UserError:
        raise
    except Exception:  # A parser or codec message can contain file contents or paths.
        raise UserError(_UNSUPPORTED if kind == 'image' else '暂时无法预览这份文件。') from None
    finally:
        if pdf_locked:
            _PDF.release()
        _SLOTS.release()
