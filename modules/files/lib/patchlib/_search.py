# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Locating text in a file: the tolerance ladder, all matches per level, indentation,
line-number hints, and the nearest candidate for refusals."""

from __future__ import annotations

import difflib
from collections import Counter
from dataclasses import dataclass

from ._text import Doc, Normalizer, norm_with_map
from ._types import LEVEL_INDEX, STRICT_LEVELS, Candidate, Options


class TooExpensive(Exception):
    pass


NEAREST_PER_CALL = 24  # on files over NEAREST_BIG_FILE lines; later refusals go without the hint
NEAREST_BIG_FILE = 2000


class Budget:
    def __init__(self, limit: int, fuzzy_windows: int = 0, fuzzy_changes: int = 0):
        self.limit = limit
        self.used = 0
        self.fuzzy_left = fuzzy_windows  # candidate windows the fuzzy level may still evaluate (whole call)
        self.fuzzy_changes_left = fuzzy_changes  # changes that may still try the fuzzy level
        self.nearest_left = NEAREST_PER_CALL  # "closest match" hints still affordable on big files

    def tick(self, n: int = 1) -> None:
        self.used += n
        if self.used > self.limit:
            raise TooExpensive()


class FileState:
    """A decoded file plus per-level caches of normalized lines and their index."""

    def __init__(self, doc: Doc, opts: Options):
        self.doc = doc
        self.opts = opts
        self._norm: dict[str, list[str]] = {}
        self._index: dict[str, dict[str, list[int]]] = {}
        self._normalizers: dict[str, Normalizer] = {}
        self._offsets: list[int] | None = None
        self._view: str | None = None

    def normalizer(self, level: str) -> Normalizer:
        n = self._normalizers.get(level)
        if n is None:
            n = self._normalizers[level] = Normalizer(level, self.opts)
        return n

    def lines(self, level: str) -> list[str]:
        cached = self._norm.get(level)
        if cached is None:
            norm = self.normalizer(level)
            cached = self._norm[level] = [norm(x) for x in self.doc.lines]
        return cached

    def index(self, level: str) -> dict[str, list[int]]:
        cached = self._index.get(level)
        if cached is None:
            cached = {}
            for i, s in enumerate(self.lines(level)):
                cached.setdefault(s, []).append(i)
            self._index[level] = cached
        return cached

    @property
    def view(self) -> str:
        if self._view is None:
            self._view = "\n".join(self.doc.lines)
            offs = []
            pos = 0
            for line in self.doc.lines:
                offs.append(pos)
                pos += len(line) + 1
            self._offsets = offs
        return self._view

    def pos_to_lc(self, pos: int) -> tuple[int, int]:
        self.view
        offs = self._offsets
        lo, hi = 0, len(offs) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if offs[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo, pos - offs[lo]


def levels_up_to(max_level: str) -> list[str]:
    """Strict levels up to ``max_level`` (the soft stages are run separately)."""
    return [lv for lv in STRICT_LEVELS if LEVEL_INDEX[lv] <= LEVEL_INDEX[max_level]]


# --- indentation ----------------------------------------------------------------


def _indent(s: str) -> str:
    return s[: len(s) - len(s.lstrip())]


def _width(ws: str, tab: int) -> int:
    w = 0
    for ch in ws:
        if ch == "\t":
            w += tab - (w % tab)
        else:
            w += 1
    return w


@dataclass
class IndentMap:
    tab: int
    shift: int
    use_tabs: bool
    exact: dict[str, str]

    def apply(self, line: str) -> str:
        if not line.strip():
            return line
        ip = _indent(line)
        body = line[len(ip):]
        if ip in self.exact:
            return self.exact[ip] + body
        width = max(0, _width(ip, self.tab) + self.shift)
        if self.use_tabs:
            return "\t" * (width // self.tab) + " " * (width % self.tab) + body
        return " " * width + body


def indent_relation(file_lines: list[str], pat_lines: list[str]) -> tuple[bool, IndentMap | None]:
    """Whether the file block equals the pattern up to one consistent indentation change.

    Return (consistent, map); map is None when indentation is identical.
    """
    pairs = [(_indent(f), _indent(p)) for f, p in zip(file_lines, pat_lines) if f.strip() and p.strip()]
    if all(f == p for f, p in pairs):
        return True, None
    use_tabs = any("\t" in f for f, _ in pairs)
    for tab in (4, 8):
        diffs = {_width(f, tab) - _width(p, tab) for f, p in pairs}
        if len(diffs) == 1:
            exact: dict[str, str] = {}
            for f, p in pairs:
                exact.setdefault(p, f)
            return True, IndentMap(tab, diffs.pop(), use_tabs, exact)
    return False, None


# --- whole-line blocks ------------------------------------------------------------


def find_block(state: FileState, pat: list[str], level: str, budget: Budget, limit: int | None = None,
               start_min: int = 0) -> tuple[list[tuple[int, IndentMap | None]], int]:
    """All starts where ``pat`` matches whole lines at ``level``.

    Returns (matches, count). With ``limit`` the list stops early and ``count`` may be
    ``limit + 1`` meaning "more"; callers that filter or pick by hint pass no limit.
    """
    m = len(pat)
    F = state.lines(level)
    n = len(F)
    if m == 0 or m > n:
        return [], 0
    norm = state.normalizer(level)
    pn = [norm(x) for x in pat]
    idx = state.index(level)
    # anchor: the non-blank pattern line with the fewest occurrences in the file
    k_best, best_count = 0, None
    for k, s in enumerate(pn):
        if not s.strip() and any(x.strip() for x in pn):
            continue
        c = len(idx.get(s, ()))
        if best_count is None or c < best_count:
            k_best, best_count = k, c
            if c == 0:
                return [], 0
    out: list[tuple[int, IndentMap | None]] = []
    count = 0
    check_indent = LEVEL_INDEX[level] >= LEVEL_INDEX["indent"]
    for o in idx.get(pn[k_best], ()):
        s = o - k_best
        if s < start_min or s + m > n:
            continue
        budget.tick(m)
        ok = True
        for j in range(m):
            if F[s + j] != pn[j]:
                ok = False
                break
        if not ok:
            continue
        imap = None
        if check_indent:
            consistent, imap = indent_relation(state.doc.lines[s:s + m], pat)
            if not consistent:
                continue
        count += 1
        if limit is None or len(out) < limit:
            out.append((s, imap))
        elif count > limit:
            break
    return out, count


# --- spans (substring matches; first/last lines may be partial) --------------------


@dataclass
class Span:
    li: int
    cs: int
    lj: int
    ce: int
    imap: IndentMap | None = None
    whole_first: bool = False


def _edge_ws(raw: str, k: int) -> tuple[bool, bool]:
    """Whether a pattern piece has leading / trailing whitespace that ``level`` forgives.

    Forgiven edge whitespace is only valid at a line edge: a substring pattern " cat"
    must not turn into "cat" in the middle of "scatter".
    """
    lead = k >= LEVEL_INDEX["indent"] and raw[:1].isspace()
    trail = k >= LEVEL_INDEX["trailing-ws"] and raw[-1:].isspace()
    return lead, trail


def find_span(state: FileState, text: str, level: str, budget: Budget,
              limit: int | None = None) -> tuple[list[Span], int]:
    if text == "":
        return [], 0
    k = LEVEL_INDEX[level]
    if k == 0:
        return _find_span_exact(state, text, budget, limit)
    opts = state.opts
    pl = text.split("\n")
    m = len(pl)
    doc = state.doc
    n = len(doc.lines)
    out: list[Span] = []
    count = 0
    max_chars = opts.limits.max_fuzzy_line_chars

    def add(sp: Span) -> bool:
        nonlocal count
        count += 1
        if limit is None or len(out) < limit:
            out.append(sp)
            return True
        return count <= limit

    if m == 1:
        np, _ = norm_with_map(pl[0], level, opts)
        if not np.strip():
            return [], 0
        lead, trail = _edge_ws(pl[0], k)
        F = state.lines(level)  # whole-line normalization, done with fast string methods
        for i, line in enumerate(doc.lines):
            budget.tick(1 + len(line) // 4096)
            if len(line) > max_chars or np not in F[i]:
                continue  # cheap rejection; the per-character map is built only for hits
            nf, mp = norm_with_map(line, level, opts)
            start = nf.find(np)
            while start != -1:
                end = start + len(np)
                if (not lead or start == 0) and (not trail or end == len(nf)):
                    cs = 0 if lead else mp[start]
                    ce = len(line) if trail else mp[end]
                    imap = indent_relation([line], [pl[0]])[1] if lead else None
                    if not add(Span(i, cs, i, ce, imap, cs == 0)):
                        return out, count
                start = nf.find(np, start + 1)
        return out, count
    # multi-line: first line may be a suffix of a file line, last line a prefix
    norm = state.normalizer(level)
    p_first, _ = norm_with_map(pl[0], level, opts)
    p_last, _ = norm_with_map(pl[-1], level, opts)
    first_lead, _ = _edge_ws(pl[0], k)
    _, last_trail = _edge_ws(pl[-1], k)
    mids = [norm(x) for x in pl[1:-1]]
    F = state.lines(level)
    if m - 1 > n - 1 + (1 if p_last == "" else 0):
        return [], 0
    if mids:
        idx = state.index(level)
        k_best, best = 0, None
        for kk, s in enumerate(mids):
            if not s.strip() and any(x.strip() for x in mids):
                continue
            c = len(idx.get(s, ()))
            if best is None or c < best:
                k_best, best = kk, c
        starts = [o - 1 - k_best for o in idx.get(mids[k_best], ())]
    else:
        starts = range(n)
    check_indent = k >= LEVEL_INDEX["indent"]
    for i in starts:
        j = i + m - 1
        if i < 0 or j > n or (j == n and p_last != ""):
            continue
        if len(doc.lines[i]) > max_chars or (j < n and len(doc.lines[j]) > max_chars):
            continue
        budget.tick(m)
        if any(F[i + 1 + t] != mids[t] for t in range(len(mids))):
            continue
        if not F[i].endswith(p_first) or (j < n and not F[j].startswith(p_last)):
            continue  # cheap rejection on the fast normalization; maps are built for hits only
        nf0, mp0 = norm_with_map(doc.lines[i], level, opts)
        if not nf0.endswith(p_first):
            continue
        whole_first = nf0 == p_first
        if first_lead and not whole_first:
            continue  # forgiven leading whitespace means the pattern starts a line
        cs = 0 if whole_first else mp0[len(nf0) - len(p_first)]
        if j == n:  # pattern ends with a newline after the last file line
            ce = 0
            whole_last = False
        else:
            nfl, mpl = norm_with_map(doc.lines[j], level, opts)
            if not nfl.startswith(p_last):
                continue
            whole_last = nfl == p_last
            if last_trail and not whole_last:
                continue  # forgiven trailing whitespace means the pattern ends a line
            ce = len(doc.lines[j]) if whole_last else (mpl[len(p_last)] if p_last else 0)
        imap = None
        if check_indent:
            # indentation is comparable on every pattern line that starts a file line
            f_lines = ([doc.lines[i]] if whole_first else []) + doc.lines[i + 1:j]
            p_lines = ([pl[0]] if whole_first else []) + pl[1:-1]
            if j < n and pl[-1].strip():
                f_lines.append(doc.lines[j])
                p_lines.append(pl[-1])
            consistent, imap = indent_relation(f_lines, p_lines)
            if not consistent:
                continue
        if not add(Span(i, cs, j, ce, imap, whole_first)):
            break
    return out, count


def _find_span_exact(state: FileState, text: str, budget: Budget, limit: int | None) -> tuple[list[Span], int]:
    """Plain substring search in the file joined with '\n' (line endings ignored)."""
    v = state.view
    doc = state.doc
    out: list[Span] = []
    count = 0
    budget.tick(1 + len(v) // 4096)
    seen: set[int] = set()

    def add(pos: int, lj: int, ce: int) -> bool:
        nonlocal count
        if pos in seen:
            return True
        seen.add(pos)
        count += 1
        if limit is None or len(out) < limit:
            li, cs = state.pos_to_lc(pos)
            out.append(Span(li, cs, lj, ce, None, cs == 0))
            return True
        return count <= limit

    pos = v.find(text)
    while pos != -1:
        lj, ce = state.pos_to_lc(pos + len(text))
        if not add(pos, lj, ce):
            return out, count
        pos = v.find(text, pos + 1)
    # A pattern ending with a newline also matches at the very end of the file when the
    # last line has its newline (that newline is not part of the joined view).
    if text.endswith("\n") and doc.lines and doc.eols[-1]:
        tail = text[:-1]
        start = len(v) - len(tail)
        if start >= 0 and v.endswith(tail):
            add(start, len(doc.lines), 0)
    return out, count


# --- line-number hints ---------------------------------------------------------------


def pick_by_hint(starts: list[int], hint: int | None, near: int, far: int) -> int | None:
    """Index into ``starts`` chosen by the hint, or None when the hint is not decisive."""
    if hint is None or len(starts) < 2:
        return None
    dist = sorted((abs(s - hint), k) for k, s in enumerate(starts))
    d1, k1 = dist[0]
    d2 = dist[1][0]
    if d1 <= near and d2 >= far:
        return k1
    return None


# --- nearest candidate for "not found" ------------------------------------------------


def _clip(s: str, k: int, width: int = 70) -> str:
    if len(s) <= 2 * width:
        return s
    a = max(0, k - width)
    b = min(len(s), k + width)
    return ("..." if a else "") + s[a:b] + ("..." if b < len(s) else "")


def _first_diff(a: str, b: str) -> int:
    for k, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return k
    return min(len(a), len(b))


def nearest(state: FileState, pat: list[str], budget: Budget, max_diff_lines: int = 12) -> Candidate | None:
    lines = state.doc.lines
    n = len(lines)
    m = len(pat)
    if not n or not m or not any(p.strip() for p in pat):
        return None
    if n > NEAREST_BIG_FILE:
        if budget.nearest_left <= 0:
            return None
        budget.nearest_left -= 1
    try:
        F = state.lines("unicode")
        norm = state.normalizer("unicode")
        P = [norm(p) for p in pat]
        want = Counter(p for p in P if p)
        starts: list[int] = []
        if m > 1 and want:
            w = min(m, n)
            score = sum(1 for j in range(w) if F[j] in want)
            scores = [(score, 0)]
            budget.tick(n)
            for s in range(1, n - w + 1):
                score += (F[s + w - 1] in want) - (F[s - 1] in want)
                scores.append((score, s))
            scores.sort(key=lambda t: (-t[0], t[1]))
            for sc, s in scores:
                if sc == 0:
                    break
                if all(abs(s - t) > m // 2 for t in starts):
                    starts.append(s)
                if len(starts) >= 3:
                    break
        if not starts:
            # single line or nothing shared: most similar lines by character ratio
            target = " ".join(p for p in P if p)
            twords = set(target.split())
            tcount = Counter(target)
            ranked = []
            budget.tick(n)
            for i, f in enumerate(F):
                if not f:
                    continue
                if len(f) > 1.5 * len(target) and twords:
                    # the target may be a fragment of a long line (prose paragraph)
                    fw = set(f.split())
                    q = len(twords & fw) / len(twords)
                    if q < 0.5:
                        continue
                    ranked.append((q, i))
                    continue
                total = len(target) + len(f)
                if 2 * min(len(target), len(f)) / total < 0.4:
                    continue
                budget.tick(1 + len(f) // 1024)
                common = sum((tcount & Counter(f)).values())  # difflib's quick_ratio, counted in C
                q = 2 * common / total
                if q >= 0.4:
                    ranked.append((q, i))
            ranked.sort(reverse=True)
            starts = [i for _, i in ranked[:3]]
            if m == 1:
                best = None
                for i in starts:
                    r, a, b = _substring_ratio(pat[0].strip(), lines[i])
                    if best is None or r > best[0]:
                        best = (r, i, a, b)
                if best is None or best[0] < 0.5:
                    return None
                r, i, a, b = best
                piece = lines[i][a:b]
                k = _first_diff(pat[0].strip(), piece)
                pre = "..." if a > 0 else ""
                post = "..." if b < len(lines[i]) else ""
                diff = [f"- {_clip(pat[0].strip(), k)}    <- your text",
                        f"+ {pre}{_clip(piece, k)}{post}    <- file, line {i + 1}"]
                return Candidate(i + 1, r, diff)
        best = None
        for s in starts:
            window = lines[s:s + m]
            budget.tick(m)
            r = _ratio("\n".join(P), "\n".join(F[s:s + m]))
            if best is None or r > best[0]:
                best = (r, s, window)
        if best is None or best[0] < 0.5:
            return None
        r, s, window = best
        return Candidate(s + 1, r, _line_diff(pat, window, s, max_diff_lines))
    except TooExpensive:
        return None


def _ratio(a: str, b: str) -> float:
    """difflib-style similarity, kept near-linear for long texts.

    Common prefix and suffix are counted directly; only the differing middle goes through
    difflib (exact when small, its linear upper bound when large).
    """
    total = len(a) + len(b)
    if total == 0:
        return 1.0
    if total <= 8000:
        return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    pre = 0
    limit = min(len(a), len(b))
    while pre < limit and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < limit - pre and a[-1 - suf] == b[-1 - suf]:
        suf += 1
    ma, mb = a[pre:len(a) - suf], b[pre:len(b) - suf]
    if not ma or not mb:
        inner = 0
    else:
        sm = difflib.SequenceMatcher(None, ma, mb, autojunk=False)
        inner = (sm.ratio() if len(ma) + len(mb) <= 8000 else sm.quick_ratio()) * (len(ma) + len(mb)) / 2
    return 2 * (pre + suf + inner) / total


def _substring_ratio(p: str, f: str) -> tuple[float, int, int]:
    """Similarity of ``p`` to its best-matching window of ``f``: (ratio, start, end)."""
    if len(f) <= len(p) * 1.5:
        return _ratio(p, f), 0, len(f)
    if len(f) > 4096:
        # long line: look only at windows around occurrences of the pattern's longest words
        words = sorted({w for w in p.split() if len(w) > 2}, key=len, reverse=True)[:3] or [p[:8]]
        best = (0.0, 0, 0)
        tried = 0
        for w in words:
            off = p.find(w)
            pos = f.find(w)
            while pos != -1 and tried < 60:
                tried += 1
                start = max(0, pos - off)
                end = min(len(f), start + len(p) + max(4, len(p) // 10))
                r = _ratio(p, f[start:end])
                if r > best[0]:
                    best = (r, start, end)
                pos = f.find(w, pos + 1)
        return best
    if len(p) + len(f) > 8000:
        return _ratio(p, f), 0, min(len(f), len(p))
    sm = difflib.SequenceMatcher(None, p, f, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks:
        return 0.0, 0, 0
    big = max(blocks, key=lambda b: b.size)
    start = max(0, big.b - big.a)
    end = min(len(f), start + len(p) + max(4, len(p) // 10))
    return _ratio(p, f[start:end]), start, end


def _line_diff(pat: list[str], window: list[str], s: int, limit: int) -> list[str]:
    out: list[str] = []
    sm = difflib.SequenceMatcher(None, pat, window, autojunk=False)
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            continue
        pa, fb = pat[a0:a1], window[b0:b1]
        for t in range(max(len(pa), len(fb))):
            x = pa[t] if t < len(pa) else None
            y = fb[t] if t < len(fb) else None
            k = _first_diff(x or "", y or "")
            if x is not None:
                out.append(f"- {_clip(x, k)}    <- your text")
            if y is not None:
                out.append(f"+ {_clip(y, k)}    <- file, line {s + b0 + t + 1}")
    if len(out) > limit:
        out = out[:limit] + [f"... ({len(out) - limit} more lines differ)"]
    if not out:
        out = ["(the lines are the same except for spaces or line breaks)"]
    return out
