"""Keep release-facing documentation, offline help and actual UI entry points in sync."""
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit

from panxu import __version__, ui_bundle

ROOT = Path(__file__).resolve().parents[1]


def read(relative):
    return (ROOT / relative).read_text(encoding='utf-8')


class DocumentationTest(unittest.TestCase):
    def test_release_references_match_build(self):
        readme, log = read('README.md'), read('CHANGELOG.md')
        demo = read('web/dev/mock.js')
        self.assertIn(f'当前版本 **{__version__}**', readme)
        self.assertEqual(re.findall(r'^## ([0-9.]+) · ', log, re.M)[0], __version__)
        names = {f'PanXu-{__version__}-{tail}' for tail in ('setup-x64.exe', 'win-x64.zip', 'SHA256SUMS.txt')}
        self.assertEqual(set(re.findall(r'PanXu-[0-9.]+-[\w.-]+', readme)), names)
        self.assertEqual(set(re.findall(r"latest_version: '([\d.]+)'", demo)), {__version__})
        for name in names:
            if not name.endswith('.txt'):
                self.assertIn(name, demo)
        notices = read('THIRD_PARTY_NOTICES.md')
        manifest = json.loads(read('licenses/third-party/manifest.json'))
        self.assertIn(f'PanXu {__version__} Windows x64', manifest['scope'])
        self.assertIn(f'盘序 {__version__} Windows x64', notices)
        self.assertIn(manifest['checked_at'], notices)

    def test_local_markdown_targets_and_headings(self):
        for src in [*ROOT.glob('*.md'), *(ROOT / 'docs').glob('*.md')]:
            links = re.findall(r'\]\(([^ \n)]+)\)', src.read_text(encoding='utf-8'))
            for link in links:
                parsed = urlsplit(link)
                if parsed.scheme or parsed.netloc:
                    continue
                with self.subTest(doc=src.name, link=link):
                    path = (src.parent / unquote(parsed.path)).resolve() if parsed.path else src
                    self.assertTrue(path.is_relative_to(ROOT) and path.exists(), link)
                    if parsed.fragment and path.suffix == '.md':
                        headings = re.findall(r'^#{1,6}\s+(.+)$', path.read_text('utf-8'), re.M)
                        slugs = {re.sub(r'[^\w -]', '', h.lower()).replace(' ', '-') for h in headings}
                        self.assertIn(unquote(parsed.fragment), slugs)

    def test_offline_guide_has_only_local_assets_and_valid_navigation(self):
        guide = read('docs/QuickStart.html')
        self.assertIn("default-src 'none'", guide)
        self.assertNotRegex(guide, r'(?i)<(?:script|link|iframe|img)\b|\b(?:src|srcset)\s*=')
        ids = re.findall(r'\bid="([^"]+)"', guide)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(set(re.findall(r'href="#([^"]+)"', guide)) <= set(ids))
        for term in ('Liss', 'AI 已配置', '启动时自动检测模型连接', '自动保护', '占用变化'):
            self.assertIn(term, guide)

    def test_production_ui_sources_loaded_exactly_once(self):
        html = read('web/index.html')
        declared = re.findall(r'(?:src|href)="([^"]+\.(?:js|css))"', html)
        expected = {p.name for p in (ROOT / 'web').iterdir() if p.suffix in ('.js', '.css')}
        self.assertEqual(set(declared), expected)
        self.assertEqual(len(declared), len(expected))
        bundle = ui_bundle.build()
        self.assertNotIn('<script src=', bundle)
        self.assertNotIn('<link rel="stylesheet"', bundle)
        self.assertNotIn('<!-- build:mark -->', bundle)
        self.assertNotIn('dev/mock.js', bundle)
        self.assertIn('Liss', read('web/page-settings.js'))
