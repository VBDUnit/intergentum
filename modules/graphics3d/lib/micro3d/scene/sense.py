# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.sense — осмысленность действий (АРХ_МЕРЫ_И_СМЫСЛ §6, ТЗ С5–С6): одно место, где из записей операций
и изменившихся тел рождаются находки-события журнала (ДАННЫЕ; текст — конвертер по таблице `messages`).

  before(scene, key, node, other, h, **kw) — дверь операции: снять, что контракт просит ДО (зазор операндов
                                             булеана), и записать в журнал событие `operation`;
  settle(scene, h)                         — перед чтением журнала (`Scene.changes`): отношения тел, которые
                                             добавили, сдвинули или изменили (`relation`), и находки по
                                             контрактам записанных операций (`finding`).

Контракт операции — поле `sense` записи реестра `scene/operations.py` (что проверить ПОСЛЕ). Настройки и
выключатели — правила `scene.check` (`INTERSECTS`, `INSIDE_ANOTHER`, `TOUCHING`, `NEAREST`, `NOT_TOUCHING`,
`TOUCH_ONLY`, `SELF_INTERSECT`, `NO_EFFECT`, `EMPTY_RESULT`, `DEGENERATE`)."""
from .entity import is_geometry
from .names import body_ref, site_ref
from .operations import OPERATIONS
from .proximity import (_dist2, _tri_box, band_width, box_gap, distance, relate, representative_pair, scene_size,
                        seg_tri, world_part)


_RELATION_CODES = ("INTERSECTS", "INSIDE_ANOTHER", "TOUCHING", "NEAREST")


def _rule_on(scene, code):
    st = scene.check
    return st.enabled and st.rule(code).enabled


def _band(scene, parts):
    return band_width(scene_size(parts), getattr(scene, "unit", 1.0) or 1.0, scene.check.rule("TOUCHING"))


def _sites(scene, A, B, near, frames):
    reg = scene.names
    eps = max(A.diag, B.diag) * 1e-6 + near.distance * 1e-6
    fa = frames.get(A.node.id, A.name)
    fb = frames.get(B.node.id, B.name)
    sa = site_ref(reg, A, A.site(near.ta, near.pa, eps), fa) if near.ta is not None else None
    sb = site_ref(reg, B, B.site(near.tb, near.pb, eps), fb) if near.tb is not None else None
    return [sa, sb]


def _ref(node, part, frames):
    return body_ref(node, frames.get(node.id, node.name), part.dg.closed if part is not None else False)


# ——— запись операции (дверь) ————————————————————————————————————————————————————
def before(scene, key, node, other, h, op=None):
    """Дверь операции `key` (ключ реестра операций) над `node` (с операндом `other`): снять, что просит
    контракт, и записать событие `operation`. Реестр ставит узлу ожидание изменения (`NO_EFFECT`), если
    контракт его не объясняет сам (операнды не встретились — `NOT_TOUCHING` / `TOUCH_ONLY`)."""
    h.stress()
    rec = OPERATIONS.get(key)
    sense = rec["sense"] if rec is not None else ()
    ev = {"kind": "operation", "op": key, "node": node.name, "node_id": node.id, "label": op or key.rsplit(".", 1)[-1],
          "sense": list(sense), "params": {}}
    if other is not None and ("NOT_TOUCHING" in sense or "TOUCH_ONLY" in sense):
        frames = scene.names.frames
        A, B = world_part(node, h), world_part(other, h)
        if A is not None and B is not None:
            r = relate(A, B, _band(scene, [A, B]), h, volume=None)
            ev["params"] = {"other": _ref(other, B, frames), "relation": r.kind, "touch": r.touch,
                            "gap": r.near.distance, "sites": _sites(scene, A, B, r.near, frames),
                            "unit": getattr(scene, "unit", 1.0) or 1.0}
            # операнды не встретились — пустоту результата объясняет NOT_TOUCHING/TOUCH_ONLY, не NO_EFFECT
            ev["explained"] = r.kind in ("separate", "touching") and op in ("difference", "intersection", "union")
    scene.names.note(ev)
    return ev


# ——— проверка после ———————————————————————————————————————————————————————————————
def _op_findings(scene, ev, h):
    """Находки по контракту записанной операции (после неё)."""
    out = []
    sense = ev.get("sense", ())
    p = ev.get("params") or {}
    base = {"kind": "finding", "node": ev["node"], "node_id": ev["node_id"]}
    op = ev.get("label")
    if p.get("relation") == "separate" and "NOT_TOUCHING" in sense and _rule_on(scene, "NOT_TOUCHING"):
        out.append(dict(base, code="NOT_TOUCHING", params=dict(p, op=op)))
    if p.get("relation") == "touching" and op in ("difference", "intersection") and "TOUCH_ONLY" in sense \
            and _rule_on(scene, "TOUCH_ONLY"):
        out.append(dict(base, code="TOUCH_ONLY", params=dict(p, op=op)))
    if "SELF_INTERSECT" in sense and _rule_on(scene, "SELF_INTERSECT"):
        nd = next((n for n in scene.iter_nodes() if n.id == ev["node_id"]), None)
        if nd is not None and nd.payload is not None and is_geometry(nd.payload):
            part = world_part(nd, h)
            hit = self_crossing(part, h) if part is not None else None
            if hit is not None:
                reg = scene.names
                frames = reg.frames
                fr = frames.get(nd.id, nd.name)
                out.append(dict(base, code="SELF_INTERSECT", params={
                    "a": site_ref(reg, part, ("face", (part.face_of(hit[0]),)), fr),
                    "b": site_ref(reg, part, ("face", (part.face_of(hit[1]),)), fr)}))
    return out


def self_crossing(part, h):
    """Первая пара НЕсоседних треугольников части, где ребро одного пронзает другой (самопересечение после
    правки) → (t1, t2) или None. Соседи (общая вершина по позиции) не в счёт."""
    g = part.grid()
    h.stress()
    h.stress_amount(len(part.tris) / 16.0)
    q = 1e7 / (part.diag or 1.0)
    eps2 = (part.diag * 1e-7) ** 2

    def key(p):
        return (round(p[0] * q), round(p[1] * q), round(p[2] * q))
    keys = [{key(p) for p in t} for t in part.tris]
    for i, t in enumerate(part.tris):
        h.stress()
        for j in g.query(_tri_box(t)):
            if j <= i or part.face_of(i) == part.face_of(j):
                continue
            u = part.tris[j]
            shared = [p for p in t if key(p) in keys[j]]
            for X, Y in ((t, u), (u, t)):
                for (a, b) in ((X[0], X[1]), (X[1], X[2]), (X[2], X[0])):
                    x = seg_tri(a, b, *Y)
                    # касание в общей вершине соседей — не самопересечение
                    if x is not None and not any(_dist2(x, sp) <= eps2 for sp in shared):
                        return i, j
    return None


def _relations(scene, dirty, h):
    """Отношения тел, которые добавили, сдвинули или изменили, к соседям по габариту: пересечение,
    вложение, касание (по настройке), «ни с чем не соприкасается» — расстояние до ближайшего."""
    if not dirty or not any(_rule_on(scene, c) for c in _RELATION_CODES):
        return []                                        # все правила отношений выключены — считать нечего
    nodes = [n for n in scene.iter_nodes() if n.payload is not None and is_geometry(n.payload)]
    want = [n for n in nodes if n.id in dirty]
    if not want:
        return []
    lim = scene.check.rule("NEAREST").max_bodies
    if len(want) > lim:                                  # массовое изменение (импорт): построчно не нужно
        return [{"kind": "finding", "node": want[0].name, "node_id": want[0].id, "code": "RELATIONS_SKIPPED",
                 "params": {"n": len(want), "limit": int(lim)}}]
    h.stress()
    boxes = {}
    for n in nodes:
        bb = scene.world_aabb(n, include_children=False)
        if bb is not None:
            boxes[n.id] = (bb[0][0], bb[0][1], bb[0][2], bb[1][0], bb[1][1], bb[1][2])
    parts = {}

    def part(n):
        if n.id not in parts:
            parts[n.id] = world_part(n, h)
        return parts[n.id]
    frames = scene.names.frames                          # сверка только что прошла (settle)
    out = []
    seen = set()
    for n in want:
        if n.id not in boxes:
            continue
        A = part(n)
        if A is None:
            continue
        others = sorted((box_gap(boxes[n.id], boxes[o.id]), i, o) for i, o in enumerate(nodes)
                        if o.id != n.id and o.id in boxes)
        h.stress_amount(len(others) / 64.0)
        size = scene_size([A] + [p for p in parts.values() if p is not None])
        band = band_width(size, getattr(scene, "unit", 1.0) or 1.0, scene.check.rule("TOUCHING"))
        met = False
        nearest = None
        for gb, _i, o in others:
            if gb > band * 4 + A.error + 1e-300:
                break
            B = part(o)
            if B is None:
                continue
            pair = frozenset((n.id, o.id))
            r = relate(A, B, band, h, volume="sample")
            if r.kind == "separate":
                if nearest is None or r.near.distance < nearest[0].near.distance:
                    nearest = (r, o, B)
                continue
            met = True
            if pair in seen:
                continue
            seen.add(pair)
            code = {"intersecting": "INTERSECTS", "inside": "INSIDE_ANOTHER", "touching": "TOUCHING"}[r.kind]
            if not _rule_on(scene, code):
                continue
            params = {"other": _ref(o, B, frames), "unit": getattr(scene, "unit", 1.0) or 1.0,
                      "sites": _sites(scene, A, B, r.near, frames), "touch": r.touch, "depth": r.depth,
                      "volume": r.volume, "inner": r.inner}
            out.append({"kind": "relation", "code": code, "node": n.name, "node_id": n.id, "params": params})
        if met or not _rule_on(scene, "NEAREST"):
            continue
        for gb, _i, o in others:                         # ближайшее тело: по габаритам, пока габарит ближе лучшего
            if nearest is not None and gb > nearest[0].near.distance:
                break
            B = part(o)
            if B is None:
                continue
            nr = distance(A, B, h, representative=False)    # пару уточнит победитель
            if nearest is None or nr.distance < nearest[0].near.distance:
                class _R:                                # отношение «на расстоянии» (вид не нужен)
                    near = nr
                nearest = (_R, o, B)
        if nearest is not None and frozenset((n.id, nearest[1].id)) not in seen:
            r, o, B = nearest
            seen.add(frozenset((n.id, o.id)))            # пара названа — у второго тела не повторяется
            near = representative_pair(A, B, r.near, h)
            out.append({"kind": "relation", "code": "NEAREST", "node": n.name, "node_id": n.id, "params": {
                "other": _ref(o, B, frames), "gap": near.distance, "unit": getattr(scene, "unit", 1.0) or 1.0,
                "sites": _sites(scene, A, B, near, frames)}})
    return out


def settle(scene, h):
    """Перед чтением журнала: находки по записанным операциям и отношения изменившихся тел — в журнал."""
    reg = scene.names                                    # сверка: события узлов уже в журнале
    ops, dirty = reg.take_pending()
    if not ops and not dirty:
        return
    h.stress()
    evs = []
    for ev in ops:
        evs.extend(_op_findings(scene, ev, h))
    evs.extend(_relations(scene, dirty, h))
    for e in evs:
        reg.note(e)
