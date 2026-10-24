# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The "fuzzy" level: Levenshtein similarity with a threshold and a margin.

Similarity = 1 - distance / length of the longer text, computed on normalized text
(the "unicode" level normalization: edges stripped, inner spaces collapsed, typography
folded). A match is accepted only when the best candidate reaches the threshold AND every
other non-overlapping candidate is worse by at least the margin.

Cost control: a trigram filter gives a lower bound on the distance of every window before
any distance is computed (one edit destroys at most GRAMS_PER_EDIT = 4 trigrams: a swap of two
neighbours touches four); windows are then
evaluated best-first with a budget, and the search stops as soon as no unevaluated window
could still change the decision. Distances use the bit-parallel algorithm of Myers (1999)
on Python integers.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, field

from ._text import fold_table, norm_with_map

_WS_RUN = re.compile(r"\s+")


# --- edit distance ------------------------------------------------------------------------


def _peq(p: str) -> dict[str, int]:
    peq: dict[str, int] = {}
    bit = 1
    for ch in p:
        peq[ch] = peq.get(ch, 0) | bit
        bit <<= 1
    return peq


def lev(a: str, b: str, limit: int | None = None) -> int:
    """Optimal-string-alignment distance: insert, delete, substitute, swap two neighbours.

    A swapped pair ("retrun", "teh") is one typo, so it costs one edit. Bit-parallel
    (Myers 1999 with the transposition term of Hyyroe 2003). With ``limit``, any result
    above it may be reported as ``limit + 1`` (cheap cut-off).
    """
    if a == b:
        return 0
    if limit is not None and abs(len(a) - len(b)) > limit:
        return limit + 1
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)
    return _scores(b, a, anchored=True)[-1]


def _scores(p: str, t: str, anchored: bool) -> list[int]:
    """Row m of the OSA distance table after each char of ``t``.

    anchored=False: approximate search (the match may start anywhere in ``t``);
    anchored=True: distance of ``p`` to the prefix ``t[:k+1]``.
    """
    m = len(p)
    if m == 0:
        return [0 if not anchored else k + 1 for k in range(len(t))]
    peq = _peq(p)
    mask = (1 << m) - 1
    high = 1 << (m - 1)
    pv, mv, score = mask, 0, m
    carry = 1 if anchored else 0
    d0 = 0
    pm_prev = 0
    out = []
    for ch in t:
        pm = peq.get(ch, 0)
        tr = (((~d0) & pm) << 1) & pm_prev
        d0 = ((((pm & pv) + pv) ^ pv) | pm | mv | tr) & mask
        ph = mv | (~(d0 | pv) & mask)
        mh = d0 & pv
        if ph & high:
            score += 1
        elif mh & high:
            score -= 1
        ph = ((ph << 1) | carry) & mask
        mh = (mh << 1) & mask
        pv = mh | (~(d0 | ph) & mask)
        mv = ph & d0
        pm_prev = pm
        out.append(score)
    return out


def approx_occurrences(p: str, t: str, maxd: int, limit: int = 200, starts: bool = True
                       ) -> list[tuple[int | None, int, int]]:
    """Approximate occurrences of ``p`` in ``t`` with at most ``maxd`` edits: (start, end, d).

    Every local minimum of the distance profile is an occurrence, so two placements a line
    apart in repetitive text both come back (they are rivals, not one match). Exact
    duplicates are merged; at most ``limit`` occurrences, best first.
    """
    if not p or not t:
        return []
    sc = _scores(p, t, anchored=False)
    n = len(sc)
    ends = []
    for k in range(n):
        v = sc[k]
        if v > maxd:
            continue
        if k > 0 and sc[k - 1] <= v:
            continue  # not the first position of a descent's bottom
        j = k
        while j + 1 < n and sc[j + 1] == v:
            j += 1
        if j + 1 < n and sc[j + 1] < v:
            continue  # still descending after a plateau
        ends.append(k)
    ends.sort(key=lambda e: (sc[e], e))
    if p.count("\n") >= 2:
        # a pattern of several lines: endings on one line of ``t`` are one place; keep the best
        nls = [k for k, ch in enumerate(t) if ch == "\n"]
        kept, lines_seen = [], set()
        for e in ends:
            ln = bisect_right(nls, e)
            if ln not in lines_seen:
                lines_seen.add(ln)
                kept.append(e)
        ends = kept
    if not starts:
        return [(None, e + 1, sc[e]) for e in ends[:limit]]  # best first; the caller finds starts
    out: list[tuple[int, int, int]] = []
    seen = set()
    rp = p[::-1]
    for e in ends[:limit]:
        d = sc[e]
        end = e + 1
        lo = max(0, end - (len(p) + d))
        pre = _scores(rp, t[lo:end][::-1], anchored=True)
        k = next((i for i, v in enumerate(pre) if v == d), None)
        if k is None:
            k = min(range(len(pre)), key=lambda i: pre[i])
            d = pre[k]
        start = end - (k + 1)
        if (start, end) not in seen:
            seen.add((start, end))
            out.append((start, end, d))
    return sorted(out)


def suffix_start(line: str, first: str) -> int:
    """Column where the suffix of ``line`` closest to ``first`` begins."""
    if not line or not first:
        return 0
    pre = _scores(first[::-1], line[::-1], anchored=True)
    k = min(range(len(pre)), key=lambda i: (pre[i], -i))
    return len(line) - (k + 1)


def char_hist(x: str) -> dict[str, int]:
    h: dict[str, int] = {}
    for ch in x:
        h[ch] = h.get(ch, 0) + 1
    return h


def hist_bound(a: dict[str, int], b: dict[str, int]) -> int:
    """Lower bound of the OSA distance from character counts: an insertion or deletion
    changes one count, a substitution moves one unit between two, a swap none."""
    more = less = 0
    for ch, c in a.items():
        d = c - b.get(ch, 0)
        if d > 0:
            more += d
        else:
            less -= d
    for ch, c in b.items():
        if ch not in a:
            less += c
    return max(more, less)


def window_hist_bound(ph: list[dict[str, int]], plens: list[int], ft, s: int, w: int) -> int:
    """Lower bound of ``eval_line_window``'s distance, with each line pair's distance
    replaced by its character-count bound (same mappings, same costs for unpaired lines)."""
    m = len(ph)

    def hb(i, j):
        return hist_bound(ph[i], ft.hist(j))

    if w == m:
        return sum(hb(i, s + i) for i in range(m))
    if w == m + 1:
        same = [hb(i, s + i) for i in range(m)]
        shifted = [hb(i, s + i + 1) for i in range(m)]
        pre = [0]
        for x in same:
            pre.append(pre[-1] + x)
        suf = [0] * (m + 1)
        for i in range(m - 1, -1, -1):
            suf[i] = suf[i + 1] + shifted[i]
        return min(pre[k] + suf[k] + ft.lens[s + k] for k in range(m + 1))
    if w == m - 1 and m > 1:
        same = [hb(i, s + i) for i in range(m - 1)]
        back = [hb(i, s + i - 1) if i >= 1 else 0 for i in range(m)]
        pre = [0]
        for x in same:
            pre.append(pre[-1] + x)
        suf = [0] * (m + 1)
        for i in range(m - 1, 0, -1):
            suf[i] = suf[i + 1] + back[i]
        return min(pre[k] + plens[k] + suf[k + 1] for k in range(m))
    return 0


# --- normalized view of the file -----------------------------------------------------------


class FuzzyText:
    """The file normalized like the "unicode" level, as lines and as one joined text."""

    def __init__(self, lines: list[str], opts):
        self.raw = lines
        self.opts = opts
        table = fold_table(opts)
        self.norm = [_WS_RUN.sub(" ", x.translate(table)).strip() for x in lines]
        self.lens = [len(x) for x in self.norm]
        self.starts: list[int] = []
        pos = 0
        for x in self.norm:
            self.starts.append(pos)
            pos += len(x) + 1
        self.text = "\n".join(self.norm)
        self.raw_starts: list[int] = []
        pos = 0
        for x in lines:
            self.raw_starts.append(pos)
            pos += len(x) + 1
        self._maps: dict[int, list[int] | None] = {}
        self.gram_freq: dict[str, int] = {}  # memo of text.count(trigram)
        self._hist: dict[int, dict[str, int]] = {}
        self.gram_pos: dict[str, list[int]] = {}  # memo of trigram positions

    def hist(self, i: int) -> dict[str, int]:
        """Character counts of normalized line ``i`` (cached)."""
        h = self._hist.get(i)
        if h is None:
            h = self._hist[i] = char_hist(self.norm[i])
        return h

    def positions(self, g: str, budget) -> list[int]:
        pos = self.gram_pos.get(g)
        if pos is None:
            pos = []
            text = self.text
            p = text.find(g)
            while p != -1:
                pos.append(p)
                p = text.find(g, p + 1)
            budget.tick(1 + len(pos) // 64)
            self.gram_pos[g] = pos
        return pos

    def line_of(self, pos: int) -> int:
        return bisect_right(self.starts, pos) - 1

    def raw_map(self, i: int) -> list[int] | None:
        """Normalized column -> raw column for line ``i`` (None if the two views disagree)."""
        if i not in self._maps:
            nl, mp = norm_with_map(self.raw[i], "unicode", self.opts)
            self._maps[i] = mp if nl == self.norm[i] else None
        return self._maps[i]


def normalize_lines(lines: list[str], opts) -> list[str]:
    table = fold_table(opts)
    return [_WS_RUN.sub(" ", x.translate(table)).strip() for x in lines]


# --- trigram filter --------------------------------------------------------------------------


def _tri_counts(strings) -> dict[str, int]:
    cnt: dict[str, int] = {}
    for s in strings:
        for i in range(len(s) - 2):
            t = s[i:i + 3]
            cnt[t] = cnt.get(t, 0) + 1
    return cnt


def _hits(ft, grams: dict[str, int], budget) -> list[tuple[int, str]]:
    """Positions of the given trigrams in the joined text, sorted (memoized per file)."""
    out = []
    for g in grams:
        out.extend((p, g) for p in ft.positions(g, budget))
    out.sort()
    return out


MAX_HITS = 400_000
GRAMS_PER_EDIT = 4  # trigram occurrences one OSA edit can destroy (a swap of neighbours: four)


def select_grams(text: str, grams: dict[str, int], maxd: int, budget,
                 memo: dict[str, int] | None = None) -> tuple[dict[str, int], int] | None:
    """The rarest pattern trigrams that still make the q-gram bound useful.

    Counting only a subset G of the pattern's trigrams keeps the bound valid: an edit
    destroys at most four trigram occurrences of the pattern (a swap of neighbours touches
    four), hence at most four of G.
    Return (subset, its total count) or None when no subset can filter (the bound needs
    more than ``4 * maxd`` trigram occurrences) or the file repeats them too much.
    """
    total = sum(grams.values())
    if total <= GRAMS_PER_EDIT * maxd:
        return None
    freq = []
    for g, c in grams.items():
        f = memo.get(g) if memo is not None else None
        if f is None:
            f = text.count(g)
            budget.tick(1 + len(text) // 65536)
            if memo is not None:
                memo[g] = f
        freq.append((f, g, c))
    freq.sort()
    chosen: dict[str, int] = {}
    mass = 0
    hits = 0
    for f, g, c in freq:  # rarest first, as many as the hit cap allows: the tighter the bound
        if hits + f > MAX_HITS and mass > GRAMS_PER_EDIT * maxd:
            break
        chosen[g] = c
        mass += c
        hits += f
    if mass <= GRAMS_PER_EDIT * maxd or hits > MAX_HITS:
        return None
    return chosen, mass


_NUMBERS = re.compile(r"0[xX][0-9a-fA-F]+|\d+(?:[.,_]\d+)*")


def digit_anchors(text: str, pattern: str) -> list[int] | None:
    """Occurrences of one of the pattern's rarest numbers as a whole number (None: no numbers).

    With typos-only matching every number must be in the match unchanged, so a match must
    contain an occurrence of each of the pattern's numbers, in particular of the rarest one.
    Only a bounded sample of numbers is counted (longest first: they are the rarest).
    """
    nums = set(_NUMBERS.findall(pattern))
    if not nums:
        return None
    sample = sorted(nums, key=lambda x: (-len(x), x))[:20]
    rarest = min(sample, key=lambda x: text.count(x))
    # every place the tokenizer could read this number (glued to letters too: "w13"); a few
    # extra places only cost time, a missing one would hide the match. A plain substring
    # search: no pattern is built from the data (isdecimal is exactly what \d matches)
    out = []
    k = len(rarest)
    start = text.find(rarest)
    while start != -1:
        end = start + k
        if (start == 0 or not text[start - 1].isdecimal()) and (end == len(text) or not text[end].isdecimal()):
            out.append(start)
        start = text.find(rarest, start + 1)
    return out


@dataclass(order=True)
class Window:
    neg_ub: float
    s: int = field(compare=False)
    w: int = field(compare=False)
    lb: int = field(compare=False)

    @property
    def ub(self) -> float:
        return -self.neg_ub


def line_windows(ft: FuzzyText, pn: list[str], sizes: list[int], thr: float, budget,
                 allowed=None, anchor_lines: list[int] | None = None) -> list[Window] | None:
    """Line windows that may reach ``thr`` (best first); None when the file is too repetitive
    for the filter to bound the work. Lines are compared by position.

    The shared-trigram count of a window is bounded by the sum of its lines' counts
    (min(P, a + b) <= min(P, a) + min(P, b)), so the distance bound stays valid while each
    line is counted once.
    """
    n = len(ft.norm)
    grams = _tri_counts(pn)
    lenp = sum(len(x) for x in pn)
    maxd = int((1 - thr) / thr * lenp)
    sel = select_grams(ft.text, grams, maxd, budget, ft.gram_freq) if grams else None
    if sel is None and anchor_lines is None and n > 2000:
        return None
    if sel is None:
        sel_grams, total = {}, 0
    else:
        sel_grams, total = sel
    per_line: dict[int, dict[str, int]] = {}
    for pos, g in _hits(ft, sel_grams, budget):
        i = ft.line_of(pos)
        if pos + 3 <= ft.starts[i] + ft.lens[i]:  # trigram inside one line
            d = per_line.setdefault(i, {})
            d[g] = d.get(g, 0) + 1
    shared_line = [0] * n
    for i, d in per_line.items():
        shared_line[i] = sum(min(c, sel_grams[g]) for g, c in d.items())
    pre_len = [0]
    for x in ft.lens:
        pre_len.append(pre_len[-1] + x)
    pre_sh = [0]
    for x in shared_line:
        pre_sh.append(pre_sh[-1] + x)
    budget.tick(1 + n // 16)
    m_p = len(pn)
    plens = [len(x) for x in pn]
    lens = ft.lens
    out: list[Window] = []
    for w in sizes:
        if w < 1 or w > n:
            continue
        if anchor_lines is not None:
            starts = sorted({s for a in anchor_lines for s in range(max(0, a - w + 1), min(a, n - w) + 1)})
        else:
            starts = range(0, n - w + 1)
        for s in starts:
            if allowed is not None and not allowed(s, w):
                continue
            shared = min(total, pre_sh[s + w] - pre_sh[s])
            lb = -(-(total - shared) // GRAMS_PER_EDIT) if total else 0
            lenw = pre_len[s + w] - pre_len[s]
            if w == m_p:  # lines compared one to one: each pair differs at least by its lengths
                lb = max(lb, sum(abs(plens[i] - lens[s + i]) for i in range(m_p)))
            else:
                lb = max(lb, abs(lenp - lenw))  # per-line distances add up to at least this
            ub = 1 - lb / max(lenp, lenw, 1)
            if ub >= thr:
                out.append(Window(-ub, s, w, lb))
                if len(out) > 200_000:
                    return None
    out.sort()
    return out


@dataclass(order=True)
class Interval:
    neg_ub: float
    a: int = field(compare=False)
    b: int = field(compare=False)

    @property
    def ub(self) -> float:
        return -self.neg_ub


def text_intervals(ft: FuzzyText, p: str, maxd: int, budget, anchors: list[int] | None = None
                   ) -> list[Interval] | None:
    """Pieces of the joined text where an occurrence of ``p`` within ``maxd`` edits may lie
    (best first, each at most a few pattern lengths long); None when the file is too
    repetitive for the filter to bound the work."""
    span = len(p) + maxd
    text = ft.text
    lenp = len(p)
    raw: list[tuple[int, int, float]] = []
    if anchors is not None:
        raw = [(max(0, a - span), a + span, 1.0) for a in anchors]
    else:
        grams = _tri_counts([p])
        sel = select_grams(text, grams, maxd, budget, ft.gram_freq)
        if sel is None:
            if len(text) > 200_000:
                return None
            raw = [(0, len(text), 1.0)]
        else:
            sel_grams, total = sel
            need = total - GRAMS_PER_EDIT * maxd
            hits = _hits(ft, sel_grams, budget)
            cnt: dict[str, int] = {}
            shared = 0
            left = 0
            for pos, g in hits:
                c = cnt.get(g, 0)
                if c < sel_grams[g]:
                    shared += 1
                cnt[g] = c + 1
                while hits[left][0] < pos - (span - 3):
                    lg = hits[left][1]
                    c2 = cnt[lg] - 1
                    cnt[lg] = c2
                    if c2 < sel_grams[lg]:
                        shared -= 1
                    left += 1
                if shared >= need:
                    lb = -(-(total - shared) // GRAMS_PER_EDIT)
                    raw.append((max(0, pos - span), pos + span, lenp / (lenp + lb)))
            budget.tick(1 + len(hits) // 16)
    raw.sort()
    merged: list[list] = []
    for a, b, ub in raw:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out = []
    piece = 4 * span
    starts = [r[0] for r in raw]
    longest = max((r[1] - r[0] for r in raw), default=0)
    for a, b in merged:
        b = min(b, len(text))
        x = a
        while True:
            y = min(b, x + piece)
            # the bound of a piece: the best window that overlaps it
            lo = bisect_right(starts, x - longest - 1)
            ub = 0.0
            for k in range(lo, len(raw)):
                ra, rb, rub = raw[k]
                if ra >= y:
                    break
                if rb > x and rub > ub:
                    ub = rub
            out.append(Interval(-ub, x, y))
            if y >= b:
                break
            x = y - span  # overlap: an occurrence never falls between two pieces
        if len(out) > 100_000:
            return None
    out.sort()
    return out


# --- line windows: alignment and similarity --------------------------------------------------


@dataclass
class LineMatch:
    s: int  # first file line of the window
    w: int  # window size
    sim: float
    mapping: list[int | None]  # pattern line -> file line (None: not in the file)
    extra: list[int]  # file lines in the window without a pattern line
    valid: bool = True  # passes the typos-only check (rivals need not)
    pairs: dict[str, str] = field(default_factory=dict)  # misspelled word -> file spelling
    numbers_differ: bool = False  # a number differs: certainly another text, never a rival

    @property
    def start(self):
        return (self.s, 0)

    @property
    def end(self):
        return (self.s + self.w, 0)

    @property
    def place(self):
        """The file lines the pattern lands on: windows that differ only by an unmentioned
        extra line at an edge are the same place, a window shifted by a line is not."""
        js = [j for j in self.mapping if j is not None]
        return (js[0], js[-1]) if js else (self.s, self.s)


def eval_line_window(pn: list[str], ft: FuzzyText, s: int, w: int, positional: bool, cache: dict,
                     budget, cap: int) -> LineMatch | None:
    """Similarity of a window; None when it cannot be within ``cap`` edits."""
    m = len(pn)
    F = ft.norm
    lens = ft.lens
    lenp = sum(len(x) for x in pn)
    lenw = sum(lens[s:s + w])

    def d(i, j):
        key = (i, j)
        v = cache.get(key)
        if v is None:
            a, b = pn[i], F[j]
            diff = abs(len(a) - len(b))
            if diff > cap:
                return cap + diff  # over the cap anyway; not cached (the cap varies)
            budget.tick(1 + (len(a) + len(b)) // 32)
            v = cache[key] = lev(a, b)
        else:
            budget.tick()
        return v

    if w == m:
        dist = 0
        for i in range(m):
            dist += d(i, s + i)
            if dist > cap:
                return None
        return LineMatch(s, w, 1 - dist / max(lenp, lenw, 1), [s + i for i in range(m)], [])
    if positional:
        return None
    if w == m + 1:  # one file line has no counterpart in the pattern
        same = [d(i, s + i) for i in range(m)]
        shifted = [d(i, s + i + 1) for i in range(m)]
        pre = [0]
        for x in same:
            pre.append(pre[-1] + x)
        suf = [0] * (m + 1)
        for i in range(m - 1, -1, -1):
            suf[i] = suf[i + 1] + shifted[i]
        k = min(range(m + 1), key=lambda k: pre[k] + suf[k] + lens[s + k])
        dist = pre[k] + suf[k] + lens[s + k]
        if dist > cap:
            return None
        mapping = [s + i if i < k else s + i + 1 for i in range(m)]
        return LineMatch(s, w, 1 - dist / max(lenp, lenw, 1), mapping, [s + k])
    if w == m - 1 and m > 1:  # one pattern line is not in the file
        same = [d(i, s + i) for i in range(m - 1)]
        back = [d(i, s + i - 1) if i >= 1 else 0 for i in range(m)]
        pre = [0]
        for x in same:
            pre.append(pre[-1] + x)
        suf = [0] * (m + 1)
        for i in range(m - 1, 0, -1):
            suf[i] = suf[i + 1] + back[i]
        k = min(range(m), key=lambda k: pre[k] + len(pn[k]) + suf[k + 1])
        dist = pre[k] + len(pn[k]) + suf[k + 1]
        if dist > cap:
            return None
        mapping = [s + i if i < k else (None if i == k else s + i - 1) for i in range(m)]
        return LineMatch(s, w, 1 - dist / max(lenp, lenw, 1), mapping, [])
    return None


# --- spans: approximate substrings --------------------------------------------------------------


@dataclass
class SpanMatch:
    li: int
    cs: int
    lj: int
    ce: int
    sim: float
    a: int = 0  # absolute raw offsets [a, b)
    b: int = 0
    valid: bool = True
    pairs: dict[str, str] = field(default_factory=dict)
    numbers_differ: bool = False

    @property
    def start(self):
        return (self.li, self.cs)

    @property
    def end(self):
        return (self.lj, self.ce)

    @property
    def s(self):
        return self.li


def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def to_raw_span(ft: FuzzyText, a: int, b: int) -> tuple[int, int, int, int] | None:
    """Joined-text range [a, b) -> raw (line, col, line, col), snapped outward to word edges."""
    text = ft.text
    while a < b and text[a] == "\n":
        a += 1
    while b > a and text[b - 1] == "\n":
        b -= 1
    if a >= b:
        return None
    li = ft.line_of(a)
    lj = ft.line_of(b - 1)
    mi, mj = ft.raw_map(li), ft.raw_map(lj)
    if mi is None or mj is None:
        return None
    cs = mi[a - ft.starts[li]]
    ce = mj[b - 1 - ft.starts[lj]] + 1
    raw_i, raw_j = ft.raw[li], ft.raw[lj]
    while ce < len(raw_j) and _is_word(raw_j[ce - 1]) and _is_word(raw_j[ce]):
        ce += 1
    while cs > 0 and _is_word(raw_i[cs - 1]) and _is_word(raw_i[cs]):
        cs -= 1
    if not raw_i[:cs].strip():
        cs = 0
    if not raw_j[ce:].strip():
        ce = len(raw_j)
    return li, cs, lj, ce


def raw_text(ft: FuzzyText, li: int, cs: int, lj: int, ce: int) -> str:
    if li == lj:
        return ft.raw[li][cs:ce]
    return "\n".join([ft.raw[li][cs:]] + ft.raw[li + 1:lj] + [ft.raw[lj][:ce]])


# --- "looks like a typo" ----------------------------------------------------------------------

# numbers (hex, decimals with "." or ",", digit groups); words split at "_" and at camelCase
# humps (so "alpha_service" vs "gamma_service" compares "alpha" with "gamma"); any other
# single non-space char
_TOKEN = re.compile(r"0[xX][0-9a-fA-F]+|\d+(?:[.,_]\d+)*|[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[^\W\d_]+|\S")
_QUOTE_CHARS = set("'\"`")
_TRAILING_STRAY = set(";.,")


def _wordish(tok: str) -> bool:
    return tok[0].isalpha() or tok[0] == "_"


def _numberish(tok: str) -> bool:
    return tok[0].isdigit()


def word_near(a: str, b: str) -> bool:
    """``b`` is a misspelling of ``a`` (or the other way round).

    Words of up to three letters: one letter added or dropped, or two neighbours swapped —
    never a substitution ("get"/"set", "x"/"y", "KB"/"MB" are different words). Longer
    words: one edit, and one more per four letters past the fourth ("открыты"/"закрыты"
    differ by two in seven).
    """
    if a == b:
        return True
    big = max(len(a), len(b))
    d = lev(a, b)
    if big <= 3:
        if d != 1:
            return False
        return len(a) != len(b) or sorted(a) == sorted(b)
    return d <= max(1, (big - 1) // 4)


def typo_pairs(p: str, s: str) -> dict[str, str] | None:
    """If ``s`` differs from ``p`` only by typos, the misspelled words of ``p`` mapped to the
    spelling in ``s`` (possibly empty); otherwise None.

    Typos only: numbers identical; each changed word a near miss of the other; no word
    added or dropped (a word split in two or joined is fine); punctuation identical except
    the kind of quote and one stray ";" "," "." at the end. Rejects "timeout = 10" vs
    "timeout = 30", "0xFF00FF" vs "0xFF00FE", "scale(1,5)" vs "scale(1.5)", "get" vs "set",
    "x+1" vs "x-1", "if not x" vs "if x".
    """
    import difflib

    tp, ts = _TOKEN.findall(p), _TOKEN.findall(s)
    if [t for t in tp if _numberish(t)] != [t for t in ts if _numberish(t)]:
        return None
    pairs: dict[str, str] = {}
    sm = difflib.SequenceMatcher(None, tp, ts, autojunk=False)
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            continue
        left, right = tp[a0:a1], ts[b0:b1]
        if tag in ("delete", "insert"):
            extra = left or right
            at_end = (a1 == len(tp)) if left else (b1 == len(ts))
            if len(extra) == 1 and extra[0] in _TRAILING_STRAY and at_end:
                continue
            return None
        lw = [t for t in left if _wordish(t)]
        rw = [t for t in right if _wordish(t)]
        lp = [t for t in left if not _wordish(t)]
        rp = [t for t in right if not _wordish(t)]
        if len(lp) != len(rp) or any(x != y and not (x in _QUOTE_CHARS and y in _QUOTE_CHARS)
                                     for x, y in zip(lp, rp)):
            return None
        if bool(lw) != bool(rw):
            return None
        if len(lw) == len(rw):
            for x, y in zip(lw, rw):
                if not word_near(x, y):
                    return None
                if x != y:
                    pairs[x] = y
        elif not word_near("".join(lw), "".join(rw)):
            return None
    return pairs


def numbers_differ(p: str, s: str) -> bool:
    """The numbers of ``p`` and ``s`` differ (``line 7`` vs ``line 8``)."""
    return [t for t in _TOKEN.findall(p) if _numberish(t)] != [t for t in _TOKEN.findall(s) if _numberish(t)]


def typo_like(p: str, s: str) -> bool:
    return typo_pairs(p, s) is not None


def merge_pairs(maps) -> dict[str, str]:
    """Union of typo maps; a word mapped two different ways is left alone."""
    out: dict[str, str] = {}
    bad: set[str] = set()
    for mp in maps:
        for k, v in mp.items():
            if k in out and out[k] != v:
                bad.add(k)
            out[k] = v
    for k in bad:
        out.pop(k, None)
    return out


def respell(text: str, pairs: dict[str, str]) -> tuple[str, list[tuple[str, str]]]:
    """Replace misspelled words of the old side that the new side repeats by the file's
    spelling ("lanch_rockets" -> "launch_rockets"). Return the text and what was changed."""
    if not pairs:
        return text, []
    out = []
    pos = 0
    used: list[tuple[str, str]] = []
    for mt in _TOKEN.finditer(text):
        tok = mt.group()
        if tok in pairs:
            out.append(text[pos:mt.start()])
            out.append(pairs[tok])
            pos = mt.end()
            if (tok, pairs[tok]) not in used:
                used.append((tok, pairs[tok]))
    out.append(text[pos:])
    return "".join(out), used


# --- the decision --------------------------------------------------------------------------------


@dataclass
class Decision:
    status: str  # applied | ambiguous | none
    best: object = None
    group: list = field(default_factory=list)  # best and its rivals


def _overlap(x, y) -> bool:
    return x.start < y.end and y.start < x.end


def same_place(x, y) -> bool:
    """Two candidates describe the same placement of the edit (so they are not rivals).

    Line windows: the same first and last file line. Text spans: overlapping by at least
    90% of the longer one (one occurrence found with slightly different edges); a span
    shifted by a word in repetitive text is another place.
    """
    if hasattr(x, "place") and hasattr(y, "place"):
        return x.place == y.place
    inter = min(x.b, y.b) - max(x.a, y.a)
    longest = max(x.b - x.a, y.b - y.a, 1)
    return inter >= 0.9 * longest


def decide(cands: list, thr: float, margin: float, hint: int | None, near: int, far: int,
           allow_ambiguous: bool, pick_by_hint, prefer_w: int | None = None,
           anchor_ends: list[int] | None = None) -> Decision:
    """Best valid candidate at or above ``thr``; refuse if any candidate at another place
    (valid or not, above the threshold or not, unless its numbers differ) is within
    ``margin`` of it. Equal scores are always rivals, whatever the margin."""
    good = [c for c in cands if c.valid and c.sim >= thr]
    if not good:
        return Decision("none")

    def key(c):
        return (-round(c.sim, 9), abs(c.s - hint) if hint is not None else 0,
                0 if prefer_w is None or getattr(c, "w", prefer_w) == prefer_w else 1, c.start)

    if anchor_ends:
        # Codex: after each anchor, the first candidate among the near-best ones there
        picks = []
        for e in anchor_ends:
            after = [c for c in good if c.s >= e]
            if not after:
                continue
            top = max(c.sim for c in after)
            pick = min((c for c in after if top - c.sim < margin or top == c.sim), key=lambda c: c.start)
            if not any(same_place(pick, p) for p in picks):
                picks.append(pick)
        if len(picks) == 1:
            return Decision("applied", picks[0], picks)
        return Decision("ambiguous" if picks else "none", picks[0] if picks else None, picks)

    good.sort(key=key)
    best = good[0]
    rivals: list = []
    for c in sorted(cands, key=key):
        if c is best or c.numbers_differ:
            continue  # a look-alike with other numbers is certainly another text, not a rival
        gap = best.sim - c.sim
        if gap >= margin and gap > 1e-9:
            continue
        if same_place(c, best) or any(same_place(c, r) for r in rivals):
            continue
        rivals.append(c)
    if not rivals:
        return Decision("applied", best, [best])
    group = [best] + rivals
    if hint is not None:
        k = pick_by_hint([c.s for c in group], hint, near, far)
        if k is not None and group[k].valid and group[k].sim >= thr:
            return Decision("applied", group[k], group)
    if allow_ambiguous:
        return Decision("applied", best, group)
    return Decision("ambiguous", best, group)
