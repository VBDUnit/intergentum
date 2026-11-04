# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у эффекторов модуля (арх §9): предок пуловых сеансов, пределы времени, типы выхода.

Разбор и сборка документов, рисование страниц, графиков и формул, чтение QR с фото — только в пуле воркеров
(`pool_only`; решения владельца 27.10 — генераторы графиков и формул и анализаторы глубже шапки тоже в пуле): чужой
формат и тяжёлый счёт изолированы, упавший разбор не роняет процесс системы и не держит его цикл событий. Сеансы —
сторона без ядра: класс находят по пути и процесс системы, и воркер. Библиотеки — в `engine`, лениво."""
from kernel.multimodal import AsyncSingleShotSession, Field
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk

#: Пределы времени в худшем случае на типовой машине, секунды (арх 043 «Предел времени»): шапка — доли секунды;
#: разбор и рисование большого документа на чистом Python — минуты; график и формула — до выгорания запаса либы.
HEAD_DURATION = 4.97
PARSE_DURATION = 239.0
DRAW_DURATION = 119.0
CODE_DURATION = 9.97
#: Картинки, которые документ отдаёт в исходном виде (что читает microread); иное — байтами без вида.
IMAGE_HINTS = ('image/png', 'image/jpeg', 'image/gif', 'image/bmp', 'image/tiff', 'image/svg+xml', 'image/emf',
               'image/wmf')
OTHER_HINT = 'application/octet-stream'
EXTENSIONS = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/bmp': 'bmp', 'image/tiff': 'tif',
              'image/svg+xml': 'svg', 'image/emf': 'emf', 'image/wmf': 'wmf', OTHER_HINT: 'bin'}


def fonts_field(enabled):
    """Параметр «шрифты системы при рисовании» с умолчанием из `[render].system_fonts`."""
    return Field('system_fonts', 'bool', default=bool(enabled))


def binary(data, hint, extension=None):
    """Байты результата → бинарный чанк стороны без ядра (в чанк ядра его превращает менеджер). Без расширения —
    картинка из документа: неизвестный вид становится байтами без вида."""
    if extension is None:
        hint = hint if hint in EXTENSIONS else OTHER_HINT
        extension = EXTENSIONS[hint]
    return DetachedBinaryChunk(bytes(data), type_hint=hint, extension=extension)


class DocumentSession(AsyncSingleShotSession):
    """Предок пуловых сеансов модуля: шрифты процесса по параметру (у сеанса без параметра — только встроенные: шрифтов
    ОС он не рисует), затем `run(вход, параметры)`. Шрифты ОС — только дверью шрифтов (`engine.setup`)."""

    async def process(self, input, parameters):
        from modules.documents import engine
        engine.setup(parameters.get('system_fonts', False))
        return await self.run(input, parameters)

    async def run(self, input, parameters):
        raise NotImplementedError(f'{type(self).__name__}: run is not defined')


async def body(chunk):
    """Тело чанка целиком (в воркере — из памяти или файла по ссылке)."""
    return bytes(await chunk.read_all_async())
