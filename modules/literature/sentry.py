# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Bounded style hints for staged UTF-8 manuscript attachments."""
import re
from collections import Counter, defaultdict
from itertools import zip_longest
from statistics import median

from kernel.entities.chunks import BinaryChunk
from modules.literature.sentry_patterns import DEFAULT_GROUPS, GROUPS, SHORT_CONTRAST

LIMIT = 256 * 1024
PATTERNS = [(group, pattern, label) for group in DEFAULT_GROUPS for pattern, label in GROUPS[group]]

# Keep a split contrast short enough to return the complete original lines as a sample.
_PAIR_LINE_LIMIT = 96


def _split_contrasts(lines, index):
    first = lines[index]
    if len(first) > _PAIR_LINE_LIMIT or not first.rstrip().endswith('.'):
        return
    other = index + 1
    if other < len(lines) and not lines[other].strip():
        if len(lines[other]) > _PAIR_LINE_LIMIT:
            return
        other += 1
    if other >= len(lines) or len(lines[other]) > _PAIR_LINE_LIMIT:
        return
    # Keep headings, scene separators and new speakers out of the second half.
    if not lines[other].lstrip()[:1].isalpha():
        return
    pair = first + '\n' + lines[other]
    for pattern, label in SHORT_CONTRAST:
        for match in pattern.finditer(pair):
            if match.start() < len(first) < match.end():
                yield label, '\n'.join(lines[index:other + 1])


def report(text, language):
    lines = text.splitlines()
    counts = Counter()
    examples = defaultdict(list)
    lengths = []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        normalized = line.replace('ё', 'е').replace('Ё', 'Е')
        for group, pattern, label in PATTERNS:
            for match in pattern.finditer(normalized):
                counts[group] += 1
                if len(examples[label]) < 3:
                    excerpt = line[max(0, match.start()-36):match.end()+36]
                    examples[label].append([number, label, excerpt])
        for label, excerpt in _split_contrasts(lines, number - 1):
            counts['contrast'] += 1
            if len(examples[label]) < 3:
                examples[label].append([number, label, excerpt])
        for sentence in re.split(r'[.!?…]+[»”"]*(?:\s+|$)', line):
            count = len(re.findall(r"\b\w+(?:[-’']\w+)*\b", sentence))
            if count:
                lengths.append(count)
    sample = []
    for row in zip_longest(*examples.values()):
        sample.extend(item for item in row if item)
    return dict(language=language, lines=len(lines), groups=dict(counts),
                matched=sum(counts.values()), examples=sample[:12],
                median_words_approx=median(lengths) if lengths else None,
                max_words_approx=max(lengths, default=0))


async def scan_style(ctx, manuscript, language):
    if language not in ('ru', 'en'):
        return 'Supported manuscript languages: ru, en.'
    if len(manuscript or ()) != 1 or not isinstance(manuscript[0], BinaryChunk):
        return 'Supply one UTF-8 text attachment from read_binary_file.'
    chunk = manuscript[0]
    if chunk.size > LIMIT:
        return 'Chapter exceeds 256 KiB. Supply a smaller excerpt.'
    try:
        body = await chunk.read_all_async(limit=LIMIT)
        text = str(body, 'utf-8-sig')
    except UnicodeDecodeError:
        return 'Expected UTF-8 plain text or Markdown.'
    if '\x00' in text:
        return 'Expected plain text or Markdown.'
    return ctx.kernel_dump_yaml_non_atomic(report(text, language))
