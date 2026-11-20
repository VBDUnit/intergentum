# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.ids — идентичность граней в кадре и манифест рендера (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §14).

Текст и картинка из одного источника (§14.4): манифест `debug_id → {номер грани, имя, поверхность,
цвет, имя цвета, пикселей на экране, подпись placed/skipped}` строится из тех же таблиц граней и той
же палитры (`core/palette`), что и картинка, и что текст CAD-операции (`face_manifest`).
"""
import bisect as _bisect

from ..core.errors import MalformedError
from ..core.ident import UniqueNames, stable_id
from ..core.names import number_of
from ..core.palette import color_name, id_color
from ..image.font import FontLibrary
from ..mesh.faceid import face_info, frame_node_id, node_info
from .elements import TOPN, face_value, local_face_id
from ..scene.entity import is_geometry


def material_color(name):
    """Цвет палитры материала — по его ИМЕНИ (АРХ §23.6): стабилен между рендерами и копиями."""
    return id_color(stable_id("material:%s" % name))


class MarkupContext:
    """Контекст главного процесса для GLOBAL-постпроцессоров и манифеста: debug_id → грань пакета;
    шрифты сцены (подписи, АРХ §24). Живёт ТОЛЬКО в главном (АРХ §21.4 п.8): воркер присоединяет кадр
    без контекста."""
    __slots__ = ("pkg", "scene", "_index", "_cache", "_fonts", "_nodes", "_names", "_nodes_by_id")

    def __init__(self, pkg, scene=None):
        self.pkg = pkg
        self.scene = scene
        self._index = None
        self._cache = {}
        self._fonts = None
        self._nodes = None
        self._names = None
        self._nodes_by_id = None

    def _scene_nodes(self):
        """Узлы сцены по номерам узлов пакета: тот же обход и тот же отбор, что у сборки пакета;
        совпадение проверяется по уникальным именам пакета (не допущение, а сверка)."""
        if self._nodes is None:
            nodes = [nd for nd in self.scene.iter_nodes() if is_geometry(nd.payload)]
            uniq = UniqueNames()
            if len(nodes) != len(self.pkg.node_names) or any(
                    uniq.take(getattr(nd, "name", None) or "node")[0] != nm
                    for nd, nm in zip(nodes, self.pkg.node_names)):
                raise MalformedError("markup context: scene nodes diverged from the render package")
            self._nodes = nodes
        return self._nodes

    def short_name(self, did):
        """Короткое имя грани кадра (АРХ §23.2) из реестра сцены; None — без сцены или id не отсюда."""
        loc = self.locate(did)
        if loc is None or self.scene is None:
            return None
        if self._names is None:
            self._names = self.scene.names             # сверка реестра — раз на кадр
        ni, lf = loc
        return self._names.name(self._scene_nodes()[ni], local_face_id(self.pkg, ni, lf, self._cache))

    def node_info(self, did):
        """Сведения об узле по id кадра уровня «деталь» (`face.node_id`): короткое имя — имя узла."""
        if self._nodes_by_id is None:
            self._nodes_by_id = {frame_node_id(nm): ni for ni, nm in enumerate(self.pkg.node_names)}
        ni = self._nodes_by_id.get(did)
        if ni is None:
            return None
        nm = self.pkg.node_names[ni]
        salts = getattr(self.pkg, "color_salts", None)
        inf = node_info(nm, salts[ni] if salts else 0)
        return {"short": nm, "name": nm, "node": nm, "salt": inf["salt"], "color": inf["color"],
                "color_name": inf["color_name"]}

    def material_info(self, mi):
        """Сведения о материале пакета по номеру (`material`): имя, короткое имя, цвет палитры."""
        mats = self.pkg.materials
        if not (0 <= mi < len(mats)):
            return None
        name = getattr(mats[mi], "name", None) or "material#%d" % mi
        col = material_color(name)
        short = self.scene.names.material_short(name) if self.scene is not None else None
        return {"name": name, "short": short, "material": mi, "color": col, "color_name": color_name(col)}

    @property
    def fonts(self):
        """Шрифты подписей: библиотека сцены (распаковка и маски глифов — раз на сцену); без сцены —
        своя на контекст."""
        if self.scene is not None:
            return self.scene.fonts
        if self._fonts is None:
            self._fonts = FontLibrary()
        return self._fonts

    def _build(self, h=None):
        pkg = self.pkg
        idx = {}
        for ni, rm in enumerate(pkg.nodes):
            lo = pkg.face_base[ni]
            hi = pkg.face_base[ni + 1] if ni + 1 < len(pkg.face_base) else lo + pkg.face_counts[ni]
            if h is not None:
                h.stress()
                h.stress_amount((hi - lo) / 256.0)
            for lf in range(hi - lo):
                did = face_value(pkg, ni, lf, "debug_id", self._cache)
                idx.setdefault(did, (ni, lf))
        self._index = idx

    def locate(self, did):
        if self._index is None:
            self._build()
        return self._index.get(did)

    def info(self, did):
        """Сведения о грани по debug_id: имя, поверхность, теги, цвет и его название."""
        loc = self.locate(did)
        if loc is None:
            return None
        ni, lf = loc
        salts = getattr(self.pkg, "color_salts", None)
        out = face_info(self.pkg.nodes[ni].faces, lf, self.pkg.node_names[ni],     # одно определение с дельтой
                        salts[ni] if salts else 0)
        out["short"] = self.short_name(did)
        return out


def build_manifest(fb, ctx, reports=(), h=None, source="face.debug_id"):
    """Манифест кадра: всё, что видно в элементе-идентичности `source` (доминирующий id пикселя), с
    числом пикселей и отчётом подписей: грани (`face.debug_id` → сведения о грани с коротким
    именем) или материалы (`material` → `material_info`). `reports` — отчёты подписей {id: …}."""
    if source + "#id" not in fb.planes or ctx is None:
        return None
    info_of = (ctx.material_info if source == "material"
               else ctx.node_info if source == "face.node_id" else ctx.info)   # уровни разметки (ТЗ_MVP М3)
    ids = fb.planes[source + "#id"]; ws = fb.planes[source + "#w"]
    n = fb.width * fb.height
    if h is not None:
        h.stress()
        h.stress_amount(n / 1024.0)
    pixels = {}
    for i in range(n):
        b = i * TOPN
        if ws[b] > 0.0:
            did = ids[b]
            pixels[did] = pixels.get(did, 0) + 1
    out = {}
    for did in sorted(pixels, key=lambda k: (-pixels[k], k)):
        info = info_of(did) or {"name": None}
        info = dict(info)
        info["pixels"] = pixels[did]
        lab = None
        for rep in reports:
            if did in rep:
                lab = rep[did]
        info["label"] = lab if lab is not None else {"status": "none"}
        out[did] = info
    return out


class RenderResult(dict):
    """Результат `Renderer.render(elements=…)`: {имя: ElementBuffer} + `manifest` (если в кадре
    есть идентичность граней) и `materials` (если есть элемент `material`) — картинка и её
    текстовое описание из одного источника. `passes` — число проходов прогрессивного кадра
    (АРХ_РЕНДЕРЕРЫ §4.1; у обычного — None). `render_engine` — путь построения отдельного кадра:
    имя рендерера, включая `projection` при переходе на сканлайн и `native_software` для программного GPU-драйвера."""
    __slots__ = ("manifest", "materials", "passes", "ascii", "post", "render_engine")

    def __init__(self, *a, **kw):
        dict.__init__(self, *a, **kw)
        self.manifest = None
        self.materials = None
        self.passes = None
        self.render_engine = None
        self.ascii = None                              # текст звена `Ascii` графа (АРХ_ПОСТПРОЦЕСС §3.2)
        self.post = []                                 # отчёты звеньев графа по порядку (АРХ_ПОСТПРОЦЕСС §2.6)


def format_manifest(manifest):
    """Манифест кадра → текст для агента: строка на грань (материал) в порядке коротких имён —
    «имя: имя грани — цвет (пикселей), подпись или причина отказа, id»."""
    if not manifest:
        return ""
    rows = []
    for did, v in manifest.items():
        lab = v.get("label") or {}
        sh = v.get("short")
        num = number_of(sh) if sh else None
        if lab.get("status") == "placed":
            where = "labeled"
        elif lab.get("status") == "skipped":
            where = "not labeled: %s" % lab.get("reason")
        else:
            where = "no label"
        rows.append((num if num is not None else 1 << 30,
                     "%s: %s — %s, %d px, %s, id %d"
                     % (sh if sh else "—", v.get("name"), v.get("color_name"),
                        v.get("pixels", 0), where, did)))
    return "\n".join(r for _k, r in sorted(rows))
