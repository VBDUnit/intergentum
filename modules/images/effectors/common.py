# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у эффекторов модуля (арх §9): предок сеансов, подготовка либы в процессе-воркере, пределы времени, цена.

Сеансы — сторона без ядра: класс находят по пути и процесс системы, и воркер пула. Пуловые сеансы (кодеки, доводка,
коллаж, рендер вектора) получают параметром `native` (умолчание — из `[native].enabled` при регистрации) и первым
делом включают или выключают нативное ядро либы в своём процессе (`set_backend`: ручка одна на процесс, у всех
пуловых сеансов модуля значение одно — то, что выставил оператор). Шрифты ОС — только дверью шрифтов (`lib/fontgate`,
решение владельца 03.11): в процессе системы — над актами (`host.door`), в воркере — с тем же фильтром прямо в ОС
поверх двери либы по умолчанию; рисунок текста одинаков в обоих местах."""
from kernel.multimodal import AsyncSingleShotSession, Field
from modules.images.lib import fontgate, microimg

#: Пределы времени в худшем случае на типовой машине, секунды (арх 043 «Предел времени»): шапка в памяти — доли
#: секунды; кодек большого кадра на чистом Python — десятки секунд; рендер и обработка многокадровых — больше.
HEAD_DURATION = 4.97
CODEC_DURATION = 119.0
PROCESS_DURATION = 239.0
#: Цена ребра маршрута (арх 043): нативное ядро в воркере — дешевле, чистый Python — дороже.
NATIVE_COST = 40
PYTHON_COST = 100


def jpeg_ready(frame):
    """Кадр в формате, который пишет кодировщик jpeg: серое — в `gray8`, остальное (цветное с прозрачностью и без:
    jpeg декодируется в `bgr8`) — в `bgra8`. Прежняя проверка «начинается с bgra» уводила `bgr8` в серое — фото из
    jpeg после доводчика уходило в модель чёрно-белым."""
    fmt = frame.meta.pixel_format
    if fmt in ('bgra8', 'gray8'):
        return frame
    return microimg.convert(frame, 'gray8' if fmt.startswith('gray') else 'bgra8')


def native_field(enabled):
    """Параметр пулового сеанса «нативное ядро» с умолчанием из настроек модуля."""
    return Field('native', 'bool', default=bool(enabled))


def cost(enabled):
    return NATIVE_COST if enabled else PYTHON_COST


def prepare(parameters):
    """Либа в процессе пулового сеанса: нативное ядро по ручке; файлы — только дверью шрифтов. Дверь ставится один раз
    поверх той, что у либы есть: в воркере это дверь либы по умолчанию (замки, нативное ядро), её файловые методы
    заменяет дверь шрифтов с прямым доступом к ОС (`fontgate.os_gate`, код внешней среды либы); дверь, у которой
    файлы уже идут через дверь шрифтов (процесс системы — `host.door`), второй раз не оборачивается."""
    door = microimg.get_host()
    if not getattr(door, 'font_gate', False):
        microimg.set_host(fontgate.MicroimgDoor(fontgate.os_gate(), door))
    microimg.set_backend('auto' if parameters.get('native', False) else 'python')
    if not microimg.system_fonts_enabled():
        microimg.set_system_fonts(True)


class ImageSession(AsyncSingleShotSession):
    """Предок пуловых сеансов модуля: готовит либу и зовёт `run(вход, параметры)`."""

    async def process(self, input, parameters):
        prepare(parameters)
        return await self.run(input, parameters)

    async def run(self, input, parameters):
        raise NotImplementedError(f'{type(self).__name__}: run is not defined')


async def body(chunk):
    """Тело чанка целиком (в воркере — из памяти или файла по ссылке)."""
    return bytes(await chunk.read_all_async())
