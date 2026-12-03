# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.views — набор ракурсов `ViewSet`: «вид со всех сторон» (АРХ_СВЕТ_КАМЕРЫ §6, решение
Дмитрия: не камера, а набор видов в самой либе).

Вид — данные: имя, направление взгляда (имя пресета `scene.cameras.view_rotation` или вектор) и
проекция (ортография | перспектива). `render_views` снимает каждый вид временной камерой (узел вне
графа сцены — сцена не меняется), кадрирует всю сцену (или `focus=`) тем же `fit_position`, что
`frame_object`; у ортографических противоположных видов — общая высота кадра (масштаб сравним).
Итог `ViewSetResult`: кадры видов (`RenderResult`), коллаж с подписями видов (текст 2D, шрифт
подписей) и общий манифест: короткое имя грани → полное имя и пиксели в каждом виде.
"""
import math

from ..core.errors import MalformedError
from ..core.linalg import Quat, Vec3
from ..core.names import LABEL_FONT
from ..image.text import draw_text, size_for_cap
from .background import MARKUP_BACKGROUND
from .camera import FRAME_MARGIN, fit_position
from .cube import shared_pool
from .framebuffer import Framebuffer
from .modes import mode as resolve_mode
from .renderer import ProjectionRenderer, RaycastRenderer, Renderer
from ..scene.cameras import (CORNER_VIEWS, SIDE_VIEWS, Camera, OrthographicCamera, PerspectiveCamera,
                             view_direction, view_rotation)
from ..scene.entity import Node

PROJECTIONS = ("ortho", "persp")
#: угол перспективных видов (вертикальный), рад
VIEW_FOV = math.radians(40.0)
#: высота прописной подписи вида, px; полоса подписи — 2 высоты
VIEW_LABEL_CAP = 10
_INK = (0.95, 0.95, 0.95)


class View:
    """Один вид: имя, направление взгляда (единичный вектор), поворот камеры, проекция. `direction`/`rotation` —
    в каноне («Y вверх»); в осях сцены — `frame(axes)` (АРХ_ОСИ: пресет — по правилу имён, вектор — координаты
    буквально, верх кадра — вертикаль сцены). `camera=` задаёт узел камеры сцены со своей оптикой и позой."""
    __slots__ = ("name", "direction", "rotation", "projection", "_preset", "camera")

    def __init__(self, name, direction=None, projection="ortho", *, camera=None):
        if projection not in PROJECTIONS:
            raise MalformedError("view projection: %s" % "|".join(PROJECTIONS))
        self.name = str(name)
        self.projection = projection
        self.camera = camera
        if camera is not None:
            if not isinstance(camera, Node) or not isinstance(camera.payload, Camera):
                raise MalformedError("view camera: use a camera node")
            self.direction = self.rotation = self._preset = None
            return
        preset = direction if direction is not None else name
        if isinstance(preset, str):
            self.direction = view_direction(preset)
            self.rotation = view_rotation(preset)
            self._preset = preset
        else:
            try:
                d = Vec3(*preset).normalized()
            except (TypeError, ValueError):
                raise MalformedError("view direction: a preset name or a vector (x, y, z)") from None
            if d.length() == 0.0:
                raise MalformedError("view direction: a non-zero vector")
            self.direction = (d.x, d.y, d.z)
            self.rotation = _look(d)
            self._preset = None

    def frame(self, axes):
        """(направление, поворот камеры) в осях сцены."""
        if self.camera is not None:
            raise MalformedError("view frame: an explicit scene camera supplies its own pose")
        if axes is None or axes.identity:
            return self.direction, self.rotation
        if self._preset is not None:
            return view_direction(self._preset, axes), view_rotation(self._preset, axes)
        dc = axes.inv_vector(Vec3(*self.direction))             # вектор — буквально; верх — по вертикали
        return self.direction, axes.quat * _look(dc)

    def __repr__(self):
        return "View(%r, %s)" % (self.name, self.projection)


def _look(d):
    """Поворот камеры по направлению в каноне: верх кадра +Y, у почти вертикального взгляда — ∓Z (как пресеты)."""
    up = Vec3(0.0, 1.0, 0.0) if abs(d.y) < 0.999 else Vec3(0.0, 0.0, -1.0 if d.y < 0 else 1.0)
    return Quat.look_rotation(d, up)


class ViewSet:
    """Список видов (порядок — порядок коллажа). Элементы: `View`, имя пресета или кортеж
    (имя, направление, проекция). Пресеты: `sides()`, `sides_and_corners(corners=)`."""
    __slots__ = ("views",)

    def __init__(self, views):
        out = []
        for v in views:
            if isinstance(v, View):
                out.append(v)
            elif isinstance(v, str):
                out.append(View(v))
            else:
                out.append(View(*v))
        if not out:
            raise MalformedError("ViewSet: empty set")
        if len({v.name for v in out}) != len(out):
            raise MalformedError("ViewSet: view names repeat")
        self.views = tuple(out)

    @classmethod
    def sides(cls):
        """6 сторон — ортография (как вьюпорты Макса)."""
        return cls([View(n) for n in SIDE_VIEWS])

    @classmethod
    def sides_and_corners(cls, corners="ortho"):
        """6 сторон + 8 углов изометрии; углы — ортографией или перспективой (`corners`)."""
        return cls([View(n) for n in SIDE_VIEWS] + [View(n, projection=corners) for n in CORNER_VIEWS])

    def __iter__(self):
        return iter(self.views)

    def __len__(self):
        return len(self.views)


class ViewSetResult:
    """Итог `render_views`: `frames` {вид: RenderResult}, `cameras` {вид: узел камеры (вне сцены)},
    `collage` (Framebuffer: сетка `grid` = (столбцы, строки), над ячейкой — подпись вида высотой
    `label_height`), `main` — имя элемента кадра в коллаже, `manifest` {короткое имя грани:
    {"name", "node", "views": {вид: пикселей}}}, `order` — порядок видов."""
    __slots__ = ("frames", "cameras", "collage", "grid", "label_height", "main", "manifest", "order")


def _renderer(r):
    if isinstance(r, Renderer):
        return r
    if r == "raycast":
        return RaycastRenderer()
    if r == "projection":
        return ProjectionRenderer()
    raise MalformedError("renderer: 'raycast' | 'projection' | Renderer")


def _camera(scene, view, focus, aspect, margin):
    """Временная камера вида (узел вне графа сцены), кадрирующая сцену или `focus`; поворот — в осях сцены."""
    cam = OrthographicCamera() if view.projection == "ortho" else PerspectiveCamera(fov_y=VIEW_FOV)
    q = view.frame(scene.axes)[1]
    fwd = q.rotate(Vec3(0.0, 0.0, -1.0)); right = q.rotate(Vec3(1.0, 0.0, 0.0)); up = q.rotate(Vec3(0.0, 1.0, 0.0))
    pos = fit_position(scene, focus, cam, fwd, right, up, aspect, margin, "tight")
    return Node(scene, -1, "<view %s>" % view.name, cam, pos, q)


def view_cameras(scene, views, focus, aspect, margin=FRAME_MARGIN):
    """Resolve the actual cameras, including the shared scale of opposite views."""
    cams = {v.name: v.camera if v.camera is not None else _camera(scene, v, focus, aspect, margin)
            for v in views}
    ortho = [v for v in views if v.camera is None and v.projection == "ortho"]
    dirs = {v.name: v.frame(scene.axes)[0] for v in ortho}
    # ортография: противоположные виды — общая высота кадра (масштаб сравним)
    for v in ortho:
        for u in ortho:
            if u is not v and sum(a * b for a, b in zip(dirs[u.name], dirs[v.name])) < -0.999999:
                a, b = cams[v.name].payload, cams[u.name].payload
                a.height = b.height = max(a.height, b.height)
    return cams


def render_views(scene, views=None, mode="face_markup", width=256, height=256, renderer="raycast",
                 focus=None, columns=None, margin=FRAME_MARGIN, title="", **kw):
    """Снять набор видов (по умолчанию `ViewSet.sides()`) режимом `mode` (по умолчанию — разметка
    граней: коллаж и манифест для агента; None — обычный кадр). `**kw` — аргументы рендера.
    `title` — общая подпись над коллажем, под тем же бюджетом, без второй копии холста.
    → `ViewSetResult`. Сцена не меняется (камеры временные)."""
    views = ViewSet.sides() if views is None else (views if isinstance(views, ViewSet) else ViewSet(views))
    R = _renderer(renderer)
    w = max(1, int(width)); ht = max(1, int(height))
    n = len(views)
    if not isinstance(title, str):
        raise MalformedError("render_views.title: a string")
    with scene._process(log_px=n * w * ht) as h:     # один процесс на N кадров: холст — весь набор
        h.stress()
        h.bits_cost(n, 16)
        h.stress_amount(n * w * ht / 1024.0)          # заряд за все кадры — до первого (§8)
        cols, rows, cw, ch = _collage_layout(n, w, ht, columns, bool(title))
        h.bits_cost(cw * ch, 30)
        # Reserve the eventual canvas while frames are alive: RGBA fp32 + depth fp32.
        # Otherwise a large batch could spend its budget before discovering its collage cannot fit.
        reserved = h.charge(cw * ch * 20)
        own = None
        try:
            aspect = w / float(ht)
            cams = view_cameras(scene, views, focus, aspect, margin)
            if mode is None:                               # кадр вида — всегда путь элементов (RenderResult)
                kw = dict(kw, elements=list(dict.fromkeys(list(kw.get("elements") or ()) + ["color"])))
            own = shared_pool(kw)
            if own is not None:
                kw = dict(kw, pool=own)
            with R.batch():
                frames = {v.name: R.render(scene, cams[v.name], w, ht, mode=mode, **kw) for v in views}
        finally:
            h.release(reserved)
            if own is not None:
                own.close()
        res = ViewSetResult()
        res.frames = frames
        res.cameras = cams
        res.order = tuple(v.name for v in views)
        res.main = resolve_mode(mode).main if mode is not None else "color"
        res.manifest = _manifest(res)
        _collage(res, scene, w, ht, columns, h, title)
        return res


def _manifest(res):
    out = {}
    for name in res.order:
        man = getattr(res.frames[name], "manifest", None) or {}
        for e in man.values():
            px = e.get("pixels", 0)
            if not px:
                continue
            rec = out.setdefault(e["short"], {"name": e["name"], "node": e.get("node"), "views": {}})
            rec["views"][name] = rec["views"].get(name, 0) + px
    return out


def _collage_layout(n, w, ht, columns, titled=False):
    cols = int(columns) if columns else int(math.ceil(math.sqrt(n * ht / float(w))))
    cols = max(1, min(n, cols))
    rows = (n + cols - 1) // cols
    return cols, rows, cols * w, rows * (ht + 2 * VIEW_LABEL_CAP) + (2 * VIEW_LABEL_CAP if titled else 0)


def _collage(res, scene, w, ht, columns, h, title=""):
    cols, rows, CW, CH = _collage_layout(len(res.order), w, ht, columns, bool(title))
    lh = 2 * VIEW_LABEL_CAP
    band = lh if title else 0
    fb = Framebuffer(h, CW, CH)
    fb.clear(*MARKUP_BACKGROUND)
    col = fb.color
    br, bg, bb = MARKUP_BACKGROUND[:3]
    fam, var = LABEL_FONT
    size = size_for_cap(scene.fonts, fam, var, VIEW_LABEL_CAP, h)
    if title:
        draw_text(col, CW, CH, VIEW_LABEL_CAP // 2, int(1.5 * VIEW_LABEL_CAP), title, _INK,
                  scene.fonts, fam, var, size, h)
    for k, name in enumerate(res.order):
        x0 = (k % cols) * w; y0 = band + (k // cols) * (ht + lh)
        el = res.frames[name][res.main]
        data = el.data
        h.stress()
        h.stress_amount(w * ht / 1024.0)
        for y in range(ht):
            row = ((y0 + lh + y) * CW + x0) * 4
            src = y * w * 4
            if min(data[src + 3:src + w * 4:4]) == 1.0:          # строка непрозрачна — копия срезом
                col[row:row + w * 4] = data[src:src + w * 4]
                continue
            for x in range(w):
                s = src + x * 4; d = row + x * 4
                a = data[s + 3]
                col[d] = data[s] * a + br * (1.0 - a)
                col[d + 1] = data[s + 1] * a + bg * (1.0 - a)
                col[d + 2] = data[s + 2] * a + bb * (1.0 - a)
                col[d + 3] = 1.0
        draw_text(col, CW, CH, x0 + VIEW_LABEL_CAP // 2, y0 + int(1.5 * VIEW_LABEL_CAP), name, _INK,
                  scene.fonts, fam, var, size, h)
    res.collage = fb
    res.grid = (cols, rows)
    res.label_height = lh
