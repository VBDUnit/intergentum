# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Line addresses refer to one exact revision. Speakers are declarations, never predictions."""
import hashlib
import re
from collections import Counter
from dataclasses import dataclass

LIMIT = 256 * 1024
PAGE = 9000
SPECIAL = frozenset(('unknown', 'conflict', 'hidden', 'group', 'quote', 'thought', 'letter', 'narration'))
OPEN = frozenset(('unknown', 'conflict', 'missing'))
NAME = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,31}')
ADDRESS = re.compile(r'L([1-9][0-9]{0,5})([a-z]?)')
DASH = re.compile(r'^\s*[—–-]\s+')
CUT = re.compile(r'(?<!\s)\s+[—–]\s+')
QUOTES = {'“': '”', '«': '»', '‘': '’', '"': '"'}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def field(value, name, limit=320):
    require(isinstance(value, str) and 0 < len(value) <= limit and value.strip(), f'Expected {name} (1–{limit} characters).')
    return value


def mapping(value, keys, label):
    require(isinstance(value, dict) and value.keys() <= keys, f'Expected {label} with fields {sorted(keys)}.')
    return value


def _dash_parts(line, start):
    # A likely reporting clause starts after punctuation and a spaced dash.
    # Preserve ordinary dashes ("Он — мой брат") and give the author the final say.
    parts = []
    reporting = False
    for hit in CUT.finditer(line, start):
        end = hit.start()
        if reporting:
            start = hit.end()
            reporting = False
        elif line[end - 1] in ',.!?…»”' and hit.end() < len(line) and line[hit.end()].islower():
            parts.append([start, end])
            reporting = True
    if not reporting and start < len(line):
        parts.append([start, len(line)])
    return parts


def _quoted_parts(line):
    parts = []
    cursor = 0
    while cursor < len(line):
        opener = line[cursor]
        if opener not in QUOTES:
            cursor += 1
            continue
        start = cursor + 1
        end = line.find(QUOTES[opener], start)
        if end == -1:
            # English paragraphs may repeat the opening quote.
            if not line[:cursor].strip() and start < len(line):
                parts.append([start, len(line)])
            break
        if end > start:
            parts.append([start, end])
        cursor = end + 1
    return parts


def proposed(line):
    hit = DASH.match(line)
    return _dash_parts(line, hit.end()) if hit else _quoted_parts(line)


def number(key, lines, *, split=True):
    match = ADDRESS.fullmatch(field(key, 'line ID', 9))
    require(match and (split or not match[2]) and int(match[1]) <= len(lines), f'No such line: {key}.')
    return int(match[1])


class Page:
    """The brief is an existing, public-to-writers instruction file, never a private portrait."""

    def __init__(self, source, brief):
        self.lines = str(source, 'utf-8-sig').splitlines()
        heading, _, body = str(brief, 'utf-8-sig').partition('\n')
        items = heading.split()
        require(len(items) >= 3 and items[0] == '@voices' and body.strip(),
                'Begin the brief with @voices book.01 ru N L then give the actual brief on later lines.')
        self.unit, self.language = items[1:3]
        require(re.fullmatch(r'[A-Za-z][\w-]{0,39}\.[0-9]{1,5}', self.unit, re.ASCII) and self.language in ('ru', 'en'),
                'Expected a book.unit ID and ru or en.')
        self.cast = items[3:]
        require(len(self.cast) <= 128 and len(set(self.cast)) == len(self.cast) and
                all(NAME.fullmatch(k) and k not in SPECIAL | {'missing'} and
                    k.lower() not in ('true', 'false', 'null') for k in self.cast),
                'Use distinct speaker IDs such as N, L, K3. Reserve special voice labels.')
        require(any(s.strip() for s in self.lines) and b'\x00' not in source + brief, 'Expected nonempty UTF-8 text.')
        require(all(not s.lstrip().startswith('@voices') for s in self.lines), 'Remove the private header from the manuscript.')
        require(not any('⟦' in line and '⟧' in line and re.match(r'^L[0-9]+ ', line) for line in self.lines),
                'A numbered speech preview leaked into the source. Restore the clean manuscript.')
        require(len(self.lines) <= 12000, 'Over 12000 lines. Split this unit.')
        self.text_id, self.brief_id = digest(source), digest(brief)
        self.revision = 'r' + digest((self.text_id + self.brief_id).encode('ascii'))[:16]
        self.parts = {f'L{i}': p for i, line in enumerate(self.lines, 1) if (p := proposed(line))}

    def window(self, start):
        first = number(start, self.lines, split=False)
        out = [f'{self.unit} {self.revision} | {len(self.lines)} lines | {len(self.parts)} candidate lines',
               'L = physical line. ⟦ ⟧ are proposed spans in this view only. Check names and boundaries.']
        used = 0
        for n in range(first, len(self.lines) + 1):
            key = f'L{n}'
            line = self.lines[n-1]
            parts = self.parts.get(key, [])
            pos = 0
            pieces = []
            for a, b in parts:
                pieces.extend((line[pos:a], '⟦', line[a:b], '⟧'))
                pos = b
            marked = ''.join(pieces) + line[pos:]
            if len(marked) > PAGE:
                raise ValueError(f'{key} exceeds one window. Split the draft or use manual reading.')
            if used and used + len(marked) + 10 > PAGE:
                out.append(f'Continue with start={key} on {self.revision}.')
                break
            out.append(f'{key} {marked}')
            used += len(marked) + 10
        else:
            out.append(f'End {self.revision}.')
        return '\n'.join(out)


def _locate(line, anchors, key):
    # Literal, unique edges, never guessed character offsets or fuzzy repair.
    require(isinstance(anchors, list) and 1 <= len(anchors) <= 24, f'{key}: expected pairs of boundary cues.')
    spans = []
    for pair in anchors:
        require(isinstance(pair, list) and len(pair) == 2, f'{key}: use [first cue, last cue].')
        left, right = (field(x, 'literal cue', 96) for x in pair)
        a, b = line.find(left), line.find(right)
        require(a >= 0 and b >= a and a == line.rfind(left) and b == line.rfind(right)
                and b + len(right) >= a + len(left), f'{key}: use longer, unique cues in source order.')
        require(not spans or spans[-1][1] <= a, f'{key}: overlapping speech.')
        spans.append([a, b + len(right)])
    return spans


def boundaries(page, cuts):
    require(isinstance(cuts, dict) and len(cuts) <= 1024, 'Expected a cuts mapping.')
    parts = page.parts.copy()
    occupied = {}
    for key, anchors in cuts.items():
        n = number(key, page.lines)
        base = f'L{n}'
        if key != base:
            require(base not in cuts, f'{base}: use either a single cut or lettered subturns.')
            parts.pop(base, None)
        spans = _locate(page.lines[n-1], anchors, key)
        occupied.setdefault(n, []).append((spans[0][0], spans[-1][1]))
        parts[key] = spans
    for n, items in occupied.items():
        end = 0
        for a, b in sorted(items):
            require(a >= end, f'L{n}: overlapping subturns.')
            end = b
    return parts


@dataclass(frozen=True)
class Turn:
    unit: str
    scene: str
    context: str
    who: str
    to: str
    keys: tuple
    speech: str

    @property
    def address(self):
        return f'{self.unit}/{self.scene}/{self.keys[0]}'


def _roles(label, cast):
    who, _, target = field(label, 'speaker or speaker>listener', 70).partition('>')
    require(who in cast or who in SPECIAL or (who.startswith('hidden.') and who[7:] in cast),
            f'Unknown speaker {who}. Check the brief roster.')
    require('>' not in label or target in cast, f'Unknown listener {target}.')
    return who, target


def _assignments(page, parts, scenes):
    require(isinstance(scenes, list) and len(scenes) <= 512, 'Expected a scenes list.')
    labels = {}
    seen = set()
    for scene in scenes:
        mapping(scene, {'id', 'context', 'voices'}, 'scene')
        name = field(scene.get('id'), 'scene ID', 48)
        context = field(scene.get('context', 'unspecified'), 'comparison context', 64)
        require(name not in seen, f'Duplicate scene {name}.')
        seen.add(name)
        voices = scene.get('voices')
        require(isinstance(voices, dict) and voices, f'{name}: expected voices by speaker.')
        for label, keys in voices.items():
            who, target = _roles(label, page.cast)
            require(isinstance(keys, list) and keys, f'{name}: use a list of line IDs per voice.')
            for key in keys:
                require(isinstance(key, str) and key in parts, 'No such speech address. Check the ID or add cuts: '
                        + (key[:24] if isinstance(key, str) else 'expected L followed by digits.'))
                require(key not in labels, f'{key}: conflicting declarations.')
                labels[key] = (name, context, who, target)
    return labels


def turns(page, record):
    mapping(record, {'at', 'choice', 'exit', 'next', 'scenes', 'cuts', 'joins', 'gaps'}, 'record')
    for key in ('choice', 'exit', 'next'):
        field(record.get(key), key)
    anchor = number(record.get('at'), page.lines, split=False)
    require(page.lines[anchor-1].strip(), 'Point at the line that carries the choice, not a blank line.')
    parts = boundaries(page, record.get('cuts', {}))
    labels = _assignments(page, parts, record.get('scenes'))
    order = sorted(parts, key=lambda key: (number(key, page.lines), parts[key][0][0]))
    missing = [k for k in order if k not in labels]
    if 'gaps' in record:
        field(record['gaps'], 'gaps')
    require(not missing or 'gaps' in record, f'Unmapped: {missing[:12]} ({len(missing)} total). Declare or explain gaps.')
    joins = record.get('joins', [])
    require(isinstance(joins, list), 'Expected joins as lists of consecutive addresses.')
    groups = {}
    index = {k: i for i, k in enumerate(order)}
    used = set()
    for group in joins:
        require(isinstance(group, list) and len(group) > 1, 'Join at least two addresses.')
        for offset, key in enumerate(group):
            require(isinstance(key, str) and key in labels and key not in used and
                    index[key] == index[group[0]] + offset and labels[key] == labels[group[0]],
                    'Join consecutive, equally attributed fragments within one scene only once.')
            used.add(key)
        groups[group[0]] = group
    result = []
    for key in order:
        if key in used and key not in groups:
            continue
        ids = tuple(groups.get(key, [key]))
        pieces = [page.lines[number(k, page.lines)-1][a:b] for k in ids for a, b in parts[k]]
        result.append(Turn(page.unit, *labels.get(key, ('?', '?', 'missing', '')), ids, ' '.join(pieces)))
    return parts, result


def coverage(items):
    counts = Counter('personal' if t.who not in SPECIAL | {'missing'} and not t.who.startswith('hidden.')
                     else t.who.split('.')[0] for t in items)
    return dict(addresses=sum(len(t.keys) for t in items), turns=len(items), by_kind=dict(counts),
                unresolved=sum(counts[k] for k in OPEN),
                examples=[t.address for t in items if t.who in OPEN][:6])
