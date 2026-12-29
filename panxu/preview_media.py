"""Static audio tags, embedded cover art and MP4 movie headers. No player or external references."""
from __future__ import annotations

import re
import struct

from .jobs import UserError
from .preview_formats import BIDI

MEDIA = frozenset('mp3 flac mp4 m4v mov m4a 3gp'.split())
_LIMIT = 2 * 1024 * 1024
_NO_INFO = '没有读到可显示的媒体信息。未播放文件。'


def _clean(value):
    return BIDI.sub('', re.sub(r'[\x00-\x1f\x7f]+', ' ', value[:160])).strip()


def _summary(label, title='', lines=(), cover=None):
    info = '\n'.join(s for s in lines if s)
    if not (info or title or cover):
        raise UserError(_NO_INFO)
    return {'kind': 'media', 'label': label, 'title': title, 'text': info}, cover


def _duration(seconds):
    if not 0 < seconds < 365 * 86400:
        return ''
    n = max(1, round(seconds))
    return f'{n // 3600}:{n // 60 % 60:02}:{n % 60:02}' if n >= 3600 else f'{n // 60}:{n % 60:02}'


def _synchsafe(raw):
    if len(raw) != 4 or any(b & 128 for b in raw):
        raise UserError(_NO_INFO)
    return (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]


def _mp3(data):
    if data[:3] != b'ID3' or len(data) < 10 or data[3] not in (3, 4) or data[5]:
        raise UserError(_NO_INFO)
    end = min(10 + _synchsafe(data[6:10]), len(data))
    tags, pos, cover = {}, 10, None
    for _ in range(128):
        if pos + 10 > end or not data[pos]:
            break
        name, size, flags = struct.unpack_from('>4s4sH', data, pos)
        length = _synchsafe(size) if data[3] == 4 else int.from_bytes(size, 'big')
        pos += 10
        if not length or pos + length > end:
            break
        start, pos = pos, pos + length
        if flags or data[start] > 3:
            continue
        if name in (b'TIT2', b'TALB', b'TPE1'):
            codec = ('latin1', 'utf-16', 'utf-16-be', 'utf-8')[data[start]]
            tags[name] = _clean(data[start + 1:min(pos, start + 1025)].decode(codec, 'replace'))
        elif name == b'APIC':
            mime = data.find(b'\0', start + 1, min(pos, start + 64))
            if (mime < 0 or mime + 2 >= pos or data[mime + 1] not in (0, 3)
                    or data[start + 1:mime].lower() not in (b'image/jpeg', b'image/png')):
                continue
            step = 2 if data[start] in (1, 2) else 1
            for at in range(mime + 2, min(pos, mime + 1026), step):
                if data[at:at + step] == b'\0' * step:
                    cover = data[at + step:pos]
                    break
    return _summary('MP3 音频', tags.get(b'TIT2', ''), (tags.get(b'TPE1'), tags.get(b'TALB')), cover)


def _flac(data):
    if len(data) < 42 or data[:4] != b'fLaC' or data[4] & 127 or data[5:8] != b'\0\0"':
        raise UserError(_NO_INFO)
    info = int.from_bytes(data[18:26], 'big')
    rate, channels, depth = info >> 44, 1 + (info >> 41 & 7), 1 + (info >> 36 & 31)
    if not rate or depth < 4:
        raise UserError(_NO_INFO)
    duration = _duration((info & ((1 << 36) - 1)) / rate)
    pos, cover = 4, None
    for _ in range(64):
        if pos + 4 > len(data):
            break
        flags = data[pos]
        start = pos + 4
        pos = start + int.from_bytes(data[start - 3:start], 'big')
        if pos > len(data):
            break
        if flags & 127 == 6 and pos - start >= 32:
            kind, mime = struct.unpack_from('>II', data, start)
            offset = start + 8 + mime
            if kind in (0, 3) and offset + 24 <= pos:
                offset += 4 + struct.unpack_from('>I', data, offset)[0] + 16
                if offset + 4 <= pos and offset + 4 + struct.unpack_from('>I', data, offset)[0] == pos:
                    cover = data[offset + 4:pos]
        if flags & 128:
            break
    return _summary('FLAC 音频', duration, (f'{rate / 1000:g} kHz · {depth} 位', f'{channels} 声道'), cover)


def _movie(stream, size, ext):
    """Skip the payload even when the movie atom is after multiple gigabytes of media data."""
    remaining = 128

    def boxes(start, stop):
        nonlocal remaining
        while remaining and start + 8 <= stop:
            remaining -= 1
            stream.seek(start)
            length, kind = struct.unpack('>I4s', stream.read(8))
            header = 8
            if length == 1:
                length, = struct.unpack('>Q', stream.read(8))
                header = 16
            elif not length:
                length = stop - start
            if length < header or start + length > stop:
                raise UserError(_NO_INFO)
            yield kind, start + header, start + length
            start += length

    duration = frame = ''
    for kind, start, stop in boxes(0, size):
        if kind != b'moov':
            continue
        for key, lo, hi in boxes(start, stop):
            if key == b'mvhd' and hi - lo >= 32:
                stream.seek(lo)
                data = stream.read(32)
                if data[0] not in (0, 1):
                    continue
                rate, ticks = struct.unpack_from('>IQ' if data[0] else '>II', data, 20 if data[0] else 12)
                if rate and ticks not in (0xffffffff, 0xffffffffffffffff):
                    duration = _duration(ticks / rate)
            elif key == b'trak' and not frame:
                for child, at, end in boxes(lo, hi):
                    if child != b'tkhd' or end - at < 84:
                        continue
                    stream.seek(at)
                    tag = stream.read(min(96, end - at))
                    offset = 52 if tag[0] == 1 else 40
                    if tag[0] not in (0, 1) or len(tag) < offset + 44:
                        break
                    w, h = struct.unpack_from('>II', tag, offset + 36)
                    if 0 < w >> 16 and 0 < h >> 16:
                        if tag[offset:offset + 4] == b'\0' * 4 and tag[offset + 4:offset + 8] != b'\0' * 4:
                            w, h = h, w
                        frame = f'{w >> 16} × {h >> 16}'
                    break
        break
    return _summary(ext.upper() + (' 音频' if ext == 'm4a' else ' 影片信息'), duration, (frame,))


def metadata(stream, size, ext):
    if ext in ('mp3', 'flac'):
        data = stream.read(min(size, _LIMIT))
        return _mp3(data) if ext == 'mp3' else _flac(data)
    return _movie(stream, size, ext)
