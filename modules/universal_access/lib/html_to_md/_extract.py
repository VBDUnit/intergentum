# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_extract — L2b экстрактор основного контента (doc 04, слой по doc 01 §2).

Чистая функция от ``(tree, meta, opt)``: выбирает корень статьи из DOM-дерева
(doc 02), возвращает ``ExtractionPlan(root, method, words, outside_ratio, link_density,
warnings)``. Confidence считает пайплайн по формуле doc 04 §8 (``_pipeline._compute_confidence``);
здесь готовим только входные данные для неё (words / outside_ratio / link_density).

Зависимости строго вниз: ``_dom``, ``_patterns``, контракт. НЕ импортирует
``_render``/``_images``/``_pipeline`` (правило слоёв doc 01 §2, циклы запрещены).

Порядок выбора — fallback-цепочка doc 04 §7:
    F0 semantic fast-path (§3)            method='semantic'
    F1 density scoring (§4–§6)           method='scored'
    F2 density_fallback                   method='density_fallback'
    F3 body_root + NO_MAIN_CANDIDATE     method='body_fallback'

Принятые интерпретации (см. docs/progress.md «Отклонения»):
- title_bonus (§5) считается через ``difflib.SequenceMatcher`` по ОТСОРТИРОВАННЫМ
  спискам слов заголовка/hn — иначе сравнение множеств недетерминировано (PYTHONHASHSEED),
  что ломало бы property-тест детерминизма doc 08 §5. Значение ratio то же.
- «synthetic container» F2 (§7) реализован маркировкой ``dropped`` несодержащих
  выбранных блоков сиблингов под общим предком (эквивалентный рендер, без репарента).
- body-кандидат не участвует в выборе 'scored' (§5 «метод присвоится body_fallback»):
  если достойного контейнера нет — переходим к F2/F3.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Optional

from ._contract import ExtractOptions, Metadata, Warning
from ._util import dim
from ._dom import DomBuildResult, Node, mark_dropped, set_undropped
from ._patterns import (EXTRACT_WORD_RE, NEG_CONTEXT_EXEMPT, NEG_MILD_PATTERNS,
                        NEG_STRONG_PATTERNS,
                        POSITIVE_CLASS_PATTERNS, SIGNAL_TOKEN_SPLIT_RE,
                        SRCSET_WIDTH_RE, IMG_FILENAME_SIZE_RE)

# ---------------------------------------------------------------- термины (doc 04 §1)

CANDIDATE_TAGS = frozenset({"div", "section", "article", "main", "aside", "td"})
UNIT_TAGS = frozenset({"p", "pre", "blockquote", "figcaption", "dd", "li", "td", "th",
                       "h1", "h2", "h3", "h4", "h5", "h6"})

# ---------------------------------------------------------------- сущности (doc 01 §3)


@dataclass
class Candidate:
    """Кандидат-контейнер + кэшированные метрики (§2) и накопленный скоринг."""
    node: Node
    score: float = 0.0          # плотностной аккумулятор (§5)
    final_score: float = 0.0    # density + class + semantic (+title) × link-штраф
    words: int = 0
    chars: int = 0
    link_chars: int = 0
    ld: float = 0.0             # link_density = link_chars / max(chars,1)
    depth: int = 0
    order: int = 0              # document-order индекс (для tie-break §6)
    class_score: int = 0        # §4
    semantic_boost: int = 0     # §3 (+25/+60)
    is_body: bool = False       # last-resort fallback-кандидат


@dataclass
class ExtractionPlan:
    """Выход экстрактора (doc 04): корень для рендера + данные для confidence."""
    root: Node
    method: str                 # semantic | scored | density_fallback | body_fallback
    words: int = 0
    outside_ratio: float = 0.0  # min(1, words(second вне root)/words(root)) — §8
    link_density: float = 0.0   # ld(root) — §8
    warnings: list[Warning] = field(default_factory=list)


# ---------------------------------------------------------------- метрики (§2)

def _count_words(text: str) -> int:
    """Число RU/EN слов (doc 04 §1, regex дословно из _patterns)."""
    return len(EXTRACT_WORD_RE.findall(text)) if text else 0


def _link_chars(node: Node) -> int:
    """Символы текста внутри <a> поддерева (с учётом dropped)."""
    return sum(len(a.ntext()) for a in node.iter_elems("a"))


def _ld(node: Node, text: Optional[str] = None) -> float:
    t = node.ntext() if text is None else text
    return _link_chars(node) / max(len(t), 1)


def _commas(node: Node) -> int:
    """Кол-во ',' '；' ';' в тексте unit'а (doc 04 §2.3)."""
    t = node.ntext()
    return sum(t.count(ch) for ch in (",", "；", ";"))


def _make_candidate(node: Node, order: int, is_body: bool = False) -> Candidate:
    text = node.ntext()
    words = _count_words(text)
    chars = len(text)
    link_chars = _link_chars(node)
    return Candidate(
        node=node, score=0.0, final_score=0.0, words=words, chars=chars,
        link_chars=link_chars, ld=link_chars / max(chars, 1), depth=node.depth,
        order=order, class_score=0, semantic_boost=0, is_body=is_body,
    )


def _build_candidates(body: Node) -> list[Candidate]:
    """Все candidate-элементы поддерева body (document order) + body как last-resort."""
    cands: list[Candidate] = []
    order = 0
    stack = [body]
    while stack:
        n = stack.pop()
        if n.tag is None or n.dropped:
            continue
        if n.tag in CANDIDATE_TAGS:
            cands.append(_make_candidate(n, order))
            order += 1
        stack.extend(reversed(n.children))
    cands.append(_make_candidate(body, order, is_body=True))   # body — всегда участник (§5)
    return cands


def _ensure_candidate(cands: list[Candidate], node: Node) -> Candidate:
    """Кандидат для узла (semantic-элемент может не быть candidate-tag'ом)."""
    for c in cands:
        if c.node is node:
            return c
    c = _make_candidate(node, len(cands))
    cands.append(c)
    return c


# ---------------------------------------------------------------- дерево (§6/§8)

def _is_ancestor(a: Node, b: Node) -> bool:
    """a — строгий предок b."""
    p = b.parent
    while p is not None:
        if p is a:
            return True
        p = p.parent
    return False


def _contains(a: Node, b: Node) -> bool:
    """a — предок-или-сам b (b внутри a)."""
    return a is b or _is_ancestor(a, b)


def _rel_depth(n: Node, body: Node) -> int:
    """Глубина n относительно body (0 = прямой ребёнок body)."""
    d = 0
    p = n.parent
    while p is not None and p is not body:
        d += 1
        p = p.parent
    return d


_HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")


# ---------------------------------------------------------------- class/ID сигналы (§4)

def _signal_string(node: Node) -> str:
    return (node.id() + " " + " ".join(node.classes())).lower()


def _signal_tokens(node: Node) -> set[str]:
    return set(SIGNAL_TOKEN_SPLIT_RE.split(_signal_string(node))) - {""}


def _neg_strong_hit(tokens: set[str]) -> bool:
    for p in NEG_STRONG_PATTERNS:
        for tk in tokens:
            if p.fullmatch(tk) is not None:
                exempt = NEG_CONTEXT_EXEMPT.get(tk)
                if exempt and tokens & exempt:
                    continue
                return True
    return False


def _class_score(node: Node) -> int:
    """doc 04 §4. Корневой путь (body/html) не наказываем. Сигналы — по токенам id/class."""
    if node.tag in ("body", "html"):
        return 0
    s = _signal_string(node)
    if not s.strip():
        return 0
    names = {n.lower() for n in ([node.id()] + node.classes()) if n}
    tokens = set(SIGNAL_TOKEN_SPLIT_RE.split(s)) - {""}

    score = 0
    # NEG_STRONG: совпадение с токеном → −60 один раз
    if _neg_strong_hit(tokens):
        score -= 60
    # POSITIVE: +25 за совпадение (fullmatch имени/токена), cap +50
    pos_hits = sum(
        1 for p in POSITIVE_CLASS_PATTERNS
        if any(p.fullmatch(nm) is not None for nm in names)
        or any(p.fullmatch(tk) is not None for tk in tokens)
    )
    score += min(pos_hits * 25, 50)
    # NEG_MILD: −20 каждое, cap −40 (по токенам)
    mild_hits = sum(1 for p in NEG_MILD_PATTERNS if any(p.fullmatch(tk) for tk in tokens))
    score += max(-40, -20 * mild_hits)
    return score


def _has_neg_strong(node: Node) -> bool:
    return _neg_strong_hit(_signal_tokens(node))


# ---------------------------------------------------------------- fast-path semantic (§3)

def _find_itemprop_articlebody(body: Node) -> Optional[Node]:
    """Ровно один элемент, у которого itemprop содержит 'articlebody' (по токенам attr)."""
    found = []
    for e in body.iter_elems():
        if e.tag is None:
            continue
        ip = e.attr("itemprop")
        if not ip:
            continue
        toks = {t.strip().lower() for t in ip.split()}
        if "articlebody" in toks:
            found.append(e)
    return found[0] if len(found) == 1 else None


def _find_mains(body: Node) -> list[Node]:
    """<main> и [role=main], без дублей, в document order."""
    seen: list[Node] = []
    for e in body.iter_elems("main"):
        if e not in seen:
            seen.append(e)
    for e in body.iter_elems():
        if e.tag is None:
            continue
        if e.attr("role").strip().lower() == "main" and e not in seen:
            seen.append(e)
    return seen


def _semantic_pass(cands, body, meta, opt, body_words):
    """§3. Возвращает (root_node|None, trusted). Применяет boost'ы к кандидатам."""
    if not opt.use_semantic_hints:
        return None, False

    # §3.1 itemprop articleBody → +60; words≥150 & ld<0.5 → выбрать сразу
    item_el = _find_itemprop_articlebody(body)
    if item_el is not None:
        cand = _ensure_candidate(cands, item_el)
        cand.semantic_boost += 60
        if cand.words >= 150 and cand.ld < 0.5:
            return cand.node, True

    # §3.2 ровно один <main>/[role=main]: trust если words ≥ min(300, 0.35*body_words) и ≥100 (§3.3)
    mains = _find_mains(body)
    if len(mains) == 1:
        m = mains[0]
        cand = _ensure_candidate(cands, m)
        threshold = min(300, int(round(0.35 * body_words)))
        if cand.words >= max(threshold, opt.min_words) and cand.words >= 100:
            return cand.node, True
        cand.semantic_boost += 60   # не доверяем → boost + полный скоринг

    # §3 единственный <article> без других article'ов → +25 (не fast-path)
    articles = list(body.iter_elems("article"))
    if len(articles) == 1:
        _ensure_candidate(cands, articles[0]).semantic_boost += 25

    return None, False


# ---------------------------------------------------------------- плотностной скоринг (§5)

def _title_bonus_candidate(cands, meta) -> Optional[Node]:
    """§5 title_bonus (+15 один раз на дерево): первый кандидат (doc order), чьё поддерево
    содержит h1/h2 с token-overlap ≥ 0.7 слов заголовка."""
    title = (meta.title or "").strip() if meta is not None else ""
    if not title:
        return None
    tw = sorted(set(EXTRACT_WORD_RE.findall(title.lower())))
    if not tw:
        return None
    if not cands:
        return None
    # Линейно: каждый h1/h2 сравниваем с заголовком ОДИН раз (раньше — заново для каждого
    # кандидата, O(кандидаты × заголовки) вызовов SequenceMatcher), затем помечаем предков.
    top = cands[0].node
    while top.parent is not None:
        top = top.parent
    marked: set[int] = set()
    for hn in top.iter_elems(("h1", "h2")):
        if hn.dropped:
            continue
        hw = sorted(set(EXTRACT_WORD_RE.findall(hn.ntext().lower())))
        if not hw or difflib.SequenceMatcher(None, tw, hw).ratio() < 0.7:
            continue
        p = hn
        while p is not None and id(p) not in marked:
            marked.add(id(p))
            p = p.parent
    for c in cands:                                   # первый кандидат в порядке документа
        if id(c.node) in marked:
            return c.node
    return None


def _density_score(cands, body, meta) -> None:
    """§5: разносим плотность по unit'ам на двух предков-кандидатов; финальный score."""
    cand_by_node = {c.node: c for c in cands}

    # проход по unit'ам (w ≥ 15): a1 += s, a2 += s/2
    stack = [body]
    while stack:
        n = stack.pop()
        if n.tag is None or n.dropped:
            continue
        if n.tag in UNIT_TAGS:
            w = _count_words(n.ntext())
            if w >= 15:
                s = 10 * min(w / 100, 3.0) + 4 * min(_commas(n), 3)
                a1 = a2 = None
                p = n.parent
                while p is not None:
                    c = cand_by_node.get(p)
                    if c is not None:
                        if a1 is None:
                            a1 = c
                        else:
                            a2 = c
                            break
                    p = p.parent
                if a1 is not None:
                    a1.score += s
                if a2 is not None:
                    a2.score += s / 2.0
        stack.extend(reversed(n.children))

    bonus_node = _title_bonus_candidate(cands, meta)
    for c in cands:
        total = c.score + c.class_score + c.semantic_boost
        if c.node is bonus_node:
            total += 15
        # link-density штраф (§5)
        if c.ld > 0.70:
            total *= 0.2
        elif c.ld > 0.45:
            total *= 0.5
        c.final_score = total


# ---------------------------------------------------------------- top-candidate + prune (§6)

def _pick_best(eligible):
    """§6: max по final_score; tie → меньшая глубина (ближе к body), затем document order."""
    best = min(eligible, key=lambda c: (-c.final_score, c.depth, c.order))
    return _collapse_down(best, eligible)


def _collapse_down(best, cands):
    """§6 collapse-вниз: вложенные .content>.article-body → leaf-контейнер."""
    while True:
        qual = [c for c in cands
                if c.node is not best and _contains(best, c.node)
                and c.final_score >= 0.9 * best.final_score
                and (best.words == 0 or c.words >= 0.75 * best.words)]
        if not qual:
            break
        # самый глубокий из подходящих (leaf), tie → document order
        best = min(qual, key=lambda c: (-c.depth, c.order))
    return best


def _img_width(img: Node) -> int:
    """Подсказка ширины картинки (doc 06 §2): attr width / srcset '…Nw' / '-WxH-' в имени."""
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


def _has_wide_image(node: Node) -> bool:
    """§6.3 ALWAYS_KEEP_IF_CONTENT: <img> с шириной ≥ 120px."""
    for img in node.iter_elems("img"):
        if _img_width(img) >= 120:
            return True
    return False


def _unit_words(node: Node) -> int:
    """Суммарные слова unit'ов поддерева (для §6.3)."""
    return sum(_count_words(u.ntext()) for u in node.iter_elems(tuple(UNIT_TAGS)))


def _should_drop_rule1(n: Node) -> bool:
    """§6.1: NEG_STRONG hit и (words<80 или ld>0.4); защита ≥3 unit'а w≥60 и §6.3."""
    if not _has_neg_strong(n):
        return False
    t = n.ntext()
    w = _count_words(t)
    ld = _link_chars(n) / max(len(t), 1)
    if not (w < 80 or ld > 0.4):
        return False
    big_units = sum(1 for u in n.iter_elems(tuple(UNIT_TAGS)) if _count_words(u.ntext()) >= 60)
    if big_units >= 3:
        return False                       # «комментарии в начале статьи» — редкий ложный case
    if _has_wide_image(n):                 # §6.3 ALWAYS_KEEP_IF_CONTENT
        return False
    if _unit_words(n) >= 40:              # §6.3
        return False
    return True


def _prune_root(root: Node, opt) -> list[Node]:
    """§6 prune внутри root (маркировка dropped, не мутация children). Возвращает дропнутые."""
    dropped: list[Node] = []

    # §6.1 — все потомки (pre-order; дропнутое поддерево не обходим)
    stack = [root]
    while stack:
        n = stack.pop()
        if n.tag is None or n.dropped:
            continue
        if n is not root and _should_drop_rule1(n):
            if _drop_keeping_heading(n, dropped):
                continue
            mark_dropped(n, "neg-strong")
            dropped.append(n)
            continue
        stack.extend(reversed(n.children))

    # §6.2 — прямые children root с ld>0.85 и words<30 («см. также», крошки внутри контейнера)
    for ch in list(root.children):
        if ch.tag is None or ch.dropped:
            continue
        # заголовок-якорь (`<h2><a href="#install">…</a></h2>`, README/доки) и нумерованные
        # списки источников — контент, а не «крошки»
        if ch.tag in _HEADINGS or ch.tag == "ol" or ch.find_first(_HEADINGS) is not None:
            continue
        t = ch.ntext()
        w = _count_words(t)
        ld = _link_chars(ch) / max(len(t), 1)
        if ld > 0.85 and w < 30:
            mark_dropped(ch, "breadcrumb")
            dropped.append(ch)

    return dropped


def _drop_keeping_heading(n: Node, dropped: list[Node]) -> bool:
    """Шапка с заголовком статьи (`<header class=entry-header><h1>…`): выбросить всё, кроме
    заголовка. True — обработано так; False — заголовка нет, дропать узел целиком."""
    if not ({"header", "шапка"} & _signal_tokens(n)) and n.tag != "header":
        return False                       # только шапки: «Комментарии (15)» не оставляем
    heads = [h for h in n.iter_elems(("h1", "h2")) if not h.dropped]
    if not heads or len(heads) > 2:
        return False
    keep: set[int] = set()
    for h in heads:
        p = h
        while p is not None and p is not n:
            keep.add(id(p))
            p = p.parent
    stack = [n]
    while stack:
        x = stack.pop()
        for c in x.children:
            if c.tag is None:
                continue
            if id(c) in keep:
                if c.tag not in ("h1", "h2"):
                    stack.append(c)
            elif not c.dropped:
                mark_dropped(c, "neg-strong")
                dropped.append(c)
    return True


def _undrop(nodes: list[Node]) -> None:
    """Откат prune (§6.4): снимаем маркировку и инвалидируем кэш ntext (doc 02 §1)."""
    for n in nodes:
        set_undropped(n)


# ---------------------------------------------------------------- F2 density_fallback (§7)

def _lca(nodes, body):
    """Общий предок набора узлов (не выше body)."""
    if not nodes:
        return body

    def chain(n):
        s = set()
        p = n
        while p is not None and p is not body:
            s.add(p)
            p = p.parent
        s.add(body)
        return s

    common = chain(nodes[0])
    for n in nodes[1:]:
        common &= chain(n)
    best = None
    for x in common:
        if x.tag is None:
            continue
        if best is None or x.depth > best.depth:
            best = x
    return best or body


def _drop_subtrees_without(anc, keep_ids) -> list:
    """F2 «synthetic container»: под anc дропаем ветки без выбранных блоков, но только
    похожие на обвязку (ссылочные, с NEG-сигналом или без слов). Заголовки, код, короткие
    списки и абзацы без ссылок между ключевыми блоками — это сама статья. Возвращает
    дропнутые (для отката)."""

    def has_keep(n):
        st = [n]
        while st:
            x = st.pop()
            if id(x) in keep_ids:
                return True
            if x.tag is not None and not x.dropped:
                st.extend(x.children)
        return False

    dropped = []
    for ch in list(anc.children):
        if ch.tag is None or ch.dropped:
            continue
        if has_keep(ch):
            continue
        t = ch.ntext()
        w = _count_words(t)
        ld = _link_chars(ch) / max(len(t), 1)
        if w == 0 or ld > 0.5 or _has_neg_strong(ch):
            mark_dropped(ch, "density_fallback")
            dropped.append(ch)
    return dropped


def _density_fallback(body, cands, opt, warnings):
    """§7 F2: блоки = p/li/pre/hn вершинного уровня (глубина ≤ 6 от body)."""
    blocks = []
    stack = [body]
    while stack:
        n = stack.pop()
        if n.tag is None or n.dropped:
            continue
        if n.tag in UNIT_TAGS and _rel_depth(n, body) <= 6:
            t = n.ntext()
            w = _count_words(t)
            ld = _link_chars(n) / max(len(t), 1)
            blocks.append((n, w * (1 - ld), w))
        stack.extend(reversed(n.children))

    if not blocks:
        return None
    max_score = max(b[1] for b in blocks)
    kept = [b for b in blocks if b[1] >= 0.3 * max_score and b[2] > 0]
    keep_ids = {id(b[0]) for b in kept}

    def nested_in_kept(n):
        p = n.parent
        while p is not None and p is not body:
            if id(p) in keep_ids:
                return True
            p = p.parent
        return False

    # слова — без двойного счёта вложенных unit'ов (blockquote>p, li>li)
    if sum(b[2] for b in kept if not nested_in_kept(b[0])) < 250:
        return None

    anc = _lca([b[0] for b in kept], body)
    dropped = _drop_subtrees_without(anc, keep_ids)
    root = anc if anc is not None else body
    if _count_words(root.ntext()) < 250:
        _undrop(dropped)                   # не наш случай — дерево как было (для body_fallback)
        return None
    return _make_plan(root, "density_fallback", cands, warnings)


# ---------------------------------------------------------------- F3 body_fallback (§7)

def _body_fallback(body, cands, opt, warnings):
    """§7 F3: root=body + NO_MAIN_CANDIDATE (words<200 → EMPTY_CONTENT)."""
    w = _count_words(body.ntext())
    warnings.append(Warning("NO_MAIN_CANDIDATE", "кандидат не найден; body-фолбэк"))
    if w < 200:
        warnings.append(Warning("EMPTY_CONTENT", f"мало текста в body ({w} слов)"))
    return _make_plan(body, "body_fallback", cands, warnings)


# ---------------------------------------------------------------- confidence-данные (§8)

def _outside_ratio(root: Node, cands) -> float:
    """§8: second = max score среди кандидатов НЕ внутри root и не предков root."""
    best = None
    for c in cands:
        n = c.node
        if n is root or _contains(root, n):
            continue          # внутри root (или сам root)
        if _is_ancestor(n, root):
            continue          # предок root
        if best is None or c.final_score > best.final_score:
            best = c
    if best is None:
        return 0.0
    rw = max(_count_words(root.ntext()), 1)
    ow = _count_words(best.node.ntext())
    return min(1.0, ow / rw)


def _make_plan(root: Node, method: str, cands, warnings) -> ExtractionPlan:
    text = root.ntext()
    words = _count_words(text)
    ld = _link_chars(root) / max(len(text), 1)
    return ExtractionPlan(
        root=root, method=method, words=words,
        outside_ratio=_outside_ratio(root, cands), link_density=ld,
        warnings=list(warnings),
    )


# ---------------------------------------------------------------- noscript fallback (§9 MVP)

def _noscript_fallback(body, cands, warnings):
    """§9 MVP: если достойного кандидата нет, а в <noscript> есть p'ы суммарно ≥ 300 chars —
    использовать его содержимое (method='noscript_fallback')."""
    for ns in body.iter_elems("noscript"):
        if ns.dropped:
            continue
        total = sum(len(p.ntext()) for p in ns.iter_elems("p"))
        if total >= 300 and _count_words(ns.ntext()) > 0:
            return _make_plan(ns, "noscript_fallback", cands, warnings)
    return None


# ---------------------------------------------------------------- пагинация (§10)

def _check_pagination(root: Node, opt, warnings) -> None:
    """§10: ссылки ?page=2 / ?p=N / /N/ рядом с root ≥ 3 → PAGINATION_SUSPECTED."""
    from ._patterns import PAGINATION_LINK_RE
    count = 0
    for a in root.iter_elems("a"):
        href = a.attr("href")
        if href and PAGINATION_LINK_RE.search(href):
            count += 1
            if count >= 3:
                warnings.append(Warning("PAGINATION_SUSPECTED", "возможна пагинация статьи"))
                return


# ---------------------------------------------------------------- публичный вход

def select_content(tree: DomBuildResult, meta: Metadata, opt: ExtractOptions) -> ExtractionPlan:
    """L2b: выбрать корень основного контента (fallback-цепочка doc 04 §7)."""
    body = tree.body()
    warnings: list[Warning] = []

    if body is None:   # пайплайн уже ловит DomBuildError; защитный путь
        return ExtractionPlan(
            root=Node("body"), method="body_fallback", words=0, outside_ratio=0.0,
            link_density=0.0, warnings=[Warning("EMPTY_CONTENT", "нет <body> в документе")],
        )

    body_words = _count_words(body.ntext())
    cands = _build_candidates(body)
    for c in cands:
        c.class_score = _class_score(c.node)

    # F0 — semantic fast-path (§3): либо ранний выход, либо boost'ы для скоринга
    sem_root, trusted = _semantic_pass(cands, body, meta, opt, body_words)
    if trusted and sem_root is not None:
        # §6 prune внутри semantic-root (боковая сессия §5#1): chrome ВНУТРИ root
        # невидим для outside_ratio (§8), поэтому режем его теми же правилами 1–2.
        _check_pagination(sem_root, opt, warnings)   # до prune — как в F1 (§10)
        dropped = _prune_root(sem_root, opt)
        if _count_words(sem_root.ntext()) >= opt.min_content_chars / 5:   # §6.4
            return _make_plan(sem_root, "semantic", cands, warnings)
        # §6.4 откат: prune съел почти всё → вернуть root как есть (trusted-вердикт
        # §3 остаётся в силе; повторный скоринг F1 дропнул бы те же блоки и упал
        # в body_fallback — потеря слов).
        _undrop(dropped)
        return _make_plan(sem_root, "semantic", cands, warnings)

    # F1 — density scoring (§4–§6)
    _density_score(cands, body, meta)
    eligible = [c for c in cands
                if (not c.is_body) and c.words >= opt.min_words and c.chars >= 150]
    if eligible:
        best = _pick_best(eligible)
        root = best.node
        # §10 пагинация — ДО prune: ссылки-пагинация могут быть дропнуты правилом 2,
        # но «рядом с root» детект должен работать независимо от последующего дропа.
        _check_pagination(root, opt, warnings)
        dropped = _prune_root(root, opt)
        # §6.4: после prune words(root) < min_content_chars/5 → откат + fallback
        if _count_words(root.ntext()) >= opt.min_content_chars / 5:
            return _make_plan(root, "scored", cands, warnings)
        _undrop(dropped)

    # §9 MVP — noscript_fallback (когда достойного кандидата нет, а в <noscript> есть текст)
    plan = _noscript_fallback(body, cands, warnings)
    if plan is not None:
        return plan

    # F2 — density_fallback (§7)
    plan = _density_fallback(body, cands, opt, warnings)
    if plan is not None:
        _check_pagination(plan.root, opt, plan.warnings)
        return plan

    # F3 — body_fallback (§7)
    return _body_fallback(body, cands, opt, warnings)


__all__ = [
    "select_content", "ExtractionPlan", "Candidate",
    "CANDIDATE_TAGS", "UNIT_TAGS",
]
