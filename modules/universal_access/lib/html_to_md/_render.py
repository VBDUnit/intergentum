# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_render — Markdown renderer: visitor по DOM-поддереву (doc 05, слой L2d).

Реализует ПОЛНОЕ покрытие таблицы тегов doc 05 §2, escaping §5, post-processing §6,
ref-ссылки §7, front matter §8 и контракт robust'ности §9.

Модель вывода «блоки» (§1): renderer produces blocks separated by blank lines; inline runs
inside a block joined per doc 02 §4 (граница с whitespace → один пробел, иначе конкатенация).

Обратная связь с images ТОЛЬКО через LinkRewriter (Callable[[str], str]) и callback
on_image(ImageRef) — модуль НЕ импортирует _images (граф docs/01 §2, без циклов).
"""
from __future__ import annotations

import re
from typing import Callable, Optional
from urllib.parse import urlparse

from ._contract import ExtractOptions, ImageRef, Metadata, Warning
from ._version import LIB_VERSION
from ._dom import Node, VOID
from ._safe import (clean_text, code_span, escape_label, escape_line_start, escape_text,
                    escape_title, max_backtick_run, safe_url)
from ._srcset import select_img_src
from ._util import absolutize, collapse_ws

# ---------------------------------------------------------------- константы (doc 05)

_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BOLD = frozenset({"b", "strong"})
_EM = frozenset({"i", "em", "cite", "var", "dfn"})
_STRIKE = frozenset({"del", "strike"})
_DROP_SEMANTIC = frozenset({"sub", "sup", "mark", "kbd", "bdi", "bdo",
                            "ruby", "span", "font", "small", "samp", "tt",
                            "nobr", "big", "wbr"})

_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "summary",
    "table", "ul", "video", "audio", "iframe", "embed", "object",
})

_MEDIA_TAGS = frozenset({"video", "audio", "iframe", "embed", "object"})
_TABLE_SECTIONS = frozenset({"thead", "tbody", "tfoot"})
_CELL_TAGS = frozenset({"td", "th"})

# §2: pre fence lang regex
_LANG_RE = re.compile(r"(?:lang|language)-([A-Za-z0-9+#._\-]+)")

# §5: экранирование текста — в _safe (escape_text / escape_line_start)

# §6: post-processing regex'ы
_NSP_RE = re.compile("\u00A0")
_ZERO_WIDTH_RE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u061c\u180e\u034f]")
_SOFT_HYPHEN_RE = re.compile("\u00AD")
_MULTI_SPACE_RE = re.compile(r" {2,}")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

# §6: leading-whitespace строк (indent вложенных списков §2) — не «внутри строки», защищаем
_LEADING_WS_RE = re.compile(r"^[ \t]+", flags=re.M)

_WS_INLINE_RE = re.compile(r"\s+")
_HAS_WORD_RE = re.compile(r"[^\W_]")
_UNESC_LINK_RE = re.compile(r"(?<!\\)\]\(")       # «](» нашей разметки, не экранированное
_DISPLAYSTYLE_RE = re.compile(r"\{\\displaystyle\s*(.*)\}", re.S)
_DOUBLE_BR_RE = re.compile("[ \t]*\x00(?:[ \t]*\x00)+[ \t]*")

_IMG_SCHEMES = frozenset({"http", "https"})
from ._safe import SAFE_LINK_SCHEMES as SAFE_LINK_SCHEMES_R  # noqa: E402

# HTML-режим таблиц (§4, F4): что можно оставить тегом, какие атрибуты
_HTML_TABLE_TAGS = frozenset({
    "table", "caption", "colgroup", "col", "thead", "tbody", "tfoot", "tr", "th", "td",
    "a", "img", "b", "strong", "i", "em", "code", "br", "sub", "sup", "s", "del", "ul", "ol",
    "li", "p",
})
_HTML_TABLE_ATTRS = frozenset({"colspan", "rowspan", "align", "valign", "scope", "headers",
                               "abbr", "alt", "title", "span", "start"})


def _html_escape(text: str, quote: bool = False) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if quote:
        text = text.replace('"', "&quot;").replace("'", "&#39;")
    return text


# Внутренние placeholder'ы (заменяются в конце render() до post-processing)
_BR_PH = "\x00"          # line break (§2 br / §6 protected two-space)
_FENCE_START_PH = "\x01"  # начало fenced code block (§6 protected range)
_FENCE_END_PH = "\x02"    # конец fenced code block


# ---------------------------------------------------------------- escaping (doc 05 §5)

def escape_md(text: str, *, in_table_cell: bool = False, at_block_start: bool = False) -> str:
    """Экранирование markdown-спецсимволов текста (doc 05 §5, правила F4 — см. _safe).

    snake_case выживает; `*` экранируется всегда; `_` — если не внутри слова.
    at_block_start — текст в начале строки (заголовки/списки/цитаты/таблицы/setext).
    in_table_cell — дополнительно `|`."""
    if not text:
        return ""
    out = escape_text(text)
    if at_block_start:
        out = escape_line_start(out)
    if in_table_cell:
        out = out.replace("|", "\\|")
    return out


class _Txt(str):
    """Метка: часть inline-сборки, пришедшая из текста страницы (уже escape_text).

    _smart_join экранирует её начало, если она оказалась в начале строки."""
    __slots__ = ()


def _text_part(raw: str) -> str:
    t = _WS_INLINE_RE.sub(" ", raw or "")
    return _Txt(escape_text(t)) if t else ""


# ---------------------------------------------------------------- post-processing (doc 05 §6)

def _hygiene(text: str) -> str:
    """§6: nbsp → пробел; невидимые/bidi и мягкий перенос — вон (и в коде тоже)."""
    text = _NSP_RE.sub(" ", text)
    text = _ZERO_WIDTH_RE.sub("", text)
    return _SOFT_HYPHEN_RE.sub("", text)


def _post_process(md: str, protected_ranges=None) -> str:
    """Совместимость: §6 для готовой строки без fence-маркеров (внутренний API тестов)."""
    md = _MULTI_NEWLINE_RE.sub("\n\n", _hygiene(md or "")).rstrip("\n")
    return md + "\n" if md else ""


# ---------------------------------------------------------------- front matter (doc 05 §8)

def _yaml_escape(value: str) -> str:
    """YAML-safe: значения всегда в двойных кавычках; перенос строк схлопнут."""
    v = clean_text(value).replace("\\", "\\\\").replace('"', '\\"')
    v = re.sub(r"\s+", " ", v)
    return f'"{v}"'


def build_front_matter(meta: Metadata, base_url: str, confidence: float) -> str:
    """Front matter §8: YAML-safe; только непустые поля + confidence/extractor."""
    lines = ["---"]
    if meta.title:
        lines.append(f"title: {_yaml_escape(meta.title)}")
    if base_url:
        lines.append(f"url: {_yaml_escape(base_url)}")
    if meta.byline:
        lines.append(f"byline: {_yaml_escape(meta.byline)}")
    if meta.date:
        lines.append(f"date: {_yaml_escape(meta.date)}")
    if meta.sitename:
        lines.append(f"sitename: {_yaml_escape(meta.sitename)}")
    if meta.description:
        lines.append(f"description: {_yaml_escape(meta.description)}")
    lines.append(f"confidence: {confidence:.2f}")
    lines.append(f"extractor: html_to_md/{LIB_VERSION}")
    lines.append("---")
    return "\n".join(lines)


# ---------------------------------------------------------------- inline join (doc 02 §4)

def _smart_join(parts: list[str], line_start: bool = True) -> str:
    """Склейка inline-частей по правилу doc 02 §4: граница с whitespace → один пробел,
    иначе конкатенация. Placeholder br (_BR_PH) — hard break без добавления пробела.

    F4: текст страницы (_Txt), оказавшийся в начале строки, экранируется escape_line_start.
    «Начало строки» — после <br> всегда; в самом начале — только если line_start (сборка
    блока). При line_start=False (содержимое inline-элемента) начало не экранируется, а
    результат помечается _Txt — решать будет внешняя сборка, которая знает, где строка.

    Линейно: куски копятся в списке, «хвост» результата отслеживается без пересборки строки."""
    out: list[str] = []
    empty = True          # в out пока ничего, кроме пробелов
    last = ""             # последний символ результата ("" — пусто)
    raw_start = False
    for p in parts:
        if not p:
            continue
        after_br = last == _BR_PH
        if isinstance(p, _Txt):
            body = p.lstrip(" ")
            if not body:                                 # одни пробелы
                if after_br:
                    continue
                if last and last != " ":
                    out.append(" ")
                    last = " "
                elif not last:
                    out.append(" ")
                    last = " "
                continue
            if after_br or (empty and line_start):
                p = p[:len(p) - len(body)] + escape_line_start(body)
            elif empty:
                raw_start = True
        if p == _BR_PH:
            while out and out[-1].endswith(" "):         # пробелы перед <br> — вон
                out[-1] = out[-1].rstrip(" ")
                if not out[-1]:
                    out.pop()
                else:
                    break
            out.append(_BR_PH)
            last = _BR_PH
            empty = False
            continue
        if after_br:
            p = p.lstrip(" ")
            if not p:
                continue
        elif last and (last.isspace() or p[0].isspace()):
            if last.isspace():
                p = p.lstrip(" ")
                if not p:
                    continue
            else:
                p = " " + p.lstrip(" ")
        out.append(p)
        last = p[-1]
        if p.strip(" "):
            empty = False
    result = "".join(out)
    return _Txt(result) if raw_start and not line_start else result


# ---------------------------------------------------------------- Renderer

class Renderer:
    """Visitor по DOM-поддереву (root передаётся из пайплайна).

    Состояние: блок-буфер, стек списков, таблица ref-ссылок (§7), счётчик картинок,
    protected ranges для post-processing (§6). dropped=True узлы пропускаются целиком.
    """

    def __init__(self, opt: ExtractOptions, *, base_url: str = "",
                 link_rewriter: Optional[Callable[[str], str]] = None,
                 on_image: Optional[Callable[[ImageRef], None]] = None,
                 title: str = ""):
        self.opt = opt
        self.title = title or ""
        self._title_shift = 0
        self._in_link = False
        self._sib_cache: dict[int, tuple] = {}
        self._em_cache: dict[int, str] = {}
        self.base_url = base_url
        self.link_rewriter = link_rewriter or (lambda u: u)
        self.on_image = on_image

        # Состояние
        self._blocks: list[str] = []
        self._list_stack: list[tuple[str, int]] = []  # [(tag, start)]
        self._ref_links: dict[str, int] = {}         # url -> label number (§7)
        self._image_counter: int = 0
        self._warnings: list[Warning] = []

    def render(self, root: Node) -> str:
        """Рендерит поддерево от root в markdown-строку (валидный UTF-8 str)."""
        if root is None or root.dropped:
            return ""
        self._inject_title(root)
        try:
            self._render_children_blocks(root)
        except Exception as exc:  # §9: renderer не бросает никогда
            self._warnings.append(Warning("RENDER_NODE_FAILED", f"root: {exc!r}"))

        md = "\n\n".join(self._blocks)

        # Ref-ссылки в хвосте (§7) — до замены placeholder'ов (не содержат их)
        if self.opt.link_style == "ref" and self._ref_links:
            ref_defs = [f"[{num}]: {url}" for url, num in
                        sorted(self._ref_links.items(), key=lambda t: t[1])]
            md += "\n\n" + "\n".join(ref_defs)

        return self._finalize(md)

    @property
    def warnings(self) -> list[Warning]:
        return self._warnings

    def _inject_title(self, root: Node) -> None:
        """doc 05 §3 / doc 04 §6: в контенте нет hn, есть title и include_title →
        первым блоком `# {title}`, прочие уровни +1 (в контенте их нет, но для единообразия)."""
        if not (self.opt.include_title and self.title.strip()):
            return
        if any(not h.dropped for h in root.iter_elems(tuple(_HEADING_TAGS))):
            return
        text = escape_line_start(escape_label(clean_text(self.title)))
        level = 1 + self.opt.heading_offset
        self._emit_block("#" * level + " " + text if 1 <= level <= 6 else f"**{text}**")
        self._title_shift = 1

    # ================================================================ PLACEHOLDERS (§6)

    def _finalize(self, md: str) -> str:
        """Маркеры → markdown + §6, одним линейным проходом.

        Строка режется по маркерам fenced-блоков: код внутри ограждения не меняется (кроме
        §6-гигиены символов), снаружи — переводы строк по break_style и схлопывание пустых
        строк. Никакого учёта позиций — нечему съезжать."""
        out: list[str] = []
        pos = 0
        n = len(md)
        while pos <= n:
            s_ = md.find(_FENCE_START_PH, pos)
            if s_ == -1:
                out.append(self._finish_text(md[pos:]))
                break
            e_ = md.find(_FENCE_END_PH, s_ + 1)
            if e_ == -1:                                 # непарный маркер (не должно быть)
                out.append(self._finish_text(md[pos:s_] + md[s_ + 1:]))
                break
            out.append(self._finish_text(md[pos:s_]))
            out.append(md[s_ + 1:e_])                    # код — байт в байт как огорожен
            pos = e_ + 1
        res = "".join(out).strip("\n")
        return res + "\n" if res.strip() else ""

    def _finish_text(self, t: str) -> str:
        """Вне кода: остаточные <br> (обычно их уже раскрыл _emit_block) и пустые строки.
        Символы НЕ меняются: всё экранирование сделано по окончательному тексту, любая
        правка после него могла бы снова собрать разметку (урок: `\u00ad` между бэктиками)."""
        if not t:
            return t
        t = self._breaks(t)
        return _MULTI_NEWLINE_RE.sub("\n\n", t)

    def _breaks(self, t: str) -> str:
        """<br> → перевод строки по break_style; <br><br> (с пробелами между) — граница
        абзаца. Линейно, без regex по рядам пробелов."""
        if _BR_PH not in t:
            return t
        brk = {"two_space": "  \n", "backslash": "\\\n"}.get(self.opt.break_style, "\n")
        pieces = t.split(_BR_PH)
        out = [pieces[0].rstrip(" \t")]
        i = 1
        while i < len(pieces):
            j = i
            while j < len(pieces) - 1 and not pieces[j].strip(" \t"):
                j += 1                                   # подряд идущие <br>
            sep = "\n\n" if j > i else brk
            nxt = pieces[j].lstrip(" \t")
            if j < len(pieces) - 1:
                nxt = nxt.rstrip(" \t")
            out.append(sep + nxt)
            i = j + 1
        return "".join(out)

    # ================================================================ BLOCK CONTEXT (§1)

    def _emit_block(self, text: str) -> None:
        """Добавить блок в буфер (если непустой после strip). <br> раскрываются здесь, ДО того
        как список/цитата расставят отступы и `> `: каждая строка получает свой префикс."""
        if _FENCE_START_PH not in text:
            text = self._breaks(text)
        stripped = text.strip()
        if stripped:
            self._blocks.append(stripped)

    def _render_children_blocks(self, node: Node, children=None) -> None:
        """Block-контекст (§1): итерируем children узла, производим блоки.

        inline-элемент/текст накапливаем в текущий paragraph; block-элемент — flush
        paragraph и обрабатываем как блок."""
        para_parts: list[str] = []

        def flush_para() -> None:
            if para_parts:
                self._emit_block(_smart_join(para_parts))
                para_parts.clear()

        for child in (node.children if children is None else children):
            if child.dropped:
                continue

            if child.tag is None:
                t = _text_part(child.text)
                if t:
                    para_parts.append(t)
                continue

            if not self._is_block(child):
                s = self._render_inline(child)
                if s:
                    para_parts.append(s)
                continue

            flush_para()
            mark = len(self._blocks)
            try:
                self._handle_block_element(child)
            except Exception as exc:  # §9: RENDER_NODE_FAILED + children продолжаются
                del self._blocks[mark:]
                self._warnings.append(Warning("RENDER_NODE_FAILED", f"<{child.tag}>: {exc!r}"))
                try:
                    self._render_children_blocks(child)
                except Exception as exc2:
                    self._warnings.append(Warning("RENDER_NODE_FAILED",
                                                  f"<{child.tag}> children: {exc2!r}"))

        flush_para()

    @staticmethod
    def _is_block(node: Node) -> bool:
        """block, если тег из _BLOCK_TAGS или среди детей есть block (§2 «неизвестный тег»)."""
        if node.tag in _BLOCK_TAGS:
            return True
        return any(gc.tag is not None and gc.tag in _BLOCK_TAGS
                   for gc in node.children if not gc.dropped)

    def _capture(self, fn, *args) -> list[str]:
        """Выполнить рендер и забрать произведённые им блоки (без копирования буфера)."""
        mark = len(self._blocks)
        fn(*args)
        new = self._blocks[mark:]
        del self._blocks[mark:]
        return new

    def _handle_block_element(self, node: Node) -> None:
        """Dispatch block-элемента по тегу (таблица doc 05 §2)."""
        tag = node.tag
        if tag is None or node.dropped:
            return

        if tag == "a":
            self._render_block_link(node)
        elif tag == "p":
            self._render_p(node)
        elif tag in _HEADING_TAGS:
            self._render_heading(node)
        elif tag == "pre":
            self._render_pre(node)
        elif tag in ("ul", "ol"):
            self._render_list(node)
        elif tag == "dl":
            self._render_dl(node)
        elif tag == "blockquote":
            self._render_blockquote(node)
        elif tag == "hr":
            self._emit_block("---")
        elif tag == "table":
            self._render_table(node)
        elif tag in ("figure",):
            # figure → блоки детей (§2)
            self._render_children_blocks(node)
        elif tag == "figcaption":
            text = self._collect_inline(node)
            if text.strip():
                marker = self.opt.em_marker
                self._emit_block(f"{marker}{text}{marker}")
        elif tag in _MEDIA_TAGS:
            self._render_media(node)
        elif tag == "details":
            self._render_details(node)
        elif tag == "summary":
            # summary вне details — как обычный блок (жирный, §2)
            text = self._collect_inline(node)
            if text.strip():
                self._emit_block(f"**{text}**")
        else:
            # Неизвестный тег / контейнер (div, section, article, main, nav, header...):
            # block — если содержит block-детей; иначе inline-текст (§2)
            has_block = any(
                c.tag is not None and c.tag in _BLOCK_TAGS for c in node.children if not c.dropped
            )
            if has_block:
                self._render_children_blocks(node)
            else:
                text = self._collect_inline(node)
                if text.strip():
                    self._emit_block(text)

    # ================================================================ BLOCK RENDERERS (§2)

    def _render_p(self, node: Node) -> None:
        """p → блок-абзац. Пропускаем только абзацы без букв/цифр и без картинок
        (разделители «·», «|», пустые)."""
        inline_text = self._collect_inline(node)
        if not inline_text.strip():
            return
        if not _HAS_WORD_RE.search(inline_text) and node.find_first("img") is None:
            return
        self._emit_block(inline_text)

    def _render_heading(self, node: Node) -> None:
        """h1..h6 → #*level+shift; ATX всегда; closing # нет. §3 remap."""
        level = int(node.tag[1])
        new_level = level + self.opt.heading_offset + self._title_shift
        text = self._collect_inline(node).replace(_BR_PH, " ").strip()
        if not text.strip():
            return
        # хвост «… #» — закрывающая последовательность ATX, парсер её съест
        text = re.sub(r"(^|\s)(#+)$", lambda m: m.group(1) + "\\" + m.group(2), text)
        if new_level < 1 or new_level > 6:
            # за пределы → жирный абзац (§3)
            self._emit_block(f"**{text}**")
        else:
            self._emit_block("#" * new_level + " " + text)

    def _render_pre(self, node: Node) -> None:
        """pre → блок fence. Код — весь текст pre (все <code>, текст вне них, <br> → \\n);
        lang из class pre или первого code; первый перевод строки после <pre> срезается
        (как в HTML). Ограждение — бэктики длиннее любого ряда внутри (§2, F4)."""
        code_node = node.find_first("code")
        raw_code = self._pre_text(node)
        if raw_code.startswith("\r\n"):
            raw_code = raw_code[2:]
        elif raw_code.startswith("\n"):
            raw_code = raw_code[1:]
        cls = " ".join(node.classes())
        if code_node is not None:
            cls = " ".join(code_node.classes()) + " " + cls

        m = _LANG_RE.search(cls)
        lang = m.group(1) if m else ""
        raw_code = raw_code.rstrip("\n").replace("\r\n", "\n").replace("\r", "\n")
        if not raw_code.strip():
            return

        # Ограждение бэктиками на один длиннее любого ряда внутри: ни одна строка кода не
        # может его закрыть. (Тильды не годятся: код может содержать строку «~~~».)
        fence = "`" * max(3, max_backtick_run(raw_code) + 1)

        block = f"{fence}{lang}\n{raw_code}\n{fence}"
        # fenced code — защищённый сегмент (§6): оборачиваем в маркеры
        self._emit_block(_FENCE_START_PH + block + _FENCE_END_PH)

    @staticmethod
    def _pre_text(node: Node) -> str:
        parts: list[str] = []

        def rec(n: Node) -> None:
            for c in n.children:
                if c.dropped:
                    continue
                if c.tag is None:
                    parts.append(c.text or "")
                elif c.tag == "br":
                    parts.append("\n")
                else:
                    rec(c)
        rec(node)
        return "".join(parts)

    def _max_consecutive(text: str, ch: str) -> int:
        max_run = cur = 0
        for c in text:
            if c == ch:
                cur += 1
                max_run = max(max_run, cur)
            else:
                cur = 0
        return max_run

    def _render_list(self, node: Node) -> None:
        """ul/ol → - / N. ; вложенность — отступом на ширину маркера (не меньше
        list_indent), так что вложенный список/код/цитата остаются внутри пункта (§2).

        li, обёрнутые в div/span, достаются; список прямо внутри списка пристёгивается к
        предыдущему пункту; голый текст в списке — отдельный пункт. ol start/reversed."""
        tag = node.tag
        entries = self._list_entries(node)
        if not entries:
            return
        count = sum(1 for kind, _ in entries if kind == "li")
        reversed_ = tag == "ol" and "reversed" in node.attrs
        start = count if reversed_ else 1
        if tag == "ol":
            try:
                start = int((node.attr("start") or "").strip())
            except (ValueError, TypeError):
                pass
        step = -1 if reversed_ else 1

        self._list_stack.append((tag, start))
        items: list[str] = []
        try:
            for kind, n in entries:
                if kind == "li":
                    content = self._render_li_content(n)
                    if content.strip():
                        items.append(content)
                elif kind == "text":
                    items.append(n)
                else:                                     # список прямо в списке
                    nested = "\n".join(self._capture(self._render_list, n))
                    if not nested:
                        continue
                    if items:
                        items[-1] = items[-1] + "\n" + nested
                    else:
                        items.append(nested)
        finally:
            self._list_stack.pop()
        if not items:
            return

        if tag == "ol":                                   # CommonMark: 0…999 999 999
            last = start + step * (len(items) - 1)
            if not (0 <= start <= 999_999_999 and 0 <= last <= 999_999_999):
                start, step = 1, 1
        lines: list[str] = []
        num = start
        for item in items:
            item = self._breaks(item) if _FENCE_START_PH not in item else item
            pfx = f"{num}. " if tag == "ol" else "- "
            num += step
            indent = " " * max(self.opt.list_indent, len(pfx))
            item_lines = item.split("\n")
            lines.append(pfx + item_lines[0])
            for extra in item_lines[1:]:
                lines.append(indent + extra if extra.strip() else "")
        self._emit_block("\n".join(lines))

    def _list_entries(self, node: Node) -> list[tuple[str, object]]:
        """Пункты списка по порядку: ("li", node) | ("list", node) | ("text", str)."""
        out: list[tuple[str, object]] = []

        def walk(container: Node) -> None:
            for child in container.children:
                if child.dropped:
                    continue
                if child.tag == "li":
                    out.append(("li", child))
                elif child.tag in ("ul", "ol"):
                    out.append(("list", child))
                elif child.tag is None:
                    t = _text_part(child.text).strip()
                    if t and _HAS_WORD_RE.search(t):
                        out.append(("text", escape_line_start(t)))
                elif child.find_first("li") is not None:
                    walk(child)                           # <ul><div><li>…</li></div></ul>
                else:
                    t = self._collect_inline(child)
                    if t.strip():
                        out.append(("text", t))
        walk(node)
        return out

    def _render_li_content(self, node: Node) -> str:
        """Контент li по порядку: inline-текст и вложенные блоки (списки, p, pre, таблицы…).
        Возвращает строки БЕЗ отступа — отступ добавляет _render_list. Вложенный список
        идёт сразу за текстом (tight), прочие блоки — через пустую строку."""
        segments: list[tuple[str, str]] = []           # (kind, text): "inline" | "list" | "block"
        inline_parts: list[str] = []

        def flush() -> None:
            if inline_parts:
                t = self._breaks(_smart_join(inline_parts)).strip()
                inline_parts.clear()
                if t:
                    segments.append(("inline", t))

        for child in node.children:
            if child.dropped:
                continue
            if child.tag is None:
                t = _text_part(child.text)
                if t:
                    inline_parts.append(t)
            elif child.tag == "br":
                inline_parts.append(_BR_PH)
            elif child.tag in ("ul", "ol"):
                flush()
                nested = self._capture(self._render_list, child)
                if nested:
                    segments.append(("list", "\n".join(nested)))
            elif self._is_block(child):
                flush()
                try:
                    blocks = self._capture(self._handle_block_element, child)
                except Exception as exc:
                    blocks = []
                    self._warnings.append(Warning("RENDER_NODE_FAILED",
                                                  f"li block <{child.tag}>: {exc!r}"))
                if blocks:
                    segments.append(("block", "\n\n".join(blocks)))
            else:
                s = self._render_inline(child)
                if s:
                    inline_parts.append(s)
        flush()

        out = ""
        prev = ""
        for kind, text in segments:
            if not out:
                out = text
            elif kind == "list" or (kind == "inline" and prev == "list"):
                out += "\n" + text
            else:
                out += "\n\n" + text
            prev = kind
        return out

    def _render_dl(self, node: Node) -> None:
        """dl/dt/dd → **dt:** dd (§2). Несколько dt подряд делят следующий dd;
        несколько dd подряд — по строке на каждый."""
        lines: list[str] = []
        terms: list[str] = []
        for child in node.children:
            if child.dropped:
                continue
            if child.tag == "dt":
                t = self._collect_inline(child).replace(_BR_PH, " ").strip()
                if t:
                    terms.append(t)
            elif child.tag == "dd":
                dd_text = self._collect_inline(child)
                if terms:
                    line = f"**{', '.join(terms)}:**"
                    if dd_text.strip():
                        line += f" {dd_text}"
                    lines.append(line)
                    terms = []
                elif dd_text.strip():
                    lines.append(dd_text)
        for t in terms:                                   # dt без dd
            lines.append(f"**{t}**")
        if lines:
            self._emit_block("\n".join(lines))

    def _render_blockquote(self, node: Node) -> None:
        """blockquote → префикс > каждой строке; вложенный quote → > > (рекурсия, §2).
        Содержимое — как обычный block-контекст: inline-дети собираются в абзац."""
        new_blocks = self._capture(self._render_children_blocks, node)
        for block in new_blocks:
            lines = block.split("\n")
            prefixed = "\n".join("> " + line if line.strip() else ">" for line in lines)
            self._emit_block(prefixed)

    @staticmethod
    def _own_rows(table: Node) -> list[Node]:
        """tr этой таблицы по порядку (thead/tbody×N/tfoot), без строк вложенных таблиц."""
        rows: list[Node] = []

        def walk(n: Node) -> None:
            for c in n.children:
                if c.dropped or c.tag is None:
                    continue
                if c.tag == "tr":
                    rows.append(c)
                elif c.tag != "table":
                    walk(c)
        walk(table)
        return rows

    @staticmethod
    def _row_cells(tr: Node) -> list[Node]:
        """Ячейки строки. Текст прямо в <tr> (битая разметка, флаттен по глубине) — тоже
        ячейка, чтобы не потерять его."""
        return [c for c in tr.children if not c.dropped and (
            c.tag in _CELL_TAGS or (c.tag is None and (c.text or "").strip()))]

    def _render_table(self, node: Node) -> None:
        """table → GFM pipe-таблица (§4) или html-режим (merged / table_style='html')."""
        rows = self._own_rows(node)
        own_cells = [c for tr in rows for c in self._row_cells(tr)]
        has_merged = any(c.attr("colspan") or c.attr("rowspan") for c in own_cells)
        nested = any(t is not node for t in node.iter_elems("table"))
        has_th = any(c.tag == "th" for c in own_cells)

        caption = ""
        for c in node.children:
            if c.tag == "caption" and not c.dropped:
                caption = self._collect_inline(c).replace(_BR_PH, " ").strip()
                break

        # §5#2: одноколоночная таблица без merged/nested/th — обёртка над абзацами
        if (self.opt.table_style != "html" and not has_merged and not has_th
                and own_cells and {len(self._row_cells(tr)) for tr in rows} <= {0, 1}):
            if caption:
                self._emit_block(caption)
            for cell in own_cells:
                self._render_cell_blocks(cell)
            return

        thead_rows = [tr for tr in rows if tr.parent is not None and tr.parent.tag == "thead"]
        header_tr = None
        if thead_rows:
            header_tr = thead_rows[0]
        elif rows and any(c.tag == "th" for c in self._row_cells(rows[0])):
            header_tr = rows[0]

        use_gfm = self.opt.table_style == "gfm" and not has_merged and header_tr is not None
        if not use_gfm:
            block = self._serialize_table_html(node)
            if caption and "<caption>" not in block:
                self._emit_block(caption)
            if block.strip():
                self._emit_block(block)
            return

        header_cells = [self._cell_text(c) for c in self._row_cells(header_tr)]
        body_rows = [[self._cell_text(c) for c in self._row_cells(tr)]
                     for tr in rows if tr is not header_tr]
        body_rows = [r for r in body_rows if any(x for x in r)]
        ncols = max([len(header_cells)] + [len(r) for r in body_rows])
        header_cells += [""] * (ncols - len(header_cells))
        if caption:
            self._emit_block(f"{self.opt.em_marker}{caption}{self.opt.em_marker}")
        block = self._build_gfm_table(header_cells, body_rows, header_tr)
        if block.strip():
            self._emit_block(block)

    def _render_cell_blocks(self, cell: Node) -> None:
        """Содержимое ячейки одноколоночной таблицы как обычные блоки (§5#2)."""
        if cell.tag is None:
            t = _text_part(cell.text)
            if t.strip():
                self._emit_block(_smart_join([t]))
            return
        # block-дети — рекурсивно; inline-текст между ними — абзац
        para_parts: list[str] = []

        def flush() -> None:
            if para_parts:
                text = _smart_join(para_parts).strip()
                if text:
                    self._emit_block(text)
                para_parts.clear()

        for child in cell.children:
            if child.dropped:
                continue
            if child.tag is None:
                t = _text_part(child.text)
                if t.strip():
                    para_parts.append(t)
                continue
            tag = child.tag
            is_block = tag in _BLOCK_TAGS or any(
                gc.tag is not None and gc.tag in _BLOCK_TAGS
                for gc in child.children if not gc.dropped
            )
            if not is_block:
                s = self._render_inline(child)
                if s:
                    para_parts.append(s)
                continue
            flush()
            try:
                self._handle_block_element(child)
            except Exception as exc:  # §9: RENDER_NODE_FAILED + children продолжаются
                self._warnings.append(Warning("RENDER_NODE_FAILED", f"td <{tag}>: {exc!r}"))

        flush()

    def _build_gfm_table(self, header_cells: list[str], body_rows: list[list[str]],
                         header_tr: Node) -> str:
        """GFM pipe-таблица с выравниванием (§4). Ширина — по самой длинной строке."""
        n = len(header_cells)
        alignments = self._get_alignments(header_tr)
        lines = ["| " + " | ".join(header_cells) + " |"]
        sep = []
        for i in range(n):
            a = alignments[i] if i < len(alignments) else ""
            sep.append({"center": ":---:", "right": "---:", "left": ":---"}.get(a, "---"))
        lines.append("| " + " | ".join(sep) + " |")
        for row in body_rows:
            row = row + [""] * (n - len(row))
            lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines)

    def _get_alignments(self, header_tr: Node) -> list[str]:
        """Выравнивание из align attr / style='text-align:' header-ячеек (§4)."""
        alignments = []
        for cell in self._row_cells(header_tr):
            align = ""
            a = (cell.attr("align") or "").lower().strip()
            if a in ("left", "center", "right"):
                align = a
            else:
                m = re.search(r"text-align\s*:\s*(\w+)", (cell.attr("style") or "").lower())
                if m and m.group(1) in ("left", "center", "right"):
                    align = m.group(1)
            alignments.append(align)
        return alignments

    def _cell_text(self, cell: Node) -> str:
        """Текст ячейки: inline-рендер; | → \\|, переводы строк → пробел (GFM, §4)."""
        if cell.tag is None:
            return escape_text(collapse_ws(cell.text or "")).replace("|", "\\|")
        text = self._collect_inline(cell).replace(_BR_PH, " ")
        text = re.sub(r"\s*\n\s*", " ", text)
        return text.replace("|", "\\|").strip()

    def _serialize_table_html(self, node: Node) -> str:
        """<table> как HTML одной строкой (merged-ячейки / table_style='html', §4).

        F4: только структурные теги таблицы и простая inline-разметка; прочие теги
        разворачиваются в детей. Атрибуты — белый список, значения экранированы; href/src —
        через safe_url. Текст экранирован. Ни один символ страницы не может закрыть тег или
        вывести разбор из HTML-блока."""
        parts: list[str] = []

        def rec(n: Node) -> None:
            if n.tag is None:
                t = collapse_ws(clean_text(n.text or ""))
                if t:
                    parts.append(_html_escape(t))
                return
            if n.dropped:
                return
            tag = n.tag
            if tag not in _HTML_TABLE_TAGS:
                for ch in n.children:
                    rec(ch)
                return
            attrs = []
            for k, v in n.attrs.items():
                if v in (None, ""):
                    continue
                if k in ("href", "src"):
                    u = safe_url(self._resolve_href(v),
                                 schemes=_IMG_SCHEMES if k == "src" else SAFE_LINK_SCHEMES_R)
                    if u:
                        attrs.append(f' {k}="{_html_escape(u, quote=True)}"')
                elif k in _HTML_TABLE_ATTRS:
                    v1 = collapse_ws(clean_text(v))      # перевод строки разорвал бы HTML-блок
                    attrs.append(f' {k}="{_html_escape(v1, quote=True)}"')
            parts.append(f"<{tag}{''.join(attrs)}>")
            for ch in n.children:
                rec(ch)
            if tag not in VOID:
                parts.append(f"</{tag}>")

        rec(node)
        return "".join(parts)

    def _render_media(self, node: Node) -> None:
        """video/audio/iframe/embed/object → [tag: filename](src) при keep_media_links (§2)."""
        if not self.opt.keep_media_links:
            return
        tag = node.tag
        src = (node.attr("src") or "").strip() or (node.attr("data-src") or "").strip()
        if not src and tag in ("object", "iframe"):
            for param in node.iter_elems("param"):
                if (param.attr("name") or "").lower() == "src":
                    src = (param.attr("value") or "").strip()
                    break
        if not src:
            return

        resolved = safe_url(self._resolve_href(src), schemes=_IMG_SCHEMES)
        if not resolved:
            return
        # iframe-youtube → [embedded video](url) (§2)
        if tag == "iframe" and ("youtube" in resolved.lower() or "youtu.be" in resolved.lower()):
            self._emit_block(f"[embedded video]({resolved})")
            return
        filename = urlparse(resolved).path.rsplit("/", 1)[-1] or "media"
        self._emit_block(f"[{tag}: {escape_label(filename)}]({resolved})")

    def _render_details(self, node: Node) -> None:
        """details → summary жирным + остальное обычным block-контекстом (§2)."""
        rest = []
        for child in node.children:
            if child.dropped:
                continue
            if child.tag == "summary":
                if any(gc.tag in _BLOCK_TAGS for gc in child.children
                       if not gc.dropped):            # <summary><h3>…</h3></summary>
                    self._render_children_blocks(child)
                    continue
                text = self._collect_inline(child).replace(_BR_PH, " ").strip()
                if text:
                    self._emit_block(f"**{text}**")
            else:
                rest.append(child)
        self._render_children_blocks(node, rest)

    # ================================================================ INLINE CONTEXT (§2)

    def _collect_inline(self, node: Node) -> str:
        """Собирает inline-контент поддерева узла в одну строку (для block-элементов)."""
        return str(self._collect_inline_raw(node, line_start=True)).strip()

    def _collect_inline_raw(self, node: Node, line_start: bool = False) -> str:
        """Как _collect_inline, но пробел на краях сохраняется (одним пробелом) — чтобы
        обёртка (`**…**`, ссылка) вынесла его наружу и слова не склеились.
        Блочные дети в inline-контексте отделяются пробелами."""
        parts: list[str] = []
        for child in node.children:
            if child.dropped:
                continue
            if child.tag is None:
                t = _text_part(child.text)
                if t:
                    parts.append(t)
            else:
                s = self._render_inline(child)
                if s:
                    if child.tag in _BLOCK_TAGS or child.tag in _CELL_TAGS:
                        s = (_Txt if isinstance(s, _Txt) else str)(" " + s + " ")
                    parts.append(s)
        return _smart_join(parts, line_start)

    def _siblings(self, parent: Node):
        """(живые дети, {id(ребёнок): индекс}) — кэш на рендер, чтобы поиск соседа был O(1)."""
        got = self._sib_cache.get(id(parent))
        if got is None:
            sibs = [c for c in parent.children if not c.dropped]
            got = (sibs, {id(c): k for k, c in enumerate(sibs)})
            self._sib_cache[id(parent)] = got
        return got

    def _neighbor(self, node: Node, step: int):
        """Ближайший соседний узел в той же строке (поднимаясь через inline-родителей)."""
        n = node
        while n is not None:
            p = n.parent
            if p is None:
                return None
            sibs, index = self._siblings(p)
            i = index.get(id(n), -2) + step
            if 0 <= i < len(sibs):
                return sibs[i]
            if p.tag in _BLOCK_TAGS or p.tag in _CELL_TAGS:
                return None
            n = p
        return None

    @staticmethod
    def _edge_em(n: Node, last: bool):
        """Эмфаза на краю узла n (сам n или крайний потомок) — или None."""
        while n is not None and n.tag is not None:
            if n.tag in _EM:
                return n
            kids = [c for c in n.children if not c.dropped and (c.tag is not None or
                                                                 (c.text or "").strip())]
            if not kids:
                return None
            n = kids[-1] if last else kids[0]
        return None

    def _em_marker_for(self, node: Node, depth: int = 0) -> str:
        """`_` не работает внутри слова (CommonMark), а две эмфазы одним маркером вплотную
        сливаются («_F__n_»). Вплотную к букве/цифре — `*`; вплотную к предыдущей эмфазе —
        маркер, противоположный её маркеру."""
        cached = self._em_cache.get(id(node))
        if cached is not None:
            return cached
        prev, nxt = self._neighbor(node, -1), self._neighbor(node, 1)

        def touches(n, last):
            if n is None or self._edge_em(n, last) is not None:
                return False
            t = n.ntext() if n.tag is not None else (n.text or "")
            if not t:
                return False
            ch = t[-1] if last else t[0]
            return ch.isalnum() or ch == "_"

        marker = "*" if (touches(prev, True) or touches(nxt, False)) else "_"
        prev_em = self._edge_em(prev, True) if prev is not None else None
        if prev_em is not None and depth < 8:
            other = self._em_marker_for(prev_em, depth + 1)
            marker = "_" if other == "*" else "*"
        self._em_cache[id(node)] = marker
        return marker

    def _wrap(self, node: Node, left: str, right: str = None) -> str:
        """Обернуть inline-содержимое маркерами, вынося краевые пробелы наружу."""
        raw = self._collect_inline_raw(node)
        inner = raw.strip()
        if not inner:
            return " " if raw else ""
        lead = " " if raw[:1].isspace() else ""
        trail = " " if raw[-1:].isspace() else ""
        return f"{lead}{left}{inner}{left if right is None else right}{trail}"

    def _render_inline(self, node: Node) -> str:
        """Рендерит inline-узел в markdown-строку. Никогда не бросает (§9)."""
        if node.tag is None:
            return _text_part(node.text)
        if node.dropped:
            return ""

        tag = node.tag
        try:
            # Bold (b/strong): внутри уже жирного — схлопнуть (не ****) (§2)
            if tag in _BOLD:
                parent = node.parent
                if parent is not None and parent.tag in _BOLD:
                    return self._collect_inline_raw(node)
                return self._wrap(node, "**")

            # Emphasis (i/em/cite/var/dfn): opt.em_marker; nesting-схлоп (§2)
            if tag in _EM:
                marker = self.opt.em_marker
                parent = node.parent
                if parent is not None and parent.tag in _EM:
                    return self._collect_inline_raw(node)
                # `_` не работает внутри слова (CommonMark): `<i>F</i><sub><i>n</i></sub>` дало
                # бы «_F__n_». Вплотную к букве/цифре или к другой эмфазе — `*`.
                if marker == "_":
                    marker = self._em_marker_for(node)
                return self._wrap(node, marker)

            # u/ins — plain text (семантика подчёркивания потеряна сознательно, §2)
            if tag in ("u", "ins"):
                return self._collect_inline_raw(node)

            # del/s/strike → ~~…~~ (§2)
            if tag in _STRIKE:
                return self._wrap(node, "~~")

            # code (inline): `…`; если внутри ` — два/три бэктика + pad; переносы → пробел (§2)
            if tag == "code":
                raw = "".join(node.itertext())
                span = code_span(raw)
                if not span:
                    return " " if raw else ""
                return (" " if raw[:1].isspace() else "") + span + \
                    (" " if raw[-1:].isspace() else "")

            # MathML: LaTeX из alttext / <annotation encoding="application/x-tex"> — одной
            # копией, inline-кодом (иначе формула выходит трижды: MathML-текст, TeX, alt)
            if tag == "math":
                return self._render_math(node)

            # a → [text](URL "title") / ref-ссылка (§2, §7)
            if tag == "a":
                return self._render_link(node)

            # img → ![alt](resolved_src); images_mode='drop' — ничего (§2)
            if tag == "img":
                return self._render_img_inline(node)

            # br → opt.break_style через placeholder (§2, §6)
            if tag == "br":
                return _BR_PH

            # sub/sup/mark/kbd/bdi/bdo/ruby/span/font... — children inline, семантику дроп (§2)
            if tag in _DROP_SEMANTIC or tag in ("sub", "sup"):
                return self._collect_inline_raw(node)

            # time → text; datetime attr — только в metadata (doc 07) (§2)
            if tag == "time":
                return self._collect_inline_raw(node)

            # abbr[title] → text (title); иначе plain (§2)
            if tag == "abbr":
                title = escape_label(clean_text(node.attr("title")))
                text = escape_label(clean_text(collapse_ws(node.ntext())))
                if not text.strip():
                    return ""
                return _Txt(f"{text} ({title})" if title else text)

            # Неизвестный inline — children (§2)
            return self._collect_inline_raw(node)

        except Exception as exc:  # §9: RENDER_NODE_FAILED + children продолжаются
            self._warnings.append(Warning("RENDER_NODE_FAILED", f"inline <{tag}>: {exc!r}"))
            parts = []
            for c in node.children:
                if not c.dropped:
                    try:
                        s = self._render_inline(c)
                        if s:
                            parts.append(s)
                    except Exception as exc2:
                        self._warnings.append(Warning("RENDER_NODE_FAILED",
                                                      f"inline <{c.tag}>: {exc2!r}"))
            return _smart_join(parts).strip()

    def _resolve_href(self, raw: str) -> str:
        """absolutize при absolute_links=True (не-http схемы — как есть), затем rewriter."""
        raw = (raw or "").strip()
        if not raw:
            return ""
        url = (absolutize(raw, self.base_url) or raw) if self.opt.absolute_links else raw
        return self.link_rewriter(url)

    def _link_target(self, node: Node):
        href = (node.attr("href") or "").strip()
        return safe_url(self._resolve_href(href)) if href else None

    def _make_link(self, label: str, url: str, node: Node) -> str:
        if self.opt.link_style == "ref":
            num = self._ref_links.get(url)
            if num is None:
                num = len(self._ref_links) + 1
                self._ref_links[url] = num
            return f"[{label}][{num}]"
        title = escape_title(node.attr("title") or "")
        title_part = f' "{title}"' if title else ""
        return f"[{label}]({url}{title_part})"

    def _render_link(self, node: Node) -> str:
        """a → [text](URL "title") / ref-ссылка (§2, §7).

        Подпись — inline-рендер детей (картинка, код, эмфаза сохраняются). F4: адрес — через
        safe_url (http/https/mailto/tel/относительный); иначе ссылки нет, остаётся текст.
        Вложенная ссылка внутри подписи разворачивается в текст."""
        url = self._link_target(node)
        if url is None or self._in_link:
            return self._collect_inline_raw(node)
        self._in_link = True
        try:
            raw = self._collect_inline_raw(node)
        finally:
            self._in_link = False
        label = re.sub(r"\s+", " ", raw.replace(_BR_PH, " ").strip())
        if not label:
            # пустая ссылка-якорь (иконка «¶»/«🔗» у заголовка, aria-hidden) — шум
            href = (node.attr("href") or "").strip()
            if href.startswith("#") or (node.attr("aria-hidden") or "").lower() == "true":
                return " " if raw else ""
            label = escape_label(url)
        lead = " " if raw[:1].isspace() else ""
        trail = " " if raw[-1:].isspace() else ""
        return lead + self._make_link(label, url, node) + trail

    def _render_block_link(self, node: Node) -> None:
        """<a href> вокруг блоков (карточки, `<a><h2>…</h2></a>`): блоки как обычно, ссылка —
        на тексте первого заголовка или абзаца; не нашлось — отдельной строкой."""
        url = self._link_target(node)
        blocks = self._capture(self._render_children_blocks, node)
        if url is None:
            self._blocks.extend(blocks)
            return
        done = False
        for i, block in enumerate(blocks):
            if block.startswith(_FENCE_START_PH) or _UNESC_LINK_RE.search(block) or "\n" in block:
                continue
            m = re.match(r"^(#{1,6} |\*\*)?(.*?)(\*\*)?$", block)
            head, body, tail = m.group(1) or "", m.group(2), m.group(3) or ""
            if head == "**" and not tail:
                head, body = "", block
            blocks[i] = head + self._make_link(body, url, node) + (tail if head == "**" else "")
            done = True
            break
        self._blocks.extend(blocks)
        if not done:
            self._emit_block(self._make_link(escape_label(url), url, node))

    def _render_math(self, node: Node) -> str:
        tex = (node.attr("alttext") or "").strip()
        if not tex:
            for ann in node.iter_elems("annotation"):
                if "tex" in (ann.attr("encoding") or "").lower():
                    tex = collapse_ws(ann.ntext())
                    break
        if tex:
            m = _DISPLAYSTYLE_RE.fullmatch(tex)
            if m:
                tex = m.group(1).strip()
            return code_span(tex)
        text = collapse_ws(node.ntext())
        return _Txt(escape_text(text)) if text else ""

    def _render_img_inline(self, node: Node) -> str:
        """img → ![alt](src); images_mode='drop' — ничего (§2).

        Источник — как в каталоге картинок (lazy-атрибуты, srcset), чтобы markdown ссылался
        на ту же картинку, что в Result.images. F4: только http/https/относительный адрес;
        data: и прочее — остаётся alt-текстом."""
        if self.opt.images_mode == "drop":
            return ""
        if (node.attr("aria-hidden") or "").lower() == "true":
            return ""            # декоративная (в т.ч. картинка-дубль формулы у Википедии)
        alt = escape_label(clean_text(node.attr("alt") or ""))
        abs_url, _kind, _w, raw_src = select_img_src(node, self.base_url, self.opt.srcset_pick)
        if not raw_src:
            return ""
        chosen = abs_url if (self.opt.absolute_links and abs_url) else raw_src
        resolved = self.link_rewriter(chosen)
        url = safe_url(resolved, schemes=_IMG_SCHEMES)

        if self.on_image is not None and url:
            self._image_counter += 1
            try:
                self.on_image(ImageRef(index=self._image_counter, url=url, alt=alt))
            except Exception as exc:                  # чужой callback не роняет рендер
                self._warnings.append(Warning("RENDER_NODE_FAILED", f"on_image: {exc!r}"))

        if not url:
            return _Txt(alt) if alt else ""
        return f"![{alt}]({url})"

    # ================================================================ UTILITY

    @staticmethod
    def _is_ancestor(ancestor: Node, descendant: Node) -> bool:
        """Проверяет, является ли ancestor предком descendant."""
        n = descendant.parent
        while n is not None:
            if n is ancestor:
                return True
            n = n.parent
        return False


__all__ = ["Renderer", "escape_md", "build_front_matter"]
