# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.messages — таблица сообщений отчёта по кодам и общая часть конвертеров текста (АРХ_МЕРЫ_И_СМЫСЛ §7,
решение Дмитрия 11.11: весь текст отчёта — по-английски).

Операции, реестр имён и правила проверки отдают ДАННЫЕ (события, находки, ссылки на участников); текст
собирают только конвертеры (`ChangesText`, `ReportText`) — по этой таблице. Другой язык или вид — наследник
конвертера с иной таблицей `messages` или перекрытыми методами, без правки операций.

Ссылка на участника (`ref`, АРХ §3а) — словарь с ключом "ref": node | face | edge | vertex | surface.
"""
import types as _types

#: код → шаблон (str.format по именованным полям)
MESSAGES = _types.MappingProxyType({
    # заголовок и группы дельты
    "no_changes": "no changes",
    "changes": "changes: {counts}",
    "group": "{body}:",
    "group_plain": "{node}:",
    # события дельты
    "collapsed": "⇩collapsed into PolyMesh (was {source}; generator parameters lost)",
    "node_created": "+node",
    "node_deleted": "−node",
    "created": "+ {face}",
    "deleted": "− {face}",
    "modified": "~ {face}",
    "merged": "∪ {face}",
    "split": "÷ {face} → {children}",
    "node_moved": "↦pose ({a}) → ({b}){turned}",
    "node_turned": "; rotation/scale changed",
    "material_assigned": "material \"{material}\" ({short})",
    "adjacent": "adjacent: {names}",
    "param_changed": "✎ {item}{param}: {a} → {b}",
    "stack_item_added": "+item {item}",
    "stack_item_removed": "−item {item}",
    # находки и отношения действия (АРХ_МЕРЫ_И_СМЫСЛ §6)
    "finding_event": "⚠ {code}: {text}",
    "relation_event": "{mark} {code}: {text}",
    "ev_NO_EFFECT": "{op} changed nothing",
    "ev_EMPTY_RESULT": "nothing is left: the geometry is empty",
    "ev_DEGENERATE": "geometry degenerated: {issues}",
    "deg_zero_area": "zero-area {faces}",
    "deg_open_edges": "open edges {a} → {b}",
    "deg_nonmanifold": "non-manifold edges {a} → {b}",
    "deg_inside_out": "turned inside out",
    "deg_zero_volume": "zero volume",
    "ev_NOT_TOUCHING_difference": "difference did not reach {other} — gap {gap}; nearest: {sa} ↔ {sb}; nothing was cut",
    "ev_NOT_TOUCHING_intersection": "intersection with {other}: the bodies do not meet — gap {gap}; nearest: {sa} ↔ {sb}",
    "ev_NOT_TOUCHING_union": "union with {other}: the bodies do not meet — gap {gap}; the result is two separate pieces; "
                             "nearest: {sa} ↔ {sb}",
    "ev_NOT_TOUCHING_feature": "{other} does not reach the body — gap {gap}; nearest: {sa}; nothing was cut",
    "ev_TOUCH_ONLY": "{op} with {other}: the bodies only touch (by {touch}) at {sa} ↔ {sb}; nothing was cut",
    "ev_SELF_INTERSECT": "the surface intersects itself: {a} ↔ {b}",
    "ev_RELATIONS_SKIPPED": "relations are not listed: {n} bodies changed (limit {limit}: check.rule(\"NEAREST\").max_bodies)",
    "rel_ev_INTERSECTS": "intersects {other}: {volume}depth up to {depth}; at {sa} ↔ {sb}",
    "rel_ev_INSIDE_ANOTHER": "is entirely inside {other}",
    "rel_ev_CONTAINS": "contains {other} entirely",
    "rel_ev_TOUCHING": "touches {other} by {touch}; at {sa} ↔ {sb}",
    "rel_ev_NEAREST": "touches nothing: {gap} to {other}; nearest: {sa} ↔ {sb}",
    # отчёт действия
    "warnings": "warnings ({n}):",
    "warning": "  ! {category}: {message}",
    "findings": "check findings ({n}):",
    "finding_item": "  ? {text}",
    "error": "error: {type}: {message}",
    # находка проверки: заголовок
    "finding": "{code}{info} {nodes}: {text}",
    "finding_info": " (info)",
    # находки проверки сцены (scene.check)
    "FLOATING": "does not touch the rest of group \"{group}\": gap {gap} to {other}",
    "INTERPENETRATION": "{small} is inside {big} by {share}% of its volume (threshold {threshold}%)",
    "INSIDE_OUT": "closed mesh is inside out (volume {volume} < 0): normals point inward",
    "OPEN": "mesh has holes: {open} open edges of {edges}",
    "OFF_FRAME": "entirely outside the frame of camera \"{camera}\"",
    "TINY": "size {size} is below {ratio} of the scene size ({scene})",
    "TOUCHING": "touches {other} by {touch}",
    # ссылки на участников (АРХ §3а)
    "ref_node": "{kind} \"{node}\" ({color})",
    "ref_node_plain": "\"{node}\" ({color})",
    "ref_face": "face {name} ({color})",
    "ref_surface": "surface {name} ({color})",
    "ref_edge": "edge {names} ({colors})",
    "ref_vertex": "vertex {names} ({colors})",
    "ref_tool": "the tool of {name}",
    "ref_vertex_many": "vertex {names}… (shared by {n} faces)",
    # меры и отношения (Scene.measure / gap / contacts)
    "measures": "{body}: {closed}, volume {volume}, area {area}, size {size}, {tris} triangles, {faces} faces{extra}",
    "measures_closed": "closed",
    "measures_open": "open ({open} open edges)",
    "measures_not_solid": "not a closed solid ({n} non-manifold edges)",
    "measures_nonmanifold": ", {n} non-manifold edges",
    "measures_no_volume": "unavailable",
    "measures_no_geometry": "no triangles",
    "measures_skipped": ", incomplete construction history",
    "measures_topology": ", {n} {issue}",
    "measures_inside_out": ", inside out",
    "measures_zero_faces": ", zero-area faces: {faces}",
    "measures_by_mesh": " (by mesh, approximate)",
    "measures_boundary": " (boundary integrals)",
    "measures_formula": " (profile formula)",
    "measures_integrated": " (surface integration)",
    "rel_separate": "{a} is {gap} from {b}; nearest: {sa} ↔ {sb}",
    "rel_touching": "{a} touches {b} by {touch}; at {sa} ↔ {sb}",
    "rel_intersecting": "{a} intersects {b}: {volume}depth up to {depth}; at {sa} ↔ {sb}",
    "rel_inside": "{a} is inside {b}",
    "rel_volume": "~{v}, ",
    "rel_volume_exact": "{v}, ",
})

#: длина: (порог в метрах, делитель, обозначение) — от крупного к мелкому
_LEN_UNITS = ((1000.0, 1000.0, "km"), (1.0, 1.0, "m"), (0.01, 0.01, "cm"), (0.0, 0.001, "mm"))
_VOL_UNITS = ((1e-3, 1.0, "m³"), (1e-6, 1e-6, "cm³"), (0.0, 1e-9, "mm³"))


class Wording:
    """Общая часть конвертеров текста: таблица `messages`, ссылки на участников, длины и объёмы в единицах
    сцены (`unit` — метров в единице сцены, как `Scene.unit`)."""

    messages = MESSAGES

    def say(self, key, **kw):
        return self.messages[key].format(**kw)

    def color(self, r):
        return r.get("color_name") or "?"

    def ref(self, r):
        """Ссылка на участника → текст: вид, имя, цвет (у ребра и вершины — цвета граней)."""
        if r is None:
            return "?"
        kind = r.get("ref")
        if kind == "node":
            if r.get("kind"):
                return self.say("ref_node", kind=r["kind"], node=r.get("node"), color=self.color(r))
            return self.say("ref_node_plain", node=r.get("node"), color=self.color(r))
        if kind == "tool":
            return self.say("ref_tool", name=r.get("name"))
        if kind in ("face", "surface"):
            return self.say("ref_" + kind, name=r.get("name"), color=self.color(r))
        if kind in ("edge", "vertex"):
            names = [str(n) for n in r.get("names", ())]
            cols = [str(c) for c in r.get("color_names", ())]
            if len(names) > 4:                         # полюс сферы, веер: вершина многих граней — сокращённо
                return self.say("ref_vertex_many", names="–".join(names[:3]), n=len(names))
            return self.say("ref_" + kind, names="–".join(names), colors=", ".join(cols))
        return str(r.get("name") or r.get("node") or "?")

    def length(self, v, unit=1.0):
        """Длина в единицах сцены → «4.2 mm» (м, см, мм по величине)."""
        if v is None:
            return "?"
        m = abs(float(v)) * (unit if unit and unit > 0 else 1.0)
        for lim, div, sym in _LEN_UNITS:
            if m >= lim:
                return "%.3g %s" % (m / div, sym)
        return "%.3g mm" % (m / 0.001)

    def volume(self, v, unit=1.0):
        """Объём в единицах сцены³ → «12 cm³»."""
        if v is None:
            return "?"
        u = unit if unit and unit > 0 else 1.0
        m3 = abs(float(v)) * u * u * u
        for lim, div, sym in _VOL_UNITS:
            if m3 >= lim:
                return "%.3g %s" % (m3 / div, sym)
        return "%.3g mm³" % (m3 / 1e-9)

    def number(self, v):
        return "%.4g" % v if isinstance(v, float) else str(v)

    def finding(self, f):
        """Находка проверки (`scene.check.Finding` — данные) → строка."""
        params = {}
        for k, v in f.params.items():
            params[k] = self.value(k, v, f.unit)
        text = self.say(f.code, **params) if f.code in self.messages else ", ".join(
            "%s=%s" % kv for kv in sorted(params.items()))
        return self.say("finding", code=f.code, info=self.say("finding_info") if f.severity != "warning" else "",
                        nodes=", ".join(self.ref(r) for r in f.nodes), text=text)

    def value(self, key, v, unit=1.0):
        """Поле данных → текст: ссылка — ссылкой, длина (`gap`, `size`, `scene`, `depth`) — с единицей."""
        if isinstance(v, dict) and "ref" in v:
            return self.ref(v)
        if key in ("gap", "size", "scene", "depth", "distance") and isinstance(v, (int, float)):
            return self.length(v, unit)
        if key == "volume" and isinstance(v, (int, float)):
            return self.number(v)
        return self.number(v) if isinstance(v, float) else v

    def area(self, v, unit=1.0):
        """Площадь в единицах сцены² → «24 cm²»."""
        if v is None:
            return "?"
        u = unit if unit and unit > 0 else 1.0
        m2 = abs(float(v)) * u * u
        for lim, div, sym in ((1e-2, 1.0, "m²"), (1e-4, 1e-4, "cm²"), (0.0, 1e-6, "mm²")):
            if m2 >= lim:
                return "%.3g %s" % (m2 / div, sym)
        return "%.3g mm²" % (m2 / 1e-6)

    def measures_text(self, m):
        """`scene.measure.Measures` → строка."""
        u = m.unit
        if not m.triangles:
            closed = self.say("measures_no_geometry")
        elif m.closed:
            closed = self.say("measures_closed")
        elif m.open_edges or not m.nonmanifold_edges:
            closed = self.say("measures_open", open=m.open_edges)
        else:
            closed = self.say("measures_not_solid", n=m.nonmanifold_edges)
        extra = ""
        if not m.construction_ok:
            extra += self.say("measures_skipped")
        if m.topology:
            for field, issue in (("duplicates", "duplicate triangles"), ("degenerate", "degenerate triangles"),
                                 ("misoriented", "inconsistently oriented edges"), ("split_vertices", "split vertices"),
                                 ("reversed_shells", "incorrect shell orientations"),
                                 ("tjunctions", "edges covered at T-junctions")):
                count = getattr(m.topology, field)
                if count:
                    extra += self.say("measures_topology", n=count, issue=issue)
        if m.nonmanifold_edges and m.open_edges:
            extra += self.say("measures_nonmanifold", n=m.nonmanifold_edges)
        if m.inside_out:
            extra += self.say("measures_inside_out")
        if m.zero_area:
            extra += self.say("measures_zero_faces", faces=", ".join(self.ref(r) for r in m.zero_area))
        if m.by_mesh and m.body and m.body.get("kind", "").startswith("CAD"):
            extra += self.say("measures_by_mesh")
        elif getattr(m, "integration_delta", None) is not None:
            extra += self.say("measures_integrated")
        elif getattr(m, "method", None) in ("formula","boundary"):
            extra += self.say("measures_"+m.method)
        size = "x".join("%.4g" % ((m.box[1][i] - m.box[0][i]) * (u or 1.0) / self._len_div(m.box, u)) for i in range(3)) \
            if m.box else "?"
        return self.say("measures", body=self.ref(m.body), closed=closed,
                        volume=self.volume(m.volume, u) if m.volume is not None else self.say("measures_no_volume"),
                        area=self.area(m.area, u), size=size + " " + self._len_sym(m.box, u) if m.box else size,
                        tris=m.triangles, faces=m.faces, extra=extra)

    def _len_pick(self, box, unit):
        big = max(box[1][i] - box[0][i] for i in range(3)) * (unit if unit and unit > 0 else 1.0)
        for lim, div, sym in _LEN_UNITS:
            if big >= lim:
                return div, sym
        return 0.001, "mm"

    def _len_div(self, box, unit):
        return self._len_pick(box, unit)[0]

    def _len_sym(self, box, unit):
        return self._len_pick(box, unit)[1]

    def contact_text(self, c):
        """`scene.measure.Contact` → строка."""
        a, b = self.ref(c.a), self.ref(c.b)
        sa = self.ref(c.sites[0]) if c.sites and c.sites[0] else "?"
        sb = self.ref(c.sites[1]) if c.sites and c.sites[1] else "?"
        if c.kind == "inside":
            inner, outer = (a, b) if c.inner == "a" else (b, a)
            return self.say("rel_inside", a=inner, b=outer)
        if c.kind == "separate":
            return self.say("rel_separate", a=a, b=b, gap=self.length(c.distance, c.unit), sa=sa, sb=sb)
        if c.kind == "touching":
            return self.say("rel_touching", a=a, b=b, touch=c.touch, sa=sa, sb=sb)
        vol = ""
        if c.volume is not None:
            vol = self.say("rel_volume_exact" if c.volume_exact else "rel_volume", v=self.volume(c.volume, c.unit))
        return self.say("rel_intersecting", a=a, b=b, volume=vol, depth=self.length(c.depth, c.unit), sa=sa, sb=sb)

    def event_finding(self, e):
        """Событие-находка действия (`kind` = "finding") → строка."""
        p = e.get("params") or {}
        code = e.get("code")
        u = p.get("unit", 1.0)
        if code == "DEGENERATE":
            parts = []
            if p.get("zero_area"):
                parts.append(self.say("deg_zero_area", faces=", ".join(self.ref(r) for r in p["zero_area"])))
            for k in ("open_edges", "nonmanifold"):
                if p.get(k):
                    parts.append(self.say("deg_" + k, a=p[k][0], b=p[k][1]))
            for k in ("inside_out", "zero_volume"):
                if p.get(k):
                    parts.append(self.say("deg_" + k))
            text = self.say("ev_DEGENERATE", issues="; ".join(parts))
        elif code == "NOT_TOUCHING":
            text = self.say("ev_NOT_TOUCHING_%s" % p.get("op"), **self._rel_fields(p, u))
        elif code in ("TOUCH_ONLY",):
            text = self.say("ev_" + code, op=p.get("op"), **self._rel_fields(p, u))
        elif code == "SELF_INTERSECT":
            text = self.say("ev_SELF_INTERSECT", a=self.ref(p.get("a")), b=self.ref(p.get("b")))
        elif "ev_" + str(code) in self.messages:
            text = self.say("ev_" + code, **{k: self.value(k, v, u) for k, v in p.items()})
        else:
            text = ", ".join("%s=%s" % (k, self.value(k, v, u)) for k, v in sorted(p.items()))
        return self.say("finding_event", code=code, text=text)

    def _rel_fields(self, p, u):
        sites = p.get("sites") or [None, None]
        vol = ""
        if p.get("volume") is not None:
            vol = self.say("rel_volume", v=self.volume(p["volume"], u))
        return {"other": self.ref(p.get("other")), "gap": self.length(p.get("gap"), u), "touch": p.get("touch"),
                "sa": self.ref(sites[0]), "sb": self.ref(sites[1]), "depth": self.length(p.get("depth"), u),
                "volume": vol}

    def event_relation(self, e):
        """Событие-отношение тела (`kind` = "relation") → строка."""
        p = e.get("params") or {}
        code = e.get("code")
        key = "rel_ev_CONTAINS" if code == "INSIDE_ANOTHER" and p.get("inner") == "b" else "rel_ev_" + str(code)
        text = self.say(key, **self._rel_fields(p, p.get("unit", 1.0)))
        return self.say("relation_event", mark="⋯" if code == "NEAREST" else "↔", code=code, text=text)

