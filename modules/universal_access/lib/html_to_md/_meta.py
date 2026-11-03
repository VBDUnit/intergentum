# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_meta — L4 извлечение Metadata из <head>, JSON-LD и микроразметки (doc 07).

Чистая функция ``extract_metadata(tree, base_url) -> (Metadata, list[Warning])``; сайд-эффектов
нет. Зависимости строго вниз: ``_dom`` (L3), ``_patterns``/``_util`` (L4), контракт. НЕ
импортирует ``_extract``/``_render``/``_images``/``_pipeline`` (правило слоёв doc 01 §2).

Вход — ПОЛНОЕ дерево (head доступен) + base_url; вызывается ДО экстрактора (meta нужен ему для
title-бонуса doc 04 §5), поэтому ExtractionPlan root здесь ещё нет: источники, ссылающиеся на
«root» (date #3 ``<time>``, lead_image «крупное содержимое-изображение root»), резолвятся по
``body`` — это ровно их fallback-ветка из doc 07 §1.

Принятые интерпретации (см. docs/progress.md «Отклонения»):
- JSON-LD headline/description/image/dateModified парсятся (§2), но в поля title/description/
  lead_image НЕ подставляются: таблица приоритетов doc 07 §1 для этих полей их не перечисляет
  («первый непустой выигрывает» строго по списку). JSON-LD питает только byline (author),
  date (datePublished) и sitename (publisher.name — «sitename fallback»).
- lead_image: og:image → иначе первое содержимое-изображение body с width_hint ≥ 120 (max);
  полная эвристика decorative=False из doc 06 A3 отнесена к S4 (_images). Добавление в catalog
  с kind='lead' — зона пайплайна/S4, здесь только lead_image_url.
- date: первый НЕПУСТОЙ источник выигрывает; если он невалиден по диапазону → BAD_DATE + ''
  (без fall-through на более низкий приоритет) — консистентно с «первый непустой» для всех полей.
"""
from __future__ import annotations

import datetime as _dt
import html as _html
import json
import re
from typing import Iterator, Optional

from ._contract import Metadata, Warning
from ._dom import DomBuildResult, Node
from ._patterns import (DATE_DMY_RE, DATE_ISO_RE, DATE_RU_MONTH_RE, DATE_URL_RE,
                        IMG_FILENAME_SIZE_RE, RU_MONTHS, SRCSET_WIDTH_RE, TITLE_SEPARATORS_RE)
from ._safe import clean_text
from ._util import absolutize, collapse_ws, dim

# ---------------------------------------------------------------- константы (doc 07)

# Типы JSON-LD-узлов, которые нас интересуют (§2): «@type, содержащим …».
_JSONLD_TYPE_KEYWORDS = ("article", "blogposting", "newsarticle", "techarticle",
                         "recipe", "webpage")
_MAIN_ENTITY_MAX_DEPTH = 3          # mainEntity рекурсивно, глубина ≤3 (§2)

# Порог «крупного» содержимого-изображения для lead_image fallback (px).
_LEAD_IMG_MIN_WIDTH = 120

# Ограничение длины byline по class/id-эвристике (§1 п.4).
_BYLINE_CLASS_MAX = 60

# Разделитель сегментов <title> при очистке (§3): правый(е) сегмент(ы) короче этого порога.
_TITLE_TAIL_MAX = 40


# ---------------------------------------------------------------- meta-теги (head)

def _collect_meta(root: Node) -> dict[str, str]:
    """Все <meta>: ключ = lower(property|name), значение = content; первый непустой выигрывает."""
    out: dict[str, str] = {}
    for el in root.iter_elems("meta"):
        key = (el.attr("property") or el.attr("name")).strip().lower()
        val = collapse_ws(el.attr("content"))
        if key and val and key not in out:
            out[key] = val
    return out


def _extras(meta: dict[str, str]) -> dict[str, str]:
    """Whitelist extras (§1): все og:*, twitter:card, keywords; значения ≤300 chars."""
    ex: dict[str, str] = {}
    for k, v in meta.items():
        if k.startswith("og:") or k == "twitter:card" or k == "keywords":
            if len(v) > 300:
                v = v[:299].rstrip() + "\u2026"
            ex[k] = v
    return ex


# ---------------------------------------------------------------- <title> (§3)

# Разделитель в <title>: «|», «•», «·», «»» — всегда; «-», «–», «—», «/», «:», «>» — только с
# пробелами вокруг (иначе «COVID-19», «Wi-Fi», «и/или» — не разделители).
_TITLE_SEP_RE = re.compile(r"\s+[-–—/:>]\s+|\s*[|•·»]\s*")


def _clean_title(raw_title: str, og_site_name: str) -> tuple[str, bool]:
    """Очистка <title> (§3). Возвращает (title, was_cut).

    Отрезается только сегмент с названием сайта (og:site_name) — в конце («Статья — Хабр»,
    «A | B | Habr» → «A | B») или в начале («Habr | Статья»). Иначе заголовок как есть."""
    raw = collapse_ws(raw_title)
    if not raw or not og_site_name:
        return raw, False
    site = og_site_name.strip().lower()
    seps = list(_TITLE_SEP_RE.finditer(raw))
    if not seps:
        return raw, False
    last = seps[-1]
    tail = raw[last.end():].strip()
    if tail and len(tail) < _TITLE_TAIL_MAX and tail.lower() == site:
        head = raw[:last.start()].strip()
        if head:
            return head, True
    first = seps[0]
    lead = raw[:first.start()].strip()
    if lead and len(lead) < _TITLE_TAIL_MAX and lead.lower() == site:
        rest = raw[first.end():].strip()
        if rest:
            return rest, True
    return raw, False


# ---------------------------------------------------------------- JSON-LD (§2)

def _jsonld_author(value: object) -> str:
    """author (string | {name} | list) → «имя» или «A, B»."""
    if value is None:
        return ""
    if isinstance(value, str):
        return collapse_ws(_html.unescape(value))
    if isinstance(value, dict):
        n = value.get("name")
        return collapse_ws(_html.unescape(n)) if isinstance(n, str) else ""
    if isinstance(value, list):
        names = [nm for nm in (_jsonld_author(it) for it in value) if nm]
        return ", ".join(names)
    return ""


def _type_matches(node: dict) -> bool:
    t = node.get("@type")
    types = t if isinstance(t, list) else ([t] if t is not None else [])
    for x in types:
        s = str(x).lower()
        if any(kw in s for kw in _JSONLD_TYPE_KEYWORDS):
            return True
    return False


def _iter_article_nodes(obj: object, depth: int = 0) -> Iterator[dict]:
    """Все article-узлы (§2): @graph / корневой list[] / сам корневой dict; mainEntity ≤3."""
    if obj is None or depth > _MAIN_ENTITY_MAX_DEPTH:
        return
    if isinstance(obj, list):
        for it in obj:
            yield from _iter_article_nodes(it, depth + 1)
        return
    if not isinstance(obj, dict):
        return
    graph = obj.get("@graph")
    if isinstance(graph, list):
        for item in graph:
            yield from _iter_article_nodes(item, depth + 1)
        return
    # сам узел (корневой или из @graph/list)
    if _type_matches(obj):
        yield obj
    me = obj.get("mainEntity")
    if me is not None:
        yield from _iter_article_nodes(me, depth + 1)


_JSONLD_MAX_NESTING = 64


def _json_nesting_ok(raw: str, limit: int) -> bool:
    """Глубина вложенности [ { без разбора (строки учитываются). Глубже limit — не парсим:
    json.loads на «[[[[…» уходит в RecursionError (F3/S3)."""
    depth = 0
    in_str = False
    esc = False
    for ch in raw:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > limit:
                return False
        elif ch in "]}":
            depth -= 1
    return True


def _parse_jsonld(tree: DomBuildResult, warnings: list[Warning],
                  max_chars: int = 0) -> dict[str, str]:
    """Собрать из всех ld+json-скриптов поля, маппингующиеся в Metadata (§2).

    Возвращает {'author':…, 'date_published':…, 'sitename':…} (первый непустой выигрывает).
    Слишком большой или слишком глубокий скрипт — META_JSONLD_BROKEN, не исключение."""
    found: dict[str, str] = {}
    for raw in tree.json_ld_scripts:
        if max_chars and len(raw) > max_chars:
            warnings.append(Warning("META_JSONLD_BROKEN", f"JSON-LD длиннее {max_chars} символов"))
            continue
        if not _json_nesting_ok(raw, _JSONLD_MAX_NESTING):
            warnings.append(Warning("META_JSONLD_BROKEN",
                                    f"JSON-LD глубже {_JSONLD_MAX_NESTING} уровней"))
            continue
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError, RecursionError):
            warnings.append(Warning("META_JSONLD_BROKEN", "битый JSON-LD"))
            continue
        for node in _iter_article_nodes(obj):
            if not found.get("author"):
                a = _jsonld_author(node.get("author"))
                if a:
                    found["author"] = a
            if not found.get("date_published"):
                dp = node.get("datePublished")
                if isinstance(dp, str) and dp.strip():
                    found["date_published"] = dp.strip()
            if not found.get("sitename"):
                pub = node.get("publisher")
                if isinstance(pub, dict):
                    pn = pub.get("name")
                    if isinstance(pn, str) and pn.strip():
                        found["sitename"] = collapse_ws(_html.unescape(pn))
    return found


# ---------------------------------------------------------------- даты (§4)

def _valid_ymd(year: int, month: int, day: int) -> bool:
    """Реальная календарная дата в правдоподобном диапазоне (30 февраля и год 0000 — нет)."""
    if not (1900 <= year <= 2100):
        return False
    try:
        _dt.date(year, month, day)
    except ValueError:
        return False
    return True


def _parse_date(raw: str) -> Optional[str]:
    """Парсер дат (§4): ISO / DD.MM.YYYY / «D месяца YYYY» → 'YYYY-MM-DD' (+время). None если нет."""
    s = collapse_ws(raw)
    if not s:
        return None

    m = DATE_ISO_RE.search(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _valid_ymd(y, mo, d):
            out = f"{y:04d}-{mo:02d}-{d:02d}"
            if m.group(4) is not None:
                hh, mm = int(m.group(4)), int(m.group(5))
                if 0 <= hh < 24 and 0 <= mm < 60:
                    out += f"T{hh:02d}:{mm:02d}"
                    if m.group(6) is not None and 0 <= int(m.group(6)) < 60:
                        out += f":{int(m.group(6)):02d}"
            return out

    m = DATE_DMY_RE.search(s)   # DD.MM.YYYY (RU домен): день.месяц.год
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _valid_ymd(y, mo, d):
            return f"{y:04d}-{mo:02d}-{d:02d}"

    m = DATE_RU_MONTH_RE.search(s)   # «18 апреля 2025» (месяц с падежом → номер из RU_MONTHS)
    if m:
        d, month_name, y = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        mo = RU_MONTHS.get(month_name)
        if mo is not None and _valid_ymd(y, mo, d):
            return f"{y:04d}-{mo:02d}-{d:02d}"

    return None


def _parse_url_date(base_url: str) -> Optional[str]:
    """URL-паттерн даты (§4 п.3), низкий приоритет."""
    m = DATE_URL_RE.search(base_url or "")
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    d = int(m.group(3)) if m.group(3) else 1
    if _valid_ymd(y, mo, d):
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def _first_time_datetime(body: Optional[Node]) -> str:
    """Первый <time datetime> в body (fallback date #3; plan root на моменте meta ещё нет)."""
    if body is None:
        return ""
    for t in body.iter_elems("time"):
        dt = collapse_ws(t.attr("datetime"))
        if dt:
            return dt
    return ""


def _microdata_updated(body: Optional[Node]) -> str:
    """date #4: «ins/updated» микроразметка — itemprop dateModified/dateCreated или <ins datetime>."""
    if body is None:
        return ""
    for el in body.iter_elems():
        if el.tag is None or el.dropped:
            continue
        ip = {x.strip().lower() for x in (el.attr("itemprop") or "").split()}
        if {"datemodified", "datecreated"} & ip:
            dt = collapse_ws(el.attr("datetime")) or collapse_ws(el.ntext())
            if dt:
                return dt
    for el in body.iter_elems("ins"):
        dt = collapse_ws(el.attr("datetime"))
        if dt:
            return dt
    return ""


def _resolve_date(jsonld: dict[str, str], meta: dict[str, str], body: Optional[Node],
                  base_url: str, warnings: list[Warning]) -> str:
    """date (§1): JSON-LD → article:published_time → <time> в body → ins/updated → URL."""
    raw = (jsonld.get("date_published")
           or meta.get("article:published_time", "")
           or _first_time_datetime(body)
           or _microdata_updated(body))
    if not raw:
        return _parse_url_date(base_url) or ""
    parsed = _parse_date(raw)
    if parsed is None:
        warnings.append(Warning("BAD_DATE", f"не распарсится дата: {raw[:60]}"))
        return ""
    return parsed


# ---------------------------------------------------------------- byline (§1)

_BYLINE_CLASS_RE = re.compile(r"(?i)\b(author|byline|.by-line)\b")


def _resolve_byline(jsonld: dict[str, str], meta: dict[str, str], body: Optional[Node]) -> str:
    """byline (§1): JSON-LD author → meta author/article:author/DC.creator → itemprop=author
    (первый) → элемент с class/id по regex (≤60 chars)."""
    if jsonld.get("author"):
        return jsonld["author"]

    for key in ("author", "article:author", "dc.creator"):
        v = meta.get(key, "")
        if v:
            return collapse_ws(v)

    if body is not None:
        for el in body.iter_elems():
            if el.tag is None or el.dropped:
                continue
            ip = {x.strip().lower() for x in (el.attr("itemprop") or "").split()}
            if "author" in ip:
                txt = collapse_ws(el.ntext())
                if txt:
                    return txt

        for el in body.iter_elems():
            if el.tag is None or el.dropped:
                continue
            sig = (el.id() + " " + " ".join(el.classes()))
            if _BYLINE_CLASS_RE.search(sig):
                txt = collapse_ws(el.ntext())
                if txt and len(txt) <= _BYLINE_CLASS_MAX:
                    return txt
    return ""


# ---------------------------------------------------------------- lead_image (§1)

def _img_width_hint(img: Node) -> int:
    """Подсказка ширины (attr width / srcset '…Nw' / '-WxH-' в имени)."""
    w = 0
    w = max(w, dim(img.attr("width")))
    ss = img.attr("srcset") or img.attr("data-srcset")
    if ss:
        for m in SRCSET_WIDTH_RE.finditer(ss):
            w = max(w, dim(m.group(1)))
    src = img.attr("src") or img.attr("data-src")
    if src:
        m = IMG_FILENAME_SIZE_RE.search(src)
        if m:
            w = max(w, dim(m.group(1)))
    return w


def _resolve_lead_image(meta: dict[str, str], body: Optional[Node], base_url: str) -> str:
    """lead_image (§1): og:image → иначе первое крупное содержимое-изображение body (max width)."""
    og = meta.get("og:image", "")
    if og:
        return absolutize(og, base_url) or og.strip()

    best_w, best_src = 0, ""
    if body is not None:
        for img in body.iter_elems("img"):
            src = collapse_ws(img.attr("src") or img.attr("data-src"))
            if not src:
                continue
            w = _img_width_hint(img)
            if w >= _LEAD_IMG_MIN_WIDTH and w > best_w:
                best_w, best_src = w, src
    return absolutize(best_src, base_url) or best_src


# ---------------------------------------------------------------- lang (§1)

def _resolve_lang(root: Node) -> str:
    """lang: <html lang>, нормализация (ru-RU → ru)."""
    html_el = root.find_first("html")
    raw = collapse_ws(html_el.attr("lang")) if html_el is not None else ""
    return raw.split("-")[0].strip().lower()


# ---------------------------------------------------------------- публичный вход

def extract_metadata(tree: DomBuildResult, base_url: str,
                     max_jsonld_chars: int = 0) -> tuple[Metadata, list[Warning]]:
    """L4: извлечь Metadata из <head>/JSON-LD/микроразметки (doc 07). Чистая функция."""
    warnings: list[Warning] = []
    root = tree.root
    body = tree.body()

    meta = _collect_meta(root)
    jsonld = _parse_jsonld(tree, warnings, max_jsonld_chars)

    # --- title (§1): og:title → <title>+очистка §3 → twitter:title --------------
    # только <title> документа (в <head>): <title> внутри <svg>-иконки в теле — не заголовок
    head = root.find_first("head")
    raw_title_el = head.find_first("title") if head is not None else None
    raw_title = collapse_ws(raw_title_el.ntext()) if raw_title_el is not None else ""
    og_site_name = meta.get("og:site_name", "")
    cleaned_title, _was_cut = _clean_title(raw_title, og_site_name)

    title = meta.get("og:title", "") or cleaned_title or meta.get("twitter:title", "")

    # --- sitename (§1): og:site_name → последний сегмент отсечённого <title> → JSON-LD publisher.name ----
    sitename = og_site_name
    if not sitename and _was_cut:
        tail_segs = [s.strip() for s in _TITLE_SEP_RE.split(raw_title)]
        last = tail_segs[-1] if tail_segs else ""
        if last:
            sitename = last
    if not sitename:
        sitename = jsonld.get("sitename", "")   # §2 publisher.name → sitename fallback

    # --- description (§1): og:description → meta[name=description] → twitter ----
    description = (meta.get("og:description", "")
                   or meta.get("description", "")
                   or meta.get("twitter:description", ""))

    byline = _resolve_byline(jsonld, meta, body)
    date = _resolve_date(jsonld, meta, body, base_url, warnings)
    lang = _resolve_lang(root)
    lead_image = _resolve_lead_image(meta, body, base_url)

    # F5: метаданные тоже уходят в контекст модели (front matter) — без невидимых/bidi/
    # одиночных суррогатов (последние ещё и ломают кодирование в UTF-8)
    title, byline, sitename, description = (clean_text(x) for x in
                                            (title, byline, sitename, description))
    md = Metadata(
        title=title,
        byline=byline,
        date=date,
        sitename=sitename,
        description=description,
        lang=lang,
        lead_image_url=lead_image,
        extras={clean_text(k): clean_text(v) for k, v in _extras(meta).items()},
    )
    return md, warnings


__all__ = ["extract_metadata"]
