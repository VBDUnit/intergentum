# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Финальный рендер по ходу работы (арх §7.6, §8: `[render].show_progress`; ТЗ живого рендера 12.11) —
`converter_model_render_live`: сцена → поток PNG-кадров.

Обновление хода — раз в долю `progress_every` готового (наблюдатель хода либы); на каждом элементе — мета хода
`graphics3d.render_progress`: доля, единицы хода, тайлы в работе `(x0, y0, x1, y1)` в пикселях кадра, слой (`key` —
кадр целиком, `tiles` — кусок с рамкой `box`) и `last` у последнего элемента обновления (решение владельца 13.11).
Кадр одной камеры тайлами: между опорными кадрами (раз в `KEY_EVERY` хода) — только тайлы, готовые с прошлого раза,
вырезанными PNG; прочее — кадр целиком. Последний элемент потока — итоговый кадр (`final`), с манифестом и
предупреждениями, как у тестового рендера. Хода нет при `progress = false`.

Либа рендерит синхронно и сообщает ход наблюдателем, поэтому рендер идёт в пуле потоков слоя `sync`, а кадры
приходят сеансу почтовым ящиком (без потолка: кусок тайлов терять нельзя). Закрытие сеанса (отмена тула, таймаут) поднимает флаг
останова — наблюдатель на следующем вызове прерывает рендер исключением, как велит либа."""
from contextlib import contextmanager

from dataclasses import asdict

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import (END_OF_STREAM, EXECUTION_POOL_ONLY, AsyncEffectorSession, Converter, EffectorInputError,
                               ExternalClass, Field)
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.workers.executor import mark_progress
from modules.graphics3d import formats, state
from modules.graphics3d.effectors.frame_feedback import frame_feedback
from modules.graphics3d.effectors.common import Warnings, body, input_refusal, limits, multiplier_field, prepare
from modules.graphics3d.effectors.scene import (MANIFEST_KEY, RENDER_COST, SHOT_KEY, TRACING_ENGINES, WARNINGS_KEY,
                                               check_frame_bytes, check_shots, draw, draw_plan, manifest_entries, set_render_engines,
                                               shot_info)
from modules.graphics3d.effectors.views import scene_of
from modules.graphics3d.lib.micro3d.core.errors import (DecodeError, EffortExhaustedError, LimitExceededError,
                                                        MalformedError, MemoryExceededError, UnsupportedError)
from modules.graphics3d.lib.micro3d.core.limits import Homeostasis
from modules.graphics3d.lib.micro3d.image.png import encode_png
from sync.atomic import Atomic
from sync.errors import WaitExhaustedError
from sync.mailbox import Mailbox
from sync.signals import ManualResetEvent
from sync.threads import run_in_pool

#: Мета хода на каждом кадре потока.
PROGRESS_KEY = 'graphics3d.render_progress'
#: Отказ по лимиту переходит границу пула текстом EffectorInputError.
LIMIT_PREFIX = 'graphics3d.render_limit '
PREPARE_SCENE = 'graphics3d.render.prepare_scene'
RENDER_QUEUE = 'graphics3d.render.queue'
RENDER_FRAME = 'graphics3d.render.frame'
ENCODE_PNG = 'graphics3d.render.encode_png'
#: Опорный кадр целиком — раз в такую долю хода; между ними — только новые тайлы кусками (решение владельца 13.11).
KEY_EVERY = 0.25
#: Предел времени финала, секунды: трассировка путей на чистом Python — минуты–десятки минут (арх §7.6; решение
#: владельца 12.11 — час, свой у живого рендера; у тестового рендера предел прежний).
LIVE_DURATION = 3600.0
#: Сколько можно ждать одного кадра, в том числе первого кадра после очереди на рендер.
LIVE_TASK_TIMEOUT = 1200.0
#: Квант ожидания кадра, секунды: между квантами — проверка, жив ли сеанс.
WAIT_QUANTUM = 0.25


class _Stopped(Exception):
    """Сеанс закрыт: наблюдатель прерывает рендер (исключение наблюдателя либа выпускает наружу им же)."""


def png_of(picture, ceiling):
    """Буфер или кадр либы → байты PNG (RGBA8 строками сверху вниз). Кодирование — свой процесс либы с потолками
    вызова (`Homeostasis`, как у `write_png` либы): кадр кодируется и вне процесса рендера (итоговый)."""
    return encode_png(picture.width, picture.height, 4, picture.to_rgba8(), Homeostasis(ceiling))


def _crop_png(rgba, width, box, ceiling):
    """Кусок кадра (RGBA8 строками сверху вниз) по рамке `(x0, y0, x1, y1)` → PNG."""
    x0, y0, x1, y1 = box
    row = (x1 - x0) * 4
    data = bytearray(row * (y1 - y0))
    for line, y in enumerate(range(y0, y1)):
        at = (y * width + x0) * 4
        data[line * row:(line + 1) * row] = rgba[at:at + row]
    return encode_png(x1 - x0, y1 - y0, 4, data, Homeostasis(ceiling))


def _boxes(tiles):
    return [[int(x0), int(y0), int(x1), int(y1)] for x0, y0, x1, y1 in tiles]


class LiveRenderSession(AsyncEffectorSession):
    """Поток кадров рендера: промежуточные (по ходу) и итоговый последним. `GUARD` — сторож многопроцессного рендера
    (замок на машину); у этого класса его нет — рендер в одном процессе; паспорт берёт наследника с замком из кода
    внешней среды."""

    GUARD = None

    async def open(self, input=None):
        self.input = input
        self.parameters = {}
        self._box = Mailbox('graphics3d.render_live', quantum=WAIT_QUANTUM)
        self._stop = Atomic(False)
        self._phase = Atomic(PREPARE_SCENE)
        self._task = None
        self._done = False
        # Законченный кадр принят, прежде чем поток начинает следующий.
        self._advance = ManualResetEvent()
        self._awaiting_next = False

    async def next(self):
        if self._done:
            return END_OF_STREAM
        if self._awaiting_next:
            self._awaiting_next = False
            self._advance.set()
        phase = self._phase.get()
        mark_progress(phase)
        if self._task is None:
            data = await body(self.input)
            self._task = run_in_pool(self._work, data, self.input.type_hint, dict(self.parameters),
                                     name='graphics3d-render-live')
        alive = lambda: not self._stop.get()
        while True:
            current = self._phase.get()
            if current != phase:
                phase = current
                mark_progress(phase)
            taken, item = self._box.try_take()
            if taken:
                break
            await self._box.wait_async(lambda box: box.size() > 0 or self._phase.get() != phase, alive,
                                       LIVE_DURATION)
        kind, value = item
        if kind == 'end':
            self._done = True
            return END_OF_STREAM
        self._awaiting_next = kind == 'shot'
        if kind == 'error':
            self._done = True
            raise value
        if kind == 'final':
            self._done = True
        return value

    async def close(self):
        self._stop.set(True)
        self._advance.set()
        self._box.wake()

    # --- в потоке пула ---

    def _stage(self, phase):
        self._phase.set(phase)
        self._box.wake()

    @contextmanager
    def _render_guard(self, stopped):
        self._stage(RENDER_QUEUE)
        with self.GUARD(stopped):
            self._stage(RENDER_FRAME)
            yield

    def _work(self, data, hint, parameters):
        try:
            for frame in self._render(data, hint, parameters):
                found, shot = frame.meta.find_visible(SHOT_KEY)
                self._box.post(('shot' if found else 'final', frame))
                if found and shot['index'] < shot['total']:
                    try:
                        self._advance.wait(lambda: not self._stop.get(), quantum=WAIT_QUANTUM)
                    except WaitExhaustedError:
                        raise _Stopped() from None
                    self._advance.clear()
                    if self._stop.get():
                        raise _Stopped()
            self._box.post(('end', None))
        except _Stopped:
            pass
        except LimitExceededError as error:
            kind = ('work' if isinstance(error, EffortExhaustedError) else
                    'memory' if isinstance(error, MemoryExceededError) else 'limit')
            detail = error.args[0] if error.args else ''
            self._box.post(('error', EffectorInputError(f'{LIMIT_PREFIX}{kind} {self._phase.get()}\n{detail}')))
        except (DecodeError, MalformedError, UnsupportedError) as error:
            self._box.post(('error', input_refusal(error)))
        except BaseException as error:        # поломка — вызывающему тем же исключением, не молча (плашка п.8)
            self._box.post(('error', error))

    def _render(self, data, hint, parameters):
        prepare()
        ceiling = limits(parameters)
        render_limits = ceiling
        engine = str(parameters.get('engine') or '').upper()
        if engine in TRACING_ENGINES:
            # CANON-QUESTION: отдельный множитель лог-резерва работы финальной трассировки (арх §7.6, §9, §13).
            factor = parameters['work_budget_multiplier']
            render_limits = limits(parameters)
            if engine == 'CYCLES':
                # Calibration at unit tracing multiplier; the module default is 2.
                render_limits.buf_reserve_floor = 3_500_000
                render_limits.buf_reserve_coeff = 4_250_000
                render_limits.buf_reserve_ref_px = 500_000
            render_limits.buf_reserve_floor *= factor
            render_limits.buf_reserve_coeff *= factor
        with Warnings() as caught:
            scene = scene_of(data, hint, parameters, scene_limits=render_limits)
            shots, layout = draw_plan(scene, parameters)
        warnings = [*caught.texts(), *check_shots(scene, parameters, shots, layout)]
        if layout != 'frames':
            yield self._frame(scene, parameters, ceiling, shots, layout, warnings)
            return
        total_bytes = 0
        creature = scene._new_creature(log_px=parameters['width'] * parameters['height'])
        for index, shot in enumerate(shots, 1):
            with creature.scope():
                frame = self._frame(scene, parameters, ceiling, [shot], 'single',
                                    warnings if index == 1 else (), shot_info(shot, index, len(shots)), creature)
            total_bytes += frame.size
            check_frame_bytes(total_bytes)
            yield frame

    def _frame(self, scene, parameters, ceiling, shots, layout, warnings, shot=None, creature=None):
        if self._stop.get():
            raise _Stopped()
        layered = layout != 'collage' and parameters['engine'] != 'PROGRESSIVE'
        observer = self._observer(ceiling, layered, shot) if parameters.get('progress', True) else None
        self._stage(RENDER_FRAME)
        guard = self._render_guard if self.GUARD is not None else None
        with Warnings() as caught:
            picture, frames, _ = draw(scene, parameters, observer, stopped=self._stop.get, guard=guard,
                                      shots=shots, layout=layout, creature=creature)
        self._stage(ENCODE_PNG)
        rgba = picture.to_rgba8()
        png = encode_png(picture.width, picture.height, 4, rgba, Homeostasis(ceiling))
        chunk = DetachedBinaryChunk(png, type_hint='image/png', extension='png')
        feedback_budget = creature or scene._new_creature(log_px=picture.width * picture.height)
        frame_feedback(chunk, rgba, picture, frames, shots, parameters, budget=feedback_budget, scene=scene,
                       series=bool(shot and shot['total'] > 1))
        kind, node = shots[0]
        progress = {'fraction': 1.0, 'unit': '', 'done': 0, 'total': 0, 'view': 0, 'views': 0,
                    'width_px': picture.width, 'height_px': picture.height, 'active': [], 'final': True,
                    'camera': node.name if layout != 'collage' and kind == 'camera' else ''}
        if shot is not None:
            chunk.meta.set(AREA_SEMILOCAL, SHOT_KEY, shot)
        chunk.meta.set(AREA_SEMILOCAL, PROGRESS_KEY, progress)
        chunk.meta.set(AREA_SEMILOCAL, MANIFEST_KEY, manifest_entries(frames))
        set_render_engines(chunk, frames)
        warnings = list(dict.fromkeys([*warnings, *caught.texts()]))
        if warnings:
            chunk.meta.set(AREA_SEMILOCAL, WARNINGS_KEY, warnings)
        return chunk

    def _observer(self, ceiling, layered, shot=None):
        """Наблюдатель хода либы → обновления хода в ящик (решение владельца 13.11). Рендер тайлами одного кадра
        (`layered`) отдаёт куски: только тайлы, готовые с прошлого раза, вырезанными PNG с координатами — вид рисует
        их поверх своего холста; раз в долю `KEY_EVERY` — опорный кадр целиком (с него вид собирает холст заново, его
        видит вызвавший, если тул оборвётся). Прочие (проходы прогрессивного, этапы видеокарты, коллаж видов) —
        кадр целиком на каждое обновление. Обновление — несколько элементов потока; у последнего `last`."""
        place = {'view': 0, 'key': None}

        def made(main):
            return lambda fraction, progress: observe(main, fraction, progress)

        def observe(main, fraction, progress):
            if self._stop.get():
                raise _Stopped()
            frame = progress.frame()
            if frame is not None:
                picture = frame[main]
                base = {'fraction': -1.0 if fraction is None else float(fraction), 'unit': str(progress.unit),
                        'done': int(progress.done), 'total': int(progress.total or 0), 'view': place['view'],
                        'views': 0, 'width_px': picture.width, 'height_px': picture.height,
                        'active': _boxes(progress.active), 'final': False}
                if shot is not None:
                    base['shot'] = shot
                if progress.tile_size is not None:
                    base['tile_size_px'] = progress.tile_size
                tiles = layered and progress.unit == 'tiles' and fraction is not None
                step = int(float(fraction) / KEY_EVERY) if fraction is not None else None
                if not tiles or step != place['key']:
                    place['key'] = step
                    self._post_part(base, 'key', [0, 0, picture.width, picture.height],
                                    png_of(picture, ceiling), True)
                else:
                    pieces = _boxes(progress.new_tiles)
                    if pieces:
                        rgba = picture.to_rgba8()
                        for index, box in enumerate(pieces):
                            self._post_part(base, 'tiles', box, _crop_png(rgba, picture.width, box, ceiling),
                                            index == len(pieces) - 1)
            if progress.total and progress.done >= progress.total:
                place['view'] += 1

        return made

    def _post_part(self, base, layer, box, data, last):
        chunk = DetachedBinaryChunk(data, type_hint='image/png', extension='png')
        chunk.meta.set(AREA_SEMILOCAL, PROGRESS_KEY, dict(base, layer=layer, box=box, last=last))
        # без потолка: кусок тайлов терять нельзя — вид дорисовывает холст по кускам
        self._box.post(('frame', chunk))


def effectors(settings):
    """Паспорт: финал по ходу работы (пул, поток на выходе, не маршрутизируемый)."""
    side = settings.viewport.max_size
    return [
        Converter(name='converter_model_render_live',
                  session=ExternalClass('modules.graphics3d.effectors.external_environment.render',
                                        'LockedLiveRenderSession'),
                  execution=EXECUTION_POOL_ONLY,
                  output_stream=True, pairs=tuple((hint, 'image/png') for hint in formats.MODEL_HINTS),
                  parameters=(Field('level', 'str', default='SURFACE'), Field('views', 'str', default=''),
                              Field('camera', 'str', default=''), Field('layout', 'str', default=''),
                              Field('width', 'int', default=side),
                              Field('height', 'int', default=side), Field('markup', 'bool', default=False),
                              Field('hardware', 'bool', default=False),
                              Field('default_views', 'list', default=list(settings.viewport.views)),
                              Field('color_samples', 'str', default=settings.viewport.color_samples),
                              Field('light_coverage_warnings', 'bool', default=settings.viewport.light_coverage_warnings),
                              Field('reject_empty_frame', 'bool', default=settings.viewport.reject_empty_frame),
                              Field('frame_warnings', 'dict', default=asdict(settings.frame_warnings)),
                              Field('engine', 'str', default=''), Field('samples', 'int', default=1),
                              Field('seed', 'int', default=0),
                              Field('work_budget_multiplier', 'float', default=settings.render.work_budget_multiplier),
                              Field('progress', 'bool', default=bool(settings.render.show_progress)),
                              Field('workers', 'int', default=int(state.RENDER_PROCESSES)),
                              Field('progress_every', 'float', default=float(settings.render.progress_every)),
                              multiplier_field(settings.limits.multiplier)),
                  routable=False, lossy=True, cost=RENDER_COST, max_duration=LIVE_DURATION,
                  worker_task_timeout=LIVE_TASK_TIMEOUT),
    ]
