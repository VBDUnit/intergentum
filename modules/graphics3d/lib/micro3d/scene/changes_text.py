# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.changes_text — класс-конвертер «события дельты → текст» (АРХ_ДИАГНОСТИКА §1, ТЗ Д2).

Решение Дмитрия (2026-10-27): операции выдают ВСЕ данные (`Scene.changes` — словари с коротким
именем, id кадра, цветом и его названием, тегами, видом поверхности, соседями по ребру), а текст
формирует ОТДЕЛЬНЫЙ класс. Операции и реестр имён строк не собирают никогда (гейт по AST в
`tests/test_changes_text.py`); другой вид текста (язык, markdown, построчно для лога) — наследник,
перекрывший `header` / `group` / `line`, без правки операций.

    print(ChangesText().format(scene.changes(mark)))
"""
from ..core.limits import _builder_h

#: значок вида события в строке (порядок вывода групп — тот же)
MARKS = (("collapsed", "⇩схлопнут"), ("node_created", "＋узел"), ("created", "+"), ("split", "÷"), ("modified", "~"), ("merged", "∪"),
         ("deleted", "−"), ("node_deleted", "−узел"), ("node_moved", "↦поза"), ("material_assigned", "материал"))
_ORDER = {k: i for i, (k, _m) in enumerate(MARKS)}
_MARK = dict(MARKS)


class ChangesText:
    """Текст дельты для агента: заголовок со счётом, затем по узлам — строка на событие.

    Строка грани: значок, короткое имя, название цвета, вид поверхности, теги, соседи —
    ровно те же имя и цвет, что подпись и палитра на картинке разметки (одна `face_info`)."""

    def format(self, events, h=None):
        h = _builder_h(h)
        h.stress()
        h.stress_amount(len(events) / 256.0)
        if not events:
            return self.header(events)
        out = [self.header(events)]
        nodes = []
        by_node = {}
        for e in events:
            k = e.get("node")
            if k not in by_node:
                by_node[k] = []
                nodes.append(k)
            by_node[k].append(e)
        for k in nodes:
            out.extend(self.group(k, by_node[k]))
        return "\n".join(out)

    def header(self, events):
        if not events:
            return "изменений нет"
        count = {}
        for e in events:
            count[e["kind"]] = count.get(e["kind"], 0) + 1
        parts = ["%s %d" % (k, count[k]) for k in sorted(count, key=lambda k: (_ORDER.get(k, 99), k))]
        return "изменения: " + ", ".join(parts)

    def group(self, node, events):
        rows = sorted(events, key=lambda e: (_ORDER.get(e["kind"], 99), str(e.get("name"))))
        return ["узел «%s»:" % node] + ["  " + self.line(e) for e in rows]

    def face(self, d):
        """Описание одной грани (события или ребёнка split)."""
        bits = [str(d.get("name")), d.get("color_name") or ""]
        if d.get("surface"):
            bits.append(str(d["surface"]))
        if d.get("tags"):
            bits.append("[%s]" % ", ".join(d["tags"]))
        if d.get("adjacent"):
            bits.append("примыкает: %s" % ", ".join(d["adjacent"]))
        return " ".join(b for b in bits if b)

    def line(self, e):
        kind = e["kind"]
        mark = _MARK.get(kind, kind)
        if kind in ("node_created", "node_deleted"):
            return mark
        if kind == "collapsed":
            return "%s в PolyMesh (был %s; параметры генератора потеряны)" % (mark, e.get("source"))
        if kind == "node_moved":
            f = ", ".join("%.4g" % c for c in e.get("from", ()))
            t = ", ".join("%.4g" % c for c in e.get("to", ()))
            return "%s (%s) → (%s)%s" % (mark, f, t, "; поворот/масштаб сменились" if e.get("turned") else "")
        if kind == "material_assigned":
            return "%s «%s» (%s)" % (mark, e.get("material"), e.get("short"))
        if kind == "split":
            kids = "; ".join(self.face(c) for c in e.get("children", ()))
            return "%s %s → %s" % (mark, self.face(e), kids)
        return "%s %s" % (mark, self.face(e))
