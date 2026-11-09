# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_dom — Node-дерево поверх html.parser.HTMLParser + recovery (doc 02, слой L3).

stdlib-парсер не строит дерево и не делает HTML5 error recovery; этот слой даёт
«как браузер» там, где это влияет на извлечение текста статьи. Правила:

- §3.1 VOID никогда не имеют детей / не ждут close; `</br>` -> игнор + MISMATCHED_END_TAG.
- §3.2 rawtext: script|style — CDATA-режим самого HTMLParser; textarea — «skip-frame»
  (весь мусор внутри удаляется вместе с элементом, стек не ломается); title парсится как
  обычный контейнер (его текст нужен для _meta.py, greedy-CDATA на незакрытый <title>
  был бы хуже). ЗАФИКСИРОВАННОЕ ОТКЛОНЕНИЕ от буквы §3.2 для title по этой причине.
- §3.3 auto-close матрица -> CLOSE_BY (doc «CLOSES» таблица, инвертированная в
  «тег X при старте закрывает открытых предков из набора»).
- §3.4 misnesting: </div> без открытого — дроп + warning; закрытие сквозь незакрытых
  intermediate — pop всего стека до совпадения (одинокий warning, не на каждый);
  adoption agency НЕ реализуем (документированное ограничение).
- §3.5 синтетические html/head/body; stray content до <body> добавляется в body;
  `</html>` раньше конца — игнор, билд продолжается.
- §2 FLOW_NOISE вырезается на build: поддерев-удаление (REMOVE_SUBTREE) или unwrap с
  сохранением детей (form/svg). noscript СОХРАНЯЕТСЯ как обычный контейнер — политика
  использования его содержимого за doc 04.

Шум warnings при misnesting-штормах каппится (_MAX_WARN), DEPTH_LIMIT выдаётся один раз.
"""
from __future__ import annotations

from html.parser import HTMLParser
from typing import Iterable, Iterator, Optional, Union

from ._contract import DomBuildError, Warning
from ._safe import clean_text
from ._patterns import WS_RE, TRUNC_MARK

# ---------------------------------------------------------------- классификация (doc 02 §2)

INLINE = frozenset("""a abbr b cite code data del dfn em font i ins kbd label mark output q
rp rt ruby s samp small span strong sub sup tt u var wbr nobr big strike""".split())

VOID = frozenset("""area base basefont br col embed frame hr img input isindex link meta param
source track""".split())

RAWTEXT = frozenset({"script", "style", "textarea"})   # title — см. докстринг модуля §3.2

HEAD_ONLY = frozenset({"title", "base", "link", "meta"})

# FLOW_NOISE (doc 02 §2): удаляется на build.
REMOVE_SUBTREE = frozenset({
    "script", "style", "textarea", "template",                        # шум/сырой текст
    "iframe", "object", "applet", "embed",                            # чужие вложения (video/audio остаются)
    "select", "option", "optgroup", "input",                          # форма-контролы
})
# <button>: браузер показывает его содержимое, а незакрытый <button> вбирает всё до конца
# документа. Поэтому не «мёртвая зона», а обычный узел; после разбора — подпись кнопки
# (только inline) выбрасывается, а блоки внутри поднимаются на место кнопки.
DROP_UNLESS_BLOCK = frozenset({"button"})
_BLOCKISH = frozenset("""p div h1 h2 h3 h4 h5 h6 ul ol dl table article section blockquote pre
figure main header footer aside nav li""".split())
# unwrap: сам тег убираем, дети поднимаются на место (их контент — реальный текст страницы)
UNWRAP_KEEP_CHILDREN = frozenset({"form", "svg"})

SECTIONS = frozenset({"thead", "tbody", "tfoot"})
CELLS = frozenset({"td", "th"})

# теги, которые HTML5 неявно закрывает «по ходу» — закрытие сквозь них не считается
# полноценным misnesting (без warning'а; §3.4 «не дублировать на каждый»)
_AUTO_OK_INTERMEDIATES = frozenset({"p", "li", "dt", "dd", "option", "optgroup",
                                    "td", "th", "tr"})

MAX_DEPTH = 120                 # doc 02 §3.4 «<div>-штормы» (умолчание ExtractOptions.max_dom_depth)
MAX_DEPTH_HARD = 200            # выше нельзя: рекурсивные проходы упрутся в стек Python
_MAX_WARN_MISMATCHED = 50       # кап на MISMATCHED_END_TAG (защита от спама листом)
_MIN_DOC_TEXT_CHARS = 16        # DomBuildError только если текста меньше (doc 02 §5)
_MAX_INLINE_JS = 256 * 1024     # сколько текста inline-скриптов держать для поиска переадресации
_JS_TYPES = frozenset({"", "text/javascript", "application/javascript", "module",
                       "text/ecmascript", "application/ecmascript", "application/x-javascript"})

# ---------------------------------------------------------------- auto-close матрица (§3.3)
# CLOSE_BY[start_tag] = набор тегов открытых предков, которые start_tag неявно закрывает.
_P_CLOSERS = frozenset("""p address article aside blockquote details div dl fieldset figcaption
figure footer form h1 h2 h3 h4 h5 h6 header hgroup hr main menu nav ol pre section table ul""".split())

CLOSE_BY: dict[str, set] = {}


def _add_close(starters, targets) -> None:
    for s in starters:
        CLOSE_BY.setdefault(s, set()).update(targets)


# li/dt/dd добавлены сверх доковой матрицы (браузеры так же): незакрытый <p> перед
# соседним <li>/dd ломал структуру списков (M1-ревью, regression test_li_closes_open_p).
for _s in _P_CLOSERS | {"li", "dt", "dd"}:
    CLOSE_BY.setdefault(_s, set()).add("p")
_add_close(("li",), ("li",))        # хвостовая запятая → настоящий одноэлементный кортеж (M1-rev2)
_add_close(("dt", "dd"), ("dt", "dd"))
_add_close(("option",), ("option",))
_add_close(("optgroup",), ("option", "optgroup"))
_add_close(("td", "th"), ("td", "th"))       # ячейка закрывает соседа-ячейку
# tr: doc-матрица «tr <- tr»; cells добавляем pragmatично (браузер так же)
_add_close(("tr",), ("tr", "td", "th"))
# thead/tbody/tfoot mutual + предварительно закрытые ячейки/строки
_add_close(tuple(SECTIONS), tuple(SECTIONS | {"tr"} | CELLS))

# ---------------------------------------------------------------- Node (§1)


class Node:
    """Узел DOM. tag=None => текстовый узел (данные в .text)."""

    __slots__ = ("tag", "attrs", "parent", "children", "text", "dropped",
                 "drop_reason", "preserve_ws", "_ntext_cache")

    def __init__(self, tag: Optional[str] = None, attrs: Optional[dict] = None,
                 text: Optional[str] = None):
        self.tag = tag
        self.attrs: dict = dict(attrs) if attrs else {}
        self.parent: Optional["Node"] = None
        self.children: list["Node"] = []
        self.text = text
        self.dropped = False            # маркировка экстрактора; children НЕ мутирует (§1)
        self.drop_reason: Optional[str] = None
        self.preserve_ws = False        # True для <pre> (ntext не схлопывает, §1)
        self._ntext_cache: Optional[str] = None

    # -- базовое -------------------------------------------------------------
    @property
    def is_text(self) -> bool:
        return self.tag is None

    @property
    def depth(self) -> int:
        n, d = self.parent, 0
        while n is not None:
            d += 1
            n = n.parent
        return d

    @property
    def is_inline(self) -> bool:
        """inline-классификация (doc 02 §2); текстовые узлы — inline."""
        return self.tag is None or self.tag in INLINE

    # -- обход ---------------------------------------------------------------
    def itertext(self, include_dropped: bool = False) -> Iterator[str]:
        """Генератор текстов поддерева; уважает dropped (поддеревья с dropped пропускаются)."""
        stack = [self]
        while stack:
            node = stack.pop()
            if node.dropped and not include_dropped:
                continue
            if node.tag is None:
                if node.text:
                    yield node.text
            else:
                # reverse, чтобы порядок был document-order при LIFO стеке
                stack.extend(reversed(node.children))

    def iter_elems(self, tag_filter: Union[None, str, Iterable[str]] = None) -> Iterator["Node"]:
        """Элементы поддерева (self включительно), document order; фильтр по тегу/набору."""
        if isinstance(tag_filter, str):
            match = lambda t: t == tag_filter  # noqa: E731
        elif tag_filter is not None:
            tf = frozenset(tag_filter)
            match = lambda t: t in tf  # noqa: E731

        def match_all(_t): return True  # noqa: E731
        m = match if tag_filter is not None else match_all
        stack = [self]
        while stack:
            node = stack.pop()
            if node.dropped:
                continue
            if node.tag is not None:
                if m(node.tag):
                    yield node
            stack.extend(reversed(node.children))

    def ntext(self) -> str:
        """Схлопнутый текст поддерева (с учётом dropped). Внутри preserve_ws — не схлопывать.

        Кэш на узле. Смена пометки dropped (mark_dropped / set_dropped) сбрасывает кэш у самого
        узла и всех предков — их текст от этого меняется; у потомков — нет. Глобального
        счётчика нет (нет изменяемого состояния уровня модуля)."""
        cached = self._ntext_cache
        if cached is not None:
            return cached
        raw = "".join(self.itertext())
        result = raw if self.preserve_ws else WS_RE.sub(" ", raw).strip()
        self._ntext_cache = result
        return result

    # -- аттрибуты -----------------------------------------------------------
    def attr(self, name: str) -> str:
        return self.attrs.get(name, "") if self.tag is not None else ""

    def classes(self) -> list[str]:
        return self.attr("class").split()

    def id(self) -> str:  # noqa: A003 — имя по доке (doc 02 §1), не builtin-shadowing-проблема
        return self.attr("id")

    def find_first(self, tag: str) -> Optional["Node"]:
        for n in self.iter_elems(tag):
            return n
        return None

    def __repr__(self) -> str:  # отладочное; golden-тесты используют dump()
        kind = "#text" if self.tag is None else self.tag
        return f"<Node {kind}>"


# --- маркировка dropped (экстрактор, M3, использует это API) ------------------
def _invalidate_up(node: Node) -> None:
    n = node
    while n is not None:
        n._ntext_cache = None
        n = n.parent


def mark_dropped(node: Node, reason: Optional[str] = None) -> None:
    """Пометить поддерево удалённым (doc 01 L2b: маркировка, не мутация children)."""
    node.dropped = True
    node.drop_reason = reason
    _invalidate_up(node)


def set_undropped(node: Node) -> None:
    """Снять пометку dropped (откат prune)."""
    node.dropped = False
    node.drop_reason = None
    _invalidate_up(node)


# ---------------------------------------------------------------- dump (§1)


def _dump_text(data: str, limit: int = 60) -> str:
    s = data.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") \
            .replace("\t", "\\t").replace("\r", "")
    if len(s) > limit:
        s = s[:limit] + TRUNC_MARK
    return f'"{s}"'


def dump(node: Node, indent: str = "  ",
         max_attrs: tuple[str, ...] = ("id", "class", "href", "src")) -> str:
    """Индетированное дерево для golden-тестов (doc 02 §1).

    Формат: элементы `<tag k="v" ...>` (только max_attrs, порядок кортежа), текстовые узлы
    `"текст"` (\\n экранируется, обрезка TRUNC_MARK по 60 симв.)."""
    out: list[str] = []

    def rec(n: Node, level: int) -> None:
        pad = indent * level
        if n.tag is None:
            if n.text and n.text.strip():
                out.append(pad + _dump_text(n.text))
            elif n.text:
                out.append(pad + '" " (ws)')
            return
        parts = [n.tag]
        for a in max_attrs:
            v = n.attrs.get(a)
            if v is not None and v != "":
                parts.append(f'{a}="{_dump_text(v, 40)[1:-1]}"')
        flag = " (dropped)" if n.dropped else ""
        out.append(pad + "<" + " ".join(parts) + ">" + flag)
        for ch in n.children:
            rec(ch, level + 1)

    rec(node, 0)
    return "\n".join(out)


# ---------------------------------------------------------------- DOMBuilder (§5)


class _Frame:
    """Кадр стека парсера. is_skip=True — «мёртвая зона» REMOVE_SUBTREE (узла нет в дереве)."""

    __slots__ = ("node", "tag", "is_skip")

    def __init__(self, node: Optional[Node], tag: str, is_skip: bool):
        self.node = node
        self.tag = tag
        self.is_skip = is_skip


class DomBuildResult:
    """Результат build'а (doc 02 §5)."""

    def __init__(self, root: Node, warnings: list[Warning],
                 json_ld_scripts: Optional[list[str]] = None,
                 inline_scripts: Optional[list[str]] = None):
        self.root = root
        self.warnings = warnings
        # текст inline-скриптов (без src, тип JS; суммарно ≤ _MAX_INLINE_JS) — только для
        # поиска простой переадресации (_redirect.py); не исполняется и в вывод не идёт
        self.inline_scripts: list[str] = list(inline_scripts) if inline_scripts else []
        # ld+json-скрипты (doc 07 §2): сырой текст <script type="application/ld+json">.
        # Содержимое script не в дереве (REMOVE_SUBTREE), поэтому L3 доставляет его сюда.
        self.json_ld_scripts: list[str] = list(json_ld_scripts) if json_ld_scripts else []
        self._body_cache: Optional[Node] = None

    def body(self) -> Optional[Node]:
        if self._body_cache is None:
            self._body_cache = self.root.find_first("body")
        return self._body_cache


class DOMBuilder(HTMLParser):
    """DOMBuilder(html_text).build() — не бросает на битом HTML (кроме «текста < 16» §5)."""

    def __init__(self, html_text: str = "", *, max_depth: int = MAX_DEPTH,
                 max_nodes: int = 0, max_attr_chars: int = 0):
        super().__init__(convert_charrefs=True)
        self._html = html_text or ""
        # потолки (F5): глубина ограничена сверху — рекурсивные проходы рендера/экстрактора
        # должны уложиться в стек интерпретатора
        self._max_depth = max(8, min(int(max_depth or MAX_DEPTH), MAX_DEPTH_HARD))
        self._max_nodes = max(0, int(max_nodes or 0))
        self._max_attr = max(0, int(max_attr_chars or 0))
        self._reset_state()

    # ---- служебное ------------------------------------------------------
    def _reset_state(self) -> None:
        self.root = Node("html")
        self.stack: list[_Frame] = [_Frame(self.root, "html", False)]
        self.head: Optional[Node] = None
        self.body_node: Optional[Node] = None
        self.warnings: list[Warning] = []
        self._warn_counts: dict[str, int] = {}
        self._overflow: dict[str, int] = {}   # теги, не пушнутые из-за MAX_DEPTH (§3.4)
        # ld+json (doc 07 §2): <script> входит в REMOVE_SUBTREE — содержимое не попадает
        # в дерево; L3 собирает сырой текст ld+json-скриптов и отдаёт их DomBuildResult,
        # чтобы _meta.py (L4) мог распарсить JSON-LD. Захват вне dead-zone.
        self._ld_capturing = False
        self._ld_buf: list[str] = []
        self._ld_scripts: list[str] = []
        self._nodes = 0
        self._full = False
        self._js_capturing = False
        self._js_buf: list[str] = []
        self._js_scripts: list[str] = []
        self._js_total = 0                     # max_nodes достигнут: дальше не разбираем

    def _warn(self, code: str, msg: str = "") -> None:
        if code == "MISMATCHED_END_TAG":
            if self._warn_counts.get(code, 0) >= _MAX_WARN_MISMATCHED:
                return
        self._warn_counts[code] = self._warn_counts.get(code, 0) + 1
        self.warnings.append(Warning(code, msg))

    def _in_skip(self) -> bool:
        for f in self.stack:
            if f.is_skip:
                return True
        return False

    def _merge_attrs(self, node: Node, attrs: list) -> None:
        for k, v in attrs or ():
            if k and k not in node.attrs:      # первый дубликат выигрывает (doc §1/§6)
                v = clean_text(v) if v is not None else ""
                if self._max_attr and len(v) > self._max_attr:
                    v = v[:self._max_attr]
                    self._limit("атрибут длиннее %d символов обрезан" % self._max_attr)
                node.attrs[k] = v

    def _limit(self, msg: str) -> None:
        if not self._warn_counts.get("INPUT_LIMIT"):
            self._warn("INPUT_LIMIT", msg)

    def _count_node(self) -> bool:
        """Учесть новый узел. False — потолок max_nodes достигнут (узел не создавать)."""
        if self._full:
            return False
        self._nodes += 1
        if self._max_nodes and self._nodes > self._max_nodes:
            self._full = True
            self._limit(f"больше {self._max_nodes} узлов DOM; хвост документа не разобран")
            return False
        return True

    def _ensure_head(self) -> Node:
        if self.head is None:
            h = Node("head")
            h.parent = self.root
            self.root.children.insert(0, h)
            self.head = h
        return self.head

    def _push_node(self, parent: Node, tag: str, attrs: list | None = None) -> Node:
        n = Node(tag, None, None)
        if attrs:
            self._merge_attrs(n, attrs)
        if tag == "pre":
            n.preserve_ws = True
        n.parent = parent
        parent.children.append(n)
        return n

    def _ensure_body(self) -> Node:
        if self.body_node is None:
            b = self._push_node(self.root, "body")
            self.body_node = b
            self.stack.append(_Frame(b, "body", False))
        return self.body_node

    def _content_target(self) -> Node:
        """Текущий родитель для вставки; flow-контент до <body> уходит в синтетический body (§3.5)."""
        top = self.stack[-1]
        if top.tag == "html":
            self._ensure_body()
            top = self.stack[-1]
        return top.node  # type: ignore[return-value]

    def _pop_to(self, index: int) -> list[_Frame]:
        popped = self.stack[index:]
        del self.stack[index:]
        return popped

    # ---- auto-close (§3.3) -------------------------------------------------
    def _auto_close(self, start_tag: str) -> None:
        closers = CLOSE_BY.get(start_tag)
        if not closers:
            return
        i = len(self.stack) - 1
        while i >= 1:
            t = self.stack[i].tag
            if t in closers:                    # нашли закрываемый предок — pop включая его
                # M1-ревью (regression test_li_closes_open_p): один старт-тег может закрыть
                # несколько вложенных закрываемых предков сразу (<li> поверх <p> поверх <li>) —
                # после pop продолжаем сканирование стека, а не выходим.
                self._pop_to(i)
                i = len(self.stack) - 1
                continue
            if t not in INLINE:                 # block-барьер: сквозь блоки не «ныряем»
                return
            i -= 1

    # ---- табличные контексты (§3.3 implicit tr/tbody) ----------------------
    def _ensure_row_context(self) -> None:
        """Для td/th: гарантировать открытый <tr> (и секцию при table без секции)."""
        for j in range(len(self.stack) - 1, -1, -1):
            t = self.stack[j].tag
            if t == "tr":
                return
            if t in SECTIONS:                   # секция есть — создаём tr внутри неё
                self._push_context_frame(self._push_node(self.stack[j].node, "tr"))
                return
            if t == "table":                    # td вне секции — неявные tbody+tr (doc §3.3)
                tb = self._push_node(self.stack[j].node, "tbody")
                self._push_context_frame(tb)
                tr = self._push_node(tb, "tr")
                self._push_context_frame(tr)
                return
            if t in ("html", "body"):           # таблицы нет — stray ячейка, generic-вставка
                return

    def _push_context_frame(self, node: Node) -> None:
        """Пуш служебного фрейма (implicit tr/tbody), минуя depth-cap логику вставки."""
        self.stack.append(_Frame(node, node.tag or "", False))

    # ---- HTMLParser события -------------------------------------------------
    def handle_decl(self, decl): pass          # doctype игнор

    def handle_pi(self, data): pass            # <?...> игнор (обычно мёртвый код)

    def unknown_decl(self, data): pass         # <![CDATA[ ... ]]> и пр. — игнор

    def handle_comment(self, data): pass       # комментарии не участвуют в извлечении текста

    def handle_data(self, data: str) -> None:
        if self._ld_capturing and data is not None:   # ld+json (doc 07 §2): в буфер, не в дерево
            self._ld_buf.append(data)
            return
        if self._js_capturing and data is not None:   # inline-JS: в буфер (поиск переадресации)
            room = _MAX_INLINE_JS - self._js_total
            if room > 0:
                piece = data[:room]
                self._js_buf.append(piece)
                self._js_total += len(piece)
            return
        if not data or self._in_skip() or self._full:
            return
        # F5: чистим ПОСЛЕ декодирования сущностей (convert_charrefs) — `&#8203;`, `&shy;`
        # в сыром HTML ещё не символы, и чистка до разбора их не видит
        data = clean_text(data)
        if not data:
            return
        if len(self.stack) == 1 and not data.strip():
            return                              # структурный whitespace на уровне root — мимо
        parent = self._content_target()
        if parent.children and parent.children[-1].tag is None:
            last = parent.children[-1]          # склейка смежных текстовых узлов
            last.text = (last.text or "") + data  # храним как есть (§4); нормализация — зона ntext()/рендерера
        else:
            if not self._count_node():
                return
            t = Node(None, None, data)
            t.parent = parent
            parent.children.append(t)

    def handle_startendtag(self, tag, attrs):
        # `<br/>` и пр. — как обычный start-тег; самозакрытие не-void в HTML5 игнорируется
        # (не foreign content). Void всё равно не пушится.
        # Исключение — шум из REMOVE_SUBTREE и <button/>: самозакрытый `<button/>`,
        # `<select/>`, `<template/>`, `<script src=…/>` не открывает мёртвую зону до конца
        # документа (содержимого у них нет).
        t = tag.lower()
        if t in REMOVE_SUBTREE or t in DROP_UNLESS_BLOCK:
            return
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        tag = tag.lower()
        if self._in_skip():                     # мёртвая зона REMOVE_SUBTREE (§2)
            if tag in REMOVE_SUBTREE:           # вложенный dead-тег — ещё один счётчик-фрейм
                if tag not in VOID:             # void (input/embed…) не ждёт close — фрейм не пушим,
                    self.stack.append(_Frame(None, tag, True))   # иначе _in_skip() навсегда True
            return                              # void-шум в dead-zone игнорируется полностью
        if tag == "html":                       # повторный <html> / атрибуты на него
            self._merge_attrs(self.root, attrs)
            return
        if tag == "head":
            self._ensure_head()                 # head не пушится в стек; дети — через HEAD_ONLY
            return
        if tag == "body":
            b = self._ensure_body()
            if attrs:                           # повторный <body> — merge атрибутов
                self._merge_attrs(b, attrs)
            return

        # ld+json (doc 07 §2): начать захват сырого текста; script уйдёт в dead-frame ниже,
        # но данные собираются в handle_data до проверки _in_skip().
        if tag == "script" and not self._ld_capturing:
            atype = ""
            for k, v in attrs or ():
                if k and k.lower() == "type" and v:
                    atype = (v or "").strip().lower()
            has_src = any(k and k.lower() == "src" for k, _v in attrs or ())
            if "application/ld+json" in atype:
                self._ld_capturing = True
                self._ld_buf = []
            elif not has_src and atype in _JS_TYPES and not self._in_skip():
                self._js_capturing = True
                self._js_buf = []

        if tag in REMOVE_SUBTREE:               # FLOW_NOISE (§2): содержимое не в дереве
            if tag not in VOID:                 # void (input/embed…) — без фрейма И без узла:
                self.stack.append(_Frame(None, tag, True))  # close придёт и снимет фрейм
            return                              # у void нет </tag>, фрейм никогда бы не снялся

        if self._full:
            return
        if tag in HEAD_ONLY and len(self.stack) == 1 and self.body_node is None:
            parent = self._ensure_head()        # head-жизнь для _meta.py (title/meta/link/base)
        else:
            self._auto_close(tag)               # §3.3 перед пушем
            if tag in CELLS:                    # implicit tr/tbody (§3.3)
                self._ensure_row_context()
            parent = self._content_target()

        if not self._count_node():
            return
        node = self._push_node(parent, tag, attrs)

        if tag not in VOID:                     # §3.1 void не ждёт close и не имеет детей
            if len(self.stack) >= self._max_depth:  # §3.4 div-штормы: флаттен вместо углубления
                self._overflow[tag] = self._overflow.get(tag, 0) + 1
                if not self._warn_counts.get("DEPTH_LIMIT"):
                    self._warn("DEPTH_LIMIT",
                               f"вложенность ≥ {self._max_depth}; содержимое флаттенится")
            else:
                self.stack.append(_Frame(node, tag, False))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._ld_capturing and tag == "script":   # завершение ld+json (doc 07 §2)
            self._ld_capturing = False
            text = "".join(self._ld_buf).strip()
            self._ld_buf = []
            if text:
                self._ld_scripts.append(text)
        if self._js_capturing and tag == "script":
            self._js_capturing = False
            text = "".join(self._js_buf).strip()
            self._js_buf = []
            if text:
                self._js_scripts.append(text)
        if self._in_skip():                     # закрытие внутри мёртвой зоны (§2/§3.1-3.2)
            for i in range(len(self.stack) - 1, 0, -1):
                f = self.stack[i]
                if f.is_skip and f.tag == tag:
                    self._pop_to(i)
                    return
            return                              # прочие теги в dead-zone — молча игнор
        if tag in ("html", "body", "head"):     # §3.5 — `</html>` раньше конца не валит билд
            return
        if tag in VOID:                         # §3.1 `</br>` и т.п.
            self._warn("MISMATCHED_END_TAG", f"закрывающий void-тег </{tag}>")
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if not self.stack[i].is_skip and self.stack[i].tag == tag:
                popped = self._pop_to(i + 1)    # intermediate...
                self.stack.pop()                # ...и сам совпавший фрейм (включительно)
                bad = [f for f in popped
                       if not (f.tag in _AUTO_OK_INTERMEDIATES or f.tag in INLINE)]
                if bad:                         # один warning на событие, не на каждый (§3.4)
                    names = ",".join(f.tag for f in bad[:5])
                    self._warn("MISMATCHED_END_TAG", f"</{tag}> сквозь незакрытые <{names}…>")
                return
        cnt = self._overflow.get(tag, 0)
        if cnt:                                 # не закрывали из-за depth-cap — тихо сворачиваем
            self._overflow[tag] = cnt - 1
            return
        self._warn("MISMATCHED_END_TAG", f"</{tag}> без открытого предка")

    # ---- публичный API --------------------------------------------------------
    def build(self) -> DomBuildResult:
        self._reset_state()
        try:
            self.feed(self._html)               # HTMLParser не бросает на битом разметке
            self.close()
        except AssertionError as exc:           # внутренности html.parser при жёстко битых данных
            raise DomBuildError(f"парсер не смог скормить документ: {exc!r}") from None
        _unwrap_pass(self.root)
        result = DomBuildResult(self.root, self.warnings, self._ld_scripts, self._js_scripts)
        body = self.body_node or self.root.find_first("body")
        text_len = len(body.ntext()) if body is not None else 0
        if text_len < _MIN_DOC_TEXT_CHARS:      # §5 — единственное исключение из «не бросает»
            err = DomBuildError(f"документ пуст или не HTML (текста {text_len} < "
                                f"{_MIN_DOC_TEXT_CHARS})")
            # разобранное всё равно отдаём: у пустой страницы-переадресации в <head> есть
            # <meta refresh>/<link canonical> — пайплайн достанет адрес (0.5.0)
            err.partial = result
            raise err
        return result


# ---------------------------------------------------------------- unwrap pass (§2)

def _unwrap_pass(root: Node) -> None:
    """UNWRAP_KEEP_CHILDREN (form/svg): тег убираем, дети поднимаются на его место.
    <button>: блоки внутри — поднимаются, подпись — выбрасывается.
    Итеративно (post-order): глубина дерева не ограничена стеком Python."""
    order: list[Node] = []
    stack = [root]
    while stack:
        n = stack.pop()
        if n.tag is None:
            continue
        order.append(n)
        stack.extend(n.children)
    for node in reversed(order):              # дети раньше родителей
        if not any(ch.tag in DROP_UNLESS_BLOCK or ch.tag in UNWRAP_KEEP_CHILDREN
                   for ch in node.children if ch.tag is not None):
            continue
        new_children: list[Node] = []
        for ch in node.children:
            if ch.tag is not None and ch.tag in DROP_UNLESS_BLOCK:
                if any(d.tag in _BLOCKISH for d in ch.iter_elems()):
                    for gc in ch.children:              # блоки внутри кнопки — контент
                        if gc.tag is None and not (gc.text or "").strip():
                            continue
                        gc.parent = node
                        new_children.append(gc)
                continue                                # подпись кнопки — шум
            if ch.tag is not None and ch.tag in UNWRAP_KEEP_CHILDREN:
                for gc in ch.children:
                    gc.parent = node
                    new_children.append(gc)
            else:
                new_children.append(ch)
        node.children[:] = new_children


__all__ = [
    "Node", "DOMBuilder", "DomBuildResult", "dump", "mark_dropped",
    "INLINE", "VOID", "RAWTEXT", "HEAD_ONLY", "REMOVE_SUBTREE", "UNWRAP_KEEP_CHILDREN",
    "CLOSE_BY", "MAX_DEPTH", "MAX_DEPTH_HARD",
]
