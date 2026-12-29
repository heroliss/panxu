"""Local-only summaries from a bounded byte snapshot, with no shell or external content."""
from __future__ import annotations

import io
import re
import struct
import xml.etree.ElementTree as ET
import zipfile

from .jobs import UserError

OFFICE = frozenset({'docx', 'pptx', 'xlsx', 'dotx', 'potx', 'ppsx', 'xltx'})
LISTING = frozenset('zip cbz jar war ear epub apk aab whl nupkg vsix msix appx xpi 3mf'.split())
BIDI = re.compile(r'[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]')
_XML_LIMIT = 1024 * 1024
_WAVE_ERROR = '仅支持未压缩的 PCM WAV 波形。未播放音频。'


def largest_icon(data: bytes) -> bytes:
    """Give WIC one frame, preferring the largest over the common 16px first entry."""
    count = int.from_bytes(data[4:6], 'little')
    frames = []
    if not 1 <= count <= 64 or len(data) < 6 + 16 * count:
        raise UserError('图标目录无法识别。')
    for i in range(count):
        at = 6 + i * 16
        w, h, _, reserved, _, bits, size, start = struct.unpack_from('<4B2H2I', data, at)
        if reserved or start < 6 + count * 16 or size < 16 or start + size > len(data):
            continue
        width, height = w or 256, h or 256
        png = data.startswith(b'\x89PNG\r\n\x1a\n', start)
        if png and (size < 33 or data[start + 12:start + 16] != b'IHDR'
                    or struct.unpack_from('>II', data, start + 16) != (width, height)):
            continue
        frames.append((width * height, bits, at, start, size, png))
    if not frames:
        raise UserError('图标缺少可显示的图像。')
    _, _, at, start, size, png = max(frames)
    # The ICO codec rejects some RGB, indexed and grayscale PNGs which the PNG codec reads.
    if png:
        return data[start:start + size]
    # A raw DIB needs the ICO directory to interpret the mask and doubled height.
    return b''.join((b'\0\0\1\0\1\0', data[at:at + 12], struct.pack('<I', 22), memoryview(data)[start:start + size]))


def first_gif_frame(data: bytes) -> bytes:
    """Give WIC just one frame, including the palette and transparency it needs."""
    def palette(flags):
        return 3 << ((flags & 7) + 1) if flags & 128 else 0

    def dimensions(pos):
        w, h = struct.unpack_from('<HH', data, pos)
        if not w or not h or max(w, h) > 32768 or w * h > 36_000_000:
            raise UserError('图片像素过多，为控制内存占用，未生成预览。')

    dimensions(6)
    pos = header = 13 + palette(data[10])
    control = b''
    blocks = 0
    while pos < len(data):
        start = pos
        if data[pos] == 0x2c:  # image descriptor, local colour table and LZW code size
            dimensions(pos + 5)
            pos += 11 + palette(data[pos + 9])
        elif data[pos] == 0x21:
            pos += 2
        else:
            break
        while pos < len(data):
            blocks += 1
            if blocks > 262144:
                raise UserError('动图数据过于复杂，未生成预览。')
            length = data[pos]
            pos += 1 + length
            if not length:
                if data[start] == 0x2c:
                    return b''.join((data[:header], control, memoryview(data)[start:pos], b'\x3b'))
                if data[start + 1] == 0xf9 and pos - start == 8:
                    control = data[start:pos]
                break
        else:
            break
    raise UserError('未能读取 GIF 的第一帧。')


def _directory(tail: bytes, total: int):
    end = tail.rfind(b'PK\x05\x06', max(0, len(tail) - 65557))
    if end < 0 or len(tail) < end + 22:
        raise UserError('无法读取这份文件的目录。')
    disk, start_disk, count_here, count, size, offset, comment = struct.unpack_from('<4H2LH', tail, end + 4)
    if (disk or start_disk or count_here != count or count > 4096 or size > 512 * 1024
            or offset + size != total - len(tail) + end or end + 22 + comment != len(tail)
            or (end >= 20 and tail[end - 20:end - 16] == b'PK\x06\x07')):
        raise UserError('分卷、特殊格式或目录过大的文件不展开预览。')
    return count, offset, size


def directory_snapshot(stream, total):
    """Read only the footer and central directory. Never pass a live handle to the ZIP parser."""
    length = min(total, 65557 + 20)
    stream.seek(total - length)
    tail = stream.read(length)
    if len(tail) != length:
        raise UserError('读取目录时文件已变化。')
    count, offset, size = _directory(tail, total)
    stream.seek(offset)
    directory = stream.read(size)
    if len(directory) != size:
        raise UserError('读取目录时文件已变化。')
    # A standalone directory at offset zero, without the original file comment or member data.
    return directory + struct.pack('<4s4H2LH', b'PK\x05\x06', 0, 0, count, count, size, 0, 0)


def archive(data: bytes, ext='zip') -> dict:
    """Bound the central directory first. ZIP listings never open any member."""
    count, _, _ = _directory(data, len(data))
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if len(zf.filelist) != count:
            raise UserError('文件目录信息不一致，未生成预览。')
        rows = [i for i in zf.infolist() if not i.is_dir()]
        if any(i.flag_bits & 1 for i in rows):
            raise UserError('加密文件不展示内容。')
        if ext in OFFICE:
            return _office(zf, {'dotx': 'docx', 'potx': 'pptx', 'ppsx': 'pptx', 'xltx': 'xlsx'}.get(ext, ext))
        return {'kind': 'zip', 'count': len(rows), 'entries': [
            {'name': BIDI.sub('', re.sub(r'[\x00-\x1f]', ' ', item.filename))[:180], 'size': item.file_size}
            for item in rows[:12]]}


def _office(zf, ext):
    # Only primary parts. Never follow links, parse formulas or load embedded objects/macros.
    # Shared strings may contain stale or hidden text, so list only visible sheet names.
    if ext == 'pptx':
        parts = [n for n in zf.namelist() if re.fullmatch(r'ppt/slides/slide[1-9]\d{0,4}\.xml', n)]
        parts.sort(key=lambda n: (len(n), n))
        label = '幻灯片文字'
    elif ext == 'docx':
        parts, label = ['word/document.xml'], '文档摘录'
    else:
        parts, label = ['xl/workbook.xml'], '可见工作表'
    limit, lines, chars = _XML_LIMIT, [], 0
    partial = len(parts) > 4
    for name in parts[:4]:
        if zf.namelist().count(name) != 1:
            raise UserError('文档结构不完整，无法提取摘要。')
        item = zf.getinfo(name)
        if (item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or item.file_size > limit or item.compress_size > _XML_LIMIT):
            if not lines:
                raise UserError('文档结构过大或压缩方式不支持，未提取文字。')
            partial = True
            break
        with zf.open(item) as stream:
            raw = stream.read(limit + 1)
        if len(raw) != item.file_size or len(raw) > limit:
            raise UserError('文档大小异常，未提取文字。')
        limit -= len(raw)
        xml = raw.decode('utf-8-sig')
        if '<!DOCTYPE' in xml or '<!ENTITY' in xml or '\x00' in xml:
            raise UserError('文档包含不支持的标记，未提取文字。')
        tree = ET.fromstring(xml)
        if tree.get('show') in ('0', 'false', 'off'):
            continue
        if ext == 'xlsx':
            values = (s.get('name', '') for s in tree.iter() if s.tag.split('}')[-1] == 'sheet'
                      and s.get('state', 'visible') == 'visible')
        else:
            values = _paragraphs(tree)
        for value in values:
            value = BIDI.sub('', value.strip())
            if value:
                lines.append(value[:3000])
                chars += len(value) + 1
            if chars > 3000:
                partial = True
                break
        if chars > 3000:
            break
    if not lines:
        raise UserError('没有可预览的正文或工作表名称。')
    return {'kind': 'text', 'label': label, 'text': '\n'.join(lines)[:3000], 'truncated': partial}


def _paragraphs(tree):
    # Walk iteratively and once. Suppress deleted text, hidden runs and whole hidden shapes.
    stack = [(tree, False)]
    line = []
    while stack:
        node, end = stack.pop()
        tag = node.tag.rsplit('}', 1)[-1]
        if end:
            if line:
                yield ''.join(line)
                line.clear()
            continue
        if tag in ('del', 'moveFrom', 'instrText', 'delText', 'extLst') or node.get('hidden') in ('1', 'true'):
            continue
        if tag == 'r' and any(child.tag.rsplit('}', 1)[-1] in ('vanish', 'webHidden')
                              for props in node if props.tag.endswith('}rPr') for child in props):
            continue
        if tag == 't' and node.text:
            line.append(node.text)
        if tag == 'p':
            stack.append((node, True))
        stack.extend((child, False) for child in reversed(node))
    if line:
        yield ''.join(line)


def waveform(data: bytes) -> dict:
    """Sample a small, fixed number of PCM frames per column, without creating a player."""
    if data[:4] != b'RIFF' or data[8:12] != b'WAVE' or len(data) < 44:
        raise UserError(_WAVE_ERROR)
    end = struct.unpack_from('<I', data, 4)[0] + 8
    if end > len(data):
        raise UserError(_WAVE_ERROR)
    pos, fmt = 12, None
    for _ in range(64):
        if pos + 8 > end:
            break
        tag, size = struct.unpack_from('<4sI', data, pos)
        pos += 8
        if pos + size > end:
            raise UserError(_WAVE_ERROR)
        if tag == b'fmt ' and size >= 16:
            fmt = struct.unpack_from('<HHIIHH', data, pos)
        if tag == b'data' and fmt:
            mode, channels, rate, byte_rate, align, bits = fmt
            if (mode != 1 or channels not in (1, 2) or not 8000 <= rate <= 384000 or bits not in (8, 16, 24, 32)
                    or align != channels * (bits // 8) or byte_rate != rate * align or not size or size % align):
                raise UserError(_WAVE_ERROR)
            frames, width = size // align, bits // 8
            bars = min(96, frames)
            peaks = []
            for i in range(bars):
                start, stop = (frames * i) // bars, (frames * (i + 1)) // bars
                peak = 0
                for j in range(start, stop, max(1, (stop - start + 23) // 24)):
                    for ch in range(channels):
                        at = pos + j * align + ch * width
                        value = data[at] - 128 if width == 1 else int.from_bytes(data[at:at + width], 'little', signed=True)
                        peak = max(peak, abs(value))
                peaks.append(round(peak * 100 / (1 << (bits - 1))))
            return {'kind': 'wave', 'peaks': peaks, 'rate': rate, 'bits': bits, 'channels': channels,
                    'seconds': round(frames / rate, 2)}
        pos += size + (size % 2)
    raise UserError(_WAVE_ERROR)
