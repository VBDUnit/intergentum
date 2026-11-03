# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_srcset — выбор источника картинки (doc 06 A1–A2): lazy-атрибуты, srcset.

Общий для каталога картинок (_images) и рендера (_render), чтобы markdown ссылался на ту же
картинку, что лежит в Result.images (и чтобы rewriter режима 'local' её узнавал).
Чистые функции, без внешнего мира."""
from __future__ import annotations

import re
from typing import Optional

from ._util import absolutize

# ---------------------------------------------------------------- A1: src selection

LAZY_SRC_ATTRS = ("data-src", "data-original", "data-lazy-src", "data-original-src",
                  "data-cfsrc", "data-echo")



# ---------------------------------------------------------------- A2: srcset parser

# data URI в srcset: payload может содержать ВТОРИЧНЫЕ запятые (url-encoded), но НИКОГДА
# не содержит пробелов. Разделитель entry'ев — запятая, за которой следует пробел/конец строки;
# внутренняя запятая data-URI всегда идёт сразу перед символом payload (без пробела).
_DATA_URI_RE = re.compile(r'data:[^,\s]+(?:,(?!\s)[^,\s]+)*')


def _parse_srcset_entries(srcset: str) -> list[tuple[str, Optional[int], Optional[float]]]:
    """A2: разбор srcset по алгоритму WHATWG → [(url, w|None, x|None)].

    URL — непрерывная последовательность непробельных символов (поэтому запятые внутри URL,
    как у Cloudinary `w_400,h_300`, и data:-адреса не рвутся); запятые в конце URL — граница
    кандидата; дескрипторы — до запятой вне скобок."""
    result: list[tuple[str, Optional[int], Optional[float]]] = []
    if not srcset:
        return result
    s = srcset
    n = len(s)
    i = 0
    while i < n:
        while i < n and (s[i].isspace() or s[i] == ","):
            i += 1
        if i >= n:
            break
        j = i
        while j < n and not s[j].isspace():
            j += 1
        url = s[i:j]
        i = j
        desc = ""
        if url.endswith(","):
            url = url.rstrip(",")
        else:
            depth = 0
            k = i
            while k < n:
                ch = s[k]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth = max(0, depth - 1)
                elif ch == "," and depth == 0:
                    break
                k += 1
            desc = s[i:k]
            i = k + 1
        if not url:
            continue
        w: Optional[int] = None
        x: Optional[float] = None
        for token in desc.split():
            t = token.lower()
            try:
                if t.endswith("w"):
                    w = int(t[:-1])
                elif t.endswith("x"):
                    x = float(t[:-1])
            except ValueError:
                pass
        result.append((url, w, x))
    return result


def _pick_srcset(srcset: str, base_url: str, pick: str) -> tuple[str, int]:
    """A2: parse srcset → (abs_url, width_hint). Broken/empty → ('', 0)."""
    entries = _parse_srcset_entries(srcset)
    if not entries:
        return ("", 0)

    # Filter to valid entries with resolvable URLs
    valid: list[tuple[str, int, float]] = []
    for raw_url, w, x in entries:
        u = raw_url.strip()
        if not u:
            continue
        abs_url = absolutize(u, base_url)
        if abs_url or u.startswith("data:"):
            valid.append((abs_url or u, w or 0, x or 0.0))

    if not valid:
        return ("", 0)

    if pick == "largest":
        with_w = [(u, w) for u, w, _x in valid if w > 0]
        with_x = [(u, x) for u, _w, x in valid if x]
        if with_w:
            best = max(with_w, key=lambda t: t[1])
        elif with_x:
            u = max(with_x, key=lambda t: t[1])[0]
            best = (u, 0)
        else:
            best = (valid[-1][0], 0)              # без дескрипторов — последний
    else:  # "first"
        best = (valid[0][0], valid[0][1])

    return (best[0], best[1])



def select_img_src(elem, base_url: str, pick: str) -> tuple[str, str, int, str]:
    """A1.2–A1.3: <img> → (url, kind, width_hint_from_srcset, raw_src).

    Порядок: lazy-атрибуты, потом src; при наличии srcset — кандидат из него.
    url — абсолютный (http/https) или data:; '' — источника нет."""
    raw_src = ""
    kind = "src"
    for attr_name in LAZY_SRC_ATTRS:
        val = (elem.attr(attr_name) or "").strip()
        if val:
            raw_src = val
            kind = "lazy"
            break
    if not raw_src:
        raw_src = (elem.attr("src") or "").strip()

    srcset_attr = (elem.attr("srcset") or "").strip()
    if not srcset_attr:
        srcset_attr = (elem.attr("data-srcset") or "").strip()
    w_hint = 0
    if srcset_attr and raw_src:
        abs_url, w_hint = _pick_srcset(srcset_attr, base_url, pick)
        if abs_url:
            kind = "srcset"
        else:
            abs_url = absolutize(raw_src, base_url)
    elif raw_src:
        abs_url = absolutize(raw_src, base_url)
    elif srcset_attr:
        abs_url, w_hint = _pick_srcset(srcset_attr, base_url, pick)
        kind = "srcset"
        raw_src = abs_url
    else:
        return "", "src", 0, ""
    if not abs_url and raw_src.startswith("data:"):
        abs_url = raw_src
    return abs_url, kind, w_hint, raw_src


__all__ = ["LAZY_SRC_ATTRS", "select_img_src", "_parse_srcset_entries", "_pick_srcset"]
