"""Windows, the installer and the window strip share one local mark."""
import importlib.util
import re
import struct
import unittest
from xml.etree import ElementTree

from panxu import ui_bundle
from tools import make_icon


class BrandTest(unittest.TestCase):
    def test_ico_has_one_correctly_sized_rgba_frame_for_each_scale(self):
        raw = make_icon.OUT.read_bytes()
        sizes = make_icon.SIZES
        self.assertEqual(struct.unpack_from('<HHH', raw), (0, 1, len(sizes)))
        end = 6 + len(sizes) * 16
        for index, size in enumerate(sizes):
            w, h, colors, reserved, planes, bits, length, start = struct.unpack_from('<BBBBHHII', raw, 6 + index * 16)
            self.assertEqual((w or 256, h or 256, colors, reserved, planes, bits, start), (size, size, 0, 0, 1, 32, end))
            self.assertEqual(raw[start:start + 8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(struct.unpack_from('>IIBB', raw, start + 16), (size, size, 8, 6))
            end += length
        self.assertEqual(end, len(raw))

    def test_shared_svg_is_self_contained_and_inlined_once(self):
        for path in ('assets/panxu-small.svg', 'web/mark.svg'):
            source = (make_icon.ROOT / path).read_text('utf-8')
            svg = ElementTree.fromstring(source)
            ids = {tag.get('id') for tag in svg.iter() if tag.get('id')}
            for tag in svg.iter():
                self.assertIn(tag.tag.rsplit('}', 1)[-1], {
                    'svg', 'defs', 'linearGradient', 'stop', 'path', 'rect', 'circle', 'g', 'use'})
                for attr, value in tag.attrib.items():
                    self.assertFalse(attr.lower().startswith('on'))
                    if attr == 'href' or value.startswith('url('):
                        self.assertRegex(value, r'^(?:#[\w-]+|url\(#[\w-]+\))$')
                        self.assertIn(re.search(r'#([\w-]+)', value)[1], ids)
        html = ui_bundle.build()
        self.assertNotIn('<!-- build:mark -->', html)
        self.assertEqual(html.count('id="px-mark"'), 1)
        self.assertEqual(html.count('href="#px-mark"'), 2)
        self.assertNotIn('src="mark.svg"', html)

    def test_offline_guide_inlines_the_same_mark(self):
        guide = make_icon.GUIDE.read_text('utf-8')
        self.assertEqual(guide, make_icon.guide_with_mark())
        self.assertEqual(guide.count('id="px-mark"'), 1)

    @unittest.skipUnless(importlib.util.find_spec('resvg_py'), 'optional icon rendering tool')
    def test_render_reproduces_all_frames(self):
        self.assertEqual(make_icon.OUT.read_bytes(), make_icon.render())
