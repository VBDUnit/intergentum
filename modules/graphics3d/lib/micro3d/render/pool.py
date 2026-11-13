# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""render.pool — постоянные воркеры рендера и планировщик тайлов (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §21).

  * Воркер — процесс с циклом над СВОИМ ящиком; его состояние (текущее задание, присоединённые
    арены) — локальные переменные цикла, не глобалы модуля.
  * Задание (заголовок `pack_job` + дескрипторы арен) уходит каждому воркеру ОДИН раз за рендер;
    сообщение тайла — (номер задания, фаза, прямоугольник): O(1) байт.
  * Планировщик в главном раздаёт тайлы динамически: у воркера в полёте до 2 тайлов, отчитался —
    получил следующий. Воркеры друг друга не ждут; главный ждёт только конца фазы.
  * Исключение в воркере поднимается в главном тем же классом; смерть процесса замечается по
    таймауту ожидания + проверке живости → `WorkerLostError` (класс отката рендера).

Файл ВНЕШНЕЙ СРЕДЫ (ТЗ_ЛИНТЕР п.4): процессы, очереди, `pickle` — временное исключение до двери пула
(решение владельца 03.11); обычные файлы либы импортируют его только внутри функций.
"""
import os as _os
import pickle as _pickle
import queue as _queue
import time as _time
import weakref as _weakref
import gc as _gc
from collections import deque as _deque
import multiprocessing as _mp

from ..core.errors import MalformedError, Micro3DError, WorkerLostError
from ..core.limits import Homeostasis, Limits
from .shared import ArenaView, pack_job, unpack_job

# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: worker {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `worker`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept worker --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#: тайлов в полёте на воркер: один считается, второй уже лежит в ящике — простоя между тайлами нет
_INFLIGHT = 2
#: период проверки живости воркеров при ожидании отчёта, с
_POLL = 0.25


def _sub_limits_for_tile(tw, th, base_limits, cost=None):
    """
    Лимиты СУБЗВЕРЯ-предохранителя воркера (§11.5, §20). НЕ разделённый бюджет и НЕ
    константа-глыба: конкретное число, кроенное под тайл = (честная стоимость тайла)×10.
    Тайл, сожравший >10× честного, дохнет — но авторитет всё равно в главном (аванс).
    `cost` — честная стоимость, объявленная заданием (`job.tile_cost(rect)`: пиксели, сэмплы,
    треугольники и примитивы оверлеев корзины тайла); без неё — по пикселям тайла.
    """
    honest = th * (1.0 + tw / 256.0) if cost is None else float(cost)
    sero = int(honest * 10.0 + 100.0)         # ×10 запас + пол; серотонин целый (§2 int)
    return Limits(serotonin=sero, cortisol=base_limits.cortisol,
                  multiplier=base_limits.multiplier, max_bits=base_limits.max_bits)


def _tile_weight(rect):
    """Вес элемента работы без объявленной цены: прямоугольник тайла (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = rect
    return (x1 - x0, y1 - y0)


def _safe_exc(e):
    """Исключение воркера → байты для главного: тот же класс, если он сериализуем."""
    try:
        data = _pickle.dumps(e)
        _pickle.loads(data)
        return data
    except Exception:
        return _pickle.dumps(Micro3DError("%s: %s" % (type(e).__name__, e)))


def _worker_main(index, inbox, outbox):
    """Цикл воркера. Сообщения ящика:
         ("job", jid, tile_fn, header, scene_desc, frame_desc, (класс, аргументы), base_limits)
         ("tile", jid, phase, rect)
         ("drop", jid)  — задание отработано: отпустить его арены сразу, не ждать следующего
         ("stop",)
    Отчёты: ("ready", index, pid) при старте; ("done", index, jid, report); ("err", index, jid, exc)."""
    outbox.put(("ready", index, _os.getpid()))
    jid = None
    job = frame = tile_fn = base = None
    views = []

    def drop():
        nonlocal job, frame, views
        job = None
        frame = None
        left = [v for v in views if not v.try_close()]
        if left:                            # виды держит цикл объектов задания — собрать и повторить
            _gc.collect()                   # (сборка — только тогда: полная стоит единицы мс на задание)
            for v in left:
                v.close()
        views = []

    while True:
        msg = inbox.get()
        kind = msg[0]
        if kind == "stop":
            drop()
            return
        if kind == "drop":
            if msg[1] == jid:               # память арен отпускается сразу после фазы, а не держится
                drop()                      # простаивающим воркером до следующего рендера
                jid = None
            continue
        if kind == "job":
            drop()
            _, jid, tile_fn, header, scene_desc, frame_desc, spec, base = msg
            try:
                sv = ArenaView.attach(scene_desc, readonly=True) if scene_desc else None
                if sv is not None:
                    views.append(sv)
                job = unpack_job(header, sv, views)   # внешние арены — в views (закрыть с заданием)
                if frame_desc is not None:
                    fv = ArenaView.attach(frame_desc, readonly=False)
                    views.append(fv)
                    cls, args = spec              # выход фазы: кадр или плоскости подготовки
                    frame = cls.over_view(fv, *args)
            except BaseException as e:      # битое задание — каждый его тайл отвечает ошибкой
                job = e
            continue
        if kind == "tile":
            _, tjid, phase, rect = msg
            if tjid != jid:                 # хвост прошлого задания (после ошибки) — не наш
                outbox.put(("stale", index, tjid, None))
                continue
            try:
                if isinstance(job, BaseException):
                    raise job
                tc = getattr(job, "tile_cost", None)      # задание объявляет честную цену элемента
                if tc is not None:
                    lim = _sub_limits_for_tile(0, 0, base, tc(rect))
                else:                                     # иначе элемент — прямоугольник тайла
                    tw, th = _tile_weight(rect)
                    lim = _sub_limits_for_tile(tw, th, base)
                sub = Homeostasis(lim)
                rep = tile_fn(job, frame, phase, rect, sub)
                outbox.put(("done", index, jid, rep))
            except BaseException as e:
                outbox.put(("err", index, jid, _safe_exc(e)))
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: worker }


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pool {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `pool`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept pool --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _shutdown(procs, inboxes):
    """Финализатор пула: попросить воркеры выйти, дождаться, добить оставшихся."""
    for q in inboxes:
        try:
            q.put(("stop",))
        except Exception:
            pass
    deadline = _time.time() + 2.0
    for p in procs:
        p.join(max(0.0, deadline - _time.time()))
    for p in procs:
        if p.is_alive():
            p.terminate()
            p.join(1.0)


class RenderPool:
    """
    Пул постоянных процессов рендера (АРХ §21.1 п.5). Явный объект с владельцем:

        with RenderPool(16) as pool:
            for кадр in кадры:
                render_raycast(scene, ..., pool=pool)

    Процессы стартуют лениво при первом `run` и живут до `close()` (или сборки пула). `stats` —
    счётчики транспорта последнего `run` (для гейтов, АРХ §21.3).
    """

    def __init__(self, workers):
        if not isinstance(workers, int) or isinstance(workers, bool) or workers < 1:
            raise MalformedError("RenderPool: workers — an integer ≥ 1")
        self.workers = workers
        self.stats = {}
        self._procs = []
        self._inboxes = []
        self._outbox = None
        self._ctx = None
        self._jid = 0
        self._fin = None

    # ——— жизнь процессов ————————————————————————————————————————————————
    def _start(self, h):
        if self._procs:
            return
        self._ctx = _mp.get_context()
        self._outbox = self._ctx.Queue()
        h.stress()
        h.stress_amount(self.workers * 4.0)      # старт процесса — дорогая работа главного
        for i in range(self.workers):
            q = self._ctx.Queue()
            p = self._ctx.Process(target=_worker_main, args=(i, q, self._outbox), daemon=True)
            p.start()
            self._procs.append(p)
            self._inboxes.append(q)
        self._fin = _weakref.finalize(self, _shutdown, list(self._procs), list(self._inboxes))
        ready = 0
        while ready < self.workers:              # spawn без __main__ умирает здесь — заметим
            msg = self._get(h)
            if msg[0] == "ready":
                ready += 1

    def pids(self):
        return [p.pid for p in self._procs]

    def close(self):
        """Остановить воркеры (повторный вызов безопасен)."""
        if self._fin is not None:
            self._fin()
            self._fin = None
        self._procs = []
        self._inboxes = []
        self._outbox = None

    def _broken(self, why):
        procs = self._procs
        self._procs = []
        self._inboxes = []
        self._outbox = None
        if self._fin is not None:
            self._fin.detach()
            self._fin = None
        for p in procs:
            if p.is_alive():
                p.terminate()
            p.join(1.0)
        raise WorkerLostError(why)

    def _get(self, h):
        """Следующий отчёт; ждёт с таймаутом и проверяет живость — смерть не вешает рендер."""
        while True:
            try:
                return self._outbox.get(timeout=_POLL)
            except _queue.Empty:
                dead = [p for p in self._procs if not p.is_alive()]
                if dead:
                    self._broken("render worker died (pid %d, code %s)" % (dead[0].pid, dead[0].exitcode))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ——— работа ————————————————————————————————————————————————————————
    def run(self, h, tile_fn, job, phases, frame=None, on_tile=None):
        """
        Прогнать фазы тайлов. `tile_fn(job, frame, phase, rect, h_тайла) → отчёт` — функция уровня
        модуля (передаётся по ссылке); `job` — задание (числовые массивы уйдут в арену сцены);
        `phases` — список списков прямоугольников, фаза k+1 начинается после конца фазы k;
        `frame` — выход фазы на общей памяти: shm-`Planes` (кадр или плоскости подготовки, §21.4)
        или None. Возвращает отчёты тайлов в порядке завершения. `on_tile(rect, active)` — наблюдатель хода
        (ТЗ_ПРОГРЕСС): в главном, после «done» тайла и раздачи следующего (`active` — посланные воркерам,
        ещё не готовые); его исключение (носитель
        `ObserverStop`) — как ошибка тайла: новых не раздаём, тайлы в полёте дожидаемся, затем — наружу.
        Аванс-заряд работы тайлов — забота вызывающего (§11.5), здесь — транспорт и упаковка.
        """
        phases = [list(ph) for ph in phases]
        total = sum(len(ph) for ph in phases)
        h.stress()
        h.stress_amount(total / 16.0)
        header, arena = pack_job(h, job)         # кортизол арены — в главном, ДО раздачи
        st = {"header_bytes": len(header), "arena_bytes": arena.nbytes, "header_sends": 0,
              "tile_msgs": 0, "tile_msg_max": 0, "workers_used": 0, "phase_seconds": []}
        self.stats = st
        used = 0
        jid = None
        try:
            self._start(h)
            self._jid += 1
            jid = self._jid
            frame_desc = None
            spec = None
            if frame is not None:
                frame_desc = frame.descriptor()
                spec = frame.attach_spec()
            base = getattr(h, "_lim", None)
            used = min(self.workers, max(len(ph) for ph in phases) if phases else 0)
            st["workers_used"] = used
            msg = ("job", jid, tile_fn, header, arena.descriptor(), frame_desc, spec, base)
            for i in range(used):
                self._inboxes[i].put(msg)
                st["header_sends"] += 1
            reports = []
            for k, rects in enumerate(phases):
                t0 = _time.time()
                reports.extend(self._phase(h, jid, k, rects, used, st, on_tile))
                st["phase_seconds"].append(_time.time() - t0)
            return reports
        finally:
            for i in range(min(used, len(self._inboxes))):  # отпустить задание у воркеров (пул мог
                try:                                          # сломаться — тогда ящиков уже нет)
                    self._inboxes[i].put(("drop", jid))
                except Exception:
                    pass
            arena.close()

    def _send_tile(self, i, jid, phase, rect, st):
        msg = ("tile", jid, phase, tuple(int(c) for c in rect))
        n = len(_pickle.dumps(msg, protocol=_pickle.HIGHEST_PROTOCOL))
        st["tile_msgs"] += 1
        if n > st["tile_msg_max"]:
            st["tile_msg_max"] = n
        self._inboxes[i].put(msg)

    def _phase(self, h, jid, phase, rects, used, st, on_tile=None):
        pending = list(reversed(rects))
        inflight = [0] * used
        sent = [_deque() for _ in range(used)] if on_tile is not None else None  # ящик воркера — FIFO
        for i in range(used):
            for _ in range(_INFLIGHT):
                if pending:
                    r = pending.pop()
                    self._send_tile(i, jid, phase, r, st)
                    inflight[i] += 1
                    if sent is not None:
                        sent[i].append(r)
        reports = []
        error = None
        stop = None
        while pending or any(inflight):
            msg = self._get(h)
            kind = msg[0]
            if kind not in ("done", "err") or msg[2] != jid:
                continue                     # «готов», хвосты чужих заданий
            i = msg[1]
            inflight[i] -= 1
            done = sent[i].popleft() if sent is not None else None
            if kind == "err":
                if error is None:
                    error = msg[3]
                    pending = []             # новых тайлов не раздаём, дожидаемся тайлов в полёте
                continue
            reports.append(msg[3])
            if pending:
                r = pending.pop()
                self._send_tile(i, jid, phase, r, st)
                inflight[i] += 1
                if sent is not None:
                    sent[i].append(r)
            if done is not None and stop is None and error is None:
                try:
                    # graphics3d: «в работе» — голова очереди каждого воркера (он считает её сейчас); второй тайл
                    # очереди (`_INFLIGHT`) только ждёт — скобок столько, сколько процессов. Правка копии — автору 13.11.
                    on_tile(done, tuple(q[0] for q in sent if q))
                except BaseException as e:   # noqa: BLE001 — остановка рендера наблюдателем
                    stop = e
                    pending = []
        if error is not None:
            raise _pickle.loads(error)
        if stop is not None:
            raise stop
        return reports
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pool }
