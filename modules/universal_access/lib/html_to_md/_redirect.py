# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_redirect — адрес, на который страница переадресует (0.5.0, Result.redirect_url).

Только разбор текста страницы: без сети и без исполнения скриптов. Источники по порядку:

1. `<meta http-equiv="refresh" content="N; url=…">` — при любом N, на любой странице.
2. Только если основного текста нет (страница пустая или почти пустая):
   `<link rel="canonical">`, затем `<meta property="og:url">` — если адрес ведёт на ДРУГОЙ
   сайт или путь, чем адрес документа (canonical на саму себя — не переадресация).
3. Тоже только на пустой странице: переадресация скриптом в простейшем виде — строковый
   литерал прямо в коде, без вычислений: `location = "…"`, `location.href = "…"`,
   `window.location.replace("…")`, `location.assign("…")`.

Адреса разрешаются относительно базы документа (`base_url` с учётом `<base href>`) и проходят
`safe_url`: только http/https.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlsplit

from ._dom import DomBuildResult
from ._safe import clean_text, safe_url
from ._util import absolutize

# Страница «почти пустая», если в теле меньше стольких слов.
EMPTY_PAGE_WORDS = 50

_HTTP = frozenset({"http", "https"})

# content у refresh: «5», «0;url=…», «0; URL='…'», «0,url=…», «3;http://…» (HTML: url= не обязателен)
_REFRESH_RE = re.compile(r"^\s*[0-9.]*\s*[;,]?\s*(?:url\s*=\s*)?(.*)$", re.IGNORECASE | re.DOTALL)

# location = "…" / location.href = '…' (с window./document./top./self. впереди или без);
# литерал целиком и сразу конец выражения — никаких «+ x», шаблонов и переменных
_JS_ASSIGN_RE = re.compile(
    r"(?<![\w$.])(?:(?:window|document|top|self|parent)\s*\.\s*)?location(?:\s*\.\s*href)?"
    r"\s*=\s*([\"'])([^\"'\\\s]+)\1\s*(?=;|\}|\n|$)")
# location.replace("…") / location.assign("…")
_JS_CALL_RE = re.compile(
    r"(?<![\w$.])(?:(?:window|document|top|self|parent)\s*\.\s*)?location\s*\.\s*"
    r"(?:replace|assign)\s*\(\s*([\"'])([^\"'\\\s]+)\1\s*\)")


def _resolve(raw: str, base: str) -> str:
    raw = clean_text(raw or "").strip().strip("'\"").strip()
    if not raw:
        return ""
    url = absolutize(raw, base) if base else raw
    return safe_url(url, allow_relative=False, schemes=_HTTP) or ""


def _norm(url: str, with_query: bool) -> tuple:
    """Ключ сравнения адресов: хост без www., путь без хвостового «/», (запрос)."""
    try:
        p = urlsplit(url)
    except ValueError:
        return (url,)
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = p.path.rstrip("/") or "/"
    return (host, path, p.query) if with_query else (host, path)


def _differs(url: str, doc_url: str, with_query: bool) -> bool:
    if not doc_url:
        return True
    return _norm(url, with_query) != _norm(doc_url, with_query)


def meta_refresh(tree: DomBuildResult, base: str, doc_url: str) -> str:
    """Первый <meta http-equiv=refresh> с адресом (вне <noscript> — раньше, чем внутри)."""
    found = []
    for m in tree.root.iter_elems("meta"):
        if (m.attr("http-equiv") or "").strip().lower() != "refresh":
            continue
        mm = _REFRESH_RE.match(m.attr("content") or "")
        url = _resolve(mm.group(1) if mm else "", base)
        if not url or not _differs(url, doc_url, with_query=True):
            continue                                  # пустой адрес или «обнови себя»
        in_noscript = False
        p = m.parent
        while p is not None:
            if p.tag == "noscript":
                in_noscript = True
                break
            p = p.parent
        found.append((in_noscript, url))
    found.sort(key=lambda t: t[0])                    # стабильно: сначала вне <noscript>
    return found[0][1] if found else ""


def canonical_or_og(tree: DomBuildResult, base: str, doc_url: str) -> str:
    """canonical, затем og:url — если ведут на другой сайт или путь."""
    cands: list[str] = []
    for ln in tree.root.iter_elems("link"):
        rels = (ln.attr("rel") or "").lower().split()
        if "canonical" in rels:
            cands.append(ln.attr("href") or "")
    for m in tree.root.iter_elems("meta"):
        if (m.attr("property") or m.attr("name") or "").strip().lower() == "og:url":
            cands.append(m.attr("content") or "")
    for raw in cands:
        url = _resolve(raw, base)
        if url and _differs(url, doc_url, with_query=False):
            return url
    return ""


def js_redirect(tree: DomBuildResult, base: str, doc_url: str) -> str:
    """Простая переадресация скриптом: первый литерал в порядке документа."""
    for script in tree.inline_scripts:
        hits = [(m.start(), m.group(2)) for m in _JS_ASSIGN_RE.finditer(script)]
        hits += [(m.start(), m.group(2)) for m in _JS_CALL_RE.finditer(script)]
        for _pos, raw in sorted(hits):
            url = _resolve(raw, base)
            if url and _differs(url, doc_url, with_query=True):
                return url
    return ""


def find_redirect(tree: Optional[DomBuildResult], base: str, doc_url: str,
                  page_empty: bool) -> str:
    """Адрес переадресации или ''. base — база для относительных адресов (с <base href>),
    doc_url — адрес самого документа (для «не на себя»)."""
    if tree is None:
        return ""
    url = meta_refresh(tree, base, doc_url)
    if url or not page_empty:
        return url
    return canonical_or_og(tree, base, doc_url) or js_redirect(tree, base, doc_url)


__all__ = ["find_redirect", "meta_refresh", "canonical_or_og", "js_redirect",
           "EMPTY_PAGE_WORDS"]
