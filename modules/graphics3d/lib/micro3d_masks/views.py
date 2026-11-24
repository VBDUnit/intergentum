# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рендер в осях масок и виды с именами Blender.

`in_lib_axes(scene, container)` — контекст вокруг любого вызова либы, которому нужны её оси
(рендер, `render_views`, glTF, 3MF): контейнер масок поворачивается `container_rotation()`,
«верх» Look-At (задан в мировых осях) переводится тем же поворотом; на выходе всё как было.

Виды: направление ВЗГЛЯДА в осях масок (вид спереди смотрит из −Y вдоль +Y, как в Blender).
«Верх» кадра — тоже в осях масок, как в Blender: +Z; у вида сверху +Y, у вида снизу −Y.
Оба переводятся `to_lib`, поэтому кадр одинаков при любой (верной) таблице осей.
"""

import shlex

from . import axes as _axes

from ._lib import micro3d as _m
from ._lib import render_views as _виды_либы

VIEWS = {
    "front": (0.0, 1.0, 0.0), "back": (0.0, -1.0, 0.0),
    "left": (1.0, 0.0, 0.0), "right": (-1.0, 0.0, 0.0),
    "top": (0.0, 0.0, -1.0), "bottom": (0.0, 0.0, 1.0),
    "iso": (-1.0, 1.0, -1.0),
    "iso_front_right_top": (-1.0, 1.0, -1.0), "iso_front_left_top": (1.0, 1.0, -1.0),
    "iso_back_right_top": (-1.0, -1.0, -1.0), "iso_back_left_top": (1.0, -1.0, -1.0),
    "iso_front_right_bottom": (-1.0, 1.0, 1.0), "iso_front_left_bottom": (1.0, 1.0, 1.0),
    "iso_back_right_bottom": (-1.0, -1.0, 1.0), "iso_back_left_bottom": (1.0, -1.0, 1.0),
}
SIX = ("front", "back", "left", "right", "top", "bottom")
NINE = SIX + ("iso_front_right_top", "iso_back_left_top", "iso_front_left_bottom")
CORNERS = ("iso_front_right_top", "iso_front_left_top", "iso_back_right_top",
           "iso_back_left_top", "iso_front_right_bottom", "iso_front_left_bottom",
           "iso_back_right_bottom", "iso_back_left_bottom")
PRESETS = {1: ("iso",), 3: ("front", "top", "iso"), 4: ("front", "right", "top", "iso"),
           6: SIX, 8: CORNERS, 9: NINE, 14: SIX + CORNERS}


def _повернуть(q, v):
    x, y, z, w = q.x, q.y, q.z, q.w
    vx, vy, vz = v
    tx = 2 * (y * vz - z * vy); ty = 2 * (z * vx - x * vz); tz = 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz),
            vz + w * tz + (x * ty - y * tx))


class in_lib_axes:
    """Контекст: контейнер масок повёрнут в оси либы на время вызова, потом возвращён.
    axes="lib" — по таблице (рендер, виды, камеры); axes="file" — в оси файлов glTF/3MF
    (`FILE_AXES`, не зависит от таблицы; так пишет `export_file`)."""

    def __init__(self, scene, container, axes="lib"):
        if axes not in ("lib", "file"):
            raise ValueError("axes is 'lib' or 'file'")
        self.scene = scene
        self.container = container
        self.axes = axes
        self._верхи = []
        self._токен = None

    def __enter__(self):
        сцена = self.scene
        # таблица этой сцены — на весь блок (виды и камеры внутри строятся по ней)
        self._токен = _axes.activate(сцена)
        q = _axes.container_rotation() if self.axes == "lib" else _axes.file_rotation()
        with сцена.edit():
            сцена.set_transform(self.container, rotation=q)
            for nd in сцена.iter_nodes():
                к = getattr(nd, "_constraint", None)
                if isinstance(к, _m.LookAtConstraint) and к.up_node is None:
                    u = к.up
                    self._верхи.append((nd, к, u))
                    к.up = _m.Vec3(*_повернуть(q, (u.x, u.y, u.z)))
                    сцена.set_constraint(nd, к)
        return self

    def __exit__(self, *_):
        сцена = self.scene
        try:
            with сцена.edit():
                сцена.set_transform(self.container, rotation=_axes.IDENTITY)
                for nd, к, u in self._верхи:
                    к.up = u
                    сцена.set_constraint(nd, к)
        finally:
            if self._токен is not None:
                _axes.deactivate(self._токен)
                self._токен = None
        self._верхи = []
        return False


def view_direction(view):
    """Имя вида или направление (x, y, z) в осях масок → направление в осях масок."""
    if isinstance(view, str):
        if view not in VIEWS:
            raise ValueError("unknown view %r; views: %s" % (view, ", ".join(VIEWS)))
        return VIEWS[view]
    d = tuple(float(c) for c in view)
    if len(d) != 3 or not any(d):
        raise ValueError("a view direction is three numbers, not all zero")
    return d


def view_up(view):
    """«Верх» кадра вида в осях масок (как в Blender): +Z; для взгляда вдоль ±Z — ∓Y."""
    d = view_direction(view)
    L = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) ** 0.5
    if abs(d[2]) / L > 0.999:
        return (0.0, -1.0 if d[2] > 0 else 1.0, 0.0)
    return (0.0, 0.0, 1.0)


def make_view(name, view=None, projection="ortho"):
    """`micro3d.render.views.View` для вида масок: направление и верх кадра — в осях либы
    (таблица текущего контекста: внутри `in_lib_axes` — таблица сцены)."""
    if projection not in ("ortho", "persp"):
        raise ValueError("projection is 'ortho' or 'persp'")
    v = name if view is None else view
    d = _axes.to_lib(view_direction(v))
    вид = _виды_либы.View(str(name), d, projection)
    вид.rotation = _m.Quat.look_rotation(_m.Vec3(*d).normalized(),
                                         _m.Vec3(*_axes.to_lib(view_up(v))))
    return вид


def view_set(views=None, n=9, projection="ortho"):
    """Набор видов для `micro3d.render_views` (в осях либы — звать внутри `in_lib_axes`).
    views — имена или пары (имя, направление); иначе пресет n: 1, 3, 4, 6, 8, 9, 14."""
    if projection not in ("ortho", "persp"):
        raise ValueError("projection is 'ortho' or 'persp'")
    if views is None:
        if n not in PRESETS:
            raise ValueError("n is one of %s" % ", ".join(str(k) for k in sorted(PRESETS)))
        пары = [(v, VIEWS[v]) for v in PRESETS[n]]
    else:
        if isinstance(views, str):
            views = [views]
        пары = []
        for v in views:
            if isinstance(v, str):
                пары.append((v, view_direction(v)))
            else:
                имя, d = v
                пары.append((str(имя), view_direction(d)))
    return _m.ViewSet([make_view(имя, d, projection) for имя, d in пары])


def view_camera(scene, view, aspect=1.0, projection="ortho", focus=None, margin=1.15):
    """Временная камера (вне графа сцены), кадрирующая сцену с вида масок. Звать внутри
    `in_lib_axes`."""
    with _axes.using(scene):
        вид = make_view(view if isinstance(view, str) else "view", view, projection)
    return _виды_либы._camera(scene, вид, focus, float(aspect), margin)


_NAMED_SETS = {
    "quad": PRESETS[4],
    "sides": SIX,
    "sides_and_corners": SIX + tuple(
        f"iso_{depth}_{side}_{height}" for depth in ("front", "back")
        for side in ("left", "right") for height in ("top", "bottom")),
}
MAX_SHOTS = 14


def _list_words(text):
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace = ","
    lexer.whitespace_split = True
    lexer.quotes = '"'
    lexer.escape = lexer.commenters = ""
    try:
        return [word for value in lexer if (word := value.strip())]
    except ValueError:
        raise ValueError('unclosed quote in shot list; use views=\'camera:"Cam, close", iso\'') from None


def shot_views(views):
    """Селекторы видов: камера с префиксом, пресет или направление фасада."""
    shots = []
    for token in _list_words(views) if isinstance(views, str) else views:
        if not isinstance(token, str):
            name, direction = token
            shots.append(("direction", (str(name), view_direction(direction))))
        elif token.startswith("camera:") and token[7:].strip():
            shots.append(("camera", token[7:].strip()))
        else:
            for view in _NAMED_SETS.get(token.casefold(), (token,)):
                if view not in VIEWS:
                    raise ValueError(f"unknown view {token!r}; use front, iso, quad, sides, sides_and_corners "
                                     "or camera:Cam")
                shots.append(("view", view))
    return shots


def select_shots(scene, camera, views, default, *, active=True):
    """Разрешить весь список на одной сцене до рендера. Камеры возвращаются узлами."""
    view_shots = shot_views(views)
    if not camera and not view_shots:
        node = scene.active_camera() if active else None
        if node is not None:
            return [("camera", node)]
        view_shots = shot_views(default)
    by_name = {}
    if camera or any(kind == "camera" for kind, _ in view_shots):
        for node in scene.cameras():
            by_name.setdefault(node.name, node)
    names = ([camera] if camera in by_name else _list_words(camera)) if camera else []
    shots = [("camera", name) for name in names] + view_shots
    if not shots:
        raise ValueError("give a camera name or a view, such as front or iso")
    unique = list(dict.fromkeys(shots))
    if len(unique) > MAX_SHOTS:
        raise ValueError(f"at most {MAX_SHOTS} shots per request, got {len(unique)}")
    resolved = []
    for kind, value in unique:
        if kind == "camera":
            if value not in by_name:
                known = ", ".join(sorted(by_name)[:20]) or "none"
                raise ValueError(f"no camera named {value!r} in the scene; cameras: {known}. "
                                 "Use camera='Cam' or views='camera:Cam, front'.")
            value = by_name[value]
        resolved.append((kind, value))
    return resolved


def shot_label(shot):
    kind, value = shot
    return "camera " + value.name if kind == "camera" else value[0] if kind == "direction" else value


def shot_view_set(shots, projection):
    """Коллаж либы с временными видами и съёмкой настоящими камерами."""
    views = []
    for kind, value in shots:
        if kind == "camera":
            views.append(_m.View(shot_label((kind, value)), camera=value))
        elif kind == "direction":
            views.append(make_view(*value, projection=projection))
        else:
            views.append(make_view(value, projection=projection))
    return _m.ViewSet(views)
