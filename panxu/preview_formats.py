"""Local-only summaries from a bounded byte snapshot, with no shell or external content."""
from __future__ import annotations

import io
import re
import struct
import xml.etree.ElementTree as ET
import zipfile

from .jobs import UserError

OFFICE = frozenset({'docx', 'pptx', 'xlsx'})
BIDI = re.compile(r'[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]')
_XML_LIMIT = 1024 * 1024
_WAVE_ERROR = '仅支持未压缩的 PCM WAV 波形。未播放音频。'


def archive(data: bytes, ext='zip') -> dict:
    """Bound the central directory first. ZIP listings never open any member."""
    end = data.rfind(b'PK\x05\x06', max(0, len(data) - 65557))
    if end < 0 or len(data) < end + 22:
        raise UserError('无法读取这份文件的目录。')
    disk, start_disk, count_here, count, size, offset, comment = struct.unpack_from('<4H2LH', data, end + 4)
    if (disk or start_disk or count_here != count or count > 2000 or size > 256 * 1024
            or offset + size != end or end + 22 + comment != len(data) or data[max(0, end - 20):end - 16] == b'PK\x06\x07'):
        raise UserError('分卷、特殊格式或目录过大的文件不展开预览。')
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if len(zf.filelist) != count:
            raise UserError('文件目录信息不一致，未生成预览。')
        rows = [i for i in zf.infolist() if not i.is_dir()]
        if any(i.flag_bits & 1 for i in rows):
            raise UserError('加密文件不展示内容。')
        if ext in OFFICE:
            return _office(zf, ext)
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
