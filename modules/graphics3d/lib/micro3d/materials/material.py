# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.material — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from ..core.errors import (MalformedError, UnsupportedError)
from ..core.limits import (_builder_h)
from . import graph as _graph
from . import lobes as _lobes
from .texture import (Texture)
from ..scene.entity import (Attachable)


# ─────────────────────────────────────────────────────────────────────────────
# СЛОТ ПАРАМЕТРА (TD-4.2): значение ИЛИ текстура — как в 3ds Max (value-or-map).
# ─────────────────────────────────────────────────────────────────────────────

class MaterialInput:
    """
    Слот параметра материала: держит КОНСТАНТУ (число/кортеж) ИЛИ Texture.
    При шейдинге: константа берётся как есть, текстура сэмплится по uv.
    """
    __slots__ = ("value", "texture")

    def __init__(self, value=None, texture=None):
        if texture is not None and not isinstance(texture, Texture):
            raise MalformedError("texture: expected a Texture")
        self.value = value
        self.texture = texture

    @property
    def is_texture(self):
        return self.texture is not None

    def resolve(self, u=0.0, v=0.0):
        """Конкретное значение в точке (u,v): текстура сэмплится, константа — как есть."""
        if self.texture is not None:
            return self.texture.sample(u, v)
        return self.value

    def __repr__(self):
        return "MaterialInput(%r)" % (self.texture if self.is_texture else self.value,)


def _as_input(x):
    """Пользователь мог дать число/кортеж, текстуру или готовый слот."""
    if isinstance(x, MaterialInput):
        return x
    if isinstance(x, Texture):
        return MaterialInput(texture=x)
    return MaterialInput(value=x)


_UNSET = object()      # «параметр не задан» — берётся от base или умолчания пресета


def _unwrap_input(v):
    """Прежний слот MaterialInput → его текстура или значение; кортежи цвета — как кортежи."""
    if isinstance(v, MaterialInput):
        return v.texture if v.texture is not None else v.value
    if isinstance(v, list):
        return tuple(v)
    return v


# ─────────────────────────────────────────────────────────────────────────────
# 5. МАТЕРИАЛЫ (TD-4.3): базовый класс + иерархия.
#      Material (база, абстрактная)
#        └── StandardMaterial — PBR metallic-roughness (сейчас единственный)
#      Рендерер зовёт resolve() полиморфно, не зная конкретный тип.
# ─────────────────────────────────────────────────────────────────────────────

class Material(Attachable):
    """
    Материал — КОРЕНЬ ГРАФА (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §6). Выходы: surface (стопка лепестков),
    emission, opacity, normal, medium, thin_walled, priority.

    Механизм входов один на все материалы: явные параметры `params` + шаблон «параметры → выходы»
    (`template`). У произвольного материала шаблон — тождество: параметры И ЕСТЬ выходы
    (`Material("m", surface=DiffuseNode(...), emission=...)`). Пресеты (StandardMaterial) задают
    свои параметры и шаблон. Наследование `base` сливает параметры цепочки — свои поверх базовых —
    одинаково для пресетов и графов; обход цепочки под экспонентой глубины (кольцо гаснет само).
    Значение параметра — узел графа, текстура или константа.
    """
    def persist_args(self):
        """m3d: имя, наследование, альфа и ЯВНЫЕ параметры (не умолчания — они у пресета)."""
        out = {"name": self.name, "base": self.base, "alpha_mode": self.alpha_mode,
               "alpha_cutoff": self.alpha_cutoff, "double_sided": self.double_sided}
        out.update(self.params)
        return out
    __slots__ = ("name", "base", "params", "alpha_mode", "alpha_cutoff", "double_sided")
    type_name = "material"
    PARAMS = _graph.OUTPUTS

    def __init__(self, name="material", base=None, alpha_mode="OPAQUE", alpha_cutoff=0.5,
                 double_sided=False, **params):
        if alpha_mode not in ("OPAQUE", "MASK", "BLEND"):
            raise MalformedError("alpha_mode: OPAQUE|MASK|BLEND")
        if base is not None and not isinstance(base, Material):
            raise MalformedError("base: another material or None")
        for k in params:
            if k not in self.PARAMS:
                raise MalformedError("%s: unknown parameter %r (there are: %s)"
                                     % (type(self).__name__, k, ", ".join(self.PARAMS)))
        self.name = name
        self.base = base
        self.params = dict(params)
        self.alpha_mode = alpha_mode
        self.alpha_cutoff = float(alpha_cutoff)
        self.double_sided = bool(double_sided)

    # ——— параметры, наследование, шаблон ——————————————————————————————————————
    def defaults(self):
        """Умолчания параметров корня цепочки."""
        return _graph.default_outputs()

    def explicit_params(self, h=None):
        """Параметры, ЗАДАННЫЕ явно по цепочке `base` (свои поверх базовых), без умолчаний."""
        h = _builder_h(h)
        with h.descend():
            out = self.base.explicit_params(h) if self.base is not None else {}
        out.update(self.params)
        return out

    def effective_params(self, h=None):
        """Параметры с учётом цепочки `base`: умолчания ЭТОГО пресета (его шаблон их и читает),
        поверх — явно заданное по цепочке (свои поверх базовых). Цепочка из разных пресетов
        (StandardMaterial поверх MatteShadowMaterial, АРХ_РЕНДЕРЕРЫ §6а.1) берёт умолчания потомка."""
        out = dict(self.defaults())
        out.update(self.explicit_params(h))
        return out

    def template(self, params):
        """Параметры → выходы корня. У произвольного материала — тождество."""
        out = _graph.default_outputs()
        out.update(params)
        return out

    def outputs(self, h=None):
        ex = self.explicit_params(h)
        p = {k: _graph.as_node(v) for k, v in self.effective_params(h).items()}
        out = self.template(p)
        # выход, которого пресет не строит своим шаблоном (его нет в PARAMS пресета), но который
        # ЯВНО задан по цепочке `base`, — проходит как есть (АРХ_РЕНДЕРЕРЫ §6а.1: StandardMaterial
        # поверх MatteShadowMaterial — металл с matte-выходами базы)
        own = self.PARAMS
        for k in _graph.OUTPUTS:
            if k in ex and k not in own:
                out[k] = _graph.as_node(ex[k])
        return {k: _graph.as_node(out[k]) for k in _graph.OUTPUTS}

    def compile(self, h=None, tables=None):
        """Скомпилировать граф для процесса рендера: существо и таблицы — процесса."""
        h = _builder_h(h)
        tb = tables if tables is not None else _lobes.EnvTables()
        return _graph.CompiledMaterial(self.name, self.outputs(h), h, tb, self.alpha_mode, self.alpha_cutoff)

    def resolve(self, u=0.0, v=0.0, material_id=0, *, point=None, h=None):
        """Прежний API нынешних рендереров (до Э5). У произвольного графа плоского вида нет."""
        raise UnsupportedError("%s does not implement resolve()" % type(self).__name__)

    def __repr__(self):
        return "%s(%r, %s)" % (type(self).__name__, self.name, self.alpha_mode)


class StandardMaterial(Material):
    """
    Пресет: PBR metallic-roughness. Параметры — константа, текстура или узел графа:
    base_color (RGB или RGBA; альфа → opacity), metallic, roughness, emissive, thin_walled,
    normal (узел `NormalMap` — выход `normal`, АРХ §22.7).
    Шаблон: surface = стопка АРХ §7.3, emission = emissive, opacity = альфа base_color.
    """
    __slots__ = ()
    type_name = "standard_material"
    PARAMS = ("base_color", "metallic", "roughness", "emissive", "thin_walled", "normal",
              "transmission", "ior")

    def __init__(self, name="material", base_color=_UNSET, metallic=_UNSET, roughness=_UNSET,
                 emissive=_UNSET, alpha_mode="OPAQUE", alpha_cutoff=0.5, double_sided=False,
                 thin_walled=_UNSET, base=None, normal=_UNSET, transmission=_UNSET, ior=_UNSET):
        given = {k: v for k, v in (("base_color", base_color), ("metallic", metallic),
                                   ("roughness", roughness), ("emissive", emissive),
                                   ("thin_walled", thin_walled), ("normal", normal),
                                   ("transmission", transmission), ("ior", ior))
                 if v is not _UNSET}
        given = {k: (_unwrap_input(v)) for k, v in given.items()}
        super().__init__(name, base=base, alpha_mode=alpha_mode, alpha_cutoff=alpha_cutoff,
                         double_sided=double_sided, **given)

    def defaults(self):
        return {"base_color": (0.8, 0.8, 0.8, 1.0), "metallic": 0.0, "roughness": 0.7,
                "emissive": (0.0, 0.0, 0.0), "thin_walled": True, "normal": None,
                "transmission": None, "ior": 1.5}

    def template(self, p):
        out = _graph.default_outputs()
        # пропускание (АРХ_РЕНДЕРЕРЫ §5) — входом стопки, только если задано: без него узел прежний
        tr = p["transmission"]
        tr = None if isinstance(tr, _graph.Const) and tr.value is None else tr
        out["surface"] = _graph.StandardStackNode(p["base_color"], p["metallic"], p["roughness"],
                                                  tr, p["ior"] if tr is not None else None)
        out["emission"] = p["emissive"]
        out["opacity"] = _graph.Component(p["base_color"], 3, 1.0)
        out["thin_walled"] = p["thin_walled"]
        out["normal"] = p["normal"]                    # NormalMap (АРХ §22.7) или None
        return out

    # ——— прежний API слотов (TD-4.2): эффективный параметр как MaterialInput ————————
    def _slot(self, key):
        v = self.effective_params()[key]
        if isinstance(v, Texture):
            return MaterialInput(texture=v)
        if isinstance(v, _graph.Tex):
            return MaterialInput(texture=v.texture)
        return MaterialInput(value=v)

    @property
    def base_color(self):
        return self._slot("base_color")

    @property
    def metallic(self):
        return self._slot("metallic")

    @property
    def roughness(self):
        return self._slot("roughness")

    @property
    def emissive(self):
        return self._slot("emissive")

    def resolve(self, u=0.0, v=0.0, material_id=0, *, point=None, h=None):
        """Прежний плоский вид в точке (u, v) — для нынешних рендереров (до Э5): вычисляется
        через те же узлы-поля. material_id ИГНОРИРУЕТСЯ (у обычного материала набор один)."""
        h = _builder_h(h)
        h.stress()
        p = self.effective_params(h)
        pt = point if point is not None else _graph._PointUV(u, v)
        bc = _graph.evaluate_field(_graph.as_node(p["base_color"]), pt, h)
        bc = tuple(bc)
        if len(bc) == 3:
            bc = (bc[0], bc[1], bc[2], 1.0)
        met = _graph.evaluate_field(_graph.as_node(p["metallic"]), pt, h)
        rough = _graph.evaluate_field(_graph.as_node(p["roughness"]), pt, h)
        em = _graph.evaluate_field(_graph.as_node(p["emissive"]), pt, h)
        if isinstance(met, (tuple, list)): met = met[0]       # текстура → первый канал
        if isinstance(rough, (tuple, list)): rough = rough[0]
        return {"base_color": bc, "metallic": met, "roughness": rough, "emissive": tuple(em)}


class GlassMaterial(Material):
    """
    Пресет стекла (АРХ_РЕНДЕРЕРЫ §5): граница диэлектрика `Dielectric(ior, roughness, color)` и
    замкнутое тело (thin_walled = False) со средой `Medium(ior, σa = absorption)` — поглощение
    по Беру (1/единица сцены) у трассировщиков. Параметры — константа, текстура или узел.
    """
    __slots__ = ()
    type_name = "glass_material"
    PARAMS = ("ior", "roughness", "color", "absorption")

    def __init__(self, name="glass", ior=_UNSET, roughness=_UNSET, color=_UNSET, absorption=_UNSET,
                 alpha_mode="OPAQUE", alpha_cutoff=0.5, double_sided=False, base=None):
        given = {k: _unwrap_input(v) for k, v in (("ior", ior), ("roughness", roughness),
                                                   ("color", color), ("absorption", absorption))
                 if v is not _UNSET}
        super().__init__(name, base=base, alpha_mode=alpha_mode, alpha_cutoff=alpha_cutoff,
                         double_sided=double_sided, **given)

    def defaults(self):
        return {"ior": 1.5, "roughness": 0.0, "color": (1.0, 1.0, 1.0), "absorption": (0.0, 0.0, 0.0)}

    def template(self, p):
        out = _graph.default_outputs()
        out["surface"] = _graph.DielectricNode(p["ior"], p["roughness"], p["color"])
        out["thin_walled"] = False
        out["medium"] = _graph.MediumNode(p["ior"], p["absorption"])
        return out


class MatteShadowMaterial(Material):
    """
    Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а): объект заслоняет всё за ним, а в кадре на его месте — фон или
    видимое окружение; опционально принимает тени (`shadows`; в альфу кадра — `shadow_alpha`, цвет
    — `shadow_color`; элемент `matte.shadow` — всегда), бликует (`reflect` — доля отражённой части
    лепестков `surface`), непрозрачная альфа (`opaque_alpha`). Обычный материал над выходами графа:
    прочие выходы (`surface`, …) — ключевыми словами, наследование — `base`.
    """
    _PERSIST_MAP = (("matte_shadows", "shadows"), ("matte_reflect", "reflect"),
                    ("matte_opaque_alpha", "opaque_alpha"), ("matte_shadow_color", "shadow_color"),
                    ("matte_shadow_alpha", "shadow_alpha"))

    def persist_args(self):
        """m3d: выходы matte — именами конструктора; прочие явные выходы — как есть."""
        p = dict(self.params)
        p.pop("matte", None)
        out = {"name": self.name, "base": self.base, "alpha_mode": self.alpha_mode,
               "alpha_cutoff": self.alpha_cutoff, "double_sided": self.double_sided}
        for key, arg in self._PERSIST_MAP:
            if key in p:
                out[arg] = p.pop(key)
        out.update(p)
        return out
    __slots__ = ()
    type_name = "matte_shadow_material"

    def __init__(self, name="matte", shadows=True, reflect=0.0, opaque_alpha=False, shadow_color=(0.0, 0.0, 0.0),
                 shadow_alpha=True, base=None, **outputs):
        super().__init__(name, base=base, matte=True, matte_shadows=shadows, matte_reflect=reflect,
                         matte_opaque_alpha=opaque_alpha, matte_shadow_color=shadow_color,
                         matte_shadow_alpha=shadow_alpha, **outputs)


class MultiMaterial(Material):
    """
    Multi/Sub-Object Material (3ds Max): контейнер под-материалов, адресуемых по
    material_id грани/треугольника. Своего цвета НЕ имеет — делегирует под-материалу.

    Геометрия несёт material_id на грань (Mesh.material_id / PolyFace.material_id),
    этот id индексирует под-материалы. Чистое разделение: геометрия знает РАСКЛАДКУ
    по id, материал знает, ЧТО за каждым id.

    id вне диапазона → берётся под-материал 0 (как «дефолтный слот»), а если список
    пуст — DEFAULT_MATERIAL. Под-материал сам может быть MultiMaterial: тогда
    resolve рекурсивно спустится (но геометрия адресует лишь ВЕРХНИЙ уровень одним
    id — как в Максе; вложенность разбирает сам материал).
    """
    persist = ("submaterials", "name", "key")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("submaterials", "key")
    type_name = "multi_material"

    def __init__(self, submaterials=None, name="multi", key="material_id"):
        """key — целый ключ грани, по которому слой назначения выбирает под-материал
        (по умолчанию `material_id`; можно любой, напр. `debug_id`)."""
        super().__init__(name)
        if not isinstance(key, str) or not key:
            raise MalformedError("MultiMaterial.key: a non-empty string")
        self.key = key
        subs = list(submaterials) if submaterials else []
        for sm in subs:
            if not isinstance(sm, Material):
                raise MalformedError("MultiMaterial: a sub-material must be a Material")
        self.submaterials = subs

    def sub(self, material_id=0):
        """Под-материал по id (id вне диапазона → 0; пусто → DEFAULT_MATERIAL)."""
        subs = self.submaterials
        if not subs:
            return DEFAULT_MATERIAL
        i = material_id if 0 <= material_id < len(subs) else 0
        return subs[i]

    def resolve(self, u=0.0, v=0.0, material_id=0, *, point=None, h=None):
        """Выбрать под-материал по id и делегировать ему resolve (Multi/Sub)."""
        h = _builder_h(h)
        with h.descend():
            return self.sub(material_id).resolve(u, v, point=point, h=h)

    def __repr__(self):
        return "MultiMaterial(%r, %d sub-materials)" % (self.name, len(self.submaterials))


# Нейтральный материал по умолчанию (всегда назначается, если явного нет).
DEFAULT_MATERIAL = StandardMaterial(name="default", base_color=(0.8, 0.8, 0.8, 1.0),
                                    metallic=0.0, roughness=0.7)
