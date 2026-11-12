# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Финальный рендер по ходу работы (арх §7.6, §8: `[render].show_progress`; ТЗ живого рендера 12.11) —
`converter_model_render_live`: сцена → поток PNG-кадров.

Промежуточный кадр — раз в долю `progress_every` готового (наблюдатель хода либы): готовые тайлы на своих местах,
остальное — фон; на кадре мета хода `graphics3d.render_progress` — доля, единицы хода, тайлы в работе
`(x0, y0, x1, y1)` в пикселях кадра. Последний элемент потока — итоговый кадр (`final`), с манифестом и
предупреждениями, как у тестового рендера. Промежуточных кадров нет при `progress = false`.

Либа рендерит синхронно и сообщает ход наблюдателем, поэтому рендер идёт в пуле потоков слоя `sync`, а кадры
приходят сеансу почтовым ящиком с потолком: медленный потребитель видит последний кадр, старые вытесняются (итоговый
вытеснить нельзя — он кладётся последним и без потолка). Закрытие сеанса (отмена тула, таймаут) поднимает флаг
останова — наблюдатель на следующем вызове прерывает рендер исключением, как велит либа."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import END_OF_STREAM, EXECUTION_POOL_ONLY, AsyncEffectorSession, Converter, Field
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.graphics3d import formats
from modules.graphics3d.effectors.common import Warnings, body, input_refusal, limits, multiplier_field, prepare
from modules.graphics3d.effectors.scene import MANIFEST_KEY, RENDER_COST, WARNINGS_KEY, draw, manifest_entries
from modules.graphics3d.effectors.views import scene_of
from modules.graphics3d.lib.micro3d.core.errors import (DecodeError, LimitExceededError, MalformedError,
                                                        UnsupportedError)
from modules.graphics3d.lib.micro3d.core.limits import Homeostasis
from modules.graphics3d.lib.micro3d.image.png import encode_png
from sync.atomic import Atomic
from sync.mailbox import Mailbox
from sync.threads import run_in_pool

#: Мета хода на каждом кадре потока.
PROGRESS_KEY = 'graphics3d.render_progress'
#: Промежуточных кадров в ящике, не больше: медленный потребитель получает свежий, старый вытесняется.
QUEUE_LIMIT = 2
#: Предел времени финала, секунды: трассировка путей на чистом Python — минуты–десятки минут (арх §7.6; решение
#: владельца 12.11 — час, свой у живого рендера; у тестового рендера предел прежний).
LIVE_DURATION = 3600.0
#: Квант ожидания кадра, секунды: между квантами — проверка, жив ли сеанс.
WAIT_QUANTUM = 0.25


class _Stopped(Exception):
    """Сеанс закрыт: наблюдатель прерывает рендер (исключение наблюдателя либа выпускает наружу им же)."""


def png_of(picture, ceiling):
    """Буфер или кадр либы → байты PNG (RGBA8 строками сверху вниз). Кодирование — свой процесс либы с потолками
    вызова (`Homeostasis`, как у `write_png` либы): кадр кодируется и вне процесса рендера (итоговый)."""
    return encode_png(picture.width, picture.height, 4, picture.to_rgba8(), Homeostasis(ceiling))


def _boxes(tiles):
    return [[int(x0), int(y0), int(x1), int(y1)] for x0, y0, x1, y1 in tiles]


class LiveRenderSession(AsyncEffectorSession):
    """Поток кадров рендера: промежуточные (по ходу) и итоговый последним."""

    async def open(self, input=None):
        self.input = input
        self.parameters = {}
        self._box = Mailbox('graphics3d.render_live', quantum=WAIT_QUANTUM)
        self._stop = Atomic(False)
        self._task = None
        self._done = False

    async def next(self):
        if self._done:
            return END_OF_STREAM
        if self._task is None:
            data = await body(self.input)
            self._task = run_in_pool(self._work, data, self.input.type_hint, dict(self.parameters),
                                     name='graphics3d-render-live')
        alive = lambda: not self._stop.get()
        while True:
            taken, item = self._box.try_take()
            if taken:
                break
            await self._box.wait_async(lambda box: box.size() > 0, alive,
                                       LIVE_DURATION)
        kind, value = item
        if kind == 'error':
            self._done = True
            raise value
        if kind == 'final':
            self._done = True
        return value

    async def close(self):
        self._stop.set(True)
        self._box.wake()

    # --- в потоке пула ---

    def _work(self, data, hint, parameters):
        try:
            self._box.post(('final', self._render(data, hint, parameters)))
        except _Stopped:
            pass
        except (DecodeError, MalformedError, UnsupportedError, LimitExceededError) as error:
            self._box.post(('error', input_refusal(error)))
        except BaseException as error:        # поломка — вызывающему тем же исключением, не молча (плашка п.8)
            self._box.post(('error', error))

    def _render(self, data, hint, parameters):
        prepare()
        with Warnings() as caught:
            scene = scene_of(data, hint, parameters)
            observer = self._observer(limits(parameters)) if parameters.get('progress', True) else None
            picture, frames, _ = draw(scene, parameters, observer)
            chunk = DetachedBinaryChunk(png_of(picture, limits(parameters)), type_hint='image/png', extension='png')
            chunk.meta.set(AREA_SEMILOCAL, PROGRESS_KEY,
                           {'fraction': 1.0, 'unit': '', 'done': 0, 'total': 0, 'view': 0, 'views': 0,
                            'width_px': picture.width, 'height_px': picture.height, 'active': [], 'final': True})
            chunk.meta.set(AREA_SEMILOCAL, MANIFEST_KEY, manifest_entries(frames))
            warnings = caught.texts()
            if warnings:
                chunk.meta.set(AREA_SEMILOCAL, WARNINGS_KEY, warnings)
            return chunk

    def _observer(self, ceiling):
        """Наблюдатель хода либы → промежуточные кадры в ящик. У коллажа ход идёт по видам по очереди: номер вида
        растёт, когда ход очередного вида дошёл до конца."""
        place = {'view': 0}

        def made(main):
            return lambda fraction, progress: observe(main, fraction, progress)

        def observe(main, fraction, progress):
            if self._stop.get():
                raise _Stopped()
            frame = progress.frame()
            if frame is not None:
                picture = frame[main]
                chunk = DetachedBinaryChunk(png_of(picture, ceiling), type_hint='image/png', extension='png')
                chunk.meta.set(AREA_SEMILOCAL, PROGRESS_KEY, {
                    'fraction': -1.0 if fraction is None else float(fraction), 'unit': str(progress.unit),
                    'done': int(progress.done), 'total': int(progress.total or 0), 'view': place['view'],
                    'views': 0, 'width_px': picture.width, 'height_px': picture.height,
                    'active': _boxes(progress.active), 'final': False})
                self._box.post_bounded(('frame', chunk), QUEUE_LIMIT, evict_oldest=True)
            if progress.total and progress.done >= progress.total:
                place['view'] += 1

        return made


def effectors(settings):
    """Паспорт: финал по ходу работы (пул, поток на выходе, не маршрутизируемый)."""
    side = settings.viewport.max_size
    return [
        Converter(name='converter_model_render_live', session=LiveRenderSession, execution=EXECUTION_POOL_ONLY,
                  output_stream=True, pairs=tuple((hint, 'image/png') for hint in formats.MODEL_HINTS),
                  parameters=(Field('level', 'str', default='SURFACE'), Field('views', 'str', default=''),
                              Field('camera', 'str', default=''), Field('width', 'int', default=side),
                              Field('height', 'int', default=side), Field('markup', 'bool', default=False),
                              Field('hardware', 'bool', default=False),
                              Field('default_views', 'list', default=list(settings.viewport.views)),
                              Field('engine', 'str', default=''), Field('samples', 'int', default=1),
                              Field('progress', 'bool', default=bool(settings.render.show_progress)),
                              Field('progress_every', 'float', default=float(settings.render.progress_every)),
                              multiplier_field(settings.limits.multiplier)),
                  routable=False, lossy=True, cost=RENDER_COST, max_duration=LIVE_DURATION),
    ]
