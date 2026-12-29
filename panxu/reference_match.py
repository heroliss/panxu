"""Local evidence only. Keep source paths and bounded match summaries, never source text."""
from __future__ import annotations

import hashlib
import os
import re
from collections import defaultdict

from . import fsops, paths

UNITY_TYPES = {'.unity', '.prefab', '.asset', '.mat', '.controller', '.anim', '.playable',
               '.overridecontroller', '.spriteatlas', '.mask', '.rendertexture', '.cubemap'}
# Capture Unity's own ID only at the top level of a .meta file. A reference
# inside an importer's nested settings does not identify the adjacent asset.
_OWNER = re.compile(r'^(?:\ufeff)?guid:[ \t]*([a-f0-9]{32})[ \t]*\r?$', re.M)
_LINK = re.compile(r'(?<![\w])guid:[ \t]*([a-f0-9]{32})(?![a-f0-9])')
MAX_LINKS = 100_000
MAX_FILE_LINKS = 16_384
MAX_MATCHES = 5


def _token(value):
    if value == '0' * 32:
        return None
    return hashlib.blake2b(bytes.fromhex(value), digest_size=16, person=b'PanXu-Unity-v1').hexdigest()


def _path_fragment(text, fragment, final):
    """Only label a relative path with real boundaries, never a longer basename or path."""
    start = 0
    while (pos := text.find(fragment, start)) != -1:
        end = pos + len(fragment)
        if (not pos or text[pos - 1] in "\"'\x60([{:=> \r\n\t") and (
                (end == len(text) and final) or end < len(text) and text[end] in "\"'\x60)]},;#?< \r\n\t"):
            return True
        start = end
    return False


class Patterns:
    """Share comparisons across a nested walk, but report each copy's own path separately."""
    def __init__(self, root, files):
        self.targets = defaultdict(dict)
        self.suffixes = defaultdict(list)
        self.max_length = 0
        self.query = None
        for f in files:
            path = f['path']
            name = os.path.basename(path).lower()
            target = paths.key(path)
            relative = os.path.relpath(path, root).replace('\\', '/').lower()
            self.add(name, target, relative)

    def add(self, name, target, relative):
        if name not in self.targets:
            self.suffixes[os.path.splitext(name)[1]].append(name)
        self.targets[name][target] = relative
        self.max_length = max(self.max_length, len(relative), len(name))
        self.query = None

    def include(self, ancestor):
        for name, copies in ancestor.targets.items():
            for target, relative in copies.items():
                self.add(name, target, relative)

    def query_id(self):
        # Only negative matches are reused, so a change in any queried name
        # invalidates the entry. Paths and Unity IDs never enter the index.
        if self.query is None:
            raw = '\0'.join(sorted(self.targets)).encode('utf-8', 'surrogatepass')
            self.query = hashlib.blake2b(raw, digest_size=20, person=b'PanXu-query-v1').digest()
        return self.query


class SourceMatches:
    """One source, even across overlapping chunks. Commit only after the final stat."""
    def __init__(self, path):
        self.ext = os.path.splitext(path)[1].lower()
        self.names = set()
        self.exact = set()
        self.owner = None
        self.links = set()
        self.limited = False

    def feed(self, patterns, text, cancel, *, first=True, final=True):
        fsops.check_cancel(cancel)
        text = text.lower()
        if self.ext == '.meta' and first:
            match = _OWNER.search(text[:4096])
            if match:
                self.owner = _token(match[1])
        elif self.ext in UNITY_TYPES and 'guid:' in text:
            for i, m in enumerate(_LINK.finditer(text)):
                if not i % 256:
                    fsops.check_cancel(cancel)
                if len(self.links) >= MAX_FILE_LINKS:
                    self.limited = True
                    break
                if not final and m.end() == len(text):
                    continue
                if token := _token(m[1]):
                    self.links.add(token)
        normalized = None
        for suffix, names in patterns.suffixes.items():
            if suffix and suffix not in text:
                continue
            for i, name in enumerate(names):
                if not i % 128:
                    fsops.check_cancel(cancel)
                if name not in text:
                    continue
                self.names.add(name)
                for target, fragment in patterns.targets[name].items():
                    if '/' not in fragment or target in self.exact:
                        continue
                    if normalized is None:
                        normalized = text.replace('\\\\', '/').replace('\\', '/')
                    if _path_fragment(normalized, fragment, final) or _path_fragment(normalized, './' + fragment, final):
                        self.exact.add(target)
        fsops.check_cancel(cancel)

    @property
    def negative(self):
        return not (self.names or self.owner or self.links or self.limited)


class UnityLinks:
    """Join only previously permitted sources. No separate probes for sibling .meta files."""
    def __init__(self):
        self.by_id = defaultdict(list)
        self.used = 0

    def record(self, loc, path, match):
        if match.owner:
            asset = path[:-5]
            if paths.key(asset) in loc.patterns.targets.get(os.path.basename(asset).lower(), {}):
                loc.assets[paths.key(asset)] = match.owner
        if match.limited:
            loc.issues.add('unity_limit')
        if match.links:
            names = frozenset(match.names)
            for token in match.links:
                if self.used >= MAX_LINKS:
                    loc.issues.add('unity_limit')
                    break
                self.by_id[token].append((loc, path, names))
                self.used += 1

    def additional(self, token, scope, name, mine):
        """A file mentioning both a name and an ID is still one source."""
        count, examples = 0, []
        for location, path, names in self.by_id.get(token, ()):
            if location not in scope or paths.key(path) == mine:
                continue
            count += int(name not in names)
            if len(examples) < MAX_MATCHES:
                examples.append(path)
        return count, examples


def summarize(hits):
    seen, found, kinds = set(), [], []
    for kind, files in hits:
        for file in files:
            if file in seen:
                continue
            seen.add(file)
            found.append(file)
            kinds.append(kind)
            if len(found) == MAX_MATCHES:
                return found, kinds
    return found, kinds


def merge_examples(*reports):
    by_kind = defaultdict(list)
    for report in reports:
        kinds = report.get('kinds', ())
        for i, file in enumerate(report.get('found', ())):
            by_kind[kinds[i] if i < len(kinds) else 'name'].append(file)
    return summarize((kind, by_kind[kind]) for kind in ('unity', 'path', 'name'))
