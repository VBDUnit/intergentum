# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.assign — слой назначения материалов (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §5).

Функция `(узел, треугольник) → материал`, вычисляемая ДО рендера. Рендерер получает индекс
материала на треугольник и таблицу материалов — про привязки, мультиматериалы и подмены он не знает.

Стек разрешения:
  1. привязка узла → его родителей → материал по умолчанию;
  2. MultiMaterial — ОПИСАНИЕ назначения: под-материал по ключу грани (`material_id` или любой
     целый ключ, параметр мультиматериала);
  3. правила прохода рендера `Rule(selector, action, keep)` по порядку, последнее подходящее
     выигрывает: action — материал-подмена или EXCLUDE (треугольник не рисуется); keep — выходы
     исходного материала, которые сохранить (`opacity`, `normal`, …).
Сцена не меняется.
"""
import array as _array
import fnmatch as _fnmatch

from ..core.errors import MalformedError
from ..core.limits import _builder_h
from ..materials.material import (DEFAULT_MATERIAL, Material, MultiMaterial)
from ..materials import graph as _graph


class _Exclude:
    __slots__ = ()

    def __repr__(self):
        return "EXCLUDE"


#: действие правила: треугольник не рисуется
EXCLUDE = _Exclude()


# ─────────────────────────────────────────────────────────────────────────────
# СЕЛЕКТОРЫ: предикат по узлу/объекту (уровень node) или по грани (уровень face)
# ─────────────────────────────────────────────────────────────────────────────

class Selector:
    """Предикат правила. `per_face` — зависит ли от грани (иначе решается раз на узел)."""
    __slots__ = ("fn", "per_face", "text")

    def __init__(self, fn, per_face, text):
        self.fn = fn
        self.per_face = per_face
        self.text = text

    def __call__(self, node, obj, faces, face):
        return self.fn(node, obj, faces, face)

    def __and__(self, other):
        return Selector(lambda n, o, fs, f: self.fn(n, o, fs, f) and other.fn(n, o, fs, f),
                        self.per_face or other.per_face, "(%s & %s)" % (self.text, other.text))

    def __or__(self, other):
        return Selector(lambda n, o, fs, f: self.fn(n, o, fs, f) or other.fn(n, o, fs, f),
                        self.per_face or other.per_face, "(%s | %s)" % (self.text, other.text))

    def __invert__(self):
        return Selector(lambda n, o, fs, f: not self.fn(n, o, fs, f), self.per_face,
                        "~%s" % self.text)

    def __repr__(self):
        return "Select%s" % self.text


def _face_value(faces, face, key):
    if faces is None or face is None or key not in faces:
        return None
    return faces.value(face, key)


class Select:
    """Конструкторы селекторов."""

    @staticmethod
    def all():
        return Selector(lambda n, o, fs, f: True, False, ".all()")

    @staticmethod
    def node(pattern):
        """Узел по имени (шаблон с * и ?)."""
        return Selector(lambda n, o, fs, f: _fnmatch.fnmatchcase(getattr(n, "name", "") or "", pattern),
                        False, ".node(%r)" % pattern)

    @staticmethod
    def type(type_name):
        """Объект по виду (`type_name` объекта или имя класса)."""
        return Selector(lambda n, o, fs, f: type_name in (getattr(o, "type_name", None), type(o).__name__),
                        False, ".type(%r)" % type_name)

    @staticmethod
    def face(key, value):
        """Грань, у которой свойство `key` равно `value`."""
        return Selector(lambda n, o, fs, f: _face_value(fs, f, key) == value, True,
                        ".face(%r, %r)" % (key, value))

    @staticmethod
    def face_name(pattern):
        """Грань по имени (свойство `name`, шаблон с * и ?)."""
        def fn(n, o, fs, f):
            v = _face_value(fs, f, "name")
            return isinstance(v, str) and _fnmatch.fnmatchcase(v, pattern)
        return Selector(fn, True, ".face_name(%r)" % pattern)


#: подмена, сохраняющая ВИДИМОСТЬ исходного (АРХ_РЕНДЕРЕРЫ §6а.1): вырезы/прозрачность и Matte/Shadow
KEEP_VISIBILITY = ("opacity",) + _graph.MATTE_OUTPUTS


class Rule:
    """Правило прохода рендера: где (selector) → что (материал или EXCLUDE), что сохранить (keep)."""
    __slots__ = ("selector", "action", "keep")

    def __init__(self, selector, action, keep=()):
        if not isinstance(selector, Selector):
            raise MalformedError("Rule: selector — a Selector (see Select.*)")
        if action is not EXCLUDE and not isinstance(action, Material):
            raise MalformedError("Rule: the action is a material or EXCLUDE")
        keep = tuple(keep)
        for k in keep:
            if k not in _graph.OUTPUTS:
                raise MalformedError("Rule.keep: output %r does not exist (there are: %s)"
                                     % (k, ", ".join(_graph.OUTPUTS)))
        self.selector = selector
        self.action = action
        self.keep = keep

    def __repr__(self):
        return "Rule(%r → %r, keep=%r)" % (self.selector, self.action, self.keep)


class _Keep(Material):
    """Подмена, сохраняющая часть выходов исходного материала (выходы исходного — входы подмены)."""
    __slots__ = ("orig", "over", "keep")
    type_name = "override_keep"

    def __init__(self, orig, over, keep):
        super().__init__("%s⟵%s" % (over.name, orig.name))
        self.orig = orig
        self.over = over
        self.keep = keep
        # прозрачность исполняется режимом материала (АРХ_РЕНДЕРЕРЫ §6.1): сохранённая opacity
        # несёт и режим исходного — иначе вырез MASK в подмене стал бы альфой OPAQUE
        src = orig if "opacity" in keep else over
        self.alpha_mode = src.alpha_mode
        self.alpha_cutoff = src.alpha_cutoff

    def outputs(self, h=None):
        h = _builder_h(h)
        out = dict(self.over.outputs(h))
        src = self.orig.outputs(h)
        for k in self.keep:
            out[k] = src[k]
        return out

    def resolve(self, u=0.0, v=0.0, material_id=0):
        """Прежний плоский вид (нынешние рендереры, до Э5): подмена, альфа — исходного."""
        r = dict(self.over.resolve(u, v))
        if "opacity" in self.keep:
            o = self.orig.resolve(u, v)
            bc = tuple(r["base_color"])
            r["base_color"] = (bc[0], bc[1], bc[2], tuple(o["base_color"])[3])
        return r


def _node_material(node):
    """Привязка узла → его родителей → материал по умолчанию."""
    n = node
    while n is not None:
        mat = getattr(n, "material", None)
        if mat is not None:
            return mat
        n = getattr(n, "parent", None)
    return DEFAULT_MATERIAL


def geometry_faces(obj):
    """(таблица граней, tri_face) объекта — у меша/poly прямо, у генератора/стека — через .mesh."""
    faces = getattr(obj, "faces", None)
    if faces is None:
        inner = getattr(obj, "mesh", None)
        if inner is not None and inner is not obj:
            return geometry_faces(inner)
        return None, None
    return faces, getattr(obj, "tri_face", None)


def face_material(mat, faces, face, h, path=None):
    """Match the face key at each level, optionally recording the actual assignment."""
    if not isinstance(mat, MultiMaterial):
        return mat
    with h.descend():
        value = _face_value(faces, face, mat.key)
        k = int(value) if isinstance(value, (int, float)) else 0
        if path is not None:
            path.append("%s=%s" % (mat.key, k if 0 <= k < len(mat.submaterials) else "default"))
        return face_material(mat.sub(k), faces, face, h, path)


class Assigner:
    """
    Назначение материалов для ОДНОГО процесса рендера. `node_triangles(узел, объект, число
    треугольников)` → array('i'): индекс в `materials` на треугольник, −1 — исключён.
    `materials` — различные материалы в порядке появления (у подмен с keep — по одной обёртке
    на пару «исходный, подмена»).
    """
    __slots__ = ("rules", "h", "materials", "_index", "_keeps")

    def __init__(self, overrides=None, h=None):
        rules = list(overrides) if overrides else []
        for r in rules:
            if not isinstance(r, Rule):
                raise MalformedError("overrides: a list of Rule")
        self.rules = rules
        self.h = _builder_h(h)
        self.materials = []
        self._index = {}
        self._keeps = {}

    def _idx(self, mat):
        i = self._index.get(id(mat))
        if i is None:
            i = len(self.materials)
            self.materials.append(mat)
            self._index[id(mat)] = i
        return i

    def _apply(self, mat, rules, node, obj, faces, face):
        for r in rules:
            if r.selector(node, obj, faces, face):
                if r.action is EXCLUDE:
                    mat = EXCLUDE
                elif r.keep and mat is not EXCLUDE:
                    key = (id(mat), id(r.action), r.keep)
                    w = self._keeps.get(key)
                    if w is None:
                        w = _Keep(mat, r.action, r.keep)
                        self._keeps[key] = w
                    mat = w
                else:
                    mat = r.action
        return mat

    def _multi(self, mat, faces, face):
        """Мультиматериал — спуск по ключу грани; вложенный — тем же значением (как в Максе)."""
        return face_material(mat, faces, face, self.h)

    def node_triangles(self, node, obj, tcount):
        h = self.h
        h.stress()
        h.bits_cost(tcount, 30)
        h.stress_amount(tcount * (1 + len(self.rules)) / 256.0)     # §5: до работы, батчем
        base = _node_material(node)
        faces, tri_face = geometry_faces(obj)
        if faces is not None and tri_face is None and len(faces) != tcount:
            faces = None                                          # таблица не про эти треугольники
        # порядок правил сохраняется (последнее подходящее выигрывает); если ни одно правило и
        # ни мультиматериал не зависят от грани — решение одно на узел
        per_face = isinstance(base, MultiMaterial) or any(r.selector.per_face for r in self.rules)
        if not per_face:                       # одно решение на узел — заливка байтами, без цикла
            mat = self._apply(base, self.rules, node, obj, faces, None)
            v = -1 if mat is EXCLUDE else self._idx(mat)
            return _array.array("i", [v]) * tcount
        out = _array.array("i", bytes(4 * tcount))
        memo = {}
        for t in range(tcount):
            f = tri_face[t] if tri_face is not None else t
            v = memo.get(f)
            if v is None:
                mat = self._apply(self._multi(base, faces, f), self.rules, node, obj, faces, f)
                v = -1 if mat is EXCLUDE else self._idx(mat)
                memo[f] = v
            out[t] = v
        return out
