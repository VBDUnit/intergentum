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
from ..mesh.faceid import BORN_FROM, face_ids, face_info, tags_of_name
from ..mesh.surfaces import face_edges, surface_founders
from ..mesh.geometry import Mesh, PolyMesh
from .entity import is_geometry

#: запасной путь: нормали в пределах 5°, центр ближе 5 % габарита объекта, площадь в 2 раза
_MATCH_COS = _math.cos(_math.radians(5.0))
_MATCH_DIST = 0.05
_MATCH_AREA = 2.0


def _geometry(payload):
    """Геометрия начинки узла: сам Mesh/PolyMesh или его вычисленный меш (кэш объекта)."""
    if isinstance(payload, (Mesh, PolyMesh)):
        return payload
    g = getattr(payload, "mesh", None)
    return g if isinstance(g, (Mesh, PolyMesh)) else payload.to_mesh()


def _faces_of(geom, h):
    """[(локальный id, born_from)] в порядке граней — дёшево, O(граней): сверка ради имён (рендер)
    подписей не считает."""
    ids = face_ids(geom)
    bc = geom.faces.column(BORN_FROM)
    h.stress()
    h.stress_amount(len(ids) / 256.0)
    return [(ids[f], bc[1][f] if bc is not None else 0) for f in range(len(ids))]


def _sigs_of(geom, h):
    """{локальный id: подпись} — (нормаль, центр, площадь) в локальных координатах по треугольникам
    грани. Считается лишь при сравнении сменившейся геометрии (modified, запасной путь)."""
    tm = geom.to_mesh(h) if not isinstance(geom, Mesh) else geom
    ids = face_ids(geom)
    nf = len(ids)
    h.stress()
    h.stress_amount(tm.triangle_count / 64.0)
    h.charge(nf * 256)
    acc = [[0.0] * 7 for _ in range(nf)]              # Σn (3), Σ центр·площадь (3), площадь
    pos = tm.positions; idx = tm.indices; tf = tm.tri_face
    for t in range(tm.triangle_count):
        f = tf[t] if tf is not None else t
        a = idx[3 * t] * 3; b = idx[3 * t + 1] * 3; c = idx[3 * t + 2] * 3
        ux = pos[b] - pos[a]; uy = pos[b + 1] - pos[a + 1]; uz = pos[b + 2] - pos[a + 2]
        vx = pos[c] - pos[a]; vy = pos[c + 1] - pos[a + 1]; vz = pos[c + 2] - pos[a + 2]
        nx = uy * vz - uz * vy; ny = uz * vx - ux * vz; nz = ux * vy - uy * vx
        ar = 0.5 * _math.sqrt(nx * nx + ny * ny + nz * nz)
        s = acc[f]
        s[0] += nx; s[1] += ny; s[2] += nz
        s[3] += ar * (pos[a] + pos[b] + pos[c]) / 3.0
        s[4] += ar * (pos[a + 1] + pos[b + 1] + pos[c + 1]) / 3.0
        s[5] += ar * (pos[a + 2] + pos[b + 2] + pos[c + 2]) / 3.0
        s[6] += ar
    out = {}
    for f in range(nf):
        s = acc[f]
        L = _math.sqrt(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]) or 1.0
        ar = s[6] or 1.0
        out[ids[f]] = ((s[0] / L, s[1] / L, s[2] / L), (s[3] / ar, s[4] / ar, s[5] / ar), s[6])
    return out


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
    __slots__ = ("node", "geom", "material", "faces", "names", "sigs", "frame", "pose")

    def __init__(self, node):
        self.frame = None        # уникальное имя узла в кадре (соль id кадра) на последней сверке
        self.node = node
        self.geom = None
        self.material = None
        self.faces = []          # локальные id в порядке граней
        self.names = {}          # локальный id → имя
        self.sigs = None         # локальный id → подпись (лениво: только при сравнении)
        self.pose = None         # мировая матрица узла (кортеж 16) на последней сверке


class NameRegistry:
    """Реестр имён граней одной сцены. Получать через `Scene.names` (сверяет при обращении)."""

    __slots__ = ("version", "counter", "recomputed", "_nodes", "_by_name", "_log", "_materials")

    def __init__(self):
        self.version = ALPHABET_VERSION
        self.counter = 0          # последний выданный номер (имя = name_of(номер))
        self.recomputed = 0       # сколько раз узел пересчитан (гейт: сверка дешёвая)
        self._nodes = {}          # id узла → _NodeState
        self._by_name = {}        # имя → (id узла, локальный id)
        self._log = []            # события по порядку; отметка = длина журнала
        self._materials = {}      # имя материала → короткое имя (свой счётчик, АРХ §23.6)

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

    def restore(self, counter, materials, per_node, h):
        """Восстановить выданные имена после загрузки сцены (`.m3d`, АРХ_IO §2): `per_node` —
        {узел: {локальный id грани: имя}}; геометрия узла — уже загруженная (сверка её не
        пересчитывает). Журнал начинается заново (отметка 0 — загруженная сцена). Имя на грани,
        которой нет у геометрии, повтор имени, номер имени за счётчиком — отказ."""
        h.stress()
        if self._nodes or self._log:
            raise MalformedError("restore: реестр уже ведёт сцену")
        by_name = {}
        nodes = {}
        for nd, names in per_node.items():
            geom = _geometry(nd.payload) if nd.payload is not None and is_geometry(nd.payload) else None
            if geom is None:
                raise MalformedError("restore: имена у узла %r без геометрии" % nd.name)
            ids = face_ids(geom)
            h.stress_amount(len(ids) / 256.0)
            have = set(ids)
            for fid, nm in names.items():
                if fid not in have:
                    raise MalformedError("restore: у узла %r нет грани %r" % (nd.name, fid))
                if nm in by_name:
                    raise MalformedError("restore: имя %r выдано дважды" % nm)
                try:
                    num = number_of(nm)
                except MalformedError:
                    raise MalformedError("restore: %r — не имя алфавита" % nm) from None
                if not (0 < num <= counter):
                    raise MalformedError("restore: имя %r за счётчиком %d" % (nm, counter))
                by_name[nm] = (nd.id, fid)
            st = _NodeState(nd)
            st.geom = geom
            st.material = nd.material
            st.faces = list(ids)
            st.names = dict(names)
            nodes[nd.id] = st
        self.counter = counter
        self._materials = dict(materials)
        self._nodes = nodes
        self._by_name = by_name
        return self

    def mark(self):
        return len(self._log)

    def note(self, event):
        """Событие вне сверки (дверь операций: `collapsed` — генератор схлопнут). ДАННЫЕ: словарь с
        `kind` и `node`; текст — `ChangesText`."""
        if not (isinstance(event, dict) and "kind" in event and "node" in event):
            raise MalformedError("note: событие — словарь с kind и node")
        self._log.append(dict(event))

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
        seen = set()
        stack = [scene.root]
        order = []
        while stack:                                   # прямой обход, дети по порядку
            nd = stack.pop()
            h.stress()
            order.append(nd)
            stack.extend(reversed(nd.children))
        frames = {}                                    # уникальные имена узлов — как у пакета кадра:
        uniq = UniqueNames()                           # тот же обход (iter_nodes) и тот же отбор
        for nd in scene.iter_nodes():
            if nd.payload is not None and is_geometry(nd.payload):
                frames[nd.id] = uniq.take(getattr(nd, "name", None) or "node")[0]
        for nd in order:
            if nd.payload is None or not is_geometry(nd.payload):
                continue
            seen.add(nd.id)
            st = self._nodes.get(nd.id)
            if st is None:
                st = self._nodes[nd.id] = _NodeState(nd)
                self._log.append({"kind": "node_created", "node": nd.name, "node_id": nd.id})
            geom = _geometry(nd.payload)
            if geom is not st.geom:
                self._update(st, geom, h, frames[nd.id], scene.surfaces.angle_for(nd))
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
                self._log.append({"kind": "node_moved", "node": nd.name, "node_id": nd.id,
                                  "from": (old[3], old[7], old[11]), "to": (pose[3], pose[7], pose[11]),
                                  "turned": any(old[i] != pose[i] for i in (0, 1, 2, 4, 5, 6, 8, 9, 10))})
            st.pose = pose
        for nid in [k for k in self._nodes if k not in seen]:
            st = self._nodes.pop(nid)
            gone = []
            for fid in list(st.faces):
                nm = self._retire(st, fid)
                gone.append({"kind": "deleted", "node": st.node.name, "node_id": nid, "face": fid, "name": nm})
            self._log.extend(_enrich(gone, st.geom, st.frame, {}, h, adjacency=False, salt=st.node.color_salt))
            self._log.append({"kind": "node_deleted", "node": st.node.name, "node_id": nid})
        return self

    def _update(self, st, geom, h, frame, angle=None):
        self.recomputed += 1
        nd = st.node
        new = _faces_of(geom, h)
        old_ids = set(st.faces)
        new_ids = [fid for fid, _b in new]
        old_sig = new_sig = None
        if st.faces:                                   # было что сравнивать: подписи старой и новой
            old_sig = st.sigs if st.sigs is not None else _sigs_of(st.geom, h)
            new_sig = _sigs_of(geom, h)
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
            ev.append({"kind": "split", "node": nd.name, "node_id": nd.id, "face": parent, "name": pname,
                       "children": splits[parent]})
        st.faces = new_ids
        st.names = names
        st.sigs = new_sig                              # None, если не считались (первая сверка)
        st.geom = geom
        tail = [e for e in ev if e["kind"] != "deleted"]
        _enrich(tail, geom, frame, names, h, salt=nd.color_salt, angle=angle)
        self._log.extend(ev)

    @staticmethod
    def _match(old_ids, old_sig, new_ids, new_sig, geom, h):
        """Новые грани ↔ старые по подписи в локальных координатах → {новый id: старый id}."""
        h.stress()
        h.bits_cost(len(new_ids), 16); h.bits_cost(len(old_ids), 16)
        h.stress_amount(len(new_ids) * len(old_ids) / 64.0)
        pos = geom.positions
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
