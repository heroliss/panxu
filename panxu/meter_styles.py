"""One layout description for the native GDI meter and the settings previews.

All positions are in logical pixels. A missing reading never draws a zero bar.
"""
from __future__ import annotations

import math

STYLES = {
    'strip': ('速览', '数字与占比条'),
    'orb': ('圆环', '一项一环'),
    'pill': ('胶囊', '紧凑双行'),
    'board': ('面板', '首项趋势与全部指标'),
    'edge': ('贴边条', '贴紧屏幕工作区'),
    'tray': ('任务栏', '通知区显示 1 至 4 项'),
}

# Display title, narrow label, unit, explanation. Order is user-controlled.
FIELDS = {
    'ram': ('内存占用', '内存', '%', '已用物理内存占比'),
    'cpu': ('CPU 使用率', 'CPU', '%', '整机处理器占用'),
    'gpu': ('GPU 使用率', 'GPU', '%', '最忙的显卡引擎，可能与任务管理器不同'),
    'available': ('可用内存', '可用', 'size', '包含可以立即复用的待机缓存'),
    'used': ('已用内存', '已用', 'size', '物理内存总量减去可用内存'),
    'commit_pct': ('提交占比', '提交', '%', '系统提交量与提交上限的比值'),
    'dedicated': ('专用显存', '显存', 'size', '系统报告的专用显存占用'),
    'cpu_temp': ('CPU 温度', 'CPU 温', '°C', '已运行的兼容传感器工具提供的 CPU 封装温度'),
    'gpu_temp': ('GPU 温度', 'GPU 温', '°C', '显卡驱动报告的主温度，多卡取可读取的最高值'),
    'receive': ('下载速度', '下载', 'rate', '网络接口接收合计，可能包含虚拟网卡'),
    'send': ('上传速度', '上传', 'rate', '网络接口发送合计，可能包含虚拟网卡'),
    'network': ('网络收发', '网络', 'rate', '下载与上传速度合计'),
    'read': ('磁盘读取', '读取', 'rate', '全部磁盘的读取速度'),
    'write': ('磁盘写入', '写入', 'rate', '全部磁盘的写入速度'),
    'disk': ('磁盘读写', '磁盘', 'rate', '全部磁盘的读写速度合计'),
    'processes': ('进程数量', '进程', 'count', '系统统计的进程数，含后台进程'),
    'battery': ('电池电量', '电量', '%', 'Windows 报告的剩余电量，没有电池时不可用'),
}

DEFAULT_METRICS = ('ram', 'cpu', 'gpu')
PRESETS = {
    '日常': DEFAULT_METRICS,
    '只看内存': ('ram',),
    '游戏': ('cpu', 'gpu', 'gpu_temp', 'dedicated'),
    '传输': ('receive', 'send', 'read', 'write'),
    '办公': ('ram', 'available', 'cpu', 'battery'),
    '全景': ('ram', 'cpu', 'gpu', 'disk', 'network', 'available', 'dedicated'),
}
SIDES = {'bottom': '下边', 'top': '上边', 'left': '左边', 'right': '右边'}

# Background, edge, foreground, secondary text, track, primary, secondary, attention, danger.
PALETTES = {
    'harbor': ('深海', '14243B', '415975', 'F5FAFF', 'B3C7E3', '354B67', '58E2CD', '8FBFFF', 'FFD182', 'FF9789'),
    'frost': ('晴空', 'F5FAFF', 'ACBFD7', '122A4B', '425D7B', 'D0DFEF', '0756CF', '007168', '955100', 'B01C39'),
    'pine': ('松影', '102F2B', '45786B', 'F0FFF4', 'AECEC2', '2B524B', 'B6EE85', '69DBCA', 'FFD38D', 'FFA59C'),
    'dusk': ('暮紫', '28223F', '645681', 'FBF7FF', 'CEC2E4', '514363', 'CEA9FF', '86DBFF', 'FFDA84', 'FF9FBE'),
    'sand': ('暖瓷', 'FFF7EB', 'C9B599', '3C2B1C', '72543B', 'E8D9C5', '9C4315', '286857', '8B5100', 'AF1D33'),
    'mono': ('墨黑', '101113', '646970', 'FFFFFF', 'D0D4D9', '42464C', 'F5F6F8', 'B9CCDF', 'FFCF61', 'FF918B'),
}

MIB = 1024 * 1024
EXAMPLE = {'cpu_temp': 59, 'gpu_temp': 63, 'dedicated': 2.1 * 1024 * MIB, 'total': 32 * 1024 * MIB,
           'battery': 84, 'commit': 29 * 1024 * MIB, 'limit': 48 * 1024 * MIB, 'processes': 184, 'ram': 62, 'available': 12.16 * 1024 * MIB, 'cpu': 28, 'gpu': 14, 'level': 'normal',
           'history': [43, 45, 45, 52, 49, 46, 49, 56, 57, 56, 71, 64, 55, 59, 58, 62],
           'read': 24 * MIB, 'write': 6 * MIB, 'receive': 6.2 * MIB, 'send': 0.3 * MIB}


def speed(n):
    if n is None:
        return '—'
    for unit in ('B/s', 'KB/s', 'MB/s', 'GB/s'):
        if n < 1024 or unit == 'GB/s':
            return (f'{n:.1f}' if n < 10 and unit != 'B/s' else f'{n:.0f}') + ' ' + unit
        n /= 1024


def free_text(data):
    n = data.get('available')
    if n is None:
        return '—'
    n /= MIB
    if 0 < n < 1:
        return '<1 MB'
    return f'{n:.0f} MB' if n < 1024 else (f'{n / 1024:.1f} GB' if n < 102400 else f'{n / 1024:.0f} GB')


def pressure(data):
    """Name the stressed resource. Don't show a CPU spike as a memory warning."""
    level = data.get('level')
    if level == 'commit':
        return '提交接近上限', 'danger'
    if level == 'low':
        return '内存紧张', 'danger'
    if level == 'watch':
        if data.get('load'):
            return data['load'], 'watch'
        return '留意内存', 'watch'
    return ('内存充足', 'accent') if data.get('ram') is not None else ('等待读数', 'sub')


def reading(data, key):
    if key in ('network', 'disk'):
        a, b = ('send', 'receive') if key == 'network' else ('read', 'write')
        return data[a] + data[b] if data.get(a) is not None and data.get(b) is not None else None
    if key == 'commit_pct':
        return data['commit'] * 100 / data['limit'] if data.get('limit') and data.get('commit') is not None else None
    if key == 'used':
        return data['total'] - data['available'] if data.get('total') and data.get('available') is not None else None
    return data.get(key)


def formatted(data, key):
    n = reading(data, key)
    if n is None:
        return '…' if data.get(key + '_pending') else '—'
    unit = FIELDS[key][2]
    if unit == 'rate':
        return speed(n)
    if unit == 'size':
        return free_text({'available': n})
    return f"{round(n)}{unit if unit != 'count' else ''}"


def short_number(data, key):
    """Up to three characters for a 16 px tray icon. The tooltip includes the unit."""
    n = reading(data, key)
    if n is None:
        return '—'
    if FIELDS[key][2] in ('size', 'rate'):
        if n == 0:
            return '0'
        units = 'BKMGT'
        for i, unit in enumerate(units):
            if n < 1:
                return '<1' + unit
            if n < 99.5:
                return str(round(n)) + unit
            if n < 1024 and i + 1 < len(units):
                return '<1' + units[i + 1]
            n /= 1024
        return '99+'
    if n >= 999.5:
        return str(min(99, round(n / 1000))) + 'k' if n < 99500 else '99+'
    return str(round(n))


def summary(metrics, data):
    return ' · '.join(FIELDS[k][1] + ' ' + formatted(data, k) for k in metrics)


def _grid(count, maximum):
    rows = math.ceil(count / maximum)
    return math.ceil(count / rows), rows


def dimensions(prefs):
    style, fields = prefs['style'], prefs['metrics']
    count = len(fields)
    if style == 'tray':
        return 32, 32, 6
    if style == 'board':
        cols, rows = _grid(max(1, count - 1), 4)
        return max(258, 24 + cols * 78), 87 + (rows * 43 if count > 1 else 0), 17
    if style == 'orb':
        cols, rows = _grid(count, 5)
        return 78 * cols, 78 * rows, 39 if rows == 1 else 20
    if style == 'edge':
        if prefs['side'] in ('left', 'right'):
            return 78, 36 * count + 6, 8
        cols, rows = _grid(count, 8)
        unit = 116 if any(FIELDS[k][2] in ('size', 'rate') for k in fields) else 96
        return unit * cols + 10, 25 * rows + 3, 8
    cols, rows = _grid(count, 5)
    wide = any(FIELDS[k][2] in ('size', 'rate') for k in fields)
    if style == 'pill':
        return 46 + (78 if wide else 60) * cols + 9, 39 * rows + 6, 22 if rows == 1 else 15
    return 53 + (81 if wide else 61) * cols + 2, 50 * rows + 8, 16


def scene(prefs, data, demo=False):
    """Scale-independent text, polylines and brand marks; no handles or user data."""
    style, fields = prefs['style'], prefs['metrics']
    w, h, _ = dimensions(prefs)
    count = len(fields)
    art = []
    status, status_color = pressure(data)

    def tint(key):
        if key in ('ram', 'used', 'available', 'commit_pct') and not data.get('load'):
            return status_color
        if key in ('gpu', 'cpu') and (reading(data, key) or 0) >= 90:
            return 'watch'
        return 'accent' if key == fields[0] else 'other'

    def text(content, x, y, size=12, color='sub', bold=False, align='left'):
        art.append(('text', str(content), x, y, size, color, bold, align))

    def line(color, weight, *points):
        art.append(('line', color, weight, points))

    def title(key):
        return FIELDS[key][1]

    def ring(cx, cy, radius, thickness, key):
        def arc(n, color):
            if n is None or n <= 0:
                return
            stop = math.tau * min(100, n) / 100
            steps = max(2, math.ceil(stop * radius / 3))
            points = ((round(cx + radius * math.sin(stop * i / steps), 2),
                       round(cy - radius * math.cos(stop * i / steps), 2)) for i in range(steps + 1))
            line(color, thickness, *points)
        arc(100, 'track')
        if FIELDS[key][2] == '%':
            arc(reading(data, key), tint(key))

    def bar(key, x, y, length):
        value = reading(data, key)
        if value is not None and FIELDS[key][2] == '%':
            line('track', 3, (x, y), (x + length, y))
            if value > 0:
                line(tint(key), 3, (x, y), (x + max(1, length * min(100, value) / 100), y))

    if style == 'orb':
        cols, _ = _grid(count, 5)
        for i, key in enumerate(fields):
            x, y = 39 + i % cols * 78, 39 + i // cols * 78
            ring(x, y, 33, 4, key)
            value = formatted(data, key)
            text(title(key), x, y - 12, 12, 'sub', False, 'middle')
            text(value, x, y + 8, 11 if len(value) > 6 else 14 if len(value) > 4 else 18, tint(key), True, 'middle')
    elif style in ('pill', 'strip'):
        cols, _ = _grid(count, 5)
        tiny = style == 'pill'
        left, padding = (46, 9) if tiny else (53, 2)
        width, height = (w - left - padding) // cols, 39 if tiny else 50
        cx, cy, size = (23, h / 2, 18) if tiny else (27, h / 2, 24)
        ring(cx, cy, 15 if tiny else 18, 3, fields[0])
        if demo:
            text('演练', cx, cy, 10, 'ink', True, 'middle')
        else:
            art.append(('brand', cx - size / 2, cy - size / 2, size))
        for i, key in enumerate(fields):
            x, y = left + i % cols * width, 3 + i // cols * height
            label = formatted(data, key)
            text(title(key), x, y + 10, 11 if tiny else 12, 'sub', True)
            text(label, x, y + (26 if tiny else 29), 13 if len(label) > 6 else 15 if tiny else 17,
                 tint(key) if i == 0 or tint(key) in ('danger', 'watch') else 'ink', True)
            if not tiny:
                bar(key, x + 1, y + 44, width - 18)
    elif style == 'board':
        art.append(('brand', 13, 11, 19))
        text('盘序演练' if demo else '盘序', 38, 20, 13, 'ink', True)
        text(status, w - 15, 20, 12, status_color, True, 'right')
        first = fields[0]
        text(FIELDS[first][0], 14, 42, 12)
        text(formatted(data, first), 13, 63, 20, tint(first), True)
        history = data.get('history', [])
        if len(history) > 1 and data.get('history_key', first) == first:
            line('track', 1, (121, 71), (w - 15, 71))
            top = 100 if FIELDS[first][2] == '%' else max(1, max(history))
            line(tint(first), 2, *((121 + i * (w - 136) / (len(history) - 1),
                                    71 - min(1, v / top) * 37) for i, v in enumerate(history)))
        else:
            text('暂缺读数' if reading(data, first) is None else '积累趋势中', w - 15, 54, 12, 'sub', False, 'right')
        if count > 1:
            line('track', 1, (14, 82), (w - 14, 82))
            cols, _ = _grid(count - 1, 4)
            for i, key in enumerate(fields[1:]):
                x, y = 14 + i % cols * (w - 24) / cols, 96 + i // cols * 43
                text(title(key), x, y, 11)
                text(formatted(data, key), x, y + 18, 13, tint(key) if tint(key) in ('watch', 'danger') else 'ink', True)
    elif style == 'edge':
        vertical = prefs['side'] in ('left', 'right')
        cols, _ = _grid(count, 8)
        for i, key in enumerate(fields):
            if vertical:
                y = i * 36
                text(title(key), w / 2, y + 12, 11, 'sub', False, 'middle')
                text(formatted(data, key), w / 2, y + 28, 13, tint(key), True, 'middle')
            else:
                width = (w - 10) / cols
                x, y = 10 + i % cols * width, 14 + i // cols * 25
                text(title(key), x, y, 11, 'sub', True)
                text(formatted(data, key), x + width - 14, y, 13, tint(key), True, 'right')
                if i % cols:
                    line('track', 1, (x - 7, y - 7), (x - 7, y + 7))
    elif style == 'tray':
        number = short_number(data, fields[0])
        text(number, 16, 14, 17 if len(number) >= 3 else 22, 'ink', True, 'middle')
        # A segmented underline identifies the selected slot even if Explorer
        # rearranges icons or the user cannot distinguish the palette colors.
        bars = prefs.get('slot', 1)
        step = 26 / bars
        color = tint(fields[0])
        if bars in (2, 4) and color == 'accent':
            color = 'other'
        for i in range(bars):
            line(color, 3, (5 + i * step, 28), (1 + (i + 1) * step, 28))
    return art


def tray_slots(prefs):
    for slot, key in enumerate(prefs['metrics'][:prefs.get('tray_count', 1)], 1):
        yield dict(prefs, slot=slot, metrics=[key])


def example(prefs):
    if prefs['style'] == 'tray':
        return {'icons': [[*dimensions(p), scene(p, EXAMPLE)] for p in tray_slots(prefs)]}
    return [*dimensions(prefs), scene(prefs, EXAMPLE)]


def gallery():
    return {'palettes': {k: dict(zip(('name', 'bg', 'edge', 'ink', 'sub', 'track', 'accent', 'other',
                                     'watch', 'danger'), v)) for k, v in PALETTES.items()},
            'styles': STYLES, 'sides': SIDES, 'fields': FIELDS, 'presets': PRESETS}
