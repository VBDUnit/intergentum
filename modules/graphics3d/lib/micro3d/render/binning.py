# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.binning — раскладка элементов по тайлам кадра фазами пула (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §21.4 п.5).

Элементы (треугольники сканлайна, примитивы оверлеев) режутся на диапазоны, размер которых зависит
только от числа элементов (`parallel.chunks`, не больше `BIN_RANGES` диапазонов) — не от воркеров. Две фазы раннера:

  * счёт — диапазон считает свои попадания в каждый тайл (плоскость `cnt`: диапазон × тайл);
  * запись — диапазон кладёт свои номера в корзины со своего смещения (плоскости `bins`, `boff`).

Между фазами главный считает только суммы по диапазонам и их префикс (O(диапазонов) + C-сумма).
Тайл читает свои отрезки всех диапазонов по порядку — порядок элементов в тайле = порядок исходного
массива (z-тест сканлайна тот же, что при последовательной раскладке).
"""
import array as _array

from .parallel import PREP_CHUNK, TileRunner, chunks
from ..core.errors import AbstractMethodError

# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: binning {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `binning`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept binning --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#: не больше стольких диапазонов у раскладки: тайл читает по отрезку из каждого (O(диапазонов)
#: на тайл), а счёт — плоскость диапазон × тайл
BIN_RANGES = 64


class BinJob:
    """
    База задания раскладки: сетка тайлов в пикселях сэмплов (`width`, `height`, сторона `ts`) и
    `cover(i)` — прямоугольник тайлов элемента i (bx0, bx1, by0, by1) включительно или None.
    Наследник даёт `cover` и данные для него; `WEIGHTED = True` + `weight(i)` — ещё и цена
    элемента (сумма по тайлу — `TileBins.cost`). Между фазами задание знает `cnt` (плоскость
    счёта — по ссылке).
    """
    __slots__ = ("width", "height", "ts", "tx", "ty", "cnt")
    WEIGHTED = False

    def grid(self, width, height, ts):
        self.width = width; self.height = height; self.ts = ts
        self.tx = -(-width // ts); self.ty = -(-height // ts)
        self.cnt = None

    def cover(self, i):
        raise AbstractMethodError()

    def tile_cost(self, item):
        return (item[2] - item[1]) / 64.0 + 4.0


def _bin_count(job, out, phase, item, h):
    """Фаза счёта, диапазон (r, i0, i1): попадания его элементов в каждый тайл → строка r плоскости
    `cnt`."""
    r, i0, i1 = item
    tx = job.tx
    T = tx * job.ty
    h.stress()
    h.stress_amount((i1 - i0) / 64.0)
    loc = [0] * T
    wt = [0.0] * T if job.WEIGHTED else None
    cover = job.cover
    for i in range(i0, i1):
        c = cover(i)
        if c is None:
            continue
        bx0, bx1, by0, by1 = c
        w = job.weight(i) if wt is not None else 0.0
        for by in range(by0, by1 + 1):
            row = by * tx
            for bx in range(bx0, bx1 + 1):
                loc[row + bx] += 1
                if wt is not None:
                    wt[row + bx] += w
    out.planes["cnt"][r * T:(r + 1) * T] = _array.array("I", loc)
    if wt is not None:
        out.planes["cost"][r * T:(r + 1) * T] = _array.array("d", wt)


def _bin_write(job, out, phase, item, h):
    """Фаза записи, диапазон (r, i0, i1, база): смещения его отрезков в тайлах (строка r плоскости
    `boff`, T+1 чисел) и номера элементов в корзины."""
    r, i0, i1, base = item
    tx = job.tx
    T = tx * job.ty
    cnt = job.cnt
    boff = out.planes["boff"]; bins = out.planes["bins"]
    h.stress()
    h.stress_amount((i1 - i0) / 64.0 + T / 256.0)
    cur = [0] * T
    acc = base
    row0 = r * (T + 1)
    for k in range(T):
        cur[k] = acc
        acc += cnt[r * T + k]
    boff[row0:row0 + T] = _array.array("I", cur)
    boff[row0 + T] = acc
    cover = job.cover
    for i in range(i0, i1):
        c = cover(i)
        if c is None:
            continue
        bx0, bx1, by0, by1 = c
        for by in range(by0, by1 + 1):
            row = by * tx
            for bx in range(bx0, bx1 + 1):
                k = row + bx
                bins[cur[k]] = i
                cur[k] += 1


class TileBins:
    """Результат раскладки: `bins` (номера элементов), `boff` (диапазон × (T+1) смещений), число
    диапазонов `ranges`, сетка. Picklable — едет в задании тайлов (плоскости — ссылками)."""
    __slots__ = ("bins", "boff", "cost_rt", "ranges", "tx", "ty", "ts")

    def spans(self, bi):
        """Отрезки корзины тайла bi: [(lo, hi)] по диапазонам — в порядке исходного массива."""
        T1 = self.tx * self.ty + 1
        boff = self.boff
        out = []
        for r in range(self.ranges):
            lo = boff[r * T1 + bi]; hi = boff[r * T1 + bi + 1]
            if hi > lo:
                out.append((lo, hi))
        return out

    def count(self, bi):
        T1 = self.tx * self.ty + 1
        boff = self.boff
        return sum(boff[r * T1 + bi + 1] - boff[r * T1 + bi] for r in range(self.ranges))

    def cost(self, bi):
        """Сумма весов элементов тайла bi (только у взвешенной раскладки)."""
        T = self.tx * self.ty
        c = self.cost_rt
        return sum(c[r * T + bi] for r in range(self.ranges))

    def tile_index(self, x0_px, y0_px, tile):
        """Номер тайла по левому верхнему пикселю (в пикселях кадра) и стороне тайла (пиксели)."""
        return (y0_px // tile) * self.tx + x0_px // tile


def bin_tiles(runner, h, job, count):
    """Разложить `count` элементов задания `job` (наследник `BinJob`) по тайлам фазами раннера.
    → `TileBins` (плоскости — раннера: живут до конца рендера; без раннера — у результата)."""
    runner = runner or TileRunner(1)      # без раннера рендера — свой, не закрываемый: плоскости
                                          # остаются у результата
    T = job.tx * job.ty
    rng = chunks(count, max(PREP_CHUNK, -(-count // BIN_RANGES)))
    R = len(rng)
    h.bits_cost(R * T, 40)
    cp = runner.planes(h, [("cnt", "I", R * T, (0,))]
                       + ([("cost", "d", R * T, (0.0,))] if job.WEIGHTED else []))
    if rng:
        runner.run(h, _bin_count, job, [(r, a, b) for r, (a, b) in enumerate(rng)], cp)
    cnt = cp["cnt"]
    h.stress()
    h.stress_amount(R * T / 4096.0)                  # суммы строк — C-суммой, префикс — по R
    base = []
    acc = 0
    for r in range(R):
        base.append(acc)
        acc += sum(cnt[r * T:(r + 1) * T])
    bp = runner.planes(h, [("bins", "I", acc, (0,)), ("boff", "I", R * (T + 1), (0,))])
    job.cnt = cnt
    if rng:
        runner.run(h, _bin_write, job, [(r, a, b, base[r]) for r, (a, b) in enumerate(rng)], bp)
    job.cnt = None
    tb = TileBins()
    tb.ranges = R; tb.tx = job.tx; tb.ty = job.ty; tb.ts = job.ts
    bp.bind(tb, ("bins", "boff"))
    if job.WEIGHTED:                      # цены тайлов нужны до конца рендера — плоскость остаётся
        tb.cost_rt = cp["cost"]
    else:
        tb.cost_rt = None
        cp.release()
    return tb
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: binning }
