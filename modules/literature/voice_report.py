# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Descriptive evidence from declared speech. No inference of mood or quality."""
import re
from collections import Counter, defaultdict
from statistics import median

WORD = re.compile(r"\b\w+(?:[-’']\w+)*\b")
SENTENCE = re.compile(r'[.!?…]+[»”"]*(?:\s+|$)')


def _lengths(values):
    if not values:
        return None
    values.sort()
    return dict(median=median(values), p90=values[(len(values)*9-1)//10], longest=values[-1])


def _examples(items):
    return [items[i].address for i in sorted({0, len(items)//2, len(items)-1})]


def profile(items, run=0):
    lengths = []
    sentences = []
    starts = Counter()
    for turn in items:
        words = WORD.findall(turn.speech)
        lengths.append(len(words))
        if words:
            starts[words[0].casefold()[:36]] += 1
        for part in SENTENCE.split(turn.speech):
            if count := len(WORD.findall(part)):
                sentences.append(count)
    summary = dict(turns=len(items), words=sum(lengths),
                   scenes=len({(t.unit, t.scene) for t in items}),
                   listeners=len({t.to for t in items if t.to}),
                   turn_words=_lengths(lengths), sentence_words_approx=_lengths(sentences),
                   with_question=sum('?' in t.speech for t in items),
                   with_exclamation=sum('!' in t.speech for t in items),
                   with_ellipsis=sum('…' in t.speech or '...' in t.speech for t in items),
                   repeat_starts=[[word, count] for word, count in starts.most_common(3) if count > 1],
                   examples=_examples(items))
    if run:
        summary['longest_consecutive_turns'] = run
    return summary


def _groups(items, roster):
    speakers = defaultdict(list)
    runs = Counter()
    last, run = None, 0
    for turn in items:
        if turn.who not in roster:
            last = None
            continue
        key = (turn.unit, turn.scene, turn.who)
        run = run + 1 if key == last else 1
        last = key
        runs[turn.who] = max(run, runs[turn.who])
        speakers[turn.who].append(turn)
    return speakers, runs


def describe(items, roster, focus):
    speakers, runs = _groups(items, roster)
    # Never choose the first eight speaking parts by position. The whole roster contributes
    # to the check. Limit the feed, then let the lead retrieve a minor character by stable ID.
    names = sorted(speakers, key=lambda name: -len(speakers[name]))
    results = {name: profile(speakers[name], runs[name]) for name in names}
    shown = [focus] if focus else names[:8]
    result = dict(declared_speakers=len(results), profiles={
        name: results.get(name, {'turns': 0}) for name in shown})
    if focus:
        groups = defaultdict(list)
        for t in speakers.get(focus, ()):
            groups[t.context, t.to].append(t)
        result['by_context'] = [dict(context=c, listener=target or None, **profile(rows))
                                for (c, target), rows in sorted(groups.items(), key=lambda pair: -len(pair[1]))[:8]]
        result['contexts_omitted'] = max(0, len(groups)-8)
    else:
        result['more_speakers'] = names[8:40]
        result['additional_count'] = max(0, len(speakers)-40)
    result['question'] = ('Use focus for one ID. Compare like situations, contrast listeners, then reread the cited '
                          'pages against the intended voice. Small samples and different situations may tell little.')
    return result
