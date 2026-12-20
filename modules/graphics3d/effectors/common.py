# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у эффекторов модуля (арх §9): предок пуловых сеансов, подготовка либы в процессе-воркере, запас работы,
предупреждения либы, пределы времени.

Сеансы — сторона без ядра: класс находят по пути и процесс системы, и воркер пула. Предок пуловых сеансов первым делом
готовит либу в своём процессе (`prepare`): дверь хоста — только дверь шрифтов (в воркере — тот же фильтр прямо в ОС,
`fontgate.os_gate`; дверь, у которой файлы уже идут через дверь шрифтов, второй раз не оборачивается). Запас работы —
`Limits` либы с множителем `[limits].multiplier` (параметр `multiplier` сеанса, умолчание — из настроек при
регистрации). Предупреждения либы (`Micro3DWarning`) — все агенту (арх §3.1): сеанс их записывает и отдаёт
словами в мете результата. Сцена либы не потокобезопасна — у каждого сеанса своя."""
import warnings

from kernel.multimodal import AsyncSingleShotSession, EffectorInputError, Field
from modules.graphics3d import libdoor
from modules.graphics3d.lib import fontgate
from modules.graphics3d.lib import micro3d, micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core import host as micro3d_host
from modules.graphics3d.lib.micro3d.core.errors import (DecodeError, LimitExceededError, MalformedError,
                                                         Micro3DWarning, UnsupportedError)
from modules.graphics3d.lib.micro3d.core.limits import Limits

#: Пределы времени в худшем случае на типовой машине, секунды (арх 043 «Предел времени»): шапка — доли секунды;
#: кодек большой сцены на чистом Python — минуты (CAD-история пересобирается при загрузке `.m3d`).
HEAD_DURATION = 4.97
CODEC_DURATION = 599.0
#: Цена ребра маршрута (арх 043): чистый Python, нативного ядра у либы нет.
CODEC_COST = 200
#: Результат правки существующей сцены. Инференс показывает её видимое имя рядом с отчётом тула.
SCENE_REVISION_KEY = 'graphics3d.scene_revision'
#: Отказ по вине входа (нет такой камеры или объекта, не тот ракурс, битый файл, непосильная сцена) — штатный отказ
#: эффектора ядра `EffectorInputError` (решение владельца 06.11): граница тела его не докладывает, тул получает чистый
#: `text` и отвечает агенту словами (`tools.common.effector_failure`). Своего наследника нет: из пула ядро узнаёт
#: отказ входа по имени типа, наследник доехал бы поломкой.
#: Начало текста отказа «непосильно» (вегетативный запас либы): тул отвечает своим текстом на языке системы.
HEAVY_MARK = 'too heavy: '


def input_refusal(error):
    """Ошибка либы по вине входа → отказ входа: битый файл (`DecodeError`, `MalformedError` — вход синтаксически или
    семантически битый, `UnsupportedError` — то, чего либа не читает: новая версия файла) и непосильная сцена (`LimitExceededError` — запас работы или памяти). Прочие исключения —
    поломка, их докладывает ядро."""
    if isinstance(error, LimitExceededError):
        return EffectorInputError(HEAVY_MARK + str(error))
    return EffectorInputError(f'the file does not read: {error}')


def find_node(scene, cont, name):
    """Узел сцены по имени (под контейнером масок, если он есть); нет — отказ с подсказкой."""
    try:
        found = masks.select_named(scene, cont, name)
    except MalformedError as error:
        raise EffectorInputError(str(error)) from error
    if found is not None:
        return found
    raise EffectorInputError(f'no object named {name!r} in the scene')


def prepare():
    """Либа в процессе пулового сеанса: файлы — только дверью шрифтов (`libdoor.install`)."""
    libdoor.install(micro3d_host, fontgate)


def limits(parameters):
    """Запас работы и потолок живой памяти одной операции (арх §9: ≈5·10⁷ единиц, 2 ГиБ; множитель — настройкой)."""
    multiplier = float(parameters.get('multiplier', 1.0))
    memory = parameters.get('memory_bytes')
    if memory is not None:
        return Limits(cortisol=max(1, int(min(1 << 31, int(memory)) / max(multiplier, 1e-12))), multiplier=multiplier)
    return Limits(multiplier=multiplier)


def multiplier_field(value):
    """Параметр сеанса «множитель запаса» с умолчанием из `[limits].multiplier`."""
    return Field('multiplier', 'float', default=float(value))


def renderer(hardware, engine='', *, scanline_fallback=True):
    """Existing engine selection, shared by automatic views and explicit diagnostic renders."""
    if engine == 'EEVEE':
        return micro3d.FastNativeAcceleratedRenderer(scanline_fallback=scanline_fallback)
    if engine in ('CYCLES', 'PROGRESSIVE'):
        return micro3d.PathtraceRenderer()
    if engine == 'RAYCAST':
        return micro3d.RaycastRenderer()
    if engine == 'RAYTRACE':
        return micro3d.RaytraceRenderer()
    if engine == 'WORKBENCH':
        return micro3d.ProjectionRenderer()
    return (micro3d.FastNativeAcceleratedRenderer(scanline_fallback=scanline_fallback)
            if hardware else micro3d.ProjectionRenderer())


class Warnings:
    """Предупреждения либы за время работы сеанса (`with`): все `Micro3DWarning` — записью, не в stderr."""

    def __init__(self):
        self.items = []
        self._catcher = None

    def __enter__(self):
        self._catcher = warnings.catch_warnings(record=True)
        self.items = self._catcher.__enter__()
        warnings.simplefilter('always', Micro3DWarning)
        return self

    def __exit__(self, *exc):
        self._catcher.__exit__(*exc)
        return False

    def texts(self, *, checks_reported=False):
        """Предупреждения строками (категория и текст), без повторов, по порядку."""
        out = []
        seen = set()
        for item in self.items:
            if checks_reported and issubclass(item.category, micro3d.CheckWarning):
                continue
            if not issubclass(item.category, Micro3DWarning):
                continue
            line = f'{item.category.__name__}: {item.message}'
            if line not in seen:
                seen.add(line)
                out.append(line)
        return out


class Micro3dSession(AsyncSingleShotSession):
    """Предок пуловых сеансов модуля: готовит либу и зовёт `run(вход, параметры, предупреждения)` под перехватом
    предупреждений."""

    action = ''

    async def process(self, input, parameters):
        prepare()
        with Warnings() as caught:
            try:
                return await self.run(input, parameters, caught)
            except micro3d.StackError as error:
                reason = masks.blender.refusal_text(error)
                if reason is None:
                    raise
                raise EffectorInputError(reason) from error
            except (DecodeError, MalformedError, UnsupportedError, LimitExceededError) as error:
                if self.action and not isinstance(error, (DecodeError, LimitExceededError)):
                    raise EffectorInputError(f'{self.action} failed. {error}') from error
                raise input_refusal(error) from error

    async def run(self, input, parameters, caught):
        raise NotImplementedError(f'{type(self).__name__}: run is not defined')


async def body(chunk):
    """Тело чанка целиком (в воркере — из памяти или файла по ссылке)."""
    return bytes(await chunk.read_all_async())
