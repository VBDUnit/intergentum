# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.modes — режимы рендера (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §13).

Режим — ДАННЫЕ, а не код в рендерере: подмены слоя назначения, элементы, цепочка
постпроцессоров, генераторы оверлеев, параметры прохода (`mesh_pass`, `shadows` — разметка, нормали,
глубина, каркас и проверка развёртки идут без теней: АРХ_СВЕТ_КАМЕРЫ §3; `glass` — у разметок и
пресетов-данных стекло — граница, `render.cutout.glass_mode`; `lighting` — разметка затеняется
стандартным светом, не лампами сцены, `render.shading.check_lighting`) и главный выход. Рендерер
только сливает их с явными аргументами вызова (`RenderMode.apply`). Пресеты — фабрики (каждый
вызов — свои экземпляры звеньев).
"""
import types as _types

from ..core.errors import MalformedError, UnsupportedError
from ..core.limits import armed
from ..materials.mapping import UVMap
from ..materials.material import StandardMaterial
from ..materials.texture import Checker
from .assign import KEEP_VISIBILITY, Rule, Select
from .background import MARKUP_BACKGROUND
from .elements import element
from .overlay import Edges, VertexNormals, VertexPoints, Wire
from .post import Composite, DepthToGray, Display, NormalsToColor, ToColor
from ..core.names import LABEL_FONT
from .labels import LABEL_KEGL, Colorize, Labels, MaterialColor, Outline, Over, Shade
from .post_denoise import Denoise, Fireflies
from .post_light import SSAO


class RenderMode:
    """
    Композиция (АРХ §13.1): `overrides` — правила слоя назначения, `elements` — элементы,
    `post` — цепочка, `overlays` — генераторы, `outputs` — что режим отдаёт (по умолчанию —
    главный выход), `main` — главный выход (для сахара `render_*`, отдающего кадр), `params` —
    параметры прохода (`mesh_pass`, …).
    """
    __slots__ = ("name", "overrides", "elements", "post", "overlays", "outputs", "main", "params")

    def __init__(self, name, overrides=(), elements=(), post=(), overlays=(), outputs=None,
                 main="color", **params):
        self.name = name
        self.overrides = tuple(overrides); self.elements = tuple(elements)
        self.post = tuple(post); self.overlays = tuple(overlays)
        self.main = main
        self.outputs = tuple(outputs) if outputs is not None else (main,)
        self.params = dict(params)

    def apply(self, kw, frame=False):
        """Слить режим с явными аргументами вызова: списки — сначала режима, потом вызова;
        параметры прохода — явный аргумент вызова выигрывает. `frame=True` — вызывающему нужен
        кадр (`render_*`): главный выход, если он не `color`, уходит в `color` (`ToColor`)."""
        out = dict(kw)
        out["overrides"] = list(self.overrides) + list(kw.get("overrides") or ())
        post = list(self.post) + list(kw.get("post") or ())
        if frame and self.main != "color":
            post.append(ToColor(self.main))
        out["post"] = post
        out["overlays"] = list(self.overlays) + list(kw.get("overlays") or ())
        for k, v in self.params.items():
            out.setdefault(k, v)
        return out

    def __repr__(self):
        return "RenderMode(%r)" % self.name


@armed(size_of=lambda names=(), **k: len(names), bytes_per=256)
def render_elements(names=("beauty", "diffuse.direct", "specular.direct", "normal", "depth")):
    """Элементы по списку (АРХ §13.2): сценовые — через `Display` (выход `<имя>.display`),
    данные (нормали, глубина, id) — как есть."""
    names = tuple(names)
    post = []
    outs = []
    for n in names:
        if element(n).referred == "scene":
            post.append(Display(n))
            outs.append(n + ".display")
        else:
            outs.append(n)
    return RenderMode("render_elements", elements=names, post=post, outputs=outs, main=outs[0])


#: уровни разметки граней (ТЗ_MVP М3): id-элемент, цвет-элемент, текст подписи
_LEVELS = {"surface": ("face.surface_id", "face.surface_color"),
           "polygon": ("face.debug_id", "face.debug_color"),
           "node": ("face.node_id", "face.node_color")}


def face_markup(text="index", kegl=LABEL_KEGL, font=LABEL_FONT, level="surface", ao_radius=None,
                ao_radius_px=8, ao_samples=16, ao_strength=0.5):
    """Разметка граней для агента (АРХ §14.3, §14.5): палитра поверх затенения, обводка граней,
    подписи внутри видимых пикселей (кегли — высота прописной, px; АРХ §24; `font` — (семейство,
    вариант) библиотеки шрифтов сцены, по умолчанию встроенный Noto Sans — АРХ_ШРИФТЫ §4); манифест — у результата. Фон по умолчанию — нейтральный серый
    (`MARKUP_BACKGROUND`, АРХ §22.6), у прочих режимов — прозрачный.

    `level` (ТЗ_MVP М3): `surface` (по умолчанию) — поверхности (грань CAD / группа сглаживания /
    угол, `Scene.surfaces`), подпись — имя грани-основателя; `polygon` — каждый полигон; `node` —
    деталь целиком, подпись — имя узла. `ao_radius` включает существующий SSAO (мировой радиус);
    `ao_radius_px` и `ao_samples` ограничивают соседство/работу. Мягкое затемнение палитры
    `ao_strength` (0…1) — до обводки и подписей; id, имена и фон не изменяются. По умолчанию AO нет."""
    if level not in _LEVELS:
        raise MalformedError("face_markup.level: %s" % "|".join(_LEVELS))
    ids, cols = _LEVELS[level]
    if level == "node":
        text = "node"
    shade = Shade(ao="ssao" if ao_radius is not None else None, ao_strength=ao_strength)
    ao = (SSAO(radius=ao_radius, radius_px=ao_radius_px, samples=ao_samples),) if ao_radius is not None else ()
    return RenderMode(
        "face_markup", elements=("face", ids, cols, "coverage"),
        post=(Colorize(cols),) + ao + (shade, Outline(ids if level != "polygon" else "face"),
              Composite("markup", "outline", (0.0, 0.0, 0.0)),
              Labels(source=ids, colors=cols, text=text, kegl=kegl, font=font), Over("markup", "labels")),
        main="markup", outputs=("markup", "labels", "outline", ids),
        background=MARKUP_BACKGROUND,          # серый по умолчанию; явный background= выигрывает
        shadows=False,                         # разметка — данные, тени её не красят (АРХ_СВЕТ_КАМЕРЫ §3)
        glass="boundary",                      # …и стекло в ней — граница: id первого попадания, без крупы
        lighting="default")                    # …и свет — стандартный: подсветка формы, не лампы сцены


def material_markup(kegl=LABEL_KEGL, font=LABEL_FONT):
    """Разметка МАТЕРИАЛОВ для агента (АРХ §23.6): палитра по материалам (элемент `material`, цвет —
    по имени материала), обводка смены материала, подписи — короткие имена материалов из реестра
    сцены; манифест материалов — `RenderResult.materials`. Та же машина, что `face_markup`."""
    return RenderMode(
        "material_markup", elements=("material", "coverage"),
        post=(MaterialColor(), Colorize("material.color"), Shade(), Outline("material"),
              Composite("markup", "outline", (0.0, 0.0, 0.0)),
              Labels(source="material", colors="material.color", text="material", kegl=kegl, font=font),
              Over("markup", "labels")),
        main="markup", outputs=("markup", "labels", "outline", "material"),
        background=MARKUP_BACKGROUND, shadows=False, glass="boundary", lighting="default")


def _uv_check_material():
    return StandardMaterial("uv_check", base_color=Checker((0.08, 0.08, 0.08), (0.92, 0.92, 0.92), scale=8.0,
                                                           mapping=UVMap()), roughness=0.8)


def _clay_material():
    return StandardMaterial("clay", base_color=(0.72, 0.72, 0.72, 1.0), roughness=0.6)


#: пресеты АРХ §13.2 — неизменяемый реестр фабрик (у источника: гейт `test_modes` берёт его)
PRESETS = _types.MappingProxyType({
    "shaded": lambda: RenderMode("shaded"),
    "render_elements": render_elements,
    "clay": lambda: RenderMode("clay", overrides=(Rule(Select.all(), _clay_material(),
                                                       keep=KEEP_VISIBILITY),)),
    "normals": lambda: RenderMode("normals", elements=("normal",), post=(NormalsToColor(),),
                                  main="normal.color", shadows=False, glass="boundary"),
    "depth": lambda: RenderMode("depth", post=(DepthToGray(),), main="depth.gray", shadows=False,
                                glass="boundary"),
    "wire": lambda: RenderMode("wire", overlays=(Wire(),), mesh_pass="off", shadows=False),
    # скрытые линии — рёбра формы (складки, силуэт, края), а не диагонали триангуляции
    "hidden_line": lambda: RenderMode("hidden_line", overlays=(Edges("feature"),), mesh_pass="depth",
                                      shadows=False),
    "vertices": lambda: RenderMode("vertices", overlays=(VertexPoints(),)),
    "vertex_normals": lambda: RenderMode("vertex_normals", overlays=(VertexNormals(),)),
    "face_markup": face_markup,
    "material_markup": material_markup,
    # проверка развёртки (АРХ §23.6): шахматка по UV вместо материала — через слой назначения
    "uv_check": lambda: RenderMode("uv_check", overrides=(Rule(Select.all(), _uv_check_material(),
                                                              keep=KEEP_VISIBILITY),), shadows=False),
    # постпроцесс (АРХ_ПОСТПРОЦЕСС §8): карта открытости полусферы и кадр после шумодава
    "ao": lambda: RenderMode("ao", elements=("ao",), main="ao", shadows=False),
    "denoise": lambda: RenderMode("denoise", post=(Fireflies(), Denoise())),
})


def preset_names():
    return tuple(PRESETS)


def mode(m):
    """Имя пресета или готовый RenderMode → RenderMode."""
    if isinstance(m, RenderMode):
        return m
    if not isinstance(m, str):
        raise MalformedError("mode: a preset name or a RenderMode")
    f = PRESETS.get(m)
    if f is None:
        raise UnsupportedError("mode %r is unknown (presets: %s)" % (m, ", ".join(PRESETS)))
    return f()
