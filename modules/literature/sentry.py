# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Bounded style hints for staged UTF-8 manuscript attachments."""
import json
import re
from collections import Counter, defaultdict
from itertools import zip_longest
from statistics import median

from kernel.entities.chunks import BinaryChunk
from kernel.tools import ToolArgument
from modules.literature.sentry_patterns import DEFAULT_GROUPS, GROUPS

LIMIT = 256 * 1024
PATTERNS = [(group, re.compile(pattern, re.I | (extra[0] if extra else 0)), label)
            for group in DEFAULT_GROUPS for pattern, label, *extra in GROUPS[group]]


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
                    examples[label].append((number, label, excerpt))
        for sentence in re.split(r'[.!?…]+[»”"]*(?:\s+|$)', line):
            count = len(re.findall(r"\b\w+(?:[-’']\w+)*\b", sentence))
            if count:
                lengths.append(count)
    sample = []
    for row in zip_longest(*examples.values()):
        sample.extend(item for item in row if item)
    return json.dumps(dict(language=language, lines=len(lines), groups=counts,
                           matched=sum(counts.values()), examples=sample[:12],
                           median_words_approx=median(lengths) if lengths else None,
                           max_words_approx=max(lengths, default=0)), ensure_ascii=False)


async def scan_style(manuscript, language):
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
    return report(text, language)


def register(ctx):
    ctx.kernel_register_tool_atomic(
        name='fiction_scan_style', body=scan_style, group='literature', external=True,
        required=False, default_timeout=60,
        meta=(('auto_import_mark', ('filesystem',)),),
        description={'ru': 'Find candidate style patterns in Russian or English prose.', 'en': 'Find candidate style patterns in Russian or English prose.'},
        arguments=(ToolArgument('manuscript', 'chunks', {'ru': 'One UTF-8 attachment', 'en': 'One UTF-8 attachment'}),
                   ToolArgument('language', 'text', {'ru': 'Language: ru or en', 'en': 'Language: ru or en'})))
