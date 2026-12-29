"""Render the shared PanXu mark and its optically adjusted small variant.

Developer tool only: python -m pip install resvg-py==0.6.0
Run python tools/make_icon.py [--check]. Normal builds use the committed ICO.
"""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'assets' / 'panxu.ico'
GUIDE = ROOT / 'docs' / 'QuickStart.html'
SOURCE = ROOT / 'web' / 'mark.svg'
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def render() -> bytes:
    import resvg_py

    detailed = SOURCE.read_text(encoding='utf-8')
    small = (ROOT / 'assets' / 'panxu-small.svg').read_text(encoding='utf-8')
    directory = bytearray(struct.pack('<HHH', 0, 1, len(SIZES)))
    data = bytearray()
    offset = 6 + 16 * len(SIZES)
    for size in SIZES:
        png = resvg_py.svg_to_bytes(svg_string=small if size <= 24 else detailed,
                                    width=size, height=size, skip_system_fonts=True)
        if struct.unpack_from('>II', png, 16) != (size, size):
            raise ValueError(f'Unexpected dimensions for {size}px frame')
        dim = size if size < 256 else 0
        directory.extend(struct.pack('<BBBBHHII', dim, dim, 0, 0, 1, 32, len(png), offset + len(data)))
        data.extend(png)
    return bytes(directory + data)


def guide_with_mark() -> str:
    """The offline guide is a single file that also works outside the package."""
    guide = GUIDE.read_text(encoding='utf-8')
    start = guide.index('<svg ', guide.index('<header>'))
    end = guide.index('</svg>', start) + len('</svg>')
    mark = SOURCE.read_text(encoding='utf-8').strip().replace(
        '<svg xmlns="http://www.w3.org/2000/svg"', '<svg width="30" height="30" aria-hidden="true"', 1)
    return guide[:start] + mark.replace('\n', '\n  ') + guide[end:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='fail if the committed icon is out of date')
    args = parser.parse_args()
    payload = render()
    guide = guide_with_mark()
    if args.check:
        if OUT.read_bytes() != payload or GUIDE.read_text(encoding='utf-8') != guide:
            raise SystemExit('Stale icon. Run python tools/make_icon.py')
    else:
        OUT.write_bytes(payload)
        GUIDE.write_text(guide, encoding='utf-8', newline='\n')
    print(f'{OUT.name}: {len(SIZES)} sizes, {len(payload)} bytes')


if __name__ == '__main__':
    main()
