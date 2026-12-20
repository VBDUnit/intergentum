# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.names — реестр коротких имён граней сцены и дельта операций (АРХ §23.2–§23.5, ТЗ И3–И4).

Имя (`core.names`) выдаётся паре (узел, ЛОКАЛЬНЫЙ debug_id) при первом появлении — по растущему
счётчику, в порядке узлов сцены (прямой обход, дети по порядку), затем граней — и не
переиспользуется никогда: удалённая грань уносит имя. Реестр сверяет сцену ПО ЗАПРОСУ (имена,
отметка, изменения, манифест рендера) и только узлы, у которых сменилась начинка (тот же объект
геометрии — `is`, не адрес) или материал; сверка складывает события в журнал:

  node_created / node_deleted          — узел с геометрией появился / исчез;
  created / deleted / modified         — грань появилась / ушла / та же идентичность, иная форма;
  split (родитель → дети)              — у новых граней `born_from` = id живой прежде грани;
  material_assigned                    — узлу назначен другой материал;
  node_moved                           — сменилась мировая поза узла (своя или родителя):
                                         `from`/`to` — мировое начало узла, `turned` — сменились
                                         поворот или масштаб (ТЗ_MVP приёмка S1: правка позы
                                         иначе давала «изменений нет»).

Запасной путь (§23.4 п.3): у узла сменилась геометрия и id старых и новых граней не пересекаются
вовсе (импорт, правка сырых массивов) — грани сопоставляются в ЛОКАЛЬНЫХ координатах (нормаль,
центр, площадь) с порогом; совпавшая новая грань получает СТАРОЕ имя; ничьи — по порядку.
Либа отдаёт ДАННЫЕ (события-словари); текст — забота обёрток (§23.7 п.2).
"""
import math as _math

from ..core.errors import MalformedError
from ..core.names import ALPHABET_VERSION, name_of, number_of
from ..core.ident import UniqueNames
from ..mesh.faceid import BORN_FROM, face_ids, face_info, node_info, node_kind, tags_of_name
from ..mesh.surfaces import face_edges, surface_founders
from ..mesh.geometry import Mesh, PolyMesh
from .entity import is_geometry
from .proximity import digest, distance, expected_closed, face_signature, mesh_part, representative_pair, world_part, \
    zero_area_faces
from .operations import must_change
from ..core.persist import persist_args_of

#: запасной путь: нормали в пределах 5°, центр ближе 5 % габарита объекта, площадь в 2 раза
_MATCH_COS = _math.cos(_math.radians(5.0))
_MATCH_DIST = 0.05
_MATCH_AREA = 2.0


def _geometry(payload, h):
    """Геометрия начинки узла: сам Mesh/PolyMesh или его вычисленный меш (кэш объекта)."""
    if isinstance(payload, (Mesh, PolyMesh)):
        return payload
    cached = getattr(payload, "_mesh_in", None)
    g = cached(h) if cached is not None else getattr(payload, "mesh", None)
    return g if isinstance(g, (Mesh, PolyMesh)) else payload.to_mesh(h)


def _faces_of(geom, h):
    """[(локальный id, born_from)] в порядке граней — дёшево, O(граней): сверка ради имён (рендер)
    подписей не считает."""
    ids = face_ids(geom)
    bc = geom.faces.column(BORN_FROM)
    h.stress()
    h.stress_amount(len(ids) / 256.0)
    return [(ids[f], bc[1][f] if bc is not None else 0) for f in range(len(ids))]


def _digest_of(geom, h):
    """Один обход треугольников геометрии в ЛОКАЛЬНЫХ координатах (`scene.proximity.digest`): подписи
    граней (нормаль, центр, площадь), замкнутость, объём — одна функция на реестр, проверку и меры."""
    tm = geom.to_mesh(h) if not isinstance(geom, Mesh) else geom
    ids = face_ids(geom)
    return digest(tm.positions, tm.indices, tm.tri_face, len(ids), h, per_face=True), ids


def _sigs_of(geom, h):
    """{локальный id: подпись} — (нормаль, центр, площадь) в локальных координатах (тот же `digest`)."""
    dg, ids = _digest_of(geom, h)
    return {ids[f]: face_signature(dg.faces[f]) for f in range(len(ids))}


#: значение параметра в снимке: простое — как есть (сравнение и текст), прочее — классом и тождеством
_SIMPLE = (int, float, str, bool, type(None))


def _pvalue(v):
    if isinstance(v, _SIMPLE):
        return ("v", v)
    if isinstance(v, (tuple, list)) and len(v) <= 8 and all(isinstance(x, _SIMPLE) for x in v):
        return ("v", tuple(v))
    return ("o", type(v).__name__, id(v))


def _items_of(payload):
    """Элементы с параметрами начинки: сама начинка (генератор), база стека и элементы стека (модификаторы,
    фичи CAD) — с подписью элемента в тексте."""
    out = []
    p = payload
    if hasattr(p, "stack") and hasattr(p, "base"):
        if type(p).__name__ != "CADBody":
            out.append(("", p.base))
        for i, it in enumerate(p.stack):
            nm = getattr(it, "name", None)
            out.append(("%s#%d%s" % (type(it).__name__, i + 1, ' "%s"' % nm if isinstance(nm, str) and nm else ""), it))
    elif not isinstance(p, (Mesh, PolyMesh)):
        out.append(("", p))
    return out


def param_snapshot(payload):
    """Снимок параметров начинки (АРХ_МЕРЫ_И_СМЫСЛ §6.1а): {(элемент, параметр): значение} по объявлению
    `persist` класса (то же, по которому пишет `.m3d`) и список тождеств элементов стека."""
    snap = {}
    stack = []
    for label, obj in _items_of(payload):
        if label:
            stack.append((id(obj), label, must_change(obj), obj if hasattr(obj, "sense_tool") else None))
        try:
            args, _sets = persist_args_of(obj)
        except Exception:                              # noqa: BLE001 — нет объявления — параметров нет
            continue
        for k, v in args.items():
            if k in ("base", "stack"):
                continue
            snap[(label, k)] = _pvalue(v)
    return snap, stack


def _ptext(v):
    """Значение снимка → данные события: простое — само значение, объект — имя класса."""
    return v[1] if v[0] == "v" else "<%s>" % v[1]


def _tool_miss(reg, nd, item, label, frame, h):
    """Фича-вычитание ничего не изменила: её инструмент (`sense_tool`) не дошёл до тела? → параметры
    `NOT_TOUCHING` (зазор в мире, ближайшее место тела, инструмент — ссылкой на элемент стека) или None
    (инструмент неизвестен или касается тела — тогда честный `NO_EFFECT`)."""
    rm = item.sense_tool(h)
    A = world_part(nd, h)
    if rm is None or A is None or not rm.triangle_count:
        return None
    T = mesh_part(nd, rm, nd.world_matrix(), True, 0.0, h=h)
    if T is None:
        return None
    near = representative_pair(A, T, distance(A, T, h, representative=False), h)
    if near.distance <= max(A.error, A.diag * 1e-9) or near.ta is None:
        return None
    eps = A.diag * 1e-6 + near.distance * 1e-6
    sa = site_ref(reg, A, A.site(near.ta, near.pa, eps), frame)
    return {"op": "feature", "other": {"ref": "tool", "name": label}, "gap": near.distance,
            "sites": [sa, None], "unit": reg.unit}


def frame_names(scene):
    """{id узла: уникальное имя в кадре} — тот же обход (`iter_nodes`) и отбор, что у пакета кадра."""
    uniq = UniqueNames()
    out = {}
    for nd in scene.iter_nodes():
        if nd.payload is not None and is_geometry(nd.payload):
            out[nd.id] = uniq.take(getattr(nd, "name", None) or "node")[0]
    return out


def site_ref(registry, part, site, frame):
    """Ссылка на место точки части (АРХ_МЕРЫ_И_СМЫСЛ §3а): ("face", (f,)) → грань; ("edge", (f1, f2)) →
    ребро — пара граней; ("vertex", (f1, f2, f3…)) → вершина. Имена — реестра, цвета — `face_info`."""
    kind, rows = site
    infos = [face_info(part.faces, f, frame, part.node.color_salt) if part.faces is not None else
             {"color": None, "color_name": None, "local_id": part.lids[f] if f < len(part.lids) else f} for f in rows]
    names = [registry.name(part.node, inf["local_id"]) for inf in infos]
    if kind == "face":
        return {"ref": "face", "node": frame, "name": names[0], "color": infos[0]["color"],
                "color_name": infos[0]["color_name"]}
    return {"ref": kind, "node": frame, "names": names, "colors": [i["color"] for i in infos],
            "color_names": [i["color_name"] for i in infos]}


def body_ref(node, frame, closed):
    """Ссылка на тело (АРХ_МЕРЫ_И_СМЫСЛ §3а): `node_info` по имени в кадре и соли узла + существительное."""
    return node_info(frame, node.color_salt, node_kind(node.payload, closed))


#: виды событий граней, которым нужны соседи по ребру ПОСЛЕ операции (ТЗ_ДИАГНОСТИКА Д2)
_ADJ_KINDS = ("created", "modified", "split")


def _adjacency(geom, h):
    """{локальный id: множество локальных id соседей по ребру}. Смежность — по ПОЗИЦИЯМ концов ребра
    (`mesh.surfaces.face_edges` — одно определение с поверхностями): вершины намеренно расщеплены по
    нормалям и швам UV, по индексам соседи «не видны»."""
    tm = geom.to_mesh(h) if not isinstance(geom, Mesh) else geom
    ids = face_ids(geom)
    out = {}
    for fs in face_edges(tm, h).values():
        if len(fs) > 1:
            loc = [ids[f] for f in fs]
            for f in loc:
                out.setdefault(f, set()).update(g for g in loc if g != f)
    return out


def _enrich(ev, geom, frame, names, h, adjacency=True, salt=0, angle=None):
    """Дополнить события граней ДАННЫМИ (закон когерентности, АРХ_ДИАГНОСТИКА §1): id кадра, цвет и
    его название, теги, вид поверхности — та же `face_info`, что у манифеста кадра; соседи по ребру
    (короткие имена, по порядку) — у created/modified/split. Текст — забота `ChangesText`."""
    if not ev:
        return ev
    h.stress()
    ids = face_ids(geom)
    where = {fid: i for i, fid in enumerate(ids)}
    want = adjacency and any(e["kind"] in _ADJ_KINDS for e in ev)
    adj = _adjacency(geom, h) if want else {}
    founders = None
    if want:                                           # поверхность грани (ТЗ_MVP М3): имя основателя
        rm = geom.render_mesh(h)
        if len(rm.faces) == len(ids):
            founders = surface_founders(rm, angle, h)
    faces = geom.faces

    def fill(d, kind):
        f = where.get(d["face"])
        if f is None:
            return
        inf = face_info(faces, f, frame, salt)
        d["debug_id"] = inf["debug_id"]
        d["color"] = inf["color"]
        d["color_name"] = inf["color_name"]
        d["tags"] = list(inf["tags"])
        d["surface"] = inf["surface"]
        d["adjacent"] = sorted(names[g] for g in adj.get(d["face"], ()) if g in names) if kind in _ADJ_KINDS else []
        d["surface_name"] = names.get(founders[f]) if founders is not None else None
    for e in ev:
        if "face" in e:
            fill(e, e["kind"])
        for c in e.get("children", ()):
            fill(c, "split")
    return ev


class _NodeState:
    """Что реестр помнит об узле на последней сверке."""
    __slots__ = ("node", "geom", "material", "faces", "names", "sigs", "frame", "pose", "closed", "closed_of", "body",
                 "dg", "params", "stack", "expect", "tool")

    def __init__(self, node):
        self.frame = None        # уникальное имя узла в кадре (соль id кадра) на последней сверке
        self.node = node
        self.geom = None
        self.material = None
        self.faces = []          # локальные id в порядке граней
        self.names = {}          # локальный id → имя
        self.sigs = None         # локальный id → подпись (лениво: только при сравнении)
        self.pose = None         # мировая матрица узла (кортеж 16) на последней сверке
        self.closed = None       # замкнута ли геометрия (объявлено начинкой или по обходу)
        self.closed_of = None    # геометрия, для которой посчитано `closed`
        self.body = None         # ссылка на тело (`body_ref`) на последней сверке
        self.dg = None           # обход треугольников геометрии (`proximity.digest`, локально) или None
        self.params = None       # снимок параметров начинки (`param_snapshot`)
        self.stack = None        # [(тождество, подпись)] элементов стека на последней сверке
        self.tool = None         # элемент стека с инструментом (`sense_tool`, ТЗ С7) — объяснит NO_EFFECT
        self.expect = None       # операция обязана изменить геометрию: подпись операции или None


class NameRegistry:
    """Реестр имён граней одной сцены. Получать через `Scene.names` (сверяет при обращении)."""

    __slots__ = ("version", "counter", "recomputed", "_nodes", "_by_name", "_log", "_materials", "_ops", "_dirty", "_settings", "frames", "unit")

    def __init__(self):
        self.version = ALPHABET_VERSION
        self.counter = 0          # последний выданный номер (имя = name_of(номер))
        self.recomputed = 0       # сколько раз узел пересчитан (гейт: сверка дешёвая)
        self._nodes = {}          # id узла → _NodeState
        self._by_name = {}        # имя → (id узла, локальный id)
        self._log = []            # события по порядку; отметка = длина журнала
        self._materials = {}      # имя материала → короткое имя (свой счётчик, АРХ §23.6)
        self._ops = []            # записи операций, ждущие проверки контрактов (`scene.sense.settle`)
        self._dirty = set()       # id узлов, добавленных / сдвинутых / изменённых с прошлой проверки
        self.unit = 1.0           # метров в единице сцены последней сверки (текст зазоров)
        self.frames = {}          # {id узла: уникальное имя в кадре} последней сверки
        self._settings = None     # настройки проверки сцены (`scene.check`): выключатели находок

    # ——— запросы ——————————————————————————————————————————————————————————————
    def node_names(self, node):
        """{локальный id: имя} граней узла (на последней сверке)."""
        st = self._nodes.get(node.id)
        return dict(st.names) if st is not None else {}

    def name(self, node, local_id):
        st = self._nodes.get(node.id)
        return st.names.get(local_id) if st is not None else None

    def lookup(self, name):
        """Имя → (id узла, локальный id) или None (имя не выдавалось или грань ушла)."""
        return self._by_name.get(name)

    def surfaces(self, node, angle, h):
        """Поверхности узла на последней сверке — ДАННЫЕ для текста (`Scene.to_text(faces=True)`,
        ТЗ_MVP М5): [{name, debug_id, color, color_name, surface, tags, faces: [имена граней]}] по
        порядку основателей. Имя, цвет и вид — грани-ОСНОВАТЕЛЯ через ту же `face_info`, что у
        манифеста кадра уровня `surface` и событий дельты (закон когерентности); теги — всех граней."""
        st = self._nodes.get(node.id)
        if st is None or st.geom is None:
            return []
        h.stress()
        geom = st.geom
        ids = face_ids(geom)
        h.stress_amount(len(ids) / 64.0)
        rm = geom.render_mesh(h)
        founders = surface_founders(rm, angle, h) if len(rm.faces) == len(ids) else ids
        where = {fid: i for i, fid in enumerate(ids)}
        out = {}
        for f, lid in enumerate(ids):
            fo = founders[f]
            d = out.get(fo)
            if d is None:
                inf = face_info(geom.faces, where.get(fo, f), st.frame or node.name, node.color_salt)
                d = out[fo] = {"name": st.names.get(fo), "debug_id": inf["debug_id"], "color": inf["color"],
                               "color_name": inf["color_name"], "surface": inf["surface"], "tags": set(), "faces": []}
            d["tags"].update(tags_of_name(geom.faces.value(f, "name")) if "name" in geom.faces else ())
            d["faces"].append(st.names.get(lid))
        res = []
        for fo in sorted(out):
            d = out[fo]
            d["tags"] = sorted(d["tags"])
            res.append(d)
        return res

    def material_short(self, name):
        """Короткое имя материала по его имени (`material_markup`): выдаётся при первом появлении,
        свой счётчик (имена материалов и граней — разные пространства), не переиспользуется."""
        sh = self._materials.get(name)
        if sh is None:
            sh = self._materials[name] = name_of(len(self._materials) + 1)
        return sh

    def material_shorts(self):
        """{имя материала: короткое имя} — выданные (сохранение сцены, АРХ_IO §2)."""
        return dict(self._materials)

    def restore(self, counter, materials, per_node, h, *, on_stale=None):
        """Восстановить выданные имена после загрузки сцены (`.m3d`, АРХ_IO §2): `per_node` —
        {узел: {локальный id грани: имя}}; геометрия узла — уже загруженная (сверка её не
        пересчитывает). Журнал начинается заново (отметка 0 — загруженная сцена). Имя на грани,
        которой нет у геометрии, повтор имени, номер имени за счётчиком — отказ.
        При загрузке незавершённой истории устаревшие имена выводятся из обращения
        с записью в отчёт кодека. Для исправного узла проверка остаётся строгой."""
        h.stress()
        if self._nodes or self._log:
            raise MalformedError("restore: the registry already tracks the scene")
        by_name = {}
        nodes = {}
        retired = set()
        missing = []
        for nd, names in per_node.items():
            h.stress()
            h.stress_amount(len(names) / 64)
            h.charge(160 * len(names))
            geom = _geometry(nd.payload, h) if nd.payload is not None and is_geometry(nd.payload) else None
            if geom is None:
                raise MalformedError("restore: names on node %r without geometry" % nd.name)
            ids = face_ids(geom)
            h.stress_amount(len(ids) / 256.0)
            h.charge(96 * len(ids))
            have = set(ids)
            issue = next((d for d in getattr(nd.payload, "_diags", ())
                          if d.status in ("skipped", "failed")), None)
            kept = {}
            for fid, nm in names.items():
                if nm in by_name or nm in retired:
                    raise MalformedError("restore: name %r issued twice" % nm)
                try:
                    num = number_of(nm)
                except MalformedError:
                    raise MalformedError("restore: %r is not an alphabet name" % nm) from None
                if not (0 < num <= counter):
                    raise MalformedError("restore: name %r beyond the counter %d" % (nm, counter))
                if fid not in have:
                    if on_stale is None or issue is None:
                        raise MalformedError("restore: node %r has no face %r" % (nd.name, fid))
                    retired.add(nm)
                    continue
                by_name[nm] = (nd.id, fid)
                kept[fid] = nm
            st = _NodeState(nd)
            st.geom = geom
            st.material = nd.material
            st.faces = list(ids)
            st.names = kept
            if len(kept) != len(names):
                on_stale("face names on %r" % nd.name,
                         "%d stale names retired, history retained: %s" % (len(names) - len(kept), issue))
                missing.extend((st, fid) for fid in ids if fid not in kept)
            nodes[nd.id] = st
        self.counter = counter
        self._materials = dict(materials)
        self._nodes = nodes
        self._by_name = by_name
        for st, fid in missing:
            st.names[fid] = self._issue(st.node.id, fid)
        return self

    def mark(self):
        return len(self._log)

    def note(self, event):
        """Событие вне сверки (дверь операций: `collapsed` — генератор схлопнут). ДАННЫЕ: словарь с
        `kind` и `node`; текст — `ChangesText`."""
        if not (isinstance(event, dict) and "kind" in event and "node" in event):
            raise MalformedError("note: an event is a dict with kind and node")
        e = dict(event)
        st = self._nodes.get(e.get("node_id"))
        if st is not None and st.body is not None and "body" not in e:
            e["body"] = dict(st.body)
        if e["kind"] == "operation":                       # дверь операции: проверить контракт после неё
            self._ops.append(e)
            if st is not None and not e.get("explained"):
                st.expect = e.get("label")                 # обязана изменить геометрию (NO_EFFECT)
        self._log.append(e)

    def take_pending(self):
        """Записи операций и изменившиеся узлы с прошлой проверки осмысленности → (операции, id узлов)."""
        ops, dirty = self._ops, self._dirty
        self._ops, self._dirty = [], set()
        return ops, dirty

    def events(self, since=0):
        return list(self._log[since:])

    # ——— сверка ————————————————————————————————————————————————————————————————
    def _issue(self, node_id, fid):
        self.counter += 1
        nm = name_of(self.counter)
        self._by_name[nm] = (node_id, fid)
        return nm

    def _retire(self, st, fid):
        nm = st.names.pop(fid, None)
        if nm is not None:
            self._by_name.pop(nm, None)
        return nm

    def sync(self, scene, h):
        """Сверить реестр со сценой: узлы по порядку обхода, пересчёт только изменившихся."""
        h.stress()
        self._settings = getattr(scene, "check", None)
        self.unit = getattr(scene, "unit", 1.0) or 1.0
        seen = set()
        stack = [scene.root]
        order = []
        while stack:                                   # прямой обход, дети по порядку
            nd = stack.pop()
            h.stress()
            order.append(nd)
            stack.extend(reversed(nd.children))
        frames = frame_names(scene)                    # уникальные имена узлов — как у пакета кадра
        self.frames = frames                           # последняя сверка: читают `scene.sense` / `measure`
        for nd in order:
            if nd.payload is None or not is_geometry(nd.payload):
                continue
            seen.add(nd.id)
            start = len(self._log)
            st = self._nodes.get(nd.id)
            if st is None:
                st = self._nodes[nd.id] = _NodeState(nd)
                self._log.append({"kind": "node_created", "node": nd.name, "node_id": nd.id})
                self._dirty.add(nd.id)
            geom = _geometry(nd.payload, h)
            if geom is not st.closed_of:                   # замкнутость — объявленная или по обходу геометрии
                dec = expected_closed(nd.payload)
                st.closed = dec if dec is not None else _digest_of(geom, h)[0].closed
                st.closed_of = geom
            st.body = body_ref(nd, frames[nd.id], st.closed)
            self._params(st, nd)
            if geom is not st.geom:
                if st.geom is not None:
                    self._dirty.add(nd.id)
                self._update(st, geom, h, frames[nd.id], scene.surfaces.angle_for(nd))
            elif st.expect is not None:                    # операция ждала изменений, геометрия та же
                cs = self._settings
                if cs is None or (cs.enabled and cs.rule("NO_EFFECT").enabled):
                    self._log.append({"kind": "finding", "node": nd.name, "node_id": nd.id, "code": "NO_EFFECT",
                                      "params": {"op": st.expect}})
                st.expect = None
            st.frame = frames[nd.id]
            mat = nd.material
            if mat is not st.material:
                if st.material is not None or mat is not None:
                    mname = getattr(mat, "name", None)
                    self._log.append({"kind": "material_assigned", "node": nd.name, "node_id": nd.id,
                                      "material": mname,
                                      "short": self.material_short(mname) if mname is not None else None})
                st.material = mat
            pose = tuple(nd.world_matrix().m)
            if st.pose is not None and pose != st.pose:
                old = st.pose
                self._dirty.add(nd.id)
                self._log.append({"kind": "node_moved", "node": nd.name, "node_id": nd.id,
                                  "from": (old[3], old[7], old[11]), "to": (pose[3], pose[7], pose[11]),
                                  "turned": any(old[i] != pose[i] for i in (0, 1, 2, 4, 5, 6, 8, 9, 10))})
            st.pose = pose
            for e in self._log[start:]:                    # тело события — вид, имя, цвет (АРХ_МЕРЫ_И_СМЫСЛ §3)
                e.setdefault("body", dict(st.body))
        for nid in [k for k in self._nodes if k not in seen]:
            st = self._nodes.pop(nid)
            gone = []
            for fid in list(st.faces):
                nm = self._retire(st, fid)
                gone.append({"kind": "deleted", "node": st.node.name, "node_id": nid, "face": fid, "name": nm})
            tail = _enrich(gone, st.geom, st.frame, {}, h, adjacency=False, salt=st.node.color_salt)
            tail.append({"kind": "node_deleted", "node": st.node.name, "node_id": nid})
            for e in tail:
                if st.body is not None:
                    e.setdefault("body", dict(st.body))
            self._log.extend(tail)
        return self

    def _params(self, st, nd):
        """Разница снимков параметров и стека → `param_changed`, `stack_item_added` / `stack_item_removed`
        (АРХ_МЕРЫ_И_СМЫСЛ §6.1а). Добавленный элемент стека обязан изменить геометрию (`expect`)."""
        snap, stack = param_snapshot(nd.payload)
        if st.params is not None:
            old_ids = {i for i, _l, _m, _t in st.stack}
            new_ids = {i for i, _l, _m, _t in stack}
            for i, label, _m, _t in st.stack:
                if i not in new_ids:
                    self._log.append({"kind": "stack_item_removed", "node": nd.name, "node_id": nd.id, "item": label})
            for i, label, must, tool in stack:
                if i not in old_ids:
                    self._log.append({"kind": "stack_item_added", "node": nd.name, "node_id": nd.id, "item": label})
                    if must:                               # контракт элемента: обязан изменить геометрию
                        st.expect = label
                        st.tool = tool                     # инструмент фичи (С7): объяснит промах зазором
            olabels = {i: l for i, l, _m, _t in st.stack}
            for key, val in snap.items():
                was = st.params.get(key)
                if was is not None and was != val:
                    item = key[0]
                    if item and item not in olabels.values():   # элемент новый — его параметры не «сменились»
                        continue
                    self._log.append({"kind": "param_changed", "node": nd.name, "node_id": nd.id, "item": item,
                                      "param": key[1], "from": _ptext(was), "to": _ptext(val)})
        st.params = snap
        st.stack = stack

    def _update(self, st, geom, h, frame, angle=None):
        self.recomputed += 1
        nd = st.node
        new = _faces_of(geom, h)
        old_ids = set(st.faces)
        new_ids = [fid for fid, _b in new]
        old_sig = new_sig = None
        new_dg = None
        if st.faces:                                   # было что сравнивать: подписи и меры старой и новой
            if st.dg is None:
                st.dg, _ids = _digest_of(st.geom, h)
            if st.sigs is None:
                oids = face_ids(st.geom)
                st.sigs = {oids[f]: face_signature(st.dg.faces[f]) for f in range(len(oids))}
            old_sig = st.sigs
            new_dg, nids = _digest_of(geom, h)
            new_sig = {nids[f]: face_signature(new_dg.faces[f]) for f in range(len(nids))}
        if st.faces and old_ids.isdisjoint(new_ids):
            rename = self._match(st.faces, old_sig, new_ids, new_sig, geom, h)   # запасной путь
        else:
            rename = {}
        ev = []
        gone = []
        new_set = set(new_ids)
        for fid in st.faces:                           # ушедшие (кроме опознанных геометрией)
            if fid not in new_set and fid not in rename.values():
                nm = self._retire(st, fid)
                gone.append({"kind": "deleted", "node": nd.name, "node_id": nd.id, "face": fid, "name": nm})
        if gone:                                       # сведения ушедших — из ПРЕЖНЕЙ геометрии
            ev.extend(_enrich(gone, st.geom, st.frame or frame, {}, h, adjacency=False, salt=nd.color_salt))
        names = {}
        splits = {}
        for fid, born in new:
            if fid in st.names:
                nm = st.names[fid]
                if old_sig is not None and old_sig.get(fid) != new_sig.get(fid):
                    ev.append({"kind": "modified", "node": nd.name, "node_id": nd.id, "face": fid, "name": nm})
            elif fid in rename:
                ofid = rename[fid]
                nm = st.names.pop(ofid)
                self._by_name[nm] = (nd.id, fid)
                if old_sig.get(ofid) != new_sig.get(fid):
                    ev.append({"kind": "modified", "node": nd.name, "node_id": nd.id, "face": fid, "name": nm})
            else:
                nm = self._issue(nd.id, fid)
                ev.append({"kind": "created", "node": nd.name, "node_id": nd.id, "face": fid, "name": nm})
                if born and born in old_ids:
                    splits.setdefault(born, []).append({"face": fid, "name": nm})
            names[fid] = nm
        for parent in sorted(splits, key=lambda p: new_ids.index(p) if p in new_set else len(new_ids)):
            pname = names.get(parent) or st.names.get(parent)
            sp = {"kind": "split", "node": nd.name, "node_id": nd.id, "face": parent, "name": pname,
                  "children": splits[parent]}
            if parent not in new_set:                  # родитель ушёл целиком (разрезан и убран): сведения — его
                was = next((g for g in gone if g["face"] == parent), None)
                if was is not None:
                    sp.update({k: v for k, v in was.items() if k not in ("kind", "children")})
                    sp["adjacent"] = []
            ev.append(sp)
        old_dg = st.dg
        st.faces = new_ids
        st.names = names
        st.sigs = new_sig                              # None, если не считались (первая сверка)
        st.dg = new_dg
        st.geom = geom
        tail = [e for e in ev if e["kind"] != "deleted"]
        _enrich(tail, geom, frame, names, h, salt=nd.color_salt, angle=angle)
        ev.extend(self._sense(st, old_dg, new_dg, ev, geom, frame, names, h))
        self._log.extend(ev)

    def _sense(self, st, old, new, ev, geom, frame, names, h):
        """Общие находки сверки (АРХ_МЕРЫ_И_СМЫСЛ §6.1) — ДАННЫЕ: геометрия пуста; испортилась (новые грани
        нулевой площади, открытые и не-многообразные рёбра, вывернулась, объём ноль); операция, обязанная
        что-то изменить, не изменила ни одной грани."""
        out = self._sense_raw(st, old, new, ev, geom, frame, names, h)
        cs = self._settings
        if cs is None:
            return out
        if not cs.enabled:
            return []
        return [e for e in out if cs.rule(e["code"]).enabled]

    def _sense_raw(self, st, old, new, ev, geom, frame, names, h):
        nd = st.node
        out = []
        expect, st.expect = st.expect, None
        tool, st.tool = st.tool, None
        base = {"kind": "finding", "node": nd.name, "node_id": nd.id}
        if not st.faces:
            if old is not None and old.tris:
                out.append(dict(base, code="EMPTY_RESULT", params={}))
            return out
        if expect is not None and not any(e["kind"] in ("created", "deleted", "modified", "split") for e in ev):
            cs = self._settings
            want = tool is not None and (cs is None or cs.rule("NOT_TOUCHING").enabled)
            miss = _tool_miss(self, nd, tool, expect, frame, h) if want else None
            out.append(dict(base, code="NOT_TOUCHING", params=miss) if miss is not None
                       else dict(base, code="NO_EFFECT", params={"op": expect}))
        if old is None or new is None:
            return out
        issues = {}
        ids = face_ids(geom)
        old_zero = len(zero_area_faces(old))
        zero = zero_area_faces(new)
        if len(zero) > old_zero:
            refs = []
            for f in zero[:16]:
                inf = face_info(geom.faces, f, frame, nd.color_salt)
                refs.append({"ref": "face", "node": frame, "name": names.get(ids[f]), "color": inf["color"],
                             "color_name": inf["color_name"]})
            issues["zero_area"] = refs
        if new.boundary > old.boundary:
            issues["open_edges"] = (old.boundary, new.boundary)
        if new.nonmanifold > old.nonmanifold:
            issues["nonmanifold"] = (old.nonmanifold, new.nonmanifold)
        if old.closed and new.closed and old.volume > 0.0 and new.volume < 0.0:
            issues["inside_out"] = True
        if new.closed and abs(new.volume) <= 1e-9 * (new.diag ** 3 or 1.0) and not (old.closed and abs(old.volume) <= 1e-9 * (old.diag ** 3 or 1.0)):
            issues["zero_volume"] = True
        if issues:
            out.append(dict(base, code="DEGENERATE", params=issues))
        return out

    @staticmethod
    def _match(old_ids, old_sig, new_ids, new_sig, geom, h):
        """Новые грани ↔ старые по подписи в локальных координатах → {новый id: старый id}."""
        h.stress()
        h.bits_cost(len(new_ids), 16); h.bits_cost(len(old_ids), 16)
        h.stress_amount(len(new_ids) * len(old_ids) / 64.0)
        pos = geom.positions
        if not len(pos) or not new_ids or not old_ids:   # пустая геометрия (булеан съел всё) — сопоставлять нечего
            return {}
        lo = [min(pos[i::3]) for i in range(3)]; hi = [max(pos[i::3]) for i in range(3)]
        size = _math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))) or 1.0
        pairs = []
        for j, fid in enumerate(new_ids):
            n1, c1, a1 = new_sig[fid]
            for i, ofid in enumerate(old_ids):
                n0, c0, a0 = old_sig[ofid]
                if n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2] < _MATCH_COS:
                    continue
                d = _math.sqrt(sum((c0[k] - c1[k]) ** 2 for k in range(3)))
                if d > _MATCH_DIST * size:
                    continue
                if a0 <= 0.0 or a1 <= 0.0 or max(a0, a1) > _MATCH_AREA * min(a0, a1):
                    continue
                pairs.append((d, i, j, ofid, fid))
        pairs.sort()
        out = {}
        used = set()
        for _d, _i, _j, ofid, fid in pairs:
            if fid in out or ofid in used:
                continue
            out[fid] = ofid
            used.add(ofid)
        return out
