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
from .messages import Wording

#: порядок групп событий в узле (вид → место)
_ORDER = {k: i for i, k in enumerate(("collapsed", "node_created", "stack_item_added", "stack_item_removed",
                                     "param_changed", "created", "split", "modified", "merged", "deleted",
                                     "node_deleted", "node_moved", "material_assigned", "finding", "relation"))}


class ChangesText(Wording):
    """Текст дельты для агента (по-английски, таблица `messages`): заголовок со счётом, затем по телам —
    заголовок тела (вид, имя, цвет — как на картинке разметки уровня «деталь») и строка на событие.

    Строка грани: значок, короткое имя, название цвета, вид поверхности, теги, соседи — ровно те же имя и
    цвет, что подпись и палитра на картинке разметки (одна `face_info`)."""

    def format(self, events, h=None):
        h = _builder_h(h)
        h.stress()
        h.stress_amount(len(events) / 256.0)
        events = [e for e in events if e.get("kind") != "operation"]   # записи дверей — данные, не строки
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
            return self.say("no_changes")
        count = {}
        for e in events:
            count[e["kind"]] = count.get(e["kind"], 0) + 1
        parts = ["%s %d" % (k, count[k]) for k in sorted(count, key=lambda k: (_ORDER.get(k, 99), k))]
        return self.say("changes", counts=", ".join(parts))

    def group(self, node, events):
        rows = sorted(events, key=lambda e: (_ORDER.get(e["kind"], 99), str(e.get("name"))))
        body = next((e["body"] for e in reversed(events) if e.get("body")), None)   # последнее — после правки
        head = self.say("group", body=self.ref(body)) if body else self.say("group_plain", node=node)
        return [head] + ["  " + ln for ln in (self.line(e) for e in rows) if ln]

    def face(self, d):
        """Описание одной грани (события или ребёнка split)."""
        bits = [str(d.get("name")), d.get("color_name") or ""]
        if d.get("surface"):
            bits.append(str(d["surface"]))
        if d.get("tags"):
            bits.append("[%s]" % ", ".join(d["tags"]))
        if d.get("adjacent"):
            bits.append(self.say("adjacent", names=", ".join(d["adjacent"])))
        return " ".join(b for b in bits if b)

    def line(self, e):
        kind = e["kind"]
        if kind == "operation":                          # запись двери — данные для проверки, не строка
            return None
        if kind in ("node_created", "node_deleted"):
            return self.say(kind)
        if kind == "finding":
            return self.event_finding(e)
        if kind == "relation":
            return self.event_relation(e)
        if kind == "param_changed":
            return self.say(kind, item=(e.get("item") + " ") if e.get("item") else "", param=e.get("param"),
                            a=self.number(e.get("from")), b=self.number(e.get("to")))
        if kind in ("stack_item_added", "stack_item_removed"):
            return self.say(kind, item=e.get("item"))
        if kind == "collapsed":
            return self.say(kind, source=e.get("source"))
        if kind == "node_moved":
            return self.say(kind, a=", ".join("%.4g" % c for c in e.get("from", ())),
                            b=", ".join("%.4g" % c for c in e.get("to", ())),
                            turned=self.say("node_turned") if e.get("turned") else "")
        if kind == "material_assigned":
            return self.say(kind, material=e.get("material"), short=e.get("short"))
        if kind == "split":
            return self.say(kind, face=self.face(e), children="; ".join(self.face(c) for c in e.get("children", ())))
        if kind in self.messages and "{face}" in self.messages[kind]:
            return self.say(kind, face=self.face(e))
        return "%s %s" % (kind, self.face(e) if "face" in e else "")
