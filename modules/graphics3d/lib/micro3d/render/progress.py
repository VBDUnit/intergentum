# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.progress — наблюдатель хода рендера: доля готового и промежуточный кадр (ТЗ_ПРОГРЕСС).

Один наблюдатель на все рендеры: `on_progress(доля, ход)`; `ход` — `RenderProgress` (сколько готово,
из скольких, в каких единицах; `frame()` — кадр по запросу). Наблюдатель зовётся только в главном
процессе рендера; без наблюдателя здесь не создаётся ничего. Исключение наблюдателя едет носителем
`ObserverStop` (наследник `BaseException` — откат параллели его не ловит) и снимается `surfacing()`.
"""
import array as _array
import math as _math
import contextlib as _contextlib

from ..core.errors import MalformedError
from .elements import ElementBuffer
from .ids import RenderResult


class ObserverStop(BaseException):
    """Носитель исключения наблюдателя через раннер и пул (снимается `surfacing`)."""

    def __init__(self, error):
        BaseException.__init__(self, error)
        self.error = error


@_contextlib.contextmanager
def surfacing():
    """Исключение наблюдателя — наружу самим собой (без носителя)."""
    try:
        yield
    except ObserverStop as s:
        raise s.error from None


def check_every(every):
    """`progress_every`: None | целое ≥ 1 (раз в N единиц) | дробь 0 < f ≤ 1 (раз в долю f)."""
    if every is None:
        return None
    if isinstance(every, bool) or not isinstance(every, (int, float)):
        raise MalformedError("progress_every: an integer ≥ 1 or a fraction 0 < f ≤ 1")
    if isinstance(every, int):
        if every < 1:
            raise MalformedError("progress_every: an integer ≥ 1 or a fraction 0 < f ≤ 1")
    elif not (0.0 < every <= 1.0):
        raise MalformedError("progress_every: an integer ≥ 1 or a fraction 0 < f ≤ 1")
    return every


def _step(every, total):
    """Шаг вызовов в единицах: раз в N или раз в долю от `total` (не меньше одной единицы)."""
    if every is None:
        return 1
    if isinstance(every, int):
        return every
    if not total:
        return 1                                   # всего не знает никто (прогрессивный по seconds=)
    return max(1, int(_math.ceil(every * total - 1e-9)))


class RenderProgress:
    """Ход рендера для наблюдателя `on_progress(доля, ход)`: `done` из `total` единиц `unit`
    ("tiles" — тайлы кадра, "passes" — проходы прогрессивного, "views" — ракурсы куба / проходы
    глубины резкости, "stages" — этапы SVG и проходы рендера на видеокарте); `pass_index` — номер
    прохода (прогрессивный); `fraction` — доля готового (None, если всего не знает никто). У тайлов — координаты
    `(x0, y0, x1, y1)` в пикселях кадра (x1, y1 — не включая): `tiles` — готовые в порядке готовности,
    `new_tiles` — готовые с прошлого вызова, `active` — в работе сейчас (у пула — посланные воркерам,
    в одном процессе — следующий). `tile_size` — номинальная сторона тайла в пикселях до обрезания
    краем кадра (None для хода без тайлов). `frame()` — промежуточный кадр `RenderResult` по запросу (лениво;
    у тайлов — готовые тайлы на месте, прочие — фон; у прогрессивного — накопленный свод, тот же, что
    `render_progressive(passes=k+1)`; None, где кадра нет); `frame(brackets=True)` — тот же кадр с
    уголками-рамками вокруг тайлов в работе на элементе color (по умолчанию уголков нет). Ход живёт
    только во время вызова наблюдателя: `frame()` после возврата — `MalformedError`."""
    __slots__ = ("done", "total", "unit", "pass_index", "tiles", "new_tiles", "active", "tile_size", "_make", "_live",
                 "_frame", "_h")

    def __init__(self, done, total, unit, make=None, pass_index=None, tiles=(), new_tiles=(), active=(),
                 h=None, *, tile_size=None):
        self.done = done
        self.total = total
        self.unit = unit
        self.pass_index = pass_index
        self.tiles = tuple(tiles)
        self.new_tiles = tuple(new_tiles)
        self.active = tuple(active)
        self.tile_size = tile_size
        self._make = make
        self._live = True
        self._frame = None
        self._h = h

    @property
    def fraction(self):
        return (self.done / float(self.total)) if self.total else None

    def frame(self, brackets=False, bracket_color=(1.0, 1.0, 1.0, 1.0)):
        """Промежуточный кадр (`RenderResult`) или None; строится при первом вызове, платит существо
        процесса рендера (копия плоскостей). `brackets=True` — копия с уголками вокруг `active` на
        элементе color (цвет — `bracket_color`, RGBA в единицах элемента)."""
        if not self._live:
            raise MalformedError("RenderProgress.frame: progress lives only during the observer call")
        if self._frame is None and self._make is not None:
            self._frame = self._make()
            self._make = None
        if brackets and isinstance(self._frame, RenderResult) and self.active:
            return draw_brackets(self._h, self._frame, self.active, bracket_color)
        return self._frame

    def __repr__(self):
        return "RenderProgress(%s/%s %s)" % (self.done, self.total, self.unit)


def draw_brackets(h, res, rects, color=(1.0, 1.0, 1.0, 1.0)):
    """Уголки-рамки вокруг тайлов `rects` на копии элемента color результата `res` (прочие элементы —
    те же буферы). Сторона уголка — четверть меньшей стороны тайла (от 2 пикселей), толщина — пиксель.
    → новый `RenderResult`; работа и кортизол копии — на существе `h`."""
    if "color" not in res:
        return res
    buf = res["color"]
    el = buf.element
    W, H = buf.width, buf.height
    c = el.comps
    src = buf.data
    h.stress()
    h.stress_amount(len(src) / 1024.0 + len(rects))
    a = h.alloc_array(src.typecode, len(src), 0)
    a[:] = src
    col = tuple(color[:c]) + (1.0,) * max(0, c - len(color))

    def put(x, y):
        if 0 <= x < W and 0 <= y < H:
            i = (y * W + x) * c
            a[i:i + c] = _array.array(src.typecode, col)
    for (x0, y0, x1, y1) in rects:
        L = max(2, min(x1 - x0, y1 - y0) // 4)
        xr, yb = x1 - 1, y1 - 1
        for k in range(L):
            for (x, y) in ((x0 + k, y0), (x0, y0 + k), (xr - k, y0), (xr, y0 + k),
                           (x0 + k, yb), (x0, yb - k), (xr - k, yb), (xr, yb - k)):
                put(x, y)
    out = RenderResult((n, (ElementBuffer(el, W, H, {el.name: a}) if n == "color" else b)) for n, b in res.items())
    return out


def notify(observer, p):
    """Позвать наблюдателя; его исключение — носителем `ObserverStop`; ход гаснет после вызова."""
    try:
        observer(p.fraction, p)
    except ObserverStop:                           # вложенный наблюдатель (текст над кадром) — уже носитель
        raise
    except BaseException as e:                     # noqa: BLE001 — любое: так вызывающий останавливает рендер
        raise ObserverStop(e)
    finally:
        p._live = False


class ProgressWatch:
    """Наблюдатель хода одного рендера (главный процесс): функция `observer`, частота `every`,
    имена элементов промежуточного кадра `names`. Тайлам — `bind` (вызов на готовый тайл),
    ракурсам/этапам — `step`."""
    __slots__ = ("observer", "every", "names")

    def __init__(self, observer, every=None, names=("color",)):
        if not callable(observer):
            raise MalformedError("on_progress: a function (fraction, progress)")
        self.observer = observer
        self.every = check_every(every)
        self.names = tuple(names)

    def bind(self, h, fb, tiles, tile_size):
        """→ `on_tile(rect, active)` для раннера: готовый тайл кадра `fb` (из списка `tiles`) и тайлы
        в работе."""
        total = len(tiles)
        step = _step(self.every, total)
        done = set()
        last = [0]
        names = self.names
        observer = self.observer

        order = []

        def on_tile(rect, active=()):
            r = tuple(rect)
            if r not in done:
                done.add(r)
                order.append(r)
            n = len(done)
            if n - last[0] >= step or (n == total and last[0] != n):
                new = order[last[0]:]
                last[0] = n
                notify(observer, RenderProgress(n, total, "tiles", lambda: tile_frame(h, fb, names, done),
                                                tiles=order, new_tiles=new,
                                                active=(tuple(a) for a in active), h=h, tile_size=tile_size))
        return on_tile

    def step(self, done, total, unit):
        """Ракурс/этап готов (кадра нет)."""
        if done == total or done % _step(self.every, total) == 0:
            notify(self.observer, RenderProgress(done, total, unit))


def tile_frame(h, fb, names, rects):
    """Промежуточный кадр тайлового рендера: копии плоскостей элементов `names` кадра `fb` — готовые
    тайлы `rects` на месте, прочие пиксели — заливка элемента (фон). Работа и кортизол копий — на
    существе `h` процесса рендера."""
    W, H = fb.width, fb.height
    npx = W * H
    els = [fb.elements[n] for n in names if n in fb.elements]
    h.stress()
    h.stress_amount(npx * max(1, len(els)) / 256.0)
    rows = [(x0, x1, y) for (x0, y0, x1, y1) in rects for y in range(y0, y1)]
    planes = {}
    out = []
    for el in els:
        for pn, tc, cnt, clear in el.planes(npx):
            c = cnt // npx if npx else 0
            a = h.alloc_array(tc, cnt, 0)
            cl = tuple(clear) if len(clear) == c else tuple(clear[:1]) * c
            if npx and any(v != 0 for v in cl):
                a[:] = _array.array(tc, cl) * npx
            src = fb.planes[pn]
            s = src if isinstance(src, memoryview) else memoryview(src)
            with memoryview(a) as d:
                for x0, x1, y in rows:
                    b = (y * W + x0) * c
                    e = (y * W + x1) * c
                    d[b:e] = s[b:e]
            if s is not src:
                s.release()
            planes[pn] = a
        out.append((el.name, ElementBuffer(el, W, H, planes)))
    return RenderResult(out)
