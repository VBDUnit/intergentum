# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Чтение и запись кадров поверх подставляемого интерфейса (слой 8).

## Зачем отдельный модуль

`frame.py` умеет читать кадр из файлового объекта: `stream.read(n)`. Интерфейс запуска даёт
не файловый объект, а пару асинхронных методов — `read_stdout(handle, size)`. Соединять их
в самом `frame.py` значило бы смешать два способа работы в одном месте.

Здесь тот же протокол, но поверх интерфейса. Правила разбора и порядок списаний повторяются
дословно — расхождение между синхронным и асинхронным путём было бы худшим видом ошибки:
оно проявилось бы только у того, кто использует один из двух.

## Короткое чтение — не край, а норма

`read_stdout` вправе вернуть меньше, чем просили: труба отдаёт что есть. Поэтому всё читается
циклом до полного набора, и это не оптимизация, а условие корректности. Пустой ответ на
границе кадра — уход собеседника; посреди кадра — порча.

## Диагностика

`stderr` вычитывается отдельно и накапливается: когда воркер падает, его последние слова —
единственное, что объясняет причину. Раньше они уходили в `DEVNULL`.
"""

import struct

from ..errors import protocol_violation
from . import frame

_HEADER = struct.Struct(">II")
_STDERR_CHUNK = 4096


async def read_exactly(io, handle, size):
    """Прочитать ровно `size` байт, добирая короткие чтения.

    Вернуть столько, сколько удалось: меньше запрошенного означает, что канал закрылся.
    Решение, порча это или уход, принимает вызывающий — оно зависит от того, где мы в кадре."""
    собрано = bytearray()
    while len(собрано) < size:
        кусок = await io.read_stdout(handle, size - len(собрано))
        if not кусок:
            break
        собрано.extend(кусок)
    return bytes(собрано)


async def read_ready(io, handle):
    """Дождаться сигнала готовности воркера.

    Конец потока → воркер умер при запуске; чужие байты → порча протокола. Различать важно:
    первое бывает от нехватки памяти или сломанного импорта, второе — только от порчи."""
    сырое = await read_exactly(io, handle, 4)
    if len(сырое) == 0:
        raise frame.ChannelClosed()
    if len(сырое) < 4 or struct.unpack(">I", сырое)[0] != frame.READY_MAGIC:
        raise protocol_violation("исполнитель прислал не сигнал готовности")


async def write_frame(io, handle, serotonin_amount, body):
    """Записать кадр одним обращением.

    Заголовок и тело склеиваются НАМЕРЕННО: две записи дали бы окно, в котором между ними
    может влезть что-то ещё, и приёмник получил бы заголовок от одного кадра с телом от
    другого. Одна запись такого окна не оставляет."""
    from ..config import check_serotonin_transportable
    check_serotonin_transportable(serotonin_amount)
    size = len(body)
    if size > 0xFFFFFFFF:
        raise protocol_violation("тело кадра больше 4 ГБ — не помещается в 32-битный размер")
    await io.write(handle, _HEADER.pack(serotonin_amount, size) + body)


async def read_header(io, handle):
    """Прочитать заголовок (бесплатно). Вернуть (остаток_серотонина, размер)."""
    заголовок = await read_exactly(io, handle, _HEADER.size)
    if len(заголовок) == 0:
        raise frame.ChannelClosed()
    if len(заголовок) < _HEADER.size:
        raise protocol_violation("обрыв посреди заголовка кадра")
    return _HEADER.unpack(заголовок)


async def read_body(io, handle, size):
    """Прочитать ровно `size` байт тела. Обрыв → порча."""
    тело = await read_exactly(io, handle, size)
    if len(тело) != size:
        raise protocol_violation("обрыв посреди тела кадра")
    return тело


async def drain_stderr(io, handle, limit=64 * 1024, собрано=None):
    """Вычитать накопившуюся диагностику.

    `limit` держит объём: воркер в цикле падения может печатать бесконечно, и неограниченное
    чтение превратило бы диагностику в новую беду. Читаем, пока даёт, но не больше предела.

    ⚠ У живого процесса `read_stderr` ЖДЁТ данных, поэтому сама по себе эта функция может не
    вернуться. Вызывающий ограничивает её по времени и передаёт `собрано` — тогда прочитанное
    до предела не теряется."""
    if собрано is None:
        собрано = bytearray()
    while len(собрано) < limit:
        try:
            кусок = await io.read_stderr(handle, min(_STDERR_CHUNK, limit - len(собрано)))
        except Exception:                                  # noqa: BLE001
            break                                          # диагностика недоступна — не беда
        if not кусок:
            break
        собрано.extend(кусок)
    return bytes(собрано)
