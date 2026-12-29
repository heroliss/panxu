"""Local duplicate previews are bounded, read-only and tied to the content checked by the scanner."""
import base64
import copy
import hashlib
import io
import os
import struct
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from panxu import duplicates, icons, preview as p, sandbox
from panxu.api import Backend, Bridge
from panxu.jobs import UserError


def png():
    return icons.encode_png(250, 150, b'\xae\xce\xff\xff' * (250 * 150))


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.policy = Mock()
        self.policy.reason.return_value = None
        self.server = SimpleNamespace(local_preview_drive=Mock(return_value=True), policy=lambda: self.policy,
                                      _other_account_file=Mock(return_value=False),
                                      settings=Mock(get=Mock(return_value={'duplicates': {'preview_mode': 'images'}})))
        self.codec = Mock(return_value={'kind': 'image', 'data': 'bounded'})

    def pair(self, ext='png', data=None, *, filename='copy'):
        raw = png() if data is None else data
        self.path = self.root / f'{filename}.{ext}'
        self.path.write_bytes(raw)
        other = self.root / f'other.{ext}'
        other.write_bytes(raw)
        size = len(raw)
        digest = hashlib.blake2b(raw, digest_size=16 if size <= 2 * duplicates.EDGE else 20).hexdigest()
        self.g = {'id': 17, 'size': size, 'content_id': digest, 'files': [
            {'path': str(path), 'mtime': path.stat().st_mtime} for path in (self.path, other)]}
        self.server.dups = {'groups': [self.g], 'stats': {'scan_id': 'active'}}
        self.args = {'scan_id': 'active', 'group_id': 17, 'content_id': digest, 'index': 0}

    def read(self, **edit):
        return p.preview(self.server, decode=self.codec, **{**self.args, **edit})

    def test_checked_duplicate_id_is_required_and_no_client_path_or_size_is_accepted(self):
        self.pair()
        for changes in ({'scan_id': 'stale'}, {'group_id': 0}, {'index': -1}, {'index': True}, {'index': 2},
                        {'content_id': 'forged'}, {'detail': 1}, {'group_id': False}):
            with self.subTest(changes), self.assertRaises(UserError):
                self.read(**changes)
        self.assertFalse(self.codec.called)
        view = Bridge(SimpleNamespace(m_dup_preview=lambda **kw: Backend.m_dup_preview(self.server, **kw)))
        with patch('panxu.api.log.exception'):
            for override in ({'path': str(self.path)}, {'width': 9000}, {'decode': 'bad'}):
                self.assertFalse(view.call('dup_preview', {**self.args, **override})['ok'])
        before = copy.deepcopy(self.server.dups)
        self.assertEqual(self.read()['kind'], 'image')
        self.codec.assert_called_once_with(png(), False)
        self.assertEqual(self.server.dups, before)

    def test_skip_private_excluded_cloud_hardlinked_and_unavailable_before_decode(self):
        self.pair()
        for prop in ('account', 'blocked'):
            self.g['files'][0][prop] = 'protected'
            with self.assertRaises(UserError):
                self.read(detail=True)
            del self.g['files'][0][prop]
        for field in (self.policy.reason, self.server._other_account_file, self.server.local_preview_drive):
            original = field.return_value
            field.return_value = not original
            with self.assertRaises(UserError):
                self.read(detail=True)
            field.return_value = original
        with patch.object(p.fsops, 'has_reparse_ancestor', return_value=True), self.assertRaises(UserError):
            self.read(detail=True)
        os.link(self.path, self.root / 'another.png')
        with self.assertRaises(UserError):
            self.read()
        self.assertFalse(self.codec.called)
        self.pair('txt', b'private', filename='passwords')
        with self.assertRaises(UserError):
            self.read(detail=True)

    def test_changed_file_with_restored_timestamp_and_same_size_never_decodes(self):
        self.pair()
        st = self.path.stat()
        self.path.write_bytes(png()[:-1] + b'!')
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns))
        with self.assertRaisesRegex(UserError, '变化'):
            self.read()
        self.assertFalse(self.codec.called)

    def test_result_replacement_while_decoding_discards_preview(self):
        self.pair()
        def change(_data, _detail):
            self.server.dups = None
            return {'data': 'stale'}
        self.codec.side_effect = change
        with self.assertRaisesRegex(UserError, '变化'):
            self.read()

    def test_edit_or_replace_during_decode_never_reaches_viewer_or_cache(self):
        self.server.preview_cache = p.PreviewCache()
        for action in ('edit', 'replace', 'remove'):
            with self.subTest(action=action):
                self.pair()
                before = self.path.stat()
                def change(data, _detail):
                    time.sleep(.02)  # allow even coarse file change clocks to advance
                    if action == 'remove':
                        self.path.unlink()
                    else:
                        if action == 'replace':
                            self.path.rename(self.root / 'old.png')
                        self.path.write_bytes(data[:-1] + b'!')
                        os.utime(self.path, ns=(before.st_atime_ns, before.st_mtime_ns))
                    return {'kind': 'image', 'data': 'stale'}
                self.codec.side_effect = change
                with self.assertRaisesRegex(UserError, '变化'):
                    self.read(detail=True)
                self.assertFalse(self.server.preview_cache.entries)

    def test_verified_memory_cache_prefetch_is_bounded_and_validates_on_every_hit(self):
        self.pair()
        now = [0]
        cache = self.server.preview_cache = p.PreviewCache(count=2, clock=lambda: now[0])
        self.assertTrue(self.read(detail=True, warm=True)['prepared'])
        self.assertEqual(self.read(detail=True)['kind'], 'image')
        self.assertEqual(self.codec.call_count, 1)
        self.read()
        self.assertEqual(len(cache.entries), 2)
        self.assertEqual(self.codec.call_count, 2)
        self.policy.reason.return_value = '排除'
        with self.assertRaises(UserError):
            self.read(detail=True)
        self.policy.reason.return_value = None
        self.read(index=1)
        self.assertEqual(len(cache.entries), 2)
        self.read(detail=True)
        self.assertEqual(self.codec.call_count, 4)
        now[0] += 181
        self.read(detail=True)
        self.assertEqual(self.codec.call_count, 5)
        cache.clear()
        self.assertEqual((len(cache.entries), cache.size), (0, 0))
        self.read(detail=True)
        self.assertEqual(self.codec.call_count, 6)

    def test_cache_never_replays_an_edited_same_size_file_with_restored_mtime(self):
        self.pair()
        self.server.preview_cache = p.PreviewCache()
        self.read(detail=True)
        st = self.path.stat()
        self.path.write_bytes(png()[:-1] + b'!')
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns))
        with self.assertRaisesRegex(UserError, '变化'):
            self.read(detail=True)
        self.assertEqual(self.codec.call_count, 1)

    def test_no_reliable_stamp_means_no_cache_and_clearing_blocks_late_results(self):
        self.pair()
        self.server.preview_cache = cache = p.PreviewCache()
        with patch.object(p.winapi, 'file_revision', return_value=None):
            self.read()
            self.read()
        self.assertEqual(self.codec.call_count, 2)
        self.assertEqual(cache.size, 0)
        def clear(*_):
            cache.clear()
            return {'kind': 'image', 'data': 'stale'}
        self.codec.side_effect = clear
        with self.assertRaisesRegex(UserError, '变化'):
            self.read()
        self.assertFalse(cache.entries)

    def test_list_excerpts_are_opt_in_and_unavailable_when_disabled(self):
        self.pair('txt', b'A' * 1500)
        opts = self.server.settings.get.return_value['duplicates']
        with self.assertRaises(UserError):
            self.read()
        opts['preview_mode'] = 'rich'
        self.assertEqual(self.read()['text'], 'A' * 240)
        self.assertEqual(self.read(detail=True)['text'], 'A' * 1500)
        opts['preview_mode'] = 'manual'
        with self.assertRaises(UserError):
            self.read()
        with self.assertRaises(UserError):
            self.read(detail=True, warm=True)
        self.assertEqual(self.read(detail=True)['text'], 'A' * 1500)

    def test_office_excerpts_only_open_primary_parts_and_respect_privacy(self):
        self.server.preview_cache = p.PreviewCache()
        self.pair('docx', sandbox.docx(['一段文字', '这 <不是> 标记'], pad=100000))
        with self.assertRaises(UserError):
            self.read()
        self.assertEqual(self.read(detail=True)['text'], '一段文字\n这 <不是> 标记')
        self.server.settings.get.return_value['duplicates']['preview_mode'] = 'rich'
        self.assertEqual(self.read()['label'], '文档摘录')
        self.pair('pptx', sandbox.pptx(['第一页', '第二页', '第三页', '第四页', '第五页']))
        slide = self.read(detail=True)
        self.assertEqual(slide['text'], '第一页\n第二页\n第三页\n第四页')
        self.assertTrue(slide['truncated'])
        raw = sandbox._zip_bytes({
            'xl/workbook.xml': b'<workbook><sheets><sheet name="Sheet 1"/><sheet name="Hidden" state="hidden"/>'
                               b'<sheet name="Other" state="veryHidden"/></sheets></workbook>',
            'xl/sharedStrings.xml': b'<sst><si><t>Private</t></si></sst>'})
        self.pair('xlsx', raw)
        self.assertEqual(self.read()['text'], 'Sheet 1')
        self.assertEqual(self.read(detail=True)['label'], '可见工作表')
        self.pair('docx', sandbox._zip_bytes({'word/document.xml': (
            b'<w:document xmlns:w="urn:example"><w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>hidden</w:t></w:r>'
            b'<w:del><w:t>deleted</w:t></w:del><w:r><w:t>visible</w:t></w:r></w:p></w:document>')}))
        self.assertEqual(self.read(detail=True)['text'], 'visible')

    def test_office_rejects_doctype_oversize_and_unrelated_members(self):
        for data in (b'<!DOCTYPE a [<!ENTITY notused "hidden">]><a/>', b'x' * (p.MB + 1),
                     b'<document><hyperlink>file:///a</hyperlink></document>', b'<document>'):
            self.pair('docx', sandbox._zip_bytes({'word/document.xml': data}))
            with self.assertRaises(UserError):
                self.read(detail=True)
        self.pair('docx', sandbox._zip_bytes({'word/media/picture.png': b'fake'}))
        with self.assertRaises(UserError):
            self.read(detail=True)

    def test_pcm_waveform_is_small_and_does_not_include_raw_samples(self):
        raw = struct.pack('<hh', 0, -32768) * 8000
        body = b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 2, 8000, 32000, 4, 16) + b'data' + struct.pack('<I', len(raw)) + raw
        data = b'RIFF' + struct.pack('<I', len(body)) + body
        self.pair('wav', data)
        with self.assertRaises(UserError):
            self.read()
        result = self.read(detail=True)
        self.assertEqual(result, {'kind': 'wave', 'peaks': [100] * 96, 'rate': 8000, 'bits': 16, 'channels': 2, 'seconds': 1})
        for bad in (data[:-10], data[:20] + b'\3\0' + data[22:], data[:32] + b'\0\0' + data[34:], b'bad'):
            self.pair('wav', bad)
            with self.assertRaises(UserError):
                self.read(detail=True)

    def test_indexed_zip_and_text_use_only_a_bounded_snapshot(self):
        from panxu.duplicate_index import DuplicateIndex
        for ext in ('zip', 'txt'):
            with self.subTest(ext=ext):
                data = b'a' * (p.MB + 180)
                if ext == 'zip':
                    data = sandbox._zip_bytes({'now.bin': data, '第二份.txt': b'sample'})
                self.pair(ext, data)
                index = self.server.dup_index = DuplicateIndex(self.root, allow_disk=False)
                memo = index.begin([str(self.root)], 1, True, [str(self.root)])
                duplicates.find_duplicates([str(self.root)], min_size=1, memo=memo)
                self.server.settings.get.return_value['duplicates']['preview_mode'] = 'rich'
                # Stand in for a file beyond the full preview budget without allocating one.
                with patch.object(p, 'SOURCE_LIMIT', 256 * 1024):
                    with patch.object(p, '_archive', wraps=p._archive) as listing:
                        result = self.read(detail=True)
                    if ext == 'zip':
                        self.assertEqual([row['name'] for row in result['entries']], ['now.bin', '第二份.txt'])
                        self.assertLess(len(listing.call_args.args[0]), 1024)
                    else:
                        self.assertEqual(result['text'], 'a' * 3000)
                    with patch.object(p.winapi, 'file_revision', return_value=None), self.assertRaises(UserError):
                        self.read(detail=True)
                    original = self.path.stat()
                    time.sleep(.02)
                    with self.path.open('r+b') as file:
                        file.seek(80000)
                        file.write(b'!')
                    os.utime(self.path, ns=(original.st_atime_ns, original.st_mtime_ns))
                    with self.assertRaisesRegex(UserError, '重新查重'):
                        self.read(detail=True)
                    index.clear()
                    with self.assertRaises(UserError):
                        self.read(index=1)

    def test_zip_families_and_svg_are_passive_and_never_execute_markup(self):
        data = sandbox._zip_bytes({'<title>.txt': b'data'})
        for ext in ('jar', 'epub', 'cbz', 'apk', 'whl', '3mf'):
            self.pair(ext, data)
            with self.assertRaises(UserError):
                self.read()
            self.assertEqual(self.read(detail=True)['entries'][0]['name'], '<title>.txt')
        self.pair('svg', b'<svg xmlns="urn:example"><script>alert(1)</script></svg>')
        with self.assertRaises(UserError):
            self.read()
        result = self.read(detail=True)
        self.assertEqual((result['kind'], result['label']), ('text', 'SVG 源码'))
        self.assertFalse(self.codec.called)
        for ext in ('sh', 'ps1', 'dart', 'mjs', 'diff', 'hlsl', 'lua'):
            self.pair(ext, b'// example')
            self.assertEqual(self.read(detail=True)['text'], '// example')
        self.pair('json', b'{}', filename='api_key')
        with self.assertRaises(UserError):
            self.read(detail=True)

    def test_media_headers_are_bounded_and_cover_art_is_reencoded_only(self):
        from panxu.preview_media import metadata
        def box(tag, raw):
            return struct.pack('>I4s', len(raw) + 8, tag) + raw
        def meta(tag, raw):
            return struct.pack('>4sIH', tag, len(raw), 0) + raw
        header = b'\0' * 12 + struct.pack('>II', 100, 7130) + b'\0' * 12
        track = b'\0' * 40 + struct.pack('>II', 0, 65536) + b'\0' * 28 + struct.pack('>II', 1920 << 16, 1080 << 16)
        movie = (box(b'ftyp', b'isom') + box(b'mdat', b'\0' * 500000) +
                 box(b'moov', box(b'mvhd', header) + box(b'trak', box(b'tkhd', track))))
        class Meter(io.BytesIO):
            total = 0
            def read(self, n=-1):
                self.total += n
                return super().read(n)
        stream = Meter(movie)
        info, art = metadata(stream, len(movie), 'mp4')
        self.assertIsNone(art)
        self.assertLess(stream.total, 256)
        self.assertEqual((info['title'], info['text']), ('1:11', '1080 × 1920'))
        self.pair('mov', movie)
        with self.assertRaises(UserError):
            self.read()
        self.assertEqual(self.read(detail=True)['kind'], 'media')
        payload = (meta(b'TIT2', b'\3<title>\xe2\x80\xae') + meta(b'TPE1', b'\3Artist')
                   + meta(b'APIC', b'\0image/png\0\3\0' + png()))
        size = bytes((len(payload) >> n) & 127 for n in (21, 14, 7, 0))
        self.pair('mp3', b'ID3\3\0\0' + size + payload)
        self.server.settings.get.return_value['duplicates']['preview_mode'] = 'rich'
        result = self.read()
        self.assertEqual((result['title'], result['text'], result['data']), ('<title>', 'Artist', 'bounded'))
        self.codec.assert_called_once_with(png(), False)
        self.codec.side_effect = RuntimeError('private')
        self.assertNotIn('data', self.read(detail=True))
        raw = b'fLaC\x80\0\0"\0' + b'\0' * 9 + struct.pack('>Q', (48000 << 44) | (1 << 41) | (23 << 36) | 96000)
        self.pair('flac', raw + b'\0' * 16)
        info = self.read()
        self.assertEqual((info['title'], info['text']), ('0:02', '48 kHz · 24 位\n2 声道'))

    def test_malformed_media_is_not_played_or_forwarded(self):
        for ext, raw in [('mov', b'\0\0\0\1moov'), ('m4a', b'\0\0\0\7mdat'),
                         ('flac', b'fLaC' + b'\xff' * 600), ('mp3', b'ID3\3\0\0\xff\xff\xff\xff')]:
            self.pair(ext, raw)
            with self.assertRaises(UserError):
                self.read(detail=True)
        self.assertFalse(self.codec.called)

    def test_ico_uses_the_largest_valid_frame_without_passing_other_entries(self):
        sizes = (16, 256, 32)
        rows, images = [], b''
        for edge in sizes:
            image = icons.encode_png(edge, edge, b'\x33\x88\xcc\xff' * edge * edge)
            rows.append(struct.pack('<4B2H2I', edge % 256, edge % 256, 0, 0, 1, 32, len(image),
                                    6 + 16 * len(sizes) + len(images)))
            images += image
        self.pair('ico', b'\0\0\1\0\3\0' + b''.join(rows) + images)
        self.read()
        single = self.codec.call_args.args[0]
        self.assertEqual(single, icons.encode_png(256, 256, b'\x33\x88\xcc\xff' * 256 * 256))
        if os.name == 'nt':
            result = p.preview(self.server, **self.args)
            self.assertEqual(result['width'], 256)

    def test_ico_png_uses_native_png_layout_and_checks_directory_dimensions(self):
        import zlib

        def chunk(tag, data):
            return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))

        # A truecolor PNG with no alpha channel. WIC's ICO decoder can refuse it.
        rgb = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>2I5B', 4, 3, 8, 2, 0, 0, 0))
               + chunk(b'IDAT', zlib.compress((b'\0' + b'\x10\x40\xf0' * 4) * 3)) + chunk(b'IEND', b''))
        icon = b'\0\0\1\0\1\0' + struct.pack('<4B2H2I', 4, 3, 0, 0, 0, 32, len(rgb), 22) + rgb
        self.pair('ico', icon)
        self.read(detail=True)
        self.codec.assert_called_once_with(rgb, True)
        if os.name == 'nt':
            result = p.preview(self.server, **self.args)
            self.assertEqual((result['width'], result['height']), (4, 3))
        with self.assertRaises(UserError):
            p.largest_icon(icon[:6] + b'\x05' + icon[7:])
        with self.assertRaises(UserError):
            p.largest_icon(icon[:19])

    def test_ico_keeps_dib_mask_and_skips_mismatched_png(self):
        dib = struct.pack('<IiiHHIIiiII', 40, 1, 2, 1, 32, 0, 4, 0, 0, 0, 0) + b'\x33\x88\xcc\xff' + bytes(4)
        frame = png()
        entries = struct.pack('<4B2H2I', 0, 0, 0, 0, 1, 32, len(frame), 38)
        entry = struct.pack('<4B2H2I', 1, 1, 0, 0, 1, 32, len(dib), 38 + len(frame))
        raw = b'\0\0\1\0\2\0' + entries + entry + frame + dib
        self.assertEqual(p.largest_icon(raw), b'\0\0\1\0\1\0' + entry[:12] + struct.pack('<I', 22) + dib)

    def test_gif_only_first_frame_reaches_the_native_decoder(self):
        header = b'GIF89a\1\0\1\0\x80\0\0\0\0\0\xff\xff\xff'
        frame = b',\0\0\0\0\1\0\1\0\0\2\2\x44\1\0'
        note = b'!\xfe' + (b'\xff' + b'x' * 255) * 34400 + b'\0'
        self.pair('gif', header + note + frame * 5 + b';')
        self.assertEqual(self.read()['kind'], 'image')
        self.codec.assert_called_once_with(header + frame + b';', False)
        for broken in [header + frame[:-2], header + b'!', header + frame.replace(b'\1\0\1\0', b'\xff' * 4)]:
            self.pair('gif', broken)
            with self.assertRaises(UserError):
                self.read(detail=True)
        self.assertEqual(self.codec.call_count, 1)

    @unittest.skipUnless(os.name == 'nt', 'Windows PDF renderer')
    def test_pdf_first_page_isolated_renderer_and_validated_shared_cache(self):
        data = sandbox._sample_invoice(2 * p.MB + 555)
        self.assertEqual(len(data), 2 * p.MB + 555)
        self.pair('pdf', data)
        self.server.preview_cache = cache = p.PreviewCache()
        with self.assertRaises(UserError):
            self.read()
        self.server.settings.get.return_value['duplicates']['preview_mode'] = 'rich'
        with self.assertRaises(UserError):
            self.read(detail=True, warm=True)
        with patch.object(p, 'first_page', wraps=p.first_page) as render:
            small = self.read()
            large = self.read(detail=True)
        self.assertEqual(render.call_count, 1)
        self.assertEqual((small['height'], large['height'], large['pages']), (192, 1200, 1))
        for view in (small, large):
            self.assertEqual(view['kind'], 'image')
            self.assertNotIn('thumb', view)
            self.assertTrue(view['data'].startswith('data:image/png;base64,'))
        self.assertGreater(cache.size, len(small['data']) + len(large['data']))
        self.path.write_bytes(b'changed')
        with self.assertRaises(UserError):
            self.read(detail=True)

    @unittest.skipUnless(os.name == 'nt', 'Windows PDF renderer')
    def test_pdf_worker_failure_timeout_and_corrupt_reply_are_safe(self):
        import subprocess
        self.pair('pdf', sandbox._sample_invoice(4096))
        for cause in [subprocess.TimeoutExpired('private', 8), OSError('private'),
                      subprocess.CompletedProcess([], 0, stdout=b'private')]:
            with patch('panxu.pdf_preview.subprocess.run', side_effect=[cause]), self.assertRaises(UserError) as ctx:
                self.read(detail=True)
            self.assertNotIn('private', str(ctx.exception))

    def test_larger_raster_uses_the_list_but_never_prefetches_big_source(self):
        self.pair('png', png() + b'\0' * (p.PREFETCH_LIMIT + 1))
        self.assertEqual(self.read()['kind'], 'image')
        with self.assertRaises(UserError):
            self.read(detail=True, warm=True)
        self.assertEqual(self.codec.call_count, 1)
        small = p.PreviewCache(limit=512)
        small.store(small.begin('a'), 'x', {'kind': 'image', 'data': 'x' * 513})
        self.assertEqual(small.size, 0)

    def test_preview_switch_large_files_invalid_signatures_and_limits(self):
        self.pair()
        self.server.settings.get.return_value['duplicates']['preview_mode'] = 'manual'
        with self.assertRaises(UserError):
            self.read()
        self.read(detail=True)
        self.server.settings.get.return_value['duplicates']['preview_mode'] = 'images'
        self.g['size'] = p.SOURCE_LIMIT + 1
        with self.assertRaisesRegex(UserError, '点开'):
            self.read()
        with self.assertRaisesRegex(UserError, '上限'):
            self.read(detail=True)
        for ext in ('svg', 'exe', 'db', 'mp4', 'jpg', 'bmp', 'pdf', 'gif', 'webp'):
            self.pair(ext, b'<html><script>bad()</script></html>')
            with self.assertRaises(UserError):
                self.read(detail=True)
        self.assertEqual(self.codec.call_count, 1)

    def test_text_requires_explicit_action_and_limits_unicode_and_binary(self):
        for encoding in ('utf-8-sig', 'utf-16', 'gb18030'):
            self.pair('html', ('<em>标题</em>\n' + '例' * 80000).encode(encoding))
            with self.assertRaises(UserError):
                self.read()
            result = self.read(detail=True)
            self.assertTrue(result['truncated'])
            self.assertTrue(result['text'].startswith('<em>标题</em>'))
            self.assertEqual(len(result['text']), 3000)
        self.pair('txt', b'zero\0bytes')
        with self.assertRaises(UserError):
            self.read(detail=True)
        self.pair('json', '安全\u202e.txt'.encode())
        self.assertEqual(self.read(detail=True)['text'], '安全.txt')

    def test_zip_directory_listing_does_not_open_extract_or_decompress_members(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for i in range(15):
                archive.writestr(f'../<sample>{i}.txt', b'1234' * 10000)
        self.pair('zip', content.getvalue())
        with self.assertRaises(UserError):
            self.read()
        with patch.object(zipfile.ZipFile, 'open', side_effect=AssertionError):
            view = self.read(detail=True)
        self.assertEqual(view['count'], 15)
        self.assertEqual(len(view['entries']), 12)
        self.assertEqual(view['entries'][0], {'name': '../<sample>0.txt', 'size': 40000})
        self.assertEqual(len(list(self.root.iterdir())), 2)
        data = bytearray(content.getvalue())
        struct.pack_into('<HH', data, len(data) - 14, 65535, 65535)
        with self.assertRaises(UserError):
            p._archive(bytes(data))

    @unittest.skipUnless(os.name == 'nt', 'Windows WIC')
    def test_wic_reusable_buffer_clears_bytes_then_releases_on_exit(self):
        self.pair('png', sandbox._sample_screen(9 * p.MB))
        self.server.preview_cache = cache = p.PreviewCache()
        p.preview(self.server, **self.args)
        saved = p._SCRATCH
        self.assertGreaterEqual(len(saved), 9 * p.MB)
        self.assertLessEqual(len(saved), p.SCRATCH_LIMIT)
        self.assertFalse(any(saved[i] for i in (*range(16), *range(9 * p.MB - 24, 9 * p.MB))))
        p.preview(self.server, **self.args, detail=True)
        self.assertIs(saved, p._SCRATCH)
        cache.clear()
        self.assertIsNone(p._SCRATCH)

    @unittest.skipUnless(os.name == 'nt', 'Windows WIC')
    def test_real_windows_raster_size_metadata_and_decoder_failure(self):
        self.pair()
        for detail, width in ((False, 192), (True, 250)):
            view = p.preview(self.server, **self.args, detail=detail)
            self.assertEqual((view['width'], view['height']), (250, 150))
            self.assertTrue(view['data'].startswith('data:image/png;base64,'))
            decoded = base64.b64decode(view['data'].split(',')[1], validate=True)
            self.assertEqual(struct.unpack('>I', decoded[16:20])[0], width)
            self.assertNotIn(b'tEXt', decoded)
            self.assertFalse(any(p._SCRATCH[i] for i in range(32)))
        before = p._SCRATCH
        self.pair(data=png()[:24])
        with self.assertRaisesRegex(UserError, '无法生成'):
            p.preview(self.server, **self.args)
        self.assertIs(before, p._SCRATCH)
        self.assertFalse(any(p._SCRATCH[i] for i in range(32)))
