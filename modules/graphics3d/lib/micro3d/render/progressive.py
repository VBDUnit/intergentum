# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.progressive — прогрессивный режим «N проходов / N секунд» (АРХ_РЕНДЕРЕРЫ §4, §4.1; ТЗ Р6).

Проход k — обычный кадр растрового рендерера с номером прохода k в пакете (зерно сэмпла,
джиттер ядра лучей): проход при данном k всегда один и тот же. Итог — свод проходов: элементы
с фильтром MEAN — среднее (сумма в float64), прочие — первого прохода. Останов — по числу проходов
или ПОСЛЕ прохода, когда суммарное время ≥ `seconds` (что раньше; хотя бы один проход). Пул
процессов — один на все проходы.
"""
import array as _array

from ..core import host as _host
from ..core.errors import MalformedError
from .elements import MEAN, ElementBuffer
from .ids import RenderResult
from .progress import RenderProgress, _step, check_every, notify, surfacing
from .renderer import PathtraceRenderer


def _check(passes, seconds):
    if passes is None and seconds is None:
        raise MalformedError("render_progressive: passes= and/or seconds=")
    if passes is not None and (isinstance(passes, bool) or not isinstance(passes, int) or passes < 1):
        raise MalformedError("passes: an integer ≥ 1")
    if seconds is not None:
        try:
            s = float(seconds)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("seconds: a non-negative number")
        if not (s >= 0.0):
            raise MalformedError("seconds: a non-negative number")


def render_progressive(scene, camera_node=None, width=400, height=300, renderer=None, passes=None,
                       seconds=None, elements=("color",), workers=1, pool=None, on_pass=None,
                       on_progress=None, progress_every=None, **kw):
    """
    Прогрессивный кадр: проходы 0, 1, … рендерера `renderer` (экземпляр растрового рендерера, по
    умолчанию `PathtraceRenderer()`), свод — среднее MEAN-элементов. `passes` — сколько проходов,
    `seconds` — останов по времени (после прохода); оба — что раньше. `on_pass(k, результат_k)` —
    наблюдатель прохода (сырой проход, не свод). `on_progress(доля, ход)` — наблюдатель хода
    (ТЗ_ПРОГРЕСС): доля — по проходам (None, если задано только `seconds`), `ход.pass_index` — номер
    прохода, `ход.frame()` — НАКОПЛЕННЫЙ кадр после прохода k (побайтно тот же, что
    `render_progressive(passes=k+1)`; строится по запросу); `progress_every=` — раз в N проходов или
    в долю от `passes`. По умолчанию выключено. Исключение наблюдателя прерывает рендер и выходит
    наружу им же (свой пул закрывается). → `RenderResult` с атрибутом `passes`.
    Заряд: при `passes` — работа всех проходов ДО первого (абсурдное число выгорает гормоном);
    время — не гормон (рычаг вызывающего).
    """
    _check(passes, seconds)
    every = check_every(progress_every)
    if on_progress is not None and not callable(on_progress):
        raise MalformedError("on_progress: a function (fraction, progress)")
    if renderer is None:
        renderer = PathtraceRenderer()
    names = list(dict.fromkeys(elements))
    w = max(1, int(width)); ht = max(1, int(height))
    if passes is not None:
        s = kw.get("samples", getattr(renderer, "default_samples", 1)) or 1
        with scene._process(log_px=w * ht) as h:
            h.bits_cost(passes, 16)                        # число проходов — вход вызывающего (§14)
            h.stress()
            h.stress_amount(passes * w * ht * s * s / 128.0)
    step = _step(every, passes)
    own = None
    if pool is None and isinstance(workers, int) and workers > 1:
        from .pool import RenderPool               # процессы — внешняя среда, лениво (ТЗ_ЛИНТЕР п.4)
        own = pool = RenderPool(workers)
    try:
        # Часы нужны только при останове по времени; фиксированное число проходов не требует двери часов.
        t0 = _host.monotonic() if seconds is not None else 0.0
        acc = {}
        first = None
        k = 0
        kw.setdefault("scene_postprocess", kw.get("scene_exposure", False))
        while True:
            res = renderer.render(scene, camera_node, w, ht, elements=names, pool=pool, workers=workers,
                                  pass_index=k, **kw)
            if k == 0 and kw.get("scene_exposure"):
                # Keep the first view's exposure for all samples of this image.
                meter = next((n for n in res.post if "display_gain" in n), None)
                if meter is not None:
                    kw["scene_exposure"] = False
                    kw["exposure"] = meter["display_gain"]
            if on_pass is not None:
                on_pass(k, res)
            if first is None:
                first = res
            for n in names:
                buf = res[n]
                if buf.element.filter is MEAN:
                    d = buf.data
                    a = acc.get(n)
                    if a is None:
                        acc[n] = _array.array("d", d)
                    else:
                        for i in range(len(d)):
                            a[i] += d[i]
            k += 1
            last = (passes is not None and k >= passes) or \
                   (seconds is not None and _host.monotonic() - t0 >= float(seconds))
            if on_progress is not None and (last or k % step == 0):
                with surfacing():
                    notify(on_progress, RenderProgress(
                        k, passes, "passes", pass_index=k - 1,
                        make=lambda kk=k: _reduce(scene, names, first, acc, kk, w, ht)))
            if last:
                break
    finally:
        if own is not None:
            own.close()
    return _reduce(scene, names, first, acc, k, w, ht)


def _reduce(scene, names, first, acc, k, w, ht):
    """Свод `k` проходов (итог и промежуточный кадр — одна функция): MEAN — среднее накопленных сумм
    `acc`, прочие и выходы цепочки — первого прохода. Работа и кортизол плоскостей — существо сцены."""
    out = []
    with scene._process(log_px=w * ht) as h:
        h.stress()
        h.stress_amount(len(acc) * w * ht / 256.0)
        inv = 1.0 / k
        for n in names:
            buf = first[n]
            a = acc.get(n)
            if a is not None:
                tc = buf.data.typecode
                plane = h.alloc_array(tc, len(a), 0)
                for i in range(len(a)):
                    plane[i] = a[i] * inv
                buf = ElementBuffer(buf.element, w, ht, {n: plane})
            out.append((n, buf))
    for n, b in first.items():                         # выходы цепочки и прочее — первого прохода
        if n not in names:
            out.append((n, b))
    result = RenderResult(out)
    result.manifest = getattr(first, "manifest", None)
    result.materials = getattr(first, "materials", None)
    result.post = list(first.post)
    result.render_engine = first.render_engine
    result.passes = k
    return result
