"""Local temporary fixtures only. No personal files or network operations."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from panxu import references
from panxu.references import ReferenceScan, combine_large_evidence


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.project = self.root / 'Project'
        self.project.mkdir()

    def source(self, name, data):
        path = self.project / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def target(self, name='Assets/Art/coin.png'):
        return {'path': str(self.project / name), 'place_root': str(self.project), 'place': 'project'}

    def test_preview_is_throttled_bounded_and_omits_self_and_source_content(self):
        preview = references.ReferencePreview()
        preview.add('one.py')
        self.assertEqual(preview.snapshot(3), ('one.py',))
        for name in ('one.py', 'two\u202e.py', 'three.py', 'four.py'):
            preview.add(name)
        self.assertEqual(preview.snapshot(3.5), ('one.py',))
        self.assertEqual(preview.snapshot(5), ('one.py', 'two.py', 'three.py'))
        asset = self.target('icon.js')
        self.source('icon.js', 'icon.js')
        self.source('unrelated.txt', 'sample')
        self.source('build/me.py', 'icon.js')
        self.source('src/read.py', 'icon.js and PRIVATE_CONTENT')
        self.source('src/settings.txt', 'icon.js')
        self.source('src/secrets.yml', 'icon.js')
        updates = []
        scan = ReferenceScan({'k': [asset]})
        with patch.object(references, 'REF_SLICE_SECONDS', 0):
            scan.advance(follow_up=True, progress=updates.append)
        names = scan.preview.snapshot(float('inf'))
        self.assertEqual(set(names), {'read.py', 'settings.txt'})
        self.assertTrue(any(r['mentions'] for r in updates))
        self.assertNotIn('PRIVATE_CONTENT', str(updates))
        self.assertEqual(scan.evidence('k', asset['path'])['count'], 2)

    def test_path_and_name_examples_stay_distinct_for_equal_basenames(self):
        left, right = self.target(), self.target('Other/coin.png')
        self.source('a.py', 'load("coin.png")')
        self.source('b.js', r'load("Assets\\Art\\coin.png")')
        self.source('c.js', 'load("notAssets/Art/coin.png.bak")')
        self.source('d.js', 'load("./Other/coin.png")')
        scan = ReferenceScan({'k': [left, right]})
        scan.advance()
        for target, strong in ((left, 'b.js'), (right, 'd.js')):
            result = scan.evidence('k', target['path'])
            self.assertEqual(result['count'], 4)
            self.assertEqual(result['found'][0], strong)
            self.assertEqual(result['kinds'], ['path', 'name', 'name', 'name'])

    def test_unity_matches_even_when_the_scene_is_read_first_and_never_doubles_a_source(self):
        asset = self.target()
        guid = '1234567890abcdef' * 2
        other = 'a' * 32
        self.source('A.unity', f'a: {{guid: {guid}, type: 3}}\nb: {{guid: {guid}}}')
        self.source('B.prefab', f'guid: {guid.upper()}\nCoin.png')
        self.source('C.asset', f'guid: {other}')
        self.source('Assets/Art/coin.png.meta', f'fileFormatVersion: 2\nguid: {guid}\n  guid: {other}')
        scan = ReferenceScan({'p': [asset]})
        while scan.pending:
            scan.advance(max_files=1, follow_up=True)
        row = scan.evidence('p', asset['path'])
        self.assertEqual(row['count'], 2)
        self.assertEqual(set(row['found']), {'A.unity', 'B.prefab'})
        self.assertEqual(row['kinds'], ['unity', 'unity'])
        self.assertNotIn(guid, str(row))
        scan = ReferenceScan({'p': [asset]})
        scan.advance(skip=lambda file: file.endswith('.meta'))
        row = scan.evidence('p', asset['path'])
        self.assertEqual(row['found'], ['B.prefab'])
        self.assertEqual(row['kinds'], ['name'])
        self.assertFalse(row['complete'])

    def test_unity_budget_never_silently_claims_completion(self):
        asset = self.target()
        self.source('A.unity', 'guid: ' + 'b' * 32)
        scan = ReferenceScan({'p': [asset]})
        with patch('panxu.reference_match.MAX_LINKS', 0):
            scan.advance()
        self.assertIn('unity_limit', scan.evidence('p', asset['path'])['issues'])

    def test_unity_links_are_not_shared_across_unrelated_roots(self):
        asset = self.target()
        guid = 'a' * 32
        self.source('Assets/Art/coin.png.meta', 'guid: ' + guid)
        second = self.root / 'Other'
        second.mkdir()
        (second / 'test.unity').write_text('guid: ' + guid)
        scan = ReferenceScan({'p': [asset], 'q': [{'path': str(second / 'coin.png'), 'place_root': str(second)}]})
        scan.advance(follow_up=True)
        self.assertEqual(scan.evidence('p', asset['path'])['count'], 0)

    def test_extended_scan_is_explicit_bounded_and_commits_matches_only_once(self):
        asset = self.target('Assets/白鹭.png')
        source = self.source('huge.json', (' ' * 508 + '"Assets/白鹭.png"  ' * 10 + ' ' * 500).encode())
        with patch.multiple(references, REF_BLOCK=513, REF_MAX_FILE=100, REF_LARGE_FILE=1024, REF_EXTENDED_FILE=2048):
            small = ReferenceScan({'k': [asset]})
            small.advance()
            base = small.evidence('k', asset['path'])
            self.assertEqual(base['issues'], ['oversized'])
            standard = ReferenceScan({'k': [asset]}, large_only=True)
            self.assertEqual(standard.advance(follow_up=True)['bytes'], 0)
            extended = ReferenceScan({'k': [asset]}, large_only=True, extended_size=True)
            self.assertEqual(extended.advance(follow_up=True, max_bytes=1024)['bytes'], 0)
            self.assertTrue(extended.pending)
            done = extended.advance(follow_up=True, max_bytes=2048)
            self.assertEqual(done['bytes'], source.stat().st_size)
            row = combine_large_evidence(base, extended.evidence('k', asset['path']), True, True)
            self.assertEqual((row['count'], row['kinds'], row['complete']), (1, ['path'], True))
            with self.assertRaises(ValueError):
                ReferenceScan({'k': [asset]}, extended_size=True)
            self.source('over.yml', b'x' * 2049)
            scan = ReferenceScan({'k': [asset]}, large_only=True, extended_size=True)
            self.assertEqual(scan.advance(follow_up=True)['searched'], 1)
            self.assertEqual(scan.evidence('k', asset['path'])['issues'], ['too_large'])

    def test_utf16_path_and_unity_id_split_across_blocks(self):
        asset = self.target()
        guid = 'c' * 32
        self.source('Assets/Art/coin.png.meta', 'guid: ' + guid)
        self.source('A.unity', (' ' * 236 + 'guid: ' + guid + ' ' * 300).encode('utf-16'))
        self.source('B.json', (' ' * 249 + '"Assets/Art/coin.png"').encode('utf-16'))
        with patch.multiple(references, REF_BLOCK=513, REF_MAX_FILE=128):
            small = ReferenceScan({'k': [asset]})
            small.advance()
            base = small.evidence('k', asset['path'])
            scan = ReferenceScan({'k': [dict(asset, unity_token=base['unity_token'])]}, large_only=True)
            scan.advance(follow_up=True)
            row = combine_large_evidence(base, scan.evidence('k', asset['path']), True)
            self.assertTrue(row['complete'])
            self.assertEqual(row['kinds'], ['unity', 'path'])
            self.assertEqual(row['found'], ['A.unity', 'B.json'])
            self.assertNotIn('unity_token', row)

    def test_chunk_cancellation_or_modification_cannot_publish_partial_matches(self):
        asset = self.target()
        txt = b'coin.png ' * 1024
        doc = self.source('A.json', txt)
        stop = threading.Event()
        read = references.SourceMatches.feed

        def pause(*args, **kwargs):
            read(*args, **kwargs)
            stop.set()

        scan = ReferenceScan({'k': [asset]}, large_only=True)
        with patch.multiple(references, REF_BLOCK=256, REF_MAX_FILE=128):
            with patch.object(references.SourceMatches, 'feed', pause):
                scan.advance(follow_up=True, cancel=stop)
            self.assertTrue(scan.paused)
            self.assertEqual(scan.evidence('k', asset['path'])['count'], 0)
            stop.clear()
            doc.write_bytes(b'changed')
            scan.advance(follow_up=True, cancel=stop)
            row = scan.evidence('k', asset['path'])
            self.assertEqual(row['issues'], ['changed'])
            self.assertEqual(row['count'], 0)

    def test_only_revision_verified_no_hit_sources_are_cached_and_name_set_is_exact(self):
        from panxu.duplicate_index import DuplicateIndex
        data = self.root / 'data'
        data.mkdir()
        index = DuplicateIndex(data)
        first = self.source('huge.txt', b'other.png' + b' ' * 65536)
        hit = self.source('hit.txt', b'coin.png' + b' ' * 65536)
        asset = self.target()

        def run(files, *, skip=None, volumes=None):
            memo = index.references([str(self.project)] if volumes is None else volumes)
            scan = ReferenceScan({'k': files}, memo=memo)
            stats = scan.advance(skip=skip)
            return stats, scan.evidence('k', asset['path'])

        cold, row = run([asset])
        self.assertEqual(cold['reused'], 0)
        self.assertEqual(index.info()['reference_entries'], 1)
        self.assertFalse(list(data.iterdir()))
        warm, again = run([asset])
        self.assertEqual(warm['reused'], 1)
        self.assertEqual(warm['saved_bytes'], first.stat().st_size)
        self.assertEqual(warm['bytes'], hit.stat().st_size)
        self.assertEqual(row, again)
        self.assertEqual(run([asset, self.target('other.png')])[0]['reused'], 0)
        self.assertEqual(run([asset], skip=lambda p: p == str(first))[0]['reused'], 0)
        self.assertEqual(run([asset], volumes=[str(data)])[0]['reused'], 0)
        with patch('panxu.winapi.file_revision', return_value=None):
            self.assertEqual(run([asset])[0]['reused'], 0)
        old = first.stat()
        first.write_bytes(b'coin.png ' + b' ' * 65536)
        os.utime(first, ns=(old.st_atime_ns, old.st_mtime_ns))
        changed, evidence = run([asset])
        self.assertEqual(changed['reused'], 0)
        self.assertEqual(evidence['count'], 2)
        index.clear()
        self.assertEqual(index.info()['entries'], 0)

    def test_opt_in_miss_entries_survive_restart_without_source_text_or_paths_and_clear_atomically(self):
        from panxu.duplicate_index import DuplicateIndex
        data = self.root / 'data'
        data.mkdir()
        sample = self.target()
        doc = self.source('proprietary.txt', b'private data ' * 8192)
        time = [10000]

        def fresh():
            return DuplicateIndex(data, True, protect=lambda s: (s, 'dpapi'), unprotect=lambda s, _: s,
                                  clock=lambda: time[0])

        def run(db):
            scan = ReferenceScan({'k': [sample]}, memo=db.references([str(self.project)]))
            return scan.advance()

        db = fresh()
        self.assertEqual(run(db)['reused'], 0)
        payload = Path(db.path).read_bytes()
        for hidden in (b'private data', b'coin.png', doc.name.encode(), str(self.project).encode()):
            self.assertNotIn(hidden, payload)
        same = fresh()
        self.assertEqual(run(same)['reused'], 1)
        self.assertEqual(same.info()['reference_entries'], 1)
        self.assertFalse(same.rows)
        time[0] += 14 * 86400
        self.assertEqual(run(fresh())['reused'], 0)
        old = same.references([str(self.project)])
        same.clear()
        old.accept((b'k' * 20, 1, False), 1)
        old.save(finish=True)
        self.assertFalse(list(data.iterdir()))
        self.assertEqual(run(same)['reused'], 0)
        same.configure(False)
        self.assertFalse(list(data.iterdir()))

    def test_reference_cache_never_hides_a_link_or_a_mid_read_revision_change(self):
        from panxu.duplicate_index import DuplicateIndex
        sample = self.target()
        self.source('sample.js', b' ' * 65536)
        index = DuplicateIndex(self.root)
        def run():
            scan = ReferenceScan({'k': [sample]}, memo=index.references([str(self.project)]))
            return scan.advance(), scan.evidence('k', sample['path'])
        self.assertEqual(run()[0]['reused'], 0)
        with patch('panxu.winapi.file_revision', side_effect=[1, 2]):
            stats, row = run()
        self.assertFalse(row['complete'])
        self.assertEqual(row['issues'], ['changed'])
        self.assertEqual(stats['reused'], 0)
        with patch('panxu.references.fsops.has_reparse_ancestor', return_value=True):
            stats, row = run()
        self.assertEqual(row['issues'], ['link'])
        self.assertEqual(stats['reused'], 0)
