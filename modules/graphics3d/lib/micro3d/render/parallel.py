# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.parallel — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import ParallelFallbackWarning, WorkerLostError
from .framebuffer import (Framebuffer)
from .planes import (Planes)





# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: runner {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `runner`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept runner --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _tiles(width, height, tile):
    """Разбивка кадра на тайлы [x0,y0,x1,y1] (§11.1)."""
    for y0 in range(0, height, tile):
        y1 = min(y0 + tile, height)
        for x0 in range(0, width, tile):
            x1 = min(x0 + tile, width)
            yield (x0, y0, x1, y1)


#: элементов (треугольников, рёбер, примитивов) на элемент работы фазы подготовки — свойство
#: ДАННЫХ, не машины (АРХ §21.4 п.7): результат не зависит от числа процессов, считавших его.
#: 1024 — десятки элементов работы уже у сцены в 30 тыс. треугольников (есть чем занять 16+
#: процессов), а цена сообщения элемента (~0.1 мс) — единицы процентов его работы.
PREP_CHUNK = 1024


def chunks(count, size=PREP_CHUNK):
    """Диапазоны [a, b) по `size` элементов: гранулярность фаз подготовки."""
    return [(a, min(a + size, count)) for a in range(0, count, size)]


# ошибки, при которых откатываемся с параллели на 1 процесс (главная — Windows/macOS
# spawn без `if __name__=='__main__':` — воркер умирает на старте → WorkerLostError)
_MP_FALLBACK_ERRORS = (WorkerLostError, RuntimeError, OSError)   # BrokenProcessPool — RuntimeError


class TileRunner:
    """
    ИСПОЛНИТЕЛЬ ФАЗ ТАЙЛОВ для всех растровых проходов (рендер мешей и цепочка постпроцессоров,
    АРХ §21.1 п.6): один интерфейс, два способа — пул на общей памяти или один процесс.
    `frame` — кадр под тайлы (страх до работы); `run` — фаза: ТА ЖЕ функция тайла
    `tile_fn(job, fb, фаза, rect, h) → отчёт` либо воркерами пула, либо в главном; `finish` —
    кадр в память процесса (одна копия). Неудача старта или смерть воркера — откат на один
    процесс с предупреждением: кадр копируется в память процесса, фаза повторяется в главном
    (тайлы пишут каждый свой пиксель — повтор безопасен).
    Пул: переданный (`pool=`) или временный на `workers` (закрывается в `close`).
    """
    __slots__ = ("pool", "_own", "parallel", "_prep")

    def __init__(self, workers=1, pool=None):
        self._own = pool is None and workers > 1
        if pool is None and workers > 1:
            from .pool import RenderPool           # процессы — внешняя среда, лениво (ТЗ_ЛИНТЕР п.4)
            pool = RenderPool(workers)
        self.pool = pool
        self.parallel = self.pool is not None
        self._prep = []

    def planes(self, h, specs):
        """Плоскости выходов ПОДГОТОВКИ (пакет, BVH, корзины — АРХ §21.4): в параллели — в общей
        памяти (фазы пишут прямо в них, тайлы читают их по ссылке, без копий), в одном процессе —
        обычные массивы. Живут до конца рендера: `close` раннера их освобождает (поля владельцев
        → None)."""
        p = Planes(h, specs, backend="shm" if self.parallel else "array")
        self._prep.append(p)
        return p

    def frame(self, h, width, height, background, planes=(), samples=1):
        """Кадр — СТРАХ ДО РАБОТЫ (§5): кортизол всех плоскостей при аллокации — абсурдный кадр
        гаснет здесь, до подготовки ядра."""
        fb = Framebuffer(h, width, height, backend="shm" if self.parallel else "array",
                         planes=planes)
        try:
            fb.clear(*background)
        except BaseException:
            fb.close_shm()
            raise
        return fb

    def run(self, h, tile_fn, job, tiles, fb, on_tile=None):
        """Одна фаза по всем тайлам → (кадр, отчёты тайлов). У пула — аванс-заряд честной цены всех
        тайлов в главном ДО раздачи (§11.5): субзвери воркеров — лишь предохранители (×10 цены
        тайла), авторитет — главный. `on_tile(rect, active)` — наблюдатель хода (ТЗ_ПРОГРЕСС): в главном,
        после готового тайла, `active` — тайлы в работе; None — прежний путь без проверки на тайл."""
        if self.parallel and fb.shared:
            tc = getattr(job, "tile_cost", None)
            for rect in tiles:
                h.stress()
                h.stress_amount(tc(rect) if tc else (rect[3] - rect[1]) * (1.0 + (rect[2] - rect[0]) / 256.0))
            try:
                return fb, self.pool.run(h, tile_fn, job, [tiles], frame=fb, on_tile=on_tile)
            except _MP_FALLBACK_ERRORS as e:   # spawn без __main__, смерть воркера → откат
                _mp_fallback_warn(e)
                self.parallel = False
                for p in self._prep:           # подготовка — тоже в память процесса (поля
                    p.to_local()               # владельцев перепривязываются сами)
                fb = fb.to_local()
        if on_tile is None:
            return fb, [tile_fn(job, fb, 0, rect, h) for rect in tiles]
        reports = []
        for i, rect in enumerate(tiles):
            reports.append(tile_fn(job, fb, 0, rect, h))
            on_tile(rect, tiles[i + 1:i + 2])          # в работе — следующий
        return fb, reports

    def finish(self, fb):
        return fb.to_local()

    def close(self):
        prep = self._prep
        self._prep = []
        for p in prep:
            p.release()
        if self._own and self.pool is not None:
            self.pool.close()
        self.pool = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _mp_fallback_warn(exc):
    _warnings.warn(
        "micro3d: параллельный рендер не запустился (%s); откат на workers=1. "
        "На Windows/macOS вызовы render(..., workers>1) должны быть ВНУТРИ "
        "`if __name__ == '__main__':` (multiprocessing spawn реимпортирует скрипт)."
        % type(exc).__name__, ParallelFallbackWarning, stacklevel=3)
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: runner }
