# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.view — снимок сцены для веб-просмотрщика (ТЗ_ПРОСМОТРЩИК §1.2): то же сырьё, что получают
рендереры, бинарным GLB.

Внутри — валидный glTF 2.0 (чужие программы видят геометрию и PBR) и расширение `MICRO3D_view`
(версия 1): на треугольник — грань; таблица граней (id кадра, цвета палитры уровней, имена); рёбра
с классами (край, граница граней, складка, диагональ), косинусом двугранного угла и нормалями двух
смежных треугольников (силуэт считает шейдер); свет — записи `bake_lights` (те же, что едут в
рендер, в мире и в единицах пакета); окружение, фон, камеры, экспозиция и тонмап.

Сырьё берётся у рендера, не пересобирается рядом: пакет рендера `build_render_package` (обход
узлов, имена узлов, материалы по треугольникам слоя назначения, свет), сведения о гранях —
`render.elements.face_value` и `render.ids.MarkupContext` (те же функции, что у манифеста кадра),
атрибуты вершин и материалы PBR — `io.gltf` (`mesh_attributes`, `_material`).
"""
import base64
import json
import struct as _struct
import math
import zlib
import array as _array

from ..core.colorspace import linear_to_srgb8
from ..core.errors import MalformedError
from ..image.png import encode_png
from ..mesh.sets import LineSet, PointSet
from ..render.assign import Assigner
from ..materials.envchain import env_atlas
from ..render.background import clear_of, reflection_chain, resolve as _resolve_env_bg
from ..render.camera import resolve_camera
from ..render.display import check_tonemap, resolve_exposure
from ..render.elements import face_value
from ..render.ids import MarkupContext
from ..render.modes import face_markup
from ..render.post import Display
from ..render.post_light import ApplyAO, SSAO
from ..render.prepare import attach_color_salts, build_render_package
from ..render.api import render_projection
from ..scene.cameras import OrthographicCamera, PerspectiveCamera
from ..scene.entity import is_geometry
from ..scene.lights import LK_AREA, LK_DIR, LK_POINT, LK_SKY, LK_SPOT
from .common import Report
from .viewer_page import DATA as _PAGE, SIZE as _PAGE_SIZE
from .gltf import (_ARRAY_BUFFER, _ELEMENT_BUFFER, _FLOAT, _U32, _U8, _Out, _col_major, _material, mesh_attributes,
                   pack_glb)

#: имя и версия расширения снимка
EXTENSION = "MICRO3D_view"
VERSION = 1

#: классы рёбер (биты байта класса)
EDGE_BOUNDARY = 1          # край: ≤ 1 смежного треугольника
EDGE_FACE = 2              # граница граней: смежные треугольники из разных граней (каркас по граням)
EDGE_DIAGONAL = 4          # диагональ: внутри одной грани (каркас «все рёбра»)
EDGE_NONMANIFOLD = 8       # больше двух смежных треугольников

_LIGHT_KIND = {LK_DIR: "directional", LK_POINT: "point", LK_SPOT: "spot", LK_AREA: "area", LK_SKY: "sky"}
_U16 = 5123
_NONE = 0xFFFFFFFF


def _split64(v):
    """Целый id (до 64 бит, знак — как у 'q') → (младшие 32, старшие 32) без знака."""
    u = int(v) & 0xFFFFFFFFFFFFFFFF
    return u & 0xFFFFFFFF, u >> 32


def _srgb8(rgb):
    return [linear_to_srgb8(float(c)) for c in tuple(rgb)[:3]]


class _Strings:
    """Таблица строк снимка: одна строка — один номер."""
    __slots__ = ("items", "_index")

    def __init__(self):
        self.items = []
        self._index = {}

    def take(self, s):
        if s is None:
            return _NONE
        k = self._index.get(s)
        if k is None:
            k = self._index[s] = len(self.items)
            self.items.append(s)
        return k


def _tri_normals(h, rm):
    """Нормали треугольников рендер-меша (локальные, единичные; вырожденный — нулевой)."""
    tc = rm.triangle_count
    pos = rm.positions; idx = rm.indices
    h.stress()
    h.stress_amount(tc / 256.0)
    out = h.alloc_array("f", 3 * tc, 0.0)
    for t in range(tc):
        if not t & 1023:
            h.stress()
        a = 3 * idx[3 * t]; b = 3 * idx[3 * t + 1]; c = 3 * idx[3 * t + 2]
        ux = pos[b] - pos[a]; uy = pos[b + 1] - pos[a + 1]; uz = pos[b + 2] - pos[a + 2]
        vx = pos[c] - pos[a]; vy = pos[c + 1] - pos[a + 1]; vz = pos[c + 2] - pos[a + 2]
        nx = uy * vz - uz * vy; ny = uz * vx - ux * vz; nz = ux * vy - uy * vx
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln > 0.0:
            out[3 * t] = nx / ln; out[3 * t + 1] = ny / ln; out[3 * t + 2] = nz / ln
    return out


def view_edges(h, rm, tri_n=None):
    """Рёбра рендер-меша для каркаса: (вершины 'I' ×2, классы 'B', косинус двугранного угла 'f',
    нормали двух смежных треугольников 'f' ×6). Рёбра — `Mesh.edge_table` (сварены по позиции);
    грань треугольника — `tri_face` (без него грань = треугольник: диагоналей нет). Косинус и нормали —
    у первых двух невырожденных смежных треугольников (тот же отбор, что `mesh_edges`); у края —
    косинус 1 и вторая нормаль = первой."""
    ev, eoff, etri = rm.edge_table(h)
    ne = len(eoff) - 1 if len(eoff) else 0
    h.bits_cost(ne, 30)
    h.stress()
    h.stress_amount(ne / 128.0)
    tn = tri_n if tri_n is not None else _tri_normals(h, rm)
    tf = rm.tri_face
    flags = h.alloc_array("B", ne, 0)
    cosv = h.alloc_array("f", ne, 1.0)
    nrm = h.alloc_array("f", 6 * ne, 0.0)
    for e in range(ne):
        if not e & 1023:
            h.stress()
        ts = [t for t in etri[eoff[e]:eoff[e + 1]]
              if tn[3 * t] != 0.0 or tn[3 * t + 1] != 0.0 or tn[3 * t + 2] != 0.0]
        f = 0
        if len(ts) <= 1:
            f |= EDGE_BOUNDARY | EDGE_FACE
        else:
            if len(ts) > 2:
                f |= EDGE_NONMANIFOLD
            a, b = ts[0], ts[1]
            same = tf is not None and tf[a] == tf[b]
            f |= EDGE_DIAGONAL if same else EDGE_FACE
            cosv[e] = tn[3 * a] * tn[3 * b] + tn[3 * a + 1] * tn[3 * b + 1] + tn[3 * a + 2] * tn[3 * b + 2]
        flags[e] = f
        if ts:
            a = ts[0]; b = ts[1] if len(ts) > 1 else ts[0]
            nrm[6 * e:6 * e + 3] = tn[3 * a:3 * a + 3]
            nrm[6 * e + 3:6 * e + 6] = tn[3 * b:3 * b + 3]
    return ev[:2 * ne], flags, cosv, nrm


def _light_json(rec, name):
    """Запись лампы пакета → JSON снимка (поля — те же, что у интегратора: единицы пакета, мир)."""
    d = {"name": name, "kind": _LIGHT_KIND.get(rec.kind, "unknown"), "color": [rec.r, rec.g, rec.b],
         "shadows": bool(rec.shadows), "samples": int(rec.samples)}
    if rec.kind == LK_DIR:
        d["direction"] = [rec.x, rec.y, rec.z]                    # К источнику
        d["spread"] = rec.spread                                  # полуугол диска, рад
        if rec.beam_r2 != float("inf"):
            d["beam"] = {"origin": [rec.ox, rec.oy, rec.oz], "radius": math.sqrt(rec.beam_r2)}
    elif rec.kind in (LK_POINT, LK_SPOT):
        d["position"] = [rec.x, rec.y, rec.z]
        if rec.kind == LK_SPOT:
            d["axis"] = [rec.ax, rec.ay, rec.az]
            d["cos_outer"] = rec.cos_outer
            d["inv_soft"] = rec.inv_soft
    elif rec.kind == LK_AREA:
        d.update(shape=rec.shape, position=[rec.x, rec.y, rec.z], u=[rec.ax, rec.ay, rec.az],
                 v=[rec.vx, rec.vy, rec.vz], normal=[rec.ex, rec.ey, rec.ez], area=rec.area,
                 radius=rec.radius, two_sided=bool(rec.two_sided))
    elif rec.kind == LK_SKY:
        d["field"] = getattr(rec, "field", None) is not None
    if rec.only is not None or rec.skip is not None:
        d["only"] = sorted(rec.only) if rec.only is not None else None
        d["skip"] = sorted(rec.skip) if rec.skip is not None else None
    return d


def _camera_json(node, aspect, rep):
    cam = node.payload
    d = {"name": getattr(node, "name", None) or "camera", "matrix": _col_major(node.world_matrix().m)}
    if isinstance(cam, PerspectiveCamera):
        d.update(type="perspective", fov_y=cam.fov_y, near=cam.near, far=cam.far,
                 shift=[getattr(cam, "shift_x", 0.0), getattr(cam, "shift_y", 0.0)])
    elif isinstance(cam, OrthographicCamera):
        d.update(type="orthographic", height=cam.height, near=cam.near, far=cam.far)
    else:
        d.update(type="perspective", fov_y=math.radians(60.0), near=getattr(cam, "near", 0.01),
                 far=getattr(cam, "far", 10000.0), approx=True)
        rep.note('camera "%s" (%s) — in the viewer as a perspective of the same direction' % (d["name"], type(cam).__name__))
    ev = cam.ev100()
    d["exposure"] = resolve_exposure(None, ev) if ev is not None else 1.0
    return d


#: ширина зеркального уровня цепочки окружения в снимке (просмотрщик — превью; уровни — половинные float)
VIEW_ENV_W0 = 256


def encode_view(scene, camera_node=None, width=1280, height=720, tonemap="neutral", bake_size=256,
                markup_level="face", report=None, reflections=True):
    """
    Снимок сцены для веб-просмотрщика (ТЗ_ПРОСМОТРЩИК) → байты GLB. Сырьё — у рендера: пакет рендера
    (меши после триангуляции, материалы по треугольникам, свет `bake_lights`), сведения о гранях — те
    же функции, что у манифеста кадра; камера — `resolve_camera` (явная → активная → неявная 3/4) с
    аспектом `width/height`. `bake_size` — сторона запекания процедурных полей материалов в UV
    (как у `encode_gltf`). Отчёт кодека (что запечено, что приближено) — в `report` (Report).
    Сцена из любого формата — сначала `load()`; снимок строится из сцены, не из файла.
    `reflections` — класть ли цепочку отражения окружения (ТЗ_ОКРУЖЕНИЕ E5: та же, что у рендеров; уровень 0 —
    шириной `VIEW_ENV_W0`, половинные float); False — снимок меньше, просмотрщик отражает средней.
    """
    scene._ensure_surfaces()     # основатели поверхностей — в меши рендера, как перед кадром разметки (ТЗ_MVP М3)
    with scene._process(log_px=max(1, int(width)) * max(1, int(height))):
        h = scene.h
        rep = report if report is not None else Report()
        skipped = getattr(rep, "skipped", ())
        skipped_before = len(skipped)
        if not isinstance(bake_size, int) or isinstance(bake_size, bool) or bake_size < 1:
            raise MalformedError("encode_view: bake_size — an integer ≥ 1")
        check_tonemap(tonemap)
        w = max(1, int(width)); ht = max(1, int(height))
        aspect = w / float(ht)
        env, bg = _resolve_env_bg(scene, None, None)
        cam_node = resolve_camera(scene, camera_node, aspect)
        pkg = build_render_package(scene, cam_node, aspect, env, None, h, default_lighting=False)
        attach_color_salts(pkg, scene)
        ctx = MarkupContext(pkg, scene)
        geo = [nd for nd in scene.iter_nodes() if is_geometry(nd.payload)]
        if len(geo) != len(pkg.node_names):                       # тот же обход, что у пакета — сверка
            raise MalformedError("encode_view: scene nodes diverged from the render package")
        # материалы по треугольникам — слой назначения тем же порядком, что у пакета (номера совпадают)
        assigner = Assigner(None, h)
        out = _Out(h, rep, bake_size, True)
        out.files = {}
        out.names = scene.names
        strings = _Strings()
        cache = {}
        nodes_json = []
        meshes_ext = []
        for ni, nd in enumerate(geo):
            h.stress()
            rm = pkg.nodes[ni]
            tc = rm.triangle_count
            h.bits_cost(tc, 30)
            tm = assigner.node_triangles(nd, rm, tc)
            subs = assigner.materials
            attrs = mesh_attributes(out, rm, list(subs), nd.name)
            groups = {}
            h.stress_amount(tc / 1024.0)
            for t in range(tc):
                if not t & 4095:
                    h.stress()
                g = tm[t]
                if g >= 0:
                    groups.setdefault(g, []).append(t)
            tf = rm.tri_face
            prims = []
            for g in sorted(groups):
                h.stress()
                tris = groups[g]
                ii = h.alloc_array("I", 3 * len(tris), 0)
                fi = h.alloc_array("I", len(tris), 0)
                idx = rm.indices
                for k, t in enumerate(tris):
                    if not k & 4095:
                        h.stress()
                    ii[3 * k] = idx[3 * t]; ii[3 * k + 1] = idx[3 * t + 1]; ii[3 * k + 2] = idx[3 * t + 2]
                    fi[k] = tf[t] if tf is not None else t
                prim = {"attributes": attrs, "mode": 4,
                        "indices": out.accessor(ii, 1, _U32, "SCALAR", _ELEMENT_BUFFER),
                        "material": _material(out, subs[g]),
                        "extensions": {EXTENSION: {"triFace": out.accessor(fi, 1, _U32, "SCALAR")}}}
                prims.append(prim)
            # таблица граней: id кадра и цвета уровней — функциями пакета (как у манифеста)
            nf = pkg.face_counts[ni]
            h.bits_cost(nf, 30)
            h.stress_amount(nf / 64.0)
            did = h.alloc_array("I", 2 * nf, 0)
            sid = h.alloc_array("I", 2 * nf, 0)
            col = h.alloc_array("B", 3 * nf, 0)
            scol = h.alloc_array("B", 3 * nf, 0)
            nm = h.alloc_array("I", nf, _NONE)
            short = h.alloc_array("I", nf, _NONE)
            for f in range(nf):
                if not f & 255:
                    h.stress()
                d = face_value(pkg, ni, f, "debug_id", cache)
                did[2 * f], did[2 * f + 1] = _split64(d)
                sid[2 * f], sid[2 * f + 1] = _split64(face_value(pkg, ni, f, "surface_id", cache))
                col[3 * f:3 * f + 3] = _array.array("B", _srgb8(face_value(pkg, ni, f, "debug_color", cache)))
                scol[3 * f:3 * f + 3] = _array.array("B", _srgb8(face_value(pkg, ni, f, "surface_color", cache)))
                info = ctx.info(d)
                if info:
                    nm[f] = strings.take(info.get("name"))
                    short[f] = strings.take(info.get("short"))
            ev, flags, cosv, en = view_edges(h, rm)
            ext = {"node": ni,
                   "faces": {"count": nf,
                             "debugId": out.accessor(did, 2, _U32, "VEC2"),
                             "surfaceId": out.accessor(sid, 2, _U32, "VEC2"),
                             "color": out.accessor(col, 3, _U8, "VEC3", normalized=True),
                             "surfaceColor": out.accessor(scol, 3, _U8, "VEC3", normalized=True),
                             "name": out.accessor(nm, 1, _U32, "SCALAR"),
                             "short": out.accessor(short, 1, _U32, "SCALAR")},
                   "edges": {"count": len(flags),
                             "vertices": out.accessor(ev, 2, _U32, "VEC2"),
                             "flags": out.accessor(flags, 1, _U8, "SCALAR"),
                             "cos": out.accessor(cosv, 1, _FLOAT, "SCALAR"),
                             "normals": out.accessor(en, 3, _FLOAT, "VEC3")}}
            out.doc["meshes"].append({"name": nd.name, "primitives": prims, "extensions": {EXTENSION: ext}})
            mesh_k = len(out.doc["meshes"]) - 1
            out.doc["nodes"].append({"name": pkg.node_names[ni], "matrix": _col_major(nd.world_matrix().m),
                                     "mesh": mesh_k})
            ninfo = ctx.node_info(face_value(pkg, ni, 0, "node_id", cache)) if nf else None
            nid = _split64(face_value(pkg, ni, 0, "node_id", cache)) if nf else (0, 0)
            nodes_json.append({"name": pkg.node_names[ni], "nodeId": list(nid), "salt": int(pkg.color_salts[ni]),
                               "color": _srgb8(ninfo["color"]) if ninfo else [128, 128, 128]})
            meshes_ext.append(mesh_k)
        # точки и линии сцены — примитивами glTF (как у encode_gltf)
        for nd in scene.iter_nodes():
            p = nd.payload
            if isinstance(p, (PointSet, LineSet)):
                h.stress()
                prim = {"attributes": {"POSITION": out.accessor(p.positions, 3, _FLOAT, "VEC3", _ARRAY_BUFFER, True)},
                        "mode": 0 if isinstance(p, PointSet) else 1}
                if isinstance(p, LineSet):
                    prim["indices"] = out.accessor(_array.array("I", p.segments), 1, _U32, "SCALAR", _ELEMENT_BUFFER)
                out.doc["meshes"].append({"name": nd.name, "primitives": [prim]})
                out.doc["nodes"].append({"name": nd.name, "matrix": _col_major(nd.world_matrix().m),
                                         "mesh": len(out.doc["meshes"]) - 1})
        # свет: записи пакета (мир, единицы пакета) — то, что получает интегратор
        lights = []
        for rec, name in zip(pkg.lights, pkg.light_names):
            h.stress()
            lights.append(_light_json(rec, name))
            if rec.kind == LK_SKY and getattr(rec, "field", None) is not None:
                rep.note('sky "%s" — a field by direction; in viewer v1 — its mean' % name)
        cams = []
        for nd in scene.iter_nodes():
            if isinstance(nd.payload, (PerspectiveCamera, OrthographicCamera)) or nd is cam_node:
                h.stress()
                cams.append(_camera_json(nd, aspect, rep))
        if cam_node not in [nd for nd in scene.iter_nodes()]:
            cams.insert(0, _camera_json(cam_node, aspect, rep))
            active = 0
        else:
            active = next(i for i, c in enumerate(cams) if c["name"] == (getattr(cam_node, "name", None) or "camera"))
        bgd = {"color": list(clear_of(bg))}
        if bg is not None and bg.node is not None:
            rep.note("background — a field; in viewer v1 — transparent")
        envd = {"mean": list(env.mean), "visible": bool(env.visible), "field": env.node is not None}
        if not isinstance(reflections, bool):
            raise MalformedError("encode_view: reflections — True or False")
        chain = reflection_chain(env, pkg, reflections, "scene", h)
        if chain is not None:                          # отражение окружения (E5): атлас цепочки — половинные float
            aw, ah, adata, geo = env_atlas(chain, VIEW_ENV_W0, h)
            rgb = [min(65504.0, max(-65504.0, adata[i])) for i in range(len(adata)) if i % 4 != 3]
            raw = _struct.pack("<%de" % len(rgb), *rgb)      # RGB построчно (альфа атласа не нужна)
            envd["chain"] = {"bufferView": out.view(raw), "width": aw, "height": ah, "levels": [list(g) for g in geo],
                             "strength": float(chain.strength)}
        elif env.node is not None:
            rep.note("environment — a field by direction; in the viewer — its mean")
        doc = out.doc
        doc["scenes"] = [{"name": "view", "nodes": list(range(len(doc["nodes"])))}]
        doc["scene"] = 0
        bb = pkg.bbox
        doc.setdefault("extensions", {})[EXTENSION] = {
            "version": VERSION, "up": scene.up, "unit": scene.unit, "strings": strings.items,
            "nodes": nodes_json, "lights": lights, "viewerLight": not scene.lights(),
            "ambient": list(pkg.env), "environment": envd,
            "background": bgd, "cameras": cams, "camera": active,
            "display": {"tonemap": tonemap, "aspect": aspect},
            "bbox": [list(bb[:3]), list(bb[3:])] if bb and bb[0] <= bb[3] else None,
            "markup": markup_level, "report": rep.text() if hasattr(rep, "text") else None}
        if any(what.startswith("texture ") for what, _why in skipped[skipped_before:]):
            doc["extensions"][EXTENSION]["materialApproximation"] = True
        used = set(out.used) | {EXTENSION}
        doc["extensionsUsed"] = sorted(used)
        for key in ("bufferViews", "accessors", "meshes", "materials", "textures", "images", "samplers",
                    "cameras", "buffers"):
            if not doc.get(key):
                doc.pop(key, None)
        out.buf += b"\0" * (-len(out.buf) % 4)
        if out.buf:
            doc["buffers"] = [{"byteLength": len(out.buf)}]
        js = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        h.charge(len(js))
        return pack_glb(js, out.buf)


#: режимы картинки без WebGL2 → аргументы сканлайна (тот же смысл, что у режимов просмотрщика)
_IMAGE_MODES = {"hq": {}, "smooth": {"shading": "gouraud"}, "flat": {"shading": "flat"},
                "wire": {"mesh_pass": "off", "edges": "feature"}, "markup": None}


def view_image(scene, width=640, height=480, camera_node=None, mode="hq", markup_level="polygon",
               workers=1, pool=None):
    """Запасной кадр просмотрщика без WebGL2 (ТЗ_ПРОСМОТРЩИК §1.3): сцена → байты PNG сканлайном либы,
    той же камерой, что у снимка `encode_view` (`resolve_camera`: явная → активная → неявная).
    `mode`: "hq" | "smooth" | "flat" | "wire" | "markup" (разметка уровня `markup_level`)."""
    if mode not in _IMAGE_MODES:
        raise MalformedError("view_image: mode — %s" % "|".join(sorted(_IMAGE_MODES)))
    w = max(1, int(width)); ht = max(1, int(height))
    kw = dict(_IMAGE_MODES[mode] or {})
    if mode == "markup":
        kw["mode"] = face_markup(level=markup_level)
    elif mode == "hq":
        bounds = scene.world_aabb()
        radius = math.dist(*bounds) * 0.05 if bounds is not None else 0.0
        if radius > 0:
            kw["post"] = [SSAO(radius=radius, radius_px=min(48, max(1, min(w, ht) // 24)), samples=16),
                          ApplyAO(ao="ssao"), Display("beauty.surface", output="color")]
    # готовый кадр режима (канал color: у разметки — цвета граней с подписями), как у render_projection
    buf = render_projection(scene, camera_node, w, ht, workers=workers, pool=pool, **kw)
    with scene._process(log_px=w * ht):
        return encode_png(buf.width, buf.height, 4, buf.to_rgba8(), scene.h)


def viewer_html():
    """Страница веб-просмотрщика целиком (HTML + JS + WebGL2, один файл, без сети и библиотек) — строкой
    (ТЗ_ПРОСМОТРЩИК §1.3, §1.3а): хост кладёт её в свой интерфейс и отдаёт ей байты снимка
    `encode_view` через `window.micro3dViewer.load(ArrayBuffer)`. Без WebGL2 страница просит у хоста
    картинку `view_image` или пишет сообщение."""
    raw = zlib.decompress(base64.b64decode("".join(_PAGE)))
    if len(raw) != _PAGE_SIZE:
        raise MalformedError("viewer_html: the built-in page is damaged")
    return raw.decode("utf-8")
