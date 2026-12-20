# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка сцены словами Blender — одна правда для тулов модуля и маски `bpy` фасада.

Функции над `micro3d.Scene` в осях масок: без TyphonHeavy, без файлов, без состояния вне сцены.
Маска `bpy` фасада зовёт их же, поэтому куб тула `create_object("CUBE")` и куб скрипта
`bpy.ops.mesh.primitive_cube_add()` — один и тот же узел (генератор, поза, имя).

Что здесь (имена и умолчания — Blender 4.x):

    create_object(scene, type, …)          CUBE, PLANE, GRID, UV_SPHERE, ICO_SPHERE, CYLINDER,
                                           CONE, TORUS, CIRCLE, свои генераторы (PYRAMID, TUBE,
                                           CISTERN, SPINDLE, TORUS_KNOT, HEDRA, TEAPOT, LOGO),
                                           TEXT, EMPTY, LIGHT (ватты Blender), CAMERA
    object_info / set_pose / set_params    чтение и правка теми же именами, что при создании
    set_light / set_camera / set_shadows
    set_parent / look_at / delete          родитель (локальная или мировая поза), «смотреть на»
    duplicate / join / separate / group    копия с потомками, объединение и обратно, группа
    add_modifier / modifiers / set_modifier / enable_modifier / remove_modifier /
    apply_modifiers                        BEVEL, SIMPLE_DEFORM, SMOOTH_BY_ANGLE (EDGE_SPLIT)
    principled_material / glass_material / emission_material / shadow_catcher_material /
    assign_materials / material_settings   материал «как Principled BSDF»
    set_world / clear_world / world_settings
    единицы: watts_to_lib, lens_to_fov, fov_to_lens, ortho_scale_to_height …
    refusal_text(error)                    отказ либы → слова агенту (те же, что у скрипта)

**Мир и лайтбокс** (решение владельца 12.11). Мир не задан (`clear_world`, сцена без
`environment`) — светит студийный лайтбокс либы: окружение «на случай, когда другого света
нет». Это сознательное отличие от Blender, где мир по умолчанию тёмно-серый. Задан мир
(`set_world`) — светит он, лайтбокса нет. Свои лампы лайтбокс не выключают.

**Отказы** — исключения либы: `MaskMalformed` (`MalformedError`: значение не то) и
`MaskUnsupported` (`UnsupportedError`: такого здесь нет), текст по-английски и с рецептом,
готов для агента (`refusal_text` отдаёт его как есть).

**Отчёт действия** — `Scene.track`: оборачивает вызов тот, кто зовёт (модуль, фасад).

**Оси.** Каждая функция со сценой работает в таблице осей этой сцены (`axes.using(scene)`).
"""

import math
from contextlib import ExitStack

from . import axes as _axes
from . import files as _files
from . import pose as _pose
from . import report as _report
from . import scene as _scene
from ._lib import micro3d as _m


# ═════════════════════════ отказы ═════════════════════════

class MaskMalformed(_m.MalformedError):
    """Значение не то (тип, диапазон, имя). Текст — для агента."""
    for_agent = True


class MaskUnsupported(_m.UnsupportedError):
    """Такого здесь нет. Текст — для агента, с рецептом."""
    for_agent = True


def _не_то(текст):
    raise MaskMalformed(текст)


def _нет(текст, code=None):
    raise MaskUnsupported(текст, code=code)


def _число(v, что):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        _не_то("%s must be a number" % что)
    x = float(v)
    if x != x or x in (float("inf"), float("-inf")):
        _не_то("%s must be a finite number" % что)
    return x


def _целое(v, что):
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, bool) or not isinstance(v, int):
        _не_то("%s must be a whole number" % что)
    return v


def _флаг(v, что):
    if not isinstance(v, bool):
        _не_то("%s must be True or False" % что)
    return v


def _строка(v, что):
    if not isinstance(v, str):
        _не_то("%s must be text" % что)
    return v


def _вектор(v, что, n=3):
    if hasattr(v, "_кортеж"):
        v = v._кортеж()
    elif hasattr(v, "x") and hasattr(v, "y") and hasattr(v, "z") and n == 3:
        v = (v.x, v.y, v.z)
    if not isinstance(v, (list, tuple)) or len(v) != n:
        _не_то("%s must be %d numbers" % (что, n))
    return tuple(_число(x, что) for x in v)


def _масштаб(v, что="scale"):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        x = _число(v, что)
        return (x, x, x)
    return _вектор(v, что)


def _цвет(v, что="color", альфа=False):
    """Цвет: 3 или 4 числа (линейные, как в Blender)."""
    if hasattr(v, "_кортеж"):
        v = v._кортеж()
    if not isinstance(v, (list, tuple)) or len(v) not in (3, 4):
        _не_то("%s is 3 or 4 numbers (linear RGB[A]), such as (0.8, 0.1, 0.1)" % что)
    c = tuple(_число(x, что) for x in v)
    return c if альфа else c[:3]


def _ключи(kw, допустимые, что):
    лишние = sorted(set(kw) - set(допустимые))
    if лишние:
        _не_то("%s has no setting %s; settings: %s" % (
            что, ", ".join(repr(k) for k in лишние), ", ".join(sorted(допустимые))))


# ═════════════════════════ единицы ═════════════════════════
#
# micro3d — физические единицы: точка и прожектор — кандела, солнце — люкс, площадь — нит;
# белый Ламберт даёт E/π. Blender пишет ватты, и его белый под точкой P Вт на расстоянии d даёт
# P/(4π d²)/π, значит: сила точки = P/4π кд, солнце S Вт/м² = S лк, площадь — P/(π·A) нит.

WATT_TO_CANDELA = 1.0 / (4.0 * math.pi)


def watts_to_candela(watts):
    """Точка и прожектор Blender (ватты) → сила micro3d (кандела)."""
    return float(watts) * WATT_TO_CANDELA


def candela_to_watts(cd):
    return float(cd) / WATT_TO_CANDELA


def area_watts_to_nits(watts, area):
    """Площадь источника в м²."""
    if not area > 0:
        _не_то("area light size must be positive")
    return float(watts) / (math.pi * area)


def area_nits_to_watts(nits, area):
    return float(nits) * math.pi * float(area)


def lens_to_fov(lens, sensor=36.0):
    """Фокусное расстояние (мм) и ширина сенсора (мм) → угол зрения по этой стороне (рад)."""
    return 2.0 * math.atan(float(sensor) / (2.0 * float(lens)))


def fov_to_lens(fov, sensor=36.0):
    return float(sensor) / (2.0 * math.tan(float(fov) / 2.0))


def fov_x_to_y(fov_x, aspect):
    """Угол по ширине → по высоте при соотношении сторон кадра aspect = ширина / высота."""
    return 2.0 * math.atan(math.tan(float(fov_x) / 2.0) / float(aspect))


def fov_y_to_x(fov_y, aspect):
    return 2.0 * math.atan(math.tan(float(fov_y) / 2.0) * float(aspect))


def ortho_scale_to_height(ortho_scale, aspect):
    """`ortho_scale` Blender — большая сторона кадра; micro3d хочет высоту."""
    return float(ortho_scale) / float(aspect) if aspect >= 1.0 else float(ortho_scale)


def height_to_ortho_scale(height, aspect):
    return float(height) * float(aspect) if aspect >= 1.0 else float(height)


# ═════════════════════════ данные лампы ═════════════════════════

LIGHT_TYPES = ("POINT", "SUN", "SPOT", "AREA")
LIGHT_NAMES = {"POINT": "Point", "SUN": "Sun", "SPOT": "Spot", "AREA": "Area"}
AREA_SHAPES = ("SQUARE", "RECTANGLE", "DISK", "ELLIPSE")


class LightData:
    """Настройки лампы Blender (`bpy.types.Light`) и перевод в лампу micro3d.

    Поля: type, energy (ватты; у солнца — Вт/м²), color, use_shadow, shadow_soft_size,
    spot_size (полный угол конуса, рад), spot_blend, size, size_y, shape (у площадной),
    angle (угловой диаметр солнца, рад). Умолчания — Blender 4.x."""

    FIELDS = ("type", "energy", "color", "use_shadow", "shadow_soft_size", "spot_size",
              "spot_blend", "size", "size_y", "shape", "angle")

    def __init__(self, type="POINT", **settings):
        t = _строка(type, "light type").upper()
        if t not in LIGHT_TYPES:
            _не_то("light type is one of %s" % ", ".join(repr(x) for x in LIGHT_TYPES))
        self.type = t
        self.energy = 1000.0 if t in ("POINT", "SPOT") else (1.0 if t == "SUN" else 50.0)
        self.color = (1.0, 1.0, 1.0)
        self.use_shadow = True
        self.shadow_soft_size = 0.25
        self.spot_size = math.radians(45.0)
        self.spot_blend = 0.15
        self.size = 1.0
        self.size_y = 1.0
        self.shape = "SQUARE"
        self.angle = math.radians(0.526)
        self.set(**settings)

    def set(self, **kw):
        """Изменить поля (имена Blender). Проверяет значения."""
        _ключи(kw, self.FIELDS, "a light")
        for k, v in kw.items():
            if k == "type":
                t = _строка(v, "type").upper()
                if t not in LIGHT_TYPES:
                    _не_то("light type is one of %s" % ", ".join(repr(x) for x in LIGHT_TYPES))
                v = t
            elif k == "color":
                v = _цвет(v)
            elif k == "use_shadow":
                v = _флаг(v, k)
            elif k == "shape":
                v = _строка(v, k).upper()
                if v not in AREA_SHAPES:
                    _не_то("shape is one of %s" % ", ".join(repr(x) for x in AREA_SHAPES))
            else:
                v = _число(v, k)
                if k in ("energy", "shadow_soft_size", "size", "size_y", "angle") and v < 0:
                    _не_то("%s must not be negative" % k)
                if k == "spot_size" and not 0 < v <= math.pi:
                    _не_то("spot_size is the full cone angle in radians, from 0 to π "
                           "(math.radians(45))")
            setattr(self, k, v)
        return self

    def as_dict(self):
        return {k: getattr(self, k) for k in self.FIELDS}

    def to_lib(self, unit=1.0):
        """Лампа micro3d."""
        цвет = tuple(self.color[:3])
        тени = bool(self.use_shadow)
        if self.type == "POINT":
            return _m.PointLight(intensity=watts_to_candela(self.energy), color=цвет,
                                 shadows=тени)
        if self.type == "SPOT":
            внешний = self.spot_size / 2.0
            внутренний = внешний * (1.0 - max(0.0, min(1.0, self.spot_blend)))
            return _m.SpotLight(intensity=watts_to_candela(self.energy), color=цвет,
                                cone_inner=max(1e-4, внутренний), cone_outer=max(2e-4, внешний),
                                shadows=тени)
        if self.type == "SUN":
            return _m.DirectionalLight(intensity=self.energy, color=цвет,
                                       angular_diameter=self.angle, shadows=тени)
        # Размеры источника заданы в единицах сцены, а формула мощности требует площадь в м².
        if self.shape in ("DISK", "ELLIPSE"):
            r = self.size / 2.0
            return _m.AreaLight(shape="disk", radius=r,
                                intensity=area_watts_to_nits(self.energy, math.pi * (r * unit) ** 2),
                                color=цвет, shadows=тени)
        w = self.size
        h = self.size_y if self.shape == "RECTANGLE" else self.size
        return _m.AreaLight(shape="rect", width=w, height=h,
                            intensity=area_watts_to_nits(self.energy, (w * unit) * (h * unit)),
                            color=цвет, shadows=тени)

    @classmethod
    def from_lib(cls, light, unit=1.0):
        """Настройки Blender по лампе micro3d (обратный перевод; `shadow_soft_size` либа не
        хранит — остаётся умолчанием)."""
        цвет = tuple(float(c) for c in light.color)[:3]
        тени = bool(getattr(light, "shadows", True))
        if isinstance(light, _m.SpotLight):
            внешний = float(light.cone_outer)
            д = cls("SPOT", color=цвет, use_shadow=тени)
            д.energy = candela_to_watts(light.intensity)
            д.spot_size = 2.0 * внешний
            д.spot_blend = max(0.0, min(1.0, 1.0 - float(light.cone_inner) / внешний))
            return д
        if isinstance(light, _m.PointLight):
            д = cls("POINT", color=цвет, use_shadow=тени)
            д.energy = candela_to_watts(light.intensity)
            return д
        if isinstance(light, _m.DirectionalLight):
            д = cls("SUN", color=цвет, use_shadow=тени)
            д.energy = float(light.intensity)
            д.angle = float(getattr(light, "angular_diameter", 0.0) or 0.0)
            return д
        if isinstance(light, _m.AreaLight):
            д = cls("AREA", color=цвет, use_shadow=тени)
            if light.shape == "disk":
                r = float(light.radius)
                д.shape = "DISK"
                д.size = 2.0 * r
            else:
                w, h = float(light.width), float(light.height)
                д.size, д.size_y = w, h
                д.shape = "SQUARE" if abs(w - h) < 1e-12 else "RECTANGLE"
            # Фиксированная яркость старых M3D переводится в эквивалентную мощность для масштаба сцены.
            д.energy = area_nits_to_watts(light.luminance(unit), light.local_area() * unit * unit)
            return д
        _нет("this light kind has no Blender equivalent")

    def __repr__(self):
        return "LightData(%s)" % ", ".join("%s=%r" % kv for kv in self.as_dict().items())


# ═════════════════════════ данные камеры ═════════════════════════

CAMERA_TYPES = ("PERSP", "ORTHO", "PANO")
PANORAMA_TYPES = ("EQUIRECTANGULAR", "FISHEYE_EQUIDISTANT", "FISHEYE_EQUISOLID")
SENSOR_FITS = ("AUTO", "HORIZONTAL", "VERTICAL")
DEFAULT_ASPECT = 16.0 / 9.0          # кадр Blender по умолчанию 1920×1080


class CameraData:
    """Настройки камеры Blender (`bpy.types.Camera`) и перевод в камеру micro3d.

    Поля: type ('PERSP', 'ORTHO', 'PANO'), lens (мм), sensor_width, sensor_height,
    sensor_fit, shift_x, shift_y, clip_start, clip_end, ortho_scale, panorama_type,
    fisheye_fov, use_dof, focus_distance, aperture_fstop. Угол камеры зависит от кадра:
    `to_lib(aspect)` — aspect = ширина / высота кадра (по умолчанию 16:9, как у Blender)."""

    FIELDS = ("type", "lens", "sensor_width", "sensor_height", "sensor_fit", "shift_x",
              "shift_y", "clip_start", "clip_end", "ortho_scale", "panorama_type",
              "fisheye_fov", "use_dof", "focus_distance", "aperture_fstop")

    def __init__(self, type="PERSP", **settings):
        self.type = "PERSP"
        self.lens = 50.0
        self.sensor_width = 36.0
        self.sensor_height = 24.0
        self.sensor_fit = "AUTO"
        self.shift_x = 0.0
        self.shift_y = 0.0
        self.clip_start = 0.1
        self.clip_end = 1000.0
        self.ortho_scale = 6.0
        self.panorama_type = "EQUIRECTANGULAR"
        self.fisheye_fov = math.pi
        self.use_dof = False
        self.focus_distance = 10.0
        self.aperture_fstop = 2.8
        self.set(type=type, **settings)

    def set(self, **kw):
        _ключи(kw, self.FIELDS + ("angle",), "a camera")
        for k, v in kw.items():
            if k == "type":
                v = _строка(v, k).upper()
                if v not in CAMERA_TYPES:
                    _не_то("camera type is one of %s" % ", ".join(repr(x) for x in CAMERA_TYPES))
            elif k == "panorama_type":
                v = _строка(v, k).upper()
                if v not in PANORAMA_TYPES:
                    _не_то("panorama_type is one of %s" % ", ".join(
                        repr(x) for x in PANORAMA_TYPES))
            elif k == "sensor_fit":
                v = _строка(v, k).upper()
                if v not in SENSOR_FITS:
                    _не_то("sensor_fit is one of %s" % ", ".join(repr(x) for x in SENSOR_FITS))
            elif k == "use_dof":
                v = _флаг(v, k)
            elif k == "angle":                       # угол линзы Blender (по сенсору) → lens
                a = _число(v, k)
                if not 0 < a < math.pi:
                    _не_то("angle is the lens angle in radians, between 0 and π")
                self.lens = fov_to_lens(a, self.sensor_width)
                continue
            else:
                v = _число(v, k)
                if k in ("lens", "sensor_width", "sensor_height", "ortho_scale", "clip_start",
                         "clip_end", "fisheye_fov", "aperture_fstop") and v <= 0:
                    _не_то("%s must be positive" % k)
            setattr(self, k, v)
        return self

    @property
    def angle(self):
        return lens_to_fov(self.lens, self.sensor_width)

    def as_dict(self):
        return {k: getattr(self, k) for k in self.FIELDS}

    def to_lib(self, aspect=DEFAULT_ASPECT):
        """Камера micro3d по настройкам и кадру (fit AUTO — по большей стороне кадра)."""
        аспект = float(aspect)
        near, far = max(1e-4, self.clip_start), max(self.clip_start * 2, self.clip_end)
        if self.type == "ORTHO":
            return _m.OrthographicCamera(height=ortho_scale_to_height(self.ortho_scale, аспект),
                                         near=near, far=far)
        if self.type == "PANO":
            if self.panorama_type.startswith("FISHEYE"):
                отобр = "equisolid" if "EQUISOLID" in self.panorama_type else "equidistant"
                return _m.FisheyeCamera(fov=self.fisheye_fov, mapping=отобр, near=near, far=far)
            return _m.PanoramaCamera(near=near, far=far)
        по_ширине = self.sensor_fit == "HORIZONTAL" or (self.sensor_fit == "AUTO" and
                                                         аспект >= 1.0)
        сенсор = self.sensor_width if (по_ширине or self.sensor_fit == "AUTO") else \
            self.sensor_height
        fov = lens_to_fov(self.lens, сенсор)
        fov_y = fov_x_to_y(fov, аспект) if по_ширине else fov
        дофы = dict(dof=bool(self.use_dof),
                    focus_distance=self.focus_distance if self.use_dof else None,
                    f_number=self.aperture_fstop if self.use_dof else None)
        return _m.PerspectiveCamera(fov_y=min(fov_y, math.pi * 0.999), shift_x=self.shift_x,
                                    shift_y=self.shift_y, near=near, far=far, **дофы)

    @classmethod
    def from_lib(cls, camera, aspect=DEFAULT_ASPECT):
        """Настройки Blender по камере micro3d (обратный перевод при кадре aspect)."""
        аспект = float(aspect)
        кв = dict(clip_start=float(camera.near), clip_end=float(camera.far))
        if isinstance(camera, _m.OrthographicCamera):
            return cls("ORTHO", ortho_scale=height_to_ortho_scale(camera.height, аспект), **кв)
        if isinstance(camera, _m.FisheyeCamera):
            return cls("PANO", panorama_type="FISHEYE_EQUISOLID" if camera.mapping ==
                       "equisolid" else "FISHEYE_EQUIDISTANT", fisheye_fov=float(camera.fov), **кв)
        if isinstance(camera, _m.PanoramaCamera):
            return cls("PANO", **кв)
        fov_y = float(camera.fov_y)
        д = cls("PERSP", shift_x=float(camera.shift_x), shift_y=float(camera.shift_y),
                use_dof=bool(camera.dof), **кв)
        if аспект >= 1.0:
            д.lens = fov_to_lens(fov_y_to_x(fov_y, аспект), д.sensor_width)
        else:
            д.lens = fov_to_lens(fov_y, д.sensor_width)
        if camera.dof:
            if camera.focus_distance is not None:
                д.focus_distance = float(camera.focus_distance)
            if camera.f_number is not None:
                д.aperture_fstop = float(camera.f_number)
        return д

    def __repr__(self):
        return "CameraData(%s)" % ", ".join("%s=%r" % kv for kv in self.as_dict().items())


# ═════════════════════════ типы объектов ═════════════════════════
#
# Тип Blender → (имя объекта по умолчанию, параметры с умолчаниями Blender). Свои генераторы
# (их у Blender нет) — с именами параметров micro3d.

PRIMITIVES = {
    "CUBE": ("Cube", {"size": 2.0}),
    "PLANE": ("Plane", {"size": 2.0}),
    "GRID": ("Grid", {"x_subdivisions": 10, "y_subdivisions": 10, "size": 2.0}),
    "UV_SPHERE": ("Sphere", {"segments": 32, "ring_count": 16, "radius": 1.0}),
    # ⚠ геодезической сферы у micro3d нет: subdivisions 1 — икосаэдр (Hedra), больше — UV-сфера
    # той же плотности; такой объект потом читается как UV_SPHERE.
    "ICO_SPHERE": ("Icosphere", {"subdivisions": 2, "radius": 1.0}),
    "CYLINDER": ("Cylinder", {"vertices": 32, "radius": 1.0, "depth": 2.0}),
    "CONE": ("Cone", {"vertices": 32, "radius1": 1.0, "radius2": 0.0, "depth": 2.0}),
    "TORUS": ("Torus", {"major_segments": 48, "minor_segments": 12, "major_radius": 1.0,
                        "minor_radius": 0.25}),
    "CIRCLE": ("Circle", {"vertices": 32, "radius": 1.0, "fill_type": "NOTHING"}),
    "PYRAMID": ("Pyramid", {"width": 2.0, "depth": 2.0, "height": 2.0, "top_scale": 0.0}),
    "TUBE": ("Tube", {"radius1": 1.0, "radius2": 0.6, "height": 2.0, "segments": 32}),
    "CISTERN": ("Cistern", {"radius": 1.0, "height": 2.0, "cap_height": 0.5, "segments": 32}),
    "SPINDLE": ("Spindle", {"radius": 1.0, "height": 2.0, "cap_height": 0.7, "segments": 32}),
    "TORUS_KNOT": ("TorusKnot", {"radius": 1.0, "tube_radius": 0.15, "p": 2, "q": 3,
                                 "segments": 120, "sides": 12}),
    "HEDRA": ("Hedra", {"kind": "dodeca", "radius": 1.0}),
    "TEAPOT": ("Teapot", {"radius": 1.0, "segments": 8}),
    "LOGO": ("Logo", {"size": 1.0}),
    "TEXT": ("Text", {"body": "Text", "size": 1.0, "extrude": 0.0}),
}
OBJECT_TYPES = tuple(PRIMITIVES) + ("EMPTY", "LIGHT", "CAMERA")
_РЕЦЕПТЫ_ТИПОВ = {
    "MONKEY": "the monkey head is not available here; for a test object use UV_SPHERE or "
              "TEAPOT",
    "SUZANNE": "the monkey head is not available here; for a test object use UV_SPHERE or "
               "TEAPOT",
    "CURVE": "curves are made in scripts (bpy curve data or m3d); for a tube use CYLINDER or "
             "TORUS",
    "METABALL": "metaballs are not available here; use UV_SPHERE",
}
_КЛАССЫ = {"Pyramid": "PYRAMID", "Tube": "TUBE", "Cistern": "CISTERN", "Spindle": "SPINDLE",
           "TorusKnot": "TORUS_KNOT", "Teapot": "TEAPOT", "Logo": "LOGO",
           "Cylinder": "CYLINDER", "Cone": "CONE", "Torus": "TORUS", "Text": "TEXT"}


def _параметры(тип, params):
    """Параметры типа с умолчаниями Blender и проверкой имён и значений."""
    имя, умолчания = PRIMITIVES[тип]
    _ключи(params, умолчания, "%s (type %r)" % (имя, тип))
    итог = dict(умолчания)
    for k, v in params.items():
        стар = умолчания[k]
        if isinstance(стар, bool):
            итог[k] = _флаг(v, k)
        elif isinstance(стар, int):
            итог[k] = _целое(v, k)
        elif isinstance(стар, float):
            итог[k] = _число(v, k)
        else:
            итог[k] = _строка(v, k)
    for k, v in итог.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in (
                "top_scale", "extrude", "radius2", "p", "q") and v <= 0:
            _не_то("%s must be positive" % k)
    return итог


def _начинка(scene, тип, п):
    """Генератор micro3d по типу Blender и проверенным параметрам."""
    if тип == "CUBE":
        return _m.Box(width=п["size"], height=п["size"], depth=п["size"])
    if тип == "PLANE":
        return _m.Plane(width=п["size"], depth=п["size"])
    if тип == "GRID":
        return _m.Plane(width=п["size"], depth=п["size"], width_segs=п["x_subdivisions"],
                        depth_segs=п["y_subdivisions"])
    if тип == "UV_SPHERE":
        return _m.Sphere(radius=п["radius"], rings=п["ring_count"], segments=п["segments"])
    if тип == "ICO_SPHERE":
        k = п["subdivisions"]
        return _m.Hedra(kind="icosa", radius=п["radius"]) if k <= 1 else \
            _m.Sphere(radius=п["radius"], rings=8 * k, segments=16 * k)
    if тип == "CYLINDER":
        return _m.Cylinder(radius=п["radius"], height=п["depth"], segments=п["vertices"])
    if тип == "CONE":
        return _m.Cone(radius1=п["radius1"], radius2=п["radius2"], height=п["depth"],
                       segments=п["vertices"])
    if тип == "TORUS":
        return _m.Torus(radius=п["major_radius"], tube_radius=п["minor_radius"],
                        segments=п["major_segments"], sides=п["minor_segments"])
    if тип == "TEXT":
        return _m.Text(text=п["body"], size=п["size"], height=max(1e-4, 2.0 * п["extrude"]),
                       family="sans", fonts=scene.fonts)
    класс = {"PYRAMID": _m.Pyramid, "TUBE": _m.Tube, "CISTERN": _m.Cistern,
             "SPINDLE": _m.Spindle, "TORUS_KNOT": _m.TorusKnot, "HEDRA": _m.Hedra,
             "TEAPOT": _m.Teapot, "LOGO": _m.Logo}[тип]
    return класс(**п)


def _генератор(node):
    p = node.payload
    if isinstance(p, _m.ModifiedObject):
        p = p.base
    return p if isinstance(p, _m.GeneratedObject) else None


def object_type(node):
    """Тип Blender узла: 'CUBE'…, 'TEXT', 'EMPTY', 'LIGHT', 'CAMERA', 'MESH' (меш, деталь CAD,
    объединение), 'CURVE' (линии, сплайны)."""
    p = node.payload
    if p is None or isinstance(p, _m.Empty):
        return "EMPTY"
    if isinstance(p, _m.Light):
        return "LIGHT"
    if isinstance(p, _m.Camera):
        return "CAMERA"
    г = _генератор(node)
    if г is None:
        if isinstance(p, (getattr(_m, "Spline", ()), getattr(_m, "Shape", ()),
                          getattr(_m, "Lines", ()))) or type(p).__name__ in ("Lines", "LineSet"):
            return "CURVE"
        return "MESH"
    имя = type(г).__name__
    if имя == "Box":
        return "CUBE"
    if имя == "Plane":
        return "GRID" if (г.width_segs > 1 or г.depth_segs > 1) else "PLANE"
    if имя == "Sphere":
        return "UV_SPHERE"
    if имя == "Hedra":
        return "ICO_SPHERE" if г.kind == "icosa" else "HEDRA"
    return _КЛАССЫ.get(имя, имя.upper())


def object_params(node):
    """Параметры объекта именами Blender (как при создании). Куб с разными сторонами —
    width/height/depth micro3d (height — по вертикали)."""
    тип = object_type(node)
    г = _генератор(node)
    if г is None:
        return {}
    if тип == "CUBE":
        if abs(г.width - г.height) < 1e-12 and abs(г.width - г.depth) < 1e-12:
            return {"size": г.width}
        return {"width": г.width, "height": г.height, "depth": г.depth}
    if тип == "PLANE":
        return {"size": г.width} if abs(г.width - г.depth) < 1e-12 else \
            {"width": г.width, "depth": г.depth}
    if тип == "GRID":
        return {"x_subdivisions": г.width_segs, "y_subdivisions": г.depth_segs, "size": г.width}
    if тип == "UV_SPHERE":
        return {"segments": г.segments, "ring_count": г.rings, "radius": г.radius}
    if тип == "ICO_SPHERE":
        return {"subdivisions": 1, "radius": г.radius}
    if тип == "CYLINDER":
        return {"vertices": г.segments, "radius": г.radius, "depth": г.height}
    if тип == "CONE":
        return {"vertices": г.segments, "radius1": г.radius1, "radius2": г.radius2,
                "depth": г.height}
    if тип == "TORUS":
        return {"major_segments": г.segments, "minor_segments": г.sides,
                "major_radius": г.radius, "minor_radius": г.tube_radius}
    if тип == "TEXT":
        return {"body": г.text, "size": г.size,
                "extrude": 0.0 if г.height <= 1e-4 + 1e-12 else г.height / 2.0}
    return {k: getattr(г, k) for k in getattr(г, "persist", ())
            if isinstance(getattr(г, k, None), (int, float, str)) and k != "fonts"}


# Имя Blender → (поле генератора, перевод)
_ПОЛЯ = {
    "CUBE": {"size": (("width", "height", "depth"), float)},
    "PLANE": {"size": (("width", "depth"), float)},
    "GRID": {"size": (("width", "depth"), float), "x_subdivisions": (("width_segs",), int),
             "y_subdivisions": (("depth_segs",), int)},
    "UV_SPHERE": {"segments": (("segments",), int), "ring_count": (("rings",), int),
                  "radius": (("radius",), float)},
    "ICO_SPHERE": {"radius": (("radius",), float)},
    "CYLINDER": {"vertices": (("segments",), int), "radius": (("radius",), float),
                 "depth": (("height",), float)},
    "CONE": {"vertices": (("segments",), int), "radius1": (("radius1",), float),
             "radius2": (("radius2",), float), "depth": (("height",), float)},
    "TORUS": {"major_segments": (("segments",), int), "minor_segments": (("sides",), int),
              "major_radius": (("radius",), float), "minor_radius": (("tube_radius",), float)},
    "TEXT": {"body": (("text",), str), "size": (("size",), float),
             "extrude": (("height",), "extrude")},
}


# ═════════════════════════ поза и матрицы ═════════════════════════

def _найти(scene, node):
    if node is None or not hasattr(node, "payload"):
        _не_то("expected an object of the scene")
    return node


def _mat_trs(t, q, s):
    """4×4 (строки) из переноса, поворота Quat и масштаба."""
    X = q.rotate(_m.Vec3(1, 0, 0))
    Y = q.rotate(_m.Vec3(0, 1, 0))
    Z = q.rotate(_m.Vec3(0, 0, 1))
    return [[X.x * s[0], Y.x * s[1], Z.x * s[2], t[0]],
            [X.y * s[0], Y.y * s[1], Z.y * s[2], t[1]],
            [X.z * s[0], Y.z * s[1], Z.z * s[2], t[2]],
            [0.0, 0.0, 0.0, 1.0]]


def _mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _mat_inv(m):
    """Обратная аффинная 4×4."""
    a, b, c = m[0][:3]
    d, e, f = m[1][:3]
    g, h, i = m[2][:3]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-300:
        _не_то("the object's scale is zero on some axis; it has no inverse")
    inv = [[(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
           [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
           [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det]]
    t = [m[0][3], m[1][3], m[2][3]]
    tt = [-sum(inv[r][k] * t[k] for k in range(3)) for r in range(3)]
    return [inv[0] + [tt[0]], inv[1] + [tt[1]], inv[2] + [tt[2]], [0.0, 0.0, 0.0, 1.0]]


def _разложить(m):
    """4×4 → (перенос, Quat, масштаб); отрицательный определитель — знак у масштаба X."""
    t = (m[0][3], m[1][3], m[2][3])
    колонки = [[m[0][j], m[1][j], m[2][j]] for j in range(3)]
    s = [math.sqrt(sum(c * c for c in col)) for col in колонки]
    for j in range(3):
        if s[j] < 1e-300:
            _не_то("the object's scale is zero on some axis")
    R = [[колонки[j][i] / s[j] for j in range(3)] for i in range(3)]
    det = (R[0][0] * (R[1][1] * R[2][2] - R[1][2] * R[2][1])
           - R[0][1] * (R[1][0] * R[2][2] - R[1][2] * R[2][0])
           + R[0][2] * (R[1][0] * R[2][1] - R[1][1] * R[2][0]))
    if det < 0:
        s[0] = -s[0]
        for i in range(3):
            R[i][0] = -R[i][0]
    return t, _axes.quat_from_matrix(tuple(tuple(r) for r in R)), tuple(s)


def _контейнер(scene):
    return _scene.container(scene, create=True)


def local_matrix(node):
    """Матрица позы Blender (location · rotation · scale) — без поправки генератора."""
    п = _pose.Pose.read(node)
    return _mat_trs(п.location, п.mask_rotation(), п.scale)


def world_matrix(scene, node):
    """`matrix_world` Blender: позы от контейнера масок до узла (строки 4×4)."""
    with _axes.using(scene):
        cont = _scene.container(scene, create=False)
        цепь = []
        nd = node
        while nd is not None and nd is not cont and nd is not scene.root:
            цепь.append(nd)
            nd = nd.parent
        M = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
        for nd in reversed(цепь):
            M = _mat_mul(M, local_matrix(nd))
        return M


def pose_of(scene, node):
    """Поза объекта словами Blender: location, rotation_euler (рад, XYZ), rotation_quaternion
    (w, x, y, z), scale; world_location — из matrix_world."""
    with _axes.using(scene):
        п = _pose.Pose.read(node)
        q = п.mask_rotation()
        M = world_matrix(scene, node)
        return {"location": tuple(п.location), "rotation_euler": tuple(п.rotation),
                "rotation_quaternion": (q.w, q.x, q.y, q.z), "scale": tuple(п.scale),
                "world_location": (M[0][3], M[1][3], M[2][3])}


def set_pose(scene, node, location=None, rotation=None, scale=None, quaternion=None):
    """Поза Blender: location, rotation (Эйлер XYZ, радианы), scale (число или 3), quaternion
    (w, x, y, z) вместо rotation. Что не задано — как было. → Pose."""
    _найти(scene, node)
    with _axes.using(scene):
        п = _pose.Pose.read(node)
        if location is not None:
            п.location = _вектор(location, "location")
        if rotation is not None:
            п.rotation = _вектор(rotation, "rotation")
            п.quat = None
        if quaternion is not None:
            w, x, y, z = _вектор(quaternion, "quaternion", 4)
            п.quat = _m.Quat(x, y, z, w)
        if scale is not None:
            п.scale = _масштаб(scale)
        with scene.edit():
            п.apply(scene, node)
        return п


def _поза_из_матрицы(node, M):
    t, q, s = _разложить(M)
    п = _pose.Pose(node)
    п.location = t
    п.rotation = _axes.quat_to_euler(q)
    п.scale = s
    return п


# ═════════════════════════ создание ═════════════════════════

def create_object(scene, type, name=None, location=None, rotation=None, scale=None,
                  parent=None, **params):
    """Объект по типу Blender → узел под контейнером масок (или под `parent`).

    type — 'CUBE', 'PLANE', 'GRID', 'UV_SPHERE', 'ICO_SPHERE', 'CYLINDER', 'CONE', 'TORUS',
    'CIRCLE', свои генераторы ('PYRAMID', 'TUBE', 'CISTERN', 'SPINDLE', 'TORUS_KNOT', 'HEDRA',
    'TEAPOT', 'LOGO'), 'TEXT', 'EMPTY', 'LIGHT', 'CAMERA'. Параметры — имена и умолчания
    Blender (`PRIMITIVES`); у LIGHT — `light_type` ('POINT', 'SUN', 'SPOT', 'AREA') и поля
    `LightData` (energy в ваттах…); у CAMERA — `camera_type` ('PERSP', 'ORTHO', 'PANO'), поля
    `CameraData` (lens…) и `aspect` кадра. Поза — location, rotation (Эйлер XYZ, радианы),
    scale. Имя — как в Blender: 'Cube', 'Cube.001'…"""
    тип = _строка(type, "type").upper()
    if тип in _РЕЦЕПТЫ_ТИПОВ:
        _нет(_РЕЦЕПТЫ_ТИПОВ[тип])
    if тип not in OBJECT_TYPES:
        _не_то("object type is one of %s" % ", ".join(OBJECT_TYPES))
    with _axes.using(scene):
        cont = _контейнер(scene)
        родитель = cont if parent is None else _найти(scene, parent)
        if тип == "LIGHT":
            лт = _строка(params.pop("light_type", "POINT"), "light_type").upper()
            данные = LightData(лт, **params)
            основа = LIGHT_NAMES[данные.type]
        elif тип == "CAMERA":
            аспект = _число(params.pop("aspect", DEFAULT_ASPECT), "aspect")
            данные = CameraData(_строка(params.pop("camera_type", "PERSP"), "camera_type"),
                                **params)
            основа = "Camera"
        elif тип == "EMPTY":
            _ключи(params, (), "an empty")
            основа = "Empty"
        else:
            п = _параметры(тип, params)
            основа = PRIMITIVES[тип][0]
        имя = _scene.unique_name(scene, основа if name is None else _строка(name, "name"), cont)
        with scene.edit():
            if тип == "LIGHT":
                узел = scene.add_light(данные.to_lib(scene.unit), parent=родитель, name=имя)
            elif тип == "CAMERA":
                узел = scene.add_camera(данные.to_lib(аспект), parent=родитель, name=имя)
                if scene.active_camera() is None:
                    scene.set_active_camera(узел)
            elif тип == "EMPTY":
                узел = scene.add_empty(name=имя, parent=родитель)
            elif тип == "CIRCLE":
                узел = _круг(scene, п, родитель, имя)
            else:
                узел = scene.add(_начинка(scene, тип, п), parent=родитель, name=имя)
            поза = _pose.Pose(узел)
            if location is not None:
                поза.location = _вектор(location, "location")
            if rotation is not None:
                поза.rotation = _вектор(rotation, "rotation")
            if scale is not None:
                поза.scale = _масштаб(scale)
            поза.apply(scene, узел)
        return узел


def _круг(scene, п, родитель, имя):
    n, r = п["vertices"], п["radius"]
    if n < 3:
        _не_то("a circle needs at least 3 vertices")
    точки = []
    for i in range(n):
        a = 2 * math.pi * i / n
        точки.extend((r * math.cos(a), r * math.sin(a), 0.0))
    заливка = п["fill_type"].upper()
    if заливка == "NOTHING":
        сегменты = []
        for i in range(n):
            сегменты.extend((i, (i + 1) % n))
        return scene.add_lines(точки, сегменты, parent=родитель, name=имя)
    if заливка not in ("NGON", "TRIFAN"):
        _не_то("fill_type is 'NOTHING', 'NGON' or 'TRIFAN'")
    pm = _m.PolyMesh.from_faces(scene.h, точки, n, [list(range(n))])
    return scene.add(pm, parent=родитель, name=имя)


# ═════════════════════════ правка объекта ═════════════════════════

def object_info(scene, node):
    """Всё об объекте словами Blender: name, type, params, pose, parent, light / camera,
    material, cast_shadow / receive_shadow, modifiers."""
    with _axes.using(scene):
        cont = _scene.container(scene, create=False)
        тип = object_type(node)
        итог = {"name": node.name, "type": тип, "params": object_params(node),
                "pose": pose_of(scene, node),
                "parent": None if node.parent in (None, cont, scene.root) else node.parent.name,
                "children": [c.name for c in node.children],
                "cast_shadow": bool(node.cast_shadows),
                "receive_shadow": bool(node.receive_shadows),
                "material": material_settings(node.material) if node.material is not None
                else None}
        if тип == "LIGHT":
            итог["light"] = LightData.from_lib(node.payload, scene.unit).as_dict()
        if тип == "CAMERA":
            итог["camera"] = CameraData.from_lib(node.payload).as_dict()
        итог["modifiers"] = modifiers(node)
        return итог


def set_params(scene, node, **params):
    """Параметры генератора теми же именами, что при создании (`create_object`); имена
    micro3d (`m3d_params`) — тоже. Объект пересобирается. → object_params."""
    тип = object_type(node)
    г = _генератор(node)
    if г is None:
        _нет('"%s" is not a live primitive any more (it was edited as a mesh, joined or '
             'converted); its shape is fixed now' % node.name)
    if тип == "ICO_SPHERE" and "subdivisions" in params:
        _нет("subdivisions of an ico sphere are chosen when it is created; create a new one")
    поля = _ПОЛЯ.get(тип, {})
    свои = set(getattr(г, "persist", ())) - {"fonts"}
    _ключи(params, set(поля) | свои, '"%s" (%s)' % (node.name, тип))
    with _axes.using(scene):
        with scene.edit():
            for k, v in params.items():
                if k in поля:
                    куда, вид = поля[k]
                    if вид == "extrude":
                        значение = max(1e-4, 2.0 * _число(v, k))
                    elif вид is int:
                        значение = _целое(v, k)
                    elif вид is str:
                        значение = _строка(v, k)
                    else:
                        значение = _число(v, k)
                    for поле in куда:
                        setattr(г, поле, значение)
                else:
                    стар = getattr(г, k)
                    if isinstance(стар, bool):
                        setattr(г, k, _флаг(v, k))
                    elif isinstance(стар, int):
                        setattr(г, k, _целое(v, k))
                    elif isinstance(стар, str):
                        setattr(г, k, _строка(v, k))
                    else:
                        setattr(г, k, _число(v, k))
            г.invalidate()
            if isinstance(node.payload, _m.ModifiedObject):
                node.payload.invalidate()
            scene.set_transform(node)
    return object_params(node)


def set_light(scene, node, **settings):
    """Лампа именами Blender (energy в ваттах, color, use_shadow, spot_size, size, shape…;
    type меняет вид лампы). → LightData."""
    if not isinstance(node.payload, _m.Light):
        _не_то('"%s" is not a light' % node.name)
    данные = LightData.from_lib(node.payload, scene.unit).set(**settings)
    with scene.edit():
        node.payload = данные.to_lib(scene.unit)
        scene.set_transform(node)
    return данные


def set_camera(scene, node, aspect=DEFAULT_ASPECT, **settings):
    """Камера именами Blender (type, lens, sensor_width, ortho_scale, clip_start…) при кадре
    aspect. → CameraData."""
    if not isinstance(node.payload, _m.Camera):
        _не_то('"%s" is not a camera' % node.name)
    данные = CameraData.from_lib(node.payload, aspect).set(**settings)
    with scene.edit():
        node.payload = данные.to_lib(aspect)
        scene.set_transform(node)
    return данные


def set_shadows(scene, node, cast=None, receive=None):
    """Тени объекта: cast — отбрасывает, receive — принимает. Тени лампы — set_light(
    use_shadow=…)."""
    if cast is not None:
        node.cast_shadows = _флаг(cast, "cast")
    if receive is not None:
        node.receive_shadows = _флаг(receive, "receive")
    return {"cast_shadow": bool(node.cast_shadows), "receive_shadow": bool(node.receive_shadows)}


def set_parent(scene, node, parent, keep_world=False):
    """Родитель объекта (None — без родителя).

    keep_world=False — как присваивание `obj.parent = p` в Python Blender: локальные
    location / rotation / scale остаются, объект переезжает вместе с родителем.
    keep_world=True — как оператор `bpy.ops.object.parent_set()` (Ctrl+P): объект остаётся на
    месте в мире, его локальная поза пересчитывается. Снятие родителя с сохранением места —
    keep_world=True (как `parent_clear(type='CLEAR_KEEP_TRANSFORM')`)."""
    with _axes.using(scene):
        cont = _контейнер(scene)
        цель = cont if parent is None else _найти(scene, parent)
        if keep_world:
            W = world_matrix(scene, node)
            P = world_matrix(scene, цель) if цель is not cont else None
            L = _mat_mul(_mat_inv(P), W) if P is not None else W
            поза = _поза_из_матрицы(node, L)
        else:
            поза = _pose.Pose.read(node)
        with scene.edit():
            scene.set_parent(node, цель)
            поза.apply(scene, node)
        return поза


TRACK_AXES = ("X", "Y", "Z", "-X", "-Y", "-Z")


def track_quat(direction, track="-Z", up="Y"):
    """Поворот, наводящий ось track объекта по direction, с осью up вверх (Blender
    `Vector.to_track_quat`; камеры и лампы смотрят вдоль −Z)."""
    оси = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1),
           "-X": (-1, 0, 0), "-Y": (0, -1, 0), "-Z": (0, 0, -1)}
    t = _строка(track, "track").upper().replace("TRACK_", "").replace("NEGATIVE_", "-")
    u = _строка(up, "up").upper().replace("UP_", "")
    if t not in оси or u not in ("X", "Y", "Z"):
        _не_то("track is 'X', 'Y', 'Z', '-X', '-Y', '-Z'; up is 'X', 'Y' or 'Z'")
    d = _вектор(direction, "direction")
    L = math.sqrt(sum(c * c for c in d))
    if L < 1e-15:
        _не_то("the direction is zero: the object already stands at the target")
    вперёд = tuple(c / L for c in d)
    верх_мира = (0.0, 0.0, 1.0)
    if abs(вперёд[2]) > 0.9999:
        верх_мира = (0.0, 1.0, 0.0)
    k = sum(a * b for a, b in zip(верх_мира, вперёд))
    б = tuple(a - k * b for a, b in zip(верх_мира, вперёд))
    Lb = math.sqrt(sum(c * c for c in б))
    б_up = tuple(c / Lb for c in б)
    t_ax, u_ax = оси[t], оси[u]
    локальные = {}
    локальные[tuple(abs(c) for c in t_ax)] = вперёд if sum(t_ax) > 0 else \
        tuple(-c for c in вперёд)
    if tuple(abs(c) for c in u_ax) in локальные:
        _не_то("track and up must be different axes")
    локальные[tuple(abs(c) for c in u_ax)] = б_up

    def вект(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    X = локальные.get((1, 0, 0))
    Y = локальные.get((0, 1, 0))
    Z = локальные.get((0, 0, 1))
    if X is None:
        X = вект(Y, Z)
    elif Y is None:
        Y = вект(Z, X)
    else:
        Z = вект(X, Y)
    return _axes.quat_from_axes(X, Y, Z)


def look_at(scene, node, target, track="-Z", up="Y", live=False):
    """Повернуть объект осью track на цель (объект или точка мира), up — вверх.

    live=True — ограничение TRACK_TO (как `constraints.new('TRACK_TO')`): объект следит за
    целью-объектом и дальше (только track '-Z', up 'Y' — так ставят камеры и лампы).
    live=False — один поворот сейчас (как `to_track_quat`), поза — кватернионом."""
    with _axes.using(scene):
        if live:
            if not hasattr(target, "payload"):
                _не_то("a live look-at follows an object; give the target object")
            if track.upper().replace("TRACK_", "").replace("NEGATIVE_", "-") != "-Z" or \
                    up.upper().replace("UP_", "") != "Y":
                _нет("a live look-at is track '-Z', up 'Y' (cameras and lights); for other "
                     "axes use live=False")
            with scene.edit():
                scene.set_constraint(node, _m.LookAtConstraint(target, up=(0.0, 0.0, 1.0)))
            return None
        W = world_matrix(scene, node)
        if hasattr(target, "payload"):
            T = world_matrix(scene, target)
            точка = (T[0][3], T[1][3], T[2][3])
        else:
            точка = _вектор(target, "target")
        d = tuple(точка[i] - W[i][3] for i in range(3))
        q = track_quat(d, track, up)
        cont = _scene.container(scene, create=False)
        if node.parent not in (None, cont, scene.root):
            P = world_matrix(scene, node.parent)
            _, qp, _ = _разложить(P)
            q = _axes.quat_mul(_axes.quat_conj(qp), q)
        п = _pose.Pose.read(node)
        п.quat = q
        п.rotation = _axes.quat_to_euler(q)
        with scene.edit():
            scene.clear_constraint(node)
            п.apply(scene, node)
        return п


def delete(scene, node, children=True):
    """Удалить объект. children=True — с потомками (как `delete_hierarchy`); False — потомки
    остаются на месте в мире и переходят к родителю объекта (как `delete` в Blender)."""
    with _axes.using(scene):
        if not children:
            for c in list(node.children):
                set_parent(scene, c, node.parent if node.parent is not
                           _scene.container(scene, create=False) else None, keep_world=True)
        with scene.edit():
            scene.remove_node(node)


# ═════════════════════════ копия, объединение, группа ═════════════════════════

def _основа_имени(имя):
    голова, _, хвост = имя.rpartition(".")
    return голова if голова and хвост.isdigit() and len(хвост) == 3 else имя


def _копия_узла(scene, nd, родитель, cont):
    p = nd.payload
    копия = _files.copy_object(scene, p) if p is not None and not isinstance(p, _m.Empty) \
        else None
    имя = _scene.unique_name(scene, _основа_имени(nd.name), cont)
    if копия is None:
        н = scene.add_empty(name=имя, parent=родитель)
    elif isinstance(копия, _m.Light):
        н = scene.add_light(копия, parent=родитель, name=имя)
    elif isinstance(копия, _m.Camera):
        н = scene.add_camera(копия, parent=родитель, name=имя)
    else:
        н = scene.add(копия, parent=родитель, name=имя)
    if nd.material is not None:
        scene.set_material(н, nd.material)
    н.cast_shadows = nd.cast_shadows
    н.receive_shadows = nd.receive_shadows
    поза = _pose.Pose.read(nd)
    новая = _pose.Pose(н, поза.fix)
    новая.location, новая.rotation, новая.scale, новая.quat = \
        поза.location, поза.rotation, поза.scale, поза.quat
    новая.apply(scene, н)
    for ребёнок in list(nd.children):
        _копия_узла(scene, ребёнок, н, cont)
    return н, новая


def duplicate(scene, nodes, offset=(0.0, 0.0, 0.0), children=True):
    """Копии объектов (`duplicate_move`): генераторы — живыми, материал, тени, поза; offset —
    сдвиг в мире. children=True — с потомками. → список новых узлов (верхних)."""
    if hasattr(nodes, "payload"):
        nodes = [nodes]
    сдвиг = _вектор(offset, "offset")
    итог = []
    with _axes.using(scene):
        cont = _контейнер(scene)
        # Держим все ветви в одной транзакции до последней копии и установки позы.
        with scene.edit(), ExitStack() as ветви:
            родители = set()
            for nd in nodes:
                родитель = nd.parent if nd.parent is not None else scene.root
                if родитель not in родители:
                    ветви.enter_context(scene.appending(родитель))
                    родители.add(родитель)
                н, поза = _копия_узла(scene, nd, nd.parent, cont) if children else \
                    _копия_узла_без_детей(scene, nd, cont)
                if any(сдвиг):
                    if nd.parent not in (None, cont, scene.root):
                        P = world_matrix(scene, nd.parent)
                        Pi = _mat_inv(P)
                        лок = tuple(sum(Pi[i][k] * сдвиг[k] for k in range(3)) for i in range(3))
                    else:
                        лок = сдвиг
                    поза.location = tuple(a + b for a, b in zip(поза.location, лок))
                    поза.apply(scene, н)
                итог.append(н)
    return итог


def _копия_узла_без_детей(scene, nd, cont):
    дети = list(nd.children)
    try:
        for c in дети:
            nd.children.remove(c)
        return _копия_узла(scene, nd, nd.parent, cont)
    finally:
        for c in дети:
            nd.children.append(c)


def _осадить(scene, node):
    """Генератор с поправкой → меш в осях масок (как collapse): нужен перед join."""
    п = _pose.Pose.read(node)
    if п.fix or isinstance(node.payload, (_m.GeneratedObject, _m.ModifiedObject, _m.CADBody)):
        if not isinstance(node.payload, (_m.PolyMesh, _m.Mesh, _m.MultiObject)):
            scene.to_poly(node)
        if п.fix:
            _pose.settle_fix(scene, node, п)


def _меш_в_мире(scene, node):
    """Полигональный меш узла в мировых координатах масок (узел станет мешем)."""
    if not isinstance(node.payload, _m.PolyMesh):
        scene.to_poly(node)
    pm = node.payload
    M = node.world_matrix()
    поз = pm.positions
    новые = []
    for i in range(pm.vertex_count):
        x, y, z = M.transform_point(поз[3 * i], поз[3 * i + 1], поз[3 * i + 2])
        новые.extend((x, y, z))
    return pm.with_positions(новые)


def join(scene, target, others):
    """Влить объекты в target (`join`): их меши — в позу target, target — мультиобъект (тела
    живут внутри, `separate` вернёт их). Потомки влитых переходят к target на своих местах.
    → target."""
    if hasattr(others, "payload"):
        others = [others]
    with _axes.using(scene):
        with scene.edit():
            _осадить(scene, target)
            обратная = _mat_inv(_lib_world(target))
            for nd in others:
                if nd is target:
                    continue
                for c in list(nd.children):
                    set_parent(scene, c, target, keep_world=True)
                меш = _меш_в_мире(scene, nd)
                поз = меш.positions
                новые = []
                for i in range(меш.vertex_count):
                    x, y, z = поз[3 * i], поз[3 * i + 1], поз[3 * i + 2]
                    новые.extend(tuple(обратная[r][0] * x + обратная[r][1] * y +
                                       обратная[r][2] * z + обратная[r][3] for r in range(3)))
                scene.attach_to_multi(target, меш.with_positions(новые))
                scene.remove_node(nd)
    return target


def _lib_world(node):
    M = node.world_matrix()
    m = M.m if hasattr(M, "m") else M
    return [[m[0], m[1], m[2], m[3]], [m[4], m[5], m[6], m[7]], [m[8], m[9], m[10], m[11]],
            [0.0, 0.0, 0.0, 1.0]]


def separate(scene, node, mode="LOOSE"):
    """Разделить объект (`separate`): мультиобъект — по телам (обратно к `join`); меш —
    mode='LOOSE', по несвязным кускам. Первый кусок остаётся в объекте, прочие — новые
    объекты на тех же местах. → список новых узлов."""
    режим = _строка(mode, "mode").upper()
    if режим not in ("LOOSE", "BODIES"):
        _нет("separate here: mode 'LOOSE' (loose parts, or the bodies of a joined object); "
             "'SELECTED' and 'MATERIAL' are not available")
    with _axes.using(scene):
        cont = _контейнер(scene)
        p = node.payload
        if isinstance(p, _m.MultiObject):
            куски = list(p.bodies)
        else:
            if isinstance(p, (_m.GeneratedObject, _m.ModifiedObject, _m.CADBody)):
                with scene.edit():
                    _осадить(scene, node)
                p = node.payload
            if not isinstance(p, _m.PolyMesh):
                _нет('"%s" is not a mesh; there is nothing to separate' % node.name)
            куски = _несвязные(scene, p)
        if len(куски) < 2:
            _нет('"%s" is one piece; there is nothing to separate' % node.name)
        поза = _pose.Pose.read(node)
        новые = []
        with scene.edit():
            node.payload = куски[0]
            scene.set_transform(node)
            for кусок in куски[1:]:
                н = scene.add(кусок, parent=node.parent,
                              name=_scene.unique_name(scene, _основа_имени(node.name), cont))
                if node.material is not None:
                    scene.set_material(н, node.material)
                п = _pose.Pose(н, False)
                п.location, п.rotation, п.scale, п.quat = \
                    поза.location, поза.rotation, поза.scale, поза.quat
                п.apply(scene, н)
                новые.append(н)
        return новые


def _несвязные(scene, pm):
    """PolyMesh → список PolyMesh по связности вершин (общие вершины — одна часть)."""
    nf = len(pm.f_half)
    родители = list(range(pm.vertex_count))

    def корень(a):
        while родители[a] != a:
            родители[a] = родители[родители[a]]
            a = родители[a]
        return a
    грани = [list(pm.face_vertices(i)) for i in range(nf)]
    for в in грани:
        for k in range(1, len(в)):
            a, b = корень(в[0]), корень(в[k])
            if a != b:
                родители[b] = a
    группы = {}
    for i, в in enumerate(грани):
        группы.setdefault(корень(в[0]), []).append(i)
    if len(группы) < 2:
        return [pm]
    поз = pm.positions
    итог = []
    for _, номера in sorted(группы.items(), key=lambda kv: kv[1][0]):
        карта = {}
        точки = []
        новые_грани = []
        for i in номера:
            г = []
            for v in грани[i]:
                if v not in карта:
                    карта[v] = len(карта)
                    точки.extend((поз[3 * v], поз[3 * v + 1], поз[3 * v + 2]))
                г.append(карта[v])
            новые_грани.append(г)
        итог.append(_m.PolyMesh.from_faces(scene.h, точки, len(карта), новые_грани))
    return итог


def group(scene, nodes, name="Group", location=None):
    """Пустышка-группа над объектами (как `Parent to Empty`): объекты остаются на местах.
    location — где встанет пустышка (по умолчанию — средняя точка объектов). → пустышка."""
    if hasattr(nodes, "payload"):
        nodes = [nodes]
    if not nodes:
        _не_то("give the objects to group")
    with _axes.using(scene):
        if location is None:
            точки = [world_matrix(scene, nd) for nd in nodes]
            location = tuple(sum(M[i][3] for M in точки) / len(точки) for i in range(3))
        пустышка = create_object(scene, "EMPTY", name=name, location=location)
        for nd in nodes:
            set_parent(scene, nd, пустышка, keep_world=True)
        return пустышка


# ═════════════════════════ модификаторы ═════════════════════════
#
# Стек Blender = стек micro3d узла: генератор под стеком — `ModifiedObject` (база жива),
# деталь CAD — `CADBody.stack` (её шаги видны как 'CAD_…', только для чтения и выключения).
# Имён у элементов либы нет — имена Blender выводятся по порядку: 'Bevel', 'Bevel.001'…

MODIFIER_TYPES = ("BEVEL", "SIMPLE_DEFORM", "SMOOTH_BY_ANGLE", "EDGE_SPLIT")
DEFORM_METHODS = ("TWIST", "BEND", "TAPER")
_ИМЕНА_ТИПОВ = {"BEVEL": "Bevel", "SIMPLE_DEFORM": "SimpleDeform",
                "SMOOTH_BY_ANGLE": "Smooth by Angle", "EDGE_SPLIT": "EdgeSplit"}
_ПАРАМЕТРЫ_МОДОВ = {
    "BEVEL": {"width": 0.1, "segments": 1, "angle_limit": math.radians(30.0),
              "limit_method": "ANGLE", "affect": "EDGES"},
    "SIMPLE_DEFORM": {"deform_method": "TWIST", "angle": math.radians(45.0),
                      "factor": math.radians(45.0), "deform_axis": "Z"},
    "SMOOTH_BY_ANGLE": {"angle": math.radians(30.0)},
    "EDGE_SPLIT": {"split_angle": math.radians(30.0)},
}
CAD_STEPS = {"SketchFeature": "CAD_SKETCH", "Extrude": "CAD_EXTRUDE", "Revolve": "CAD_REVOLVE",
             "Hole": "CAD_HOLE", "Chamfer": "CAD_CHAMFER", "Boolean": "CAD_BOOLEAN",
             "PlaneFeature": "CAD_PLANE", "AxisFeature": "CAD_AXIS", "PointFeature": "CAD_POINT",
             "ToBody": "CAD_TO_BODY", "ToPoly": "CAD_TO_MESH"}
MODIFIER_RECIPES = {
    "SUBSURF": "for a smooth surface use more segments on the primitive and smooth shading",
    "MULTIRES": "use more segments on the primitive and smooth shading",
    "SOLIDIFY": "give thickness by extruding the faces, or model the wall as a separate object",
    "ARRAY": "copy the object with an offset (duplicate) as many times as needed",
    "MIRROR": "duplicate the object and set its scale to -1 on the mirror axis",
    "DECIMATE": "create the primitive with fewer segments",
    "SCREW": "use a CYLINDER or a SIMPLE_DEFORM 'TWIST'",
    "WIREFRAME": "look at the faces on the views picture instead",
    "DISPLACE": "use SIMPLE_DEFORM ('BEND', 'TWIST', 'TAPER') for shape changes",
    "CURVE": "use SIMPLE_DEFORM with deform_method 'BEND'",
    "LATTICE": "use SIMPLE_DEFORM ('BEND', 'TWIST', 'TAPER')",
    "REMESH": "create the primitive with the segments you need",
    "SKIN": "build the shape from cylinders and spheres",
    "BOOLEAN": "a boolean is a one-time operation here: the scene's boolean on two objects",
    "NODES": "geometry nodes are not available here; SMOOTH_BY_ANGLE is",
}


def stack_of(node):
    """Стек модификаторов узла (список либы) или None."""
    p = node.payload
    if isinstance(p, (_m.CADBody, _m.ModifiedObject)):
        return p.stack
    if isinstance(p, _m.MultiObject):
        for тело in p.bodies:
            if isinstance(тело, _m.CADBody):
                return тело.stack
    return None


def modifier_type(element):
    """Тип Blender элемента стека: 'BEVEL', 'SIMPLE_DEFORM', 'SMOOTH_BY_ANGLE' или 'CAD_…'."""
    имя = type(element).__name__
    if имя in CAD_STEPS:
        return CAD_STEPS[имя]
    return {"BevelModifier": "BEVEL", "Bend": "SIMPLE_DEFORM", "Twist": "SIMPLE_DEFORM",
            "Taper": "SIMPLE_DEFORM", "AutoSmooth": "SMOOTH_BY_ANGLE"}.get(имя, имя.upper())


def modifier_names(stack):
    """Имена Blender элементов стека по порядку: 'Bevel', 'Bevel.001', 'SimpleDeform'…"""
    счёт = {}
    итог = []
    for э in stack or ():
        т = modifier_type(э)
        основа = _ИМЕНА_ТИПОВ.get(т, т.replace("CAD_", "").title())
        k = счёт.get(основа, 0)
        счёт[основа] = k + 1
        итог.append(основа if k == 0 else "%s.%03d" % (основа, k))
    return итог


def _ось_начинки(node, ось):
    """Ось Blender объекта ('X', 'Y', 'Z') → ось начинки либы ('x', 'y', 'z'): у генератора —
    его собственные оси (таблица масок)."""
    буква = _строка(ось, "deform_axis").upper()
    if буква not in ("X", "Y", "Z"):
        _не_то("deform_axis is 'X', 'Y' or 'Z'")
    if not _pose.needs_fix(node.payload) and _генератор(node) is None:
        return буква.lower()
    if _генератор(node) is None:
        return буква.lower()
    e = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}[буква]
    g = _axes.to_lib(e)
    return "xyz"[max(range(3), key=lambda i: abs(g[i]))]


def _ось_blender(node, ось):
    if ось is None:
        return "Z"
    if _генератор(node) is None:
        return str(ось).upper()
    e = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[str(ось).lower()]
    v = _axes.from_lib(e)
    return "XYZ"[max(range(3), key=lambda i: abs(v[i]))]


def modifier_element(node, type, **params):
    """Элемент стека либы по типу и параметрам Blender (ещё не в стеке)."""
    т = _строка(type, "type").upper()
    if т in MODIFIER_RECIPES:
        _нет("modifier %r is not available here; %s" % (т, MODIFIER_RECIPES[т]))
    if т not in MODIFIER_TYPES:
        _не_то("modifier type is one of %s" % ", ".join(MODIFIER_TYPES))
    _ключи(params, _ПАРАМЕТРЫ_МОДОВ[т], "modifier %s" % т)
    п = dict(_ПАРАМЕТРЫ_МОДОВ[т])
    п.update(params)
    if т == "BEVEL":
        _проверить_фаску(п)
        return _m.BevelModifier(amount=_число(п["width"], "width"), angle=_угол_фаски(п))
    if т == "SIMPLE_DEFORM":
        return _деформер(node, п["deform_method"], п["angle"], п["factor"], п["deform_axis"])
    if т == "EDGE_SPLIT":
        return _m.AutoSmooth(angle=math.degrees(_число(п["split_angle"], "split_angle")))
    return _m.AutoSmooth(angle=math.degrees(_число(п["angle"], "angle")))


def _проверить_фаску(п):
    if _целое(п["segments"], "segments") != 1:
        _нет("a bevel with several segments is not available here; segments=1 gives a flat "
             "chamfer of the same width")
    if _строка(п["limit_method"], "limit_method").upper() not in ("ANGLE", "NONE"):
        _нет("the bevel here works by angle: limit_method 'ANGLE' (edges sharper than "
             "angle_limit) or 'NONE' (every edge); weights and vertex groups are not "
             "available")
    if _строка(п["affect"], "affect").upper() != "EDGES":
        _нет("beveling vertices is not available here; bevel edges")


def _угол_фаски(п):
    """Предел фаски в градусах либы: 'NONE' — все рёбра (предел 0°)."""
    if _строка(п["limit_method"], "limit_method").upper() == "NONE":
        return 0.0
    return math.degrees(_число(п["angle_limit"], "angle_limit"))


def _деформер(node, метод, угол, фактор, ось):
    м = _строка(метод, "deform_method").upper()
    if м not in DEFORM_METHODS:
        _нет("deform_method is 'TWIST', 'BEND' or 'TAPER' here; 'STRETCH' is not available")
    a = _ось_начинки(node, ось)
    if м == "TAPER":
        return _m.Taper(amount=_число(фактор, "factor"), axis=a)
    return {"TWIST": _m.Twist, "BEND": _m.Bend}[м](
        angle=math.degrees(_число(угол, "angle")), axis=a)


def modifier_settings(node, element):
    """Параметры элемента именами Blender."""
    т = modifier_type(element)
    вкл = bool(getattr(element, "enabled", True))
    if т == "BEVEL":
        п = {"width": float(element.amount), "segments": 1,
             "angle_limit": math.radians(element.angle) if element.angle > 0 else
             math.radians(30.0), "limit_method": "ANGLE" if element.angle > 0 else "NONE",
             "affect": "EDGES"}
    elif т == "SIMPLE_DEFORM":
        имя = type(element).__name__
        п = {"deform_method": имя.upper(), "deform_axis": _ось_blender(node, element.axis)}
        if имя == "Taper":
            п["factor"] = float(element.amount)
        else:
            п["angle"] = math.radians(element.angle)
    elif т == "SMOOTH_BY_ANGLE":
        п = {"angle": math.radians(element.angle)}
    else:
        п = {k: getattr(element, k) for k in getattr(element, "persist", ())
             if isinstance(getattr(element, k, None), (int, float, str, bool))}
    return {"type": т, "enabled": вкл, "params": п}


def set_modifier_element(node, element, **params):
    """Изменить элемент стека параметрами Blender. → элемент (смена deform_method меняет
    элемент на месте в стеке)."""
    т = modifier_type(element)
    стек = stack_of(node)
    if т.startswith("CAD_"):
        свои = set(getattr(element, "persist", ()))
        _ключи(params, свои, "CAD step %s" % т)
        for k, v in params.items():
            стар = getattr(element, k)
            setattr(element, k, _число(v, k) if isinstance(стар, (int, float)) and
                    not isinstance(стар, bool) else v)
        return element
    if т == "EDGE_SPLIT" or (т == "SMOOTH_BY_ANGLE" and "split_angle" in params):
        params = {("angle" if k == "split_angle" else k): v for k, v in params.items()}
    _ключи(params, _ПАРАМЕТРЫ_МОДОВ.get(т, {}), "modifier %s" % т)
    if т == "BEVEL":
        п = modifier_settings(node, element)["params"]
        п.update(params)
        if "angle_limit" in params and "limit_method" not in params:
            п["limit_method"] = "ANGLE"
        _проверить_фаску(п)
        element.amount = _число(п["width"], "width")
        element.angle = _угол_фаски(п)
        return element
    if т == "SMOOTH_BY_ANGLE":
        if "angle" in params:
            element.angle = math.degrees(_число(params["angle"], "angle"))
        return element
    п = modifier_settings(node, element)["params"]
    п.setdefault("angle", math.radians(45.0))
    п.setdefault("factor", math.radians(45.0))
    п.update(params)
    новый = _деформер(node, п["deform_method"], п["angle"], п["factor"], п["deform_axis"])
    новый.enabled = getattr(element, "enabled", True)
    if стек is not None and element in стек:
        стек[стек.index(element)] = новый
    return новый


def modifiers(node):
    """Стек объекта: [{index, name, type, enabled, params}] — имена и параметры Blender."""
    стек = stack_of(node) or []
    имена = modifier_names(стек)
    итог = []
    for i, э in enumerate(стек):
        з = modifier_settings(node, э)
        з["index"] = i
        з["name"] = имена[i]
        итог.append(з)
    return итог


def _индекс_мода(node, which):
    стек = stack_of(node)
    if not стек:
        _не_то('"%s" has no modifiers' % node.name)
    if isinstance(which, int) and not isinstance(which, bool):
        if not -len(стек) <= which < len(стек):
            _не_то("modifier index out of range: %d modifiers" % len(стек))
        return which % len(стек)
    имена = modifier_names(стек)
    if which in имена:
        return имена.index(which)
    _не_то('"%s" has no modifier %r; its modifiers: %s' % (node.name, which, ", ".join(имена)))


def _перестроить(scene, node):
    p = node.payload
    if hasattr(p, "invalidate"):
        p.invalidate()
    if isinstance(p, _m.MultiObject):
        for тело in p.bodies:
            if hasattr(тело, "invalidate"):
                тело.invalidate()
    scene.set_transform(node)


def add_modifier(scene, node, type, **params):
    """Модификатор наверх стека (`modifiers.new(name, type)`). → {index, name, type, …}."""
    with _axes.using(scene):
        if isinstance(node.payload, (_m.Light, _m.Camera, _m.Empty)) or node.payload is None:
            _не_то('"%s" has no geometry to modify' % node.name)
        элемент = modifier_element(node, type, **params)
        with scene.edit():
            scene.add_modifier(node, элемент)
        return modifiers(node)[-1]


def set_modifier(scene, node, which, **params):
    """Изменить модификатор (индекс или имя Blender) параметрами Blender."""
    with _axes.using(scene):
        i = _индекс_мода(node, which)
        with scene.edit():
            set_modifier_element(node, stack_of(node)[i], **params)
            _перестроить(scene, node)
        return modifiers(node)[i]


def enable_modifier(scene, node, which, enabled=True):
    """Включить или выключить модификатор (`show_viewport`, `show_render`): он остаётся в
    стеке."""
    i = _индекс_мода(node, which)
    with scene.edit():
        stack_of(node)[i].enabled = _флаг(enabled, "enabled")
        _перестроить(scene, node)
    return modifiers(node)[i]


def remove_modifier(scene, node, which):
    """Снять модификатор (`modifiers.remove`). Шаги CAD так не снимаются — их выключают."""
    i = _индекс_мода(node, which)
    стек = stack_of(node)
    if modifier_type(стек[i]).startswith("CAD_"):
        _нет("CAD steps are not removed; switch them off (enable_modifier(..., False)) or "
             "edit the part's history")
    with scene.edit():
        del стек[i]
        _перестроить(scene, node)
    return modifiers(node)


def move_modifier(scene, node, which, index):
    """Переставить модификатор на позицию index (`modifier_move_to_index`)."""
    i = _индекс_мода(node, which)
    стек = stack_of(node)
    j = max(0, min(len(стек) - 1, _целое(index, "index")))
    with scene.edit():
        стек.insert(j, стек.pop(i))
        _перестроить(scene, node)
    return modifiers(node)


def apply_modifiers(scene, node):
    """Применить стек (`modifier_apply`): объект становится мешем со всеми включёнными
    модификаторами (у micro3d стек схлопывается целиком, как Collapse в 3ds Max)."""
    with _axes.using(scene):
        if stack_of(node) is None:
            _не_то('"%s" has no modifiers to apply' % node.name)
        п = _pose.Pose.read(node)               # поправка — по ещё живой начинке
        with scene.edit():
            scene.to_poly(node)
            if п.fix:
                _pose.settle_fix(scene, node, п)
        return node


def smooth(scene, node, angle=None):
    """Сглаживание: angle=None — гладко везде (`shade_smooth`), 0 — плоско (`shade_flat`),
    угол в радианах — по углу (`shade_smooth_by_angle`). Детали CAD сглаживаются по своим
    поверхностям — для них ничего не меняется (→ False)."""
    if isinstance(node.payload, _m.CADBody):
        return False
    градусы = 180.0 if angle is None else math.degrees(_число(angle, "angle"))
    with scene.edit():
        scene.auto_smooth(node, angle_deg=градусы)
    return True


# ═════════════════════════ материалы ═════════════════════════

def _значение_или_текстура(v, что, цвет=False):
    if isinstance(v, _m.Texture):
        return v
    if цвет:
        return _цвет(v, что, альфа=True)
    return _число(v, что)


def principled_material(name="Material", base_color=(0.8, 0.8, 0.8, 1.0), metallic=0.0,
                        roughness=0.5, ior=1.5, alpha=1.0, transmission=0.0,
                        emission_color=(1.0, 1.0, 1.0, 1.0), emission_strength=0.0,
                        normal=None, alpha_mode=None):
    """Материал «как Principled BSDF» (умолчания Blender 4.x). Значения — числа и цвета
    (линейные) или текстуры micro3d. transmission ≥ 0.5 — стекло (`GlassMaterial`). alpha < 1
    — прозрачность; alpha_mode: 'BLEND' (по умолчанию при alpha < 1), 'CLIP' (резкий срез,
    как HASHED/CLIP Blender) или 'OPAQUE'. normal — `micro3d.NormalMap`."""
    имя = _строка(name, "name")
    база = _значение_или_текстура(base_color, "base_color", цвет=True)
    металл = _значение_или_текстура(metallic, "metallic")
    шерох = _значение_или_текстура(roughness, "roughness")
    пропуск = _число(transmission, "transmission")
    if пропуск >= 0.5:
        return _m.GlassMaterial(имя, ior=_число(ior, "ior"),
                                roughness=шерох if not isinstance(шерох, _m.Texture) else 0.0,
                                color=база[:3] if isinstance(база, tuple) else база)
    кв = {"metallic": металл, "roughness": шерох}
    a = _число(alpha, "alpha") if not isinstance(alpha, _m.Texture) else 1.0
    if isinstance(база, tuple):
        a = min(a, база[3]) if len(база) == 4 else a
        кв["base_color"] = база[:3] + ((a,) if a < 1.0 else ())
    else:
        кв["base_color"] = база
    режим = None if alpha_mode is None else _строка(alpha_mode, "alpha_mode").upper()
    if режим not in (None, "BLEND", "CLIP", "OPAQUE", "HASHED", "MASK"):
        _не_то("alpha_mode is 'BLEND', 'CLIP' or 'OPAQUE'")
    if режим is None and a < 1.0:
        режим = "BLEND"
    if режим in ("CLIP", "HASHED", "MASK"):
        кв["alpha_mode"] = "MASK"
    elif режим == "BLEND":
        кв["alpha_mode"] = "BLEND"
    сила = _число(emission_strength, "emission_strength")
    if сила > 0:
        e = _значение_или_текстура(emission_color, "emission_color", цвет=True)
        кв["emissive"] = e if isinstance(e, _m.Texture) else tuple(c * сила for c in e[:3])
    if normal is not None:
        кв["normal"] = normal
    return _m.StandardMaterial(имя, **кв)


def glass_material(name="Glass", color=(1.0, 1.0, 1.0), ior=1.45, roughness=0.0):
    """Стекло (Glass BSDF)."""
    c = _значение_или_текстура(color, "color", цвет=True)
    return _m.GlassMaterial(_строка(name, "name"), ior=_число(ior, "ior"),
                            roughness=_число(roughness, "roughness"),
                            color=c[:3] if isinstance(c, tuple) else c)


def emission_material(name="Emission", color=(1.0, 1.0, 1.0), strength=1.0):
    """Светящийся материал (Emission): светит сам, лампой не служит."""
    c = _значение_или_текстура(color, "color", цвет=True)
    s = _число(strength, "strength")
    return _m.StandardMaterial(_строка(name, "name"), base_color=(0.0, 0.0, 0.0),
                               emissive=c if isinstance(c, _m.Texture) else
                               tuple(x * s for x in c[:3]))


def diffuse_material(name="Diffuse", color=(0.8, 0.8, 0.8)):
    c = _значение_или_текстура(color, "color", цвет=True)
    return _m.StandardMaterial(_строка(name, "name"),
                               base_color=c[:3] if isinstance(c, tuple) else c,
                               metallic=0.0, roughness=1.0)


def glossy_material(name="Glossy", color=(0.8, 0.8, 0.8), roughness=0.5):
    c = _значение_или_текстура(color, "color", цвет=True)
    return _m.StandardMaterial(_строка(name, "name"),
                               base_color=c[:3] if isinstance(c, tuple) else c,
                               metallic=1.0, roughness=_число(roughness, "roughness"))


def transparent_material(name="Transparent"):
    return _m.StandardMaterial(_строка(name, "name"), base_color=(1.0, 1.0, 1.0, 0.0),
                               alpha_mode="BLEND")


def shadow_catcher_material(name="shadow_catcher"):
    """«Только тень» (Shadow Catcher, Holdout): объект показывает лишь тени на нём, поверх фона."""
    return _m.MatteShadowMaterial(_строка(name, "name"))


def assign_materials(scene, node, materials):
    """Материалы объекта по слотам: один — на весь объект; список — по `material_index`
    граней (многоматериал); None в слоте — материал по умолчанию; None — снять."""
    if materials is None:
        мат = None
    elif isinstance(materials, (list, tuple)):
        слоты = list(materials)
        if not слоты or all(x is None for x in слоты):
            мат = None
        elif len(слоты) == 1:
            мат = слоты[0]
        else:
            мат = _m.MultiMaterial([x if x is not None else _m.DEFAULT_MATERIAL for x in слоты],
                                   name="slots")
    else:
        мат = materials
    with scene.edit():
        scene.set_material(node, мат)
    return мат


def material_settings(material):
    """Эффективные параметры материала после наследования. Текстура — 'texture'."""
    if material is None:
        return None

    def знач(v):
        if isinstance(v, _m.Texture):
            return "texture"
        if isinstance(v, (tuple, list)):
            return tuple(float(x) for x in v)
        if v is None or isinstance(v, (str, bool, int, float)):
            return v
        return "graph"
    if isinstance(material, _m.MultiMaterial):
        return {"kind": "MULTI", "name": material.name,
                "slots": [material_settings(x) for x in material.submaterials]}
    if isinstance(material, _m.MatteShadowMaterial):
        return {"kind": "SHADOW_CATCHER", "name": material.name}
    п = material.effective_params()
    if isinstance(material, _m.GlassMaterial):
        return {"kind": "GLASS", "name": material.name,
                "color": знач(п["color"]), "ior": знач(п["ior"]), "roughness": знач(п["roughness"])}
    if not isinstance(material, _m.StandardMaterial):
        return {"kind": material.type_name, "name": material.name,
                "parameters": {key: знач(value) for key, value in п.items()}}
    база = п["base_color"]
    итог = {"kind": "PRINCIPLED", "name": material.name, "base_color": знач(база),
            "metallic": знач(п["metallic"]), "roughness": знач(п["roughness"]),
            "alpha": (float(база[3]) if isinstance(база, (tuple, list)) and len(база) == 4
                      else 1.0),
            "alpha_mode": {"MASK": "CLIP"}.get(material.alpha_mode, material.alpha_mode)}
    if п["emissive"] is not None:
        итог["emission"] = знач(п["emissive"])
    return итог


def set_shadow_catcher(scene, node, on=True, restore=None):
    """«Только тень» на объекте (`is_shadow_catcher`); выключить — вернуть материал restore."""
    with scene.edit():
        scene.set_material(node, shadow_catcher_material() if _флаг(on, "on") else restore)


# ═════════════════════════ мир ═════════════════════════

BLENDER_WORLD_COLOR = (0.0509, 0.0509, 0.0509)


def world_environment(color=BLENDER_WORLD_COLOR, strength=1.0, visible=True, texture=None,
                      image=None, *, h=None):
    """Окружение micro3d по миру Blender: цвет фона (Background: Color, Strength) или картинка
    по направлению (Environment Texture: equirectangular HDR — `image` micro3d или готовая
    `texture`). visible=False — фон прозрачен (`film_transparent`), свет остаётся."""
    s = _число(strength, "strength")
    if image is not None:
        texture = _m.ImageTexture(image, mapping=_m.DirectionMap("latlong"), h=h)
    if texture is not None:
        if not isinstance(texture, _m.Texture):
            _не_то("texture must be a micro3d texture")
        return _m.Environment(value=texture, strength=s, visible=_флаг(visible, "visible"))
    return _m.Environment(value=_цвет(color), strength=s, visible=_флаг(visible, "visible"))


def set_world(scene, color=BLENDER_WORLD_COLOR, strength=1.0, visible=True, texture=None,
              image=None):
    """Мир сцены (`bpy.data.worlds`): светит он, лайтбокса нет."""
    with scene._process() as h:
        scene.environment = world_environment(color, strength, visible, texture, image, h=h)
    return world_settings(scene)


def clear_world(scene):
    """Мира нет — светит студийный лайтбокс либы («когда другого света нет»; сознательное
    отличие от Blender, где мир по умолчанию тёмно-серый)."""
    scene.environment = None
    return world_settings(scene)


def world_settings(scene):
    """Мир словами Blender: {'set': False, 'lightbox': True} или {'set': True, color /
    texture, strength, visible}."""
    env = scene.environment
    if env is None:
        return {"set": False, "lightbox": True}
    итог = {"set": True, "lightbox": False, "strength": float(env.strength),
            "visible": bool(env.visible)}
    if env.constant is not None:
        итог["color"] = tuple(float(c) for c in env.constant)
    else:
        итог["texture"] = True
    return итог


# ═════════════════════════ отказы либы — словами агенту ═════════════════════════

def refusal_text(error):
    """Исключение либы (или этих функций) → текст отказа агенту, теми же словами, что у
    скрипта. Не исключение micro3d → None (пусть идёт дальше)."""
    if getattr(error, "for_agent", False):
        return str(error)
    СТЕК = _report.STACK_CODES
    if isinstance(error, _m.StackError):
        if error.code == "INTERNAL":
            return None
        code = ("[" + error.code + "] ") if error.code and error.code not in str(error) else ""
        detail = code + str(error)
        hint = error.hint or СТЕК.get(error.code)
        if hint and hint not in detail:
            detail += ". " + hint
        return "Check the construction history. " + (detail[:2045] + "..." if len(detail) > 2048 else detail)
    if isinstance(error, _m.LimitExceededError):
        return ("this call needs more work or memory than the run allows; make it smaller "
                "(fewer pixels, samples or segments)")
    if isinstance(error, _m.CoreGapError):
        return СТЕК.get("KERNEL_GAP", "this operation is not available for this shape yet")
    if isinstance(error, _m.UnsupportedError):
        код = getattr(error, "code", None)
        if код in ("NO_EXPORTABLE_GEOMETRY", "SMOOTHING_GROUP_LIMIT",
                   "BOOLEAN_MIXED", "BOOLEAN_POSE", "BOOLEAN_DEPENDENCY", "BOOLEAN_INCOMPLETE_INPUT",
                   "BOOLEAN_PRECISION", "TESSELLATION_TOLERANCE", "SAT_NO_BODIES",
                   "BOOLEAN_EMPTY", "BOOLEAN_NORMALIZATION", "STACK_CYCLE", "PROFILE_INNER_LOOPS",
                   "EMPTY_SOLID", "INVALID_SOLID", "INVALID_BREP", "EMPTY_GROUP"):
            return f"{код}: {error}" + (f". {error.hint}" if error.hint else "")
        if код and код in СТЕК:
            return СТЕК[код]
        return "this operation or option is not supported for this input"
    if isinstance(error, (_m.DecodeError, _m.MalformedError)):
        текст = str(error)
        if "грани" in текст or "face" in текст:
            return ("a face, edge or vertex name was not found on this object; read the names "
                    "from the report or the markup picture")
        return "the input is invalid or damaged"
    if isinstance(error, _m.UsageError):
        return "the operation was called the wrong way"
    if isinstance(error, _m.GeometryCoreError):
        return "the geometry is inconsistent for this operation (broken topology)"
    if isinstance(error, _m.Micro3DError):
        return "the 3D operation could not be completed with these arguments"
    return None
