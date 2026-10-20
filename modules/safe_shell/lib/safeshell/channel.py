# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канал между процессами (ТЗ §1.4, §3.11).

⚠ СВОЕЙ РАМКИ У КАНАЛА БОЛЬШЕ НЕТ. Единица обмена — ровно один блок 078.

История, чтобы не повторять. Сначала кадр был записью в JSON, и байты
кодировались в неё через base64; потом — своей двоичной рамкой (две магии,
версия, части, crc32). Вторая решила главное: канал перестал считать кадром
ТЕКСТ и перестал быть обязан кодировать байты. Но рамка дублировала то, что
у блока 078 уже есть само: границы (длина тела), целостность (свёртка),
версию и магию.

Теперь граница, целостность и версия — конверт блока, а канал знает ровно
три вещи:

    единица     блок 078 со значениями (род, нагрузка)
    род         2 — «объект», как у нативного протокола 075 системы
    нагрузка    запись сообщения: словарь, байты внутри — на любой глубине

⚠ Род `2` и раскладка «род, нагрузка» — НЕ своя выдумка: это единица-объект
нативного транспорта системы (075). Поэтому поток канала байт в байт тот же,
что пишет приёмопередатчик системы, и в системе модуль подставляет его вместо
наших потоков, ничего не перекодируя.

⚠ Движок в обменах не участвует и содержимое не толкует (§1.4): принял,
доставил, вернул ответ.

Как байты попадают в трубу и из неё — не дело канала: писать и читать он
умеет только через переданные ему функции (у хоста это методы двери хоста).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from . import serial

#: Род единицы «объект» нативного транспорта 075. Сообщений (род 1) канал
#: не шлёт: у него нет лент и чанков, только записи обменов.
UNIT_OBJECT = 2

#: Потолок блока по умолчанию — по реальному размеру тела (§5.4 ТЗ).
DEFAULT_MAX_BLOCK = serial.DEFAULT_MAX_BLOCK


class ChannelError(Exception):
    """Поломка самого канала. Общий предок двух родов ниже."""


class ChannelVersionError(ChannelError):
    """Стороны говорят на разных версиях формата.

    ⚠ РАСХОЖДЕНИЕ, а не порча: байты целы. Чинится одинаковой поставкой
    сторон, а не повтором.
    """


class ChannelCorruptError(ChannelError):
    """Поток испорчен или оборван: магия, длина, свёртка, обрыв, чужая форма.

    ⚠ После него поток непригоден: границу следующей единицы найти нечем,
    кроме скана, а скан канала — это уже восстановление, не чтение. Процесс
    снимается, пул поднимает новый.
    """


def encode(message: dict, max_block: int = DEFAULT_MAX_BLOCK) -> bytes:
    """Запись сообщения — в байты одной единицы.

    Не уложилось — `SerialError`, и это ошибка ОТПРАВИТЕЛЯ (живой объект в
    ответе, кольцо), а не канала: её ловит тот, кто собирал сообщение.
    """
    return serial.dump_block((UNIT_OBJECT, message), max_block_bytes=max_block)


def decode(block: bytes, max_block: int = DEFAULT_MAX_BLOCK) -> dict:
    """Байты одной единицы — в запись сообщения."""
    try:
        values, конец = serial.load_block(block, max_block_bytes=max_block)
    except serial.BlockVersionError as беда:
        raise ChannelVersionError(str(беда)) from None
    except serial.SerialError as беда:
        raise ChannelCorruptError(str(беда)) from None
    if конец != len(block):
        raise ChannelCorruptError("за единицей канала лишние байты")
    return _запись(values)


def _запись(values: tuple) -> dict:
    """Значения блока — в запись, проверив вид единицы (объект, запись)."""
    if (
        len(values) != 2
        or values[0] != UNIT_OBJECT
        or isinstance(values[0], bool)
        or not isinstance(values[1], dict)
    ):
        raise ChannelCorruptError(
            "единица канала не вида (объект, запись): не наш собеседник"
        )
    return values[1]


class ByteSource:
    """Чтение ровно N байт поверх функции «дай до N байт».

    Функция чтения возвращает от одного до N байт и `b""` только у закрытого
    потока — ровно так устроено чтение у двери хоста (`read_stdout`) и у
    потоков asyncio. Накопитель — список порций, склейка один раз на запрос.
    """

    def __init__(self, read: Callable[[int], Awaitable[bytes]]) -> None:
        self._read = read
        self._запас = bytearray()

    async def exactly(self, сколько: int) -> bytes:
        """Ровно `сколько` байт; короче — только если поток кончился."""
        while len(self._запас) < сколько:
            порция = await self._read(max(сколько - len(self._запас), 65536))
            if not порция:
                break
            self._запас += порция
        # Одна копия, а не две: срез bytearray сам был бы копией.
        if len(self._запас) <= сколько:
            вышло = bytes(self._запас)
            self._запас.clear()
            return вышло
        with memoryview(self._запас) as вид:
            вышло = bytes(вид[:сколько])
        del self._запас[:сколько]
        return вышло


async def read_unit(
    source: ByteSource, max_block: int = DEFAULT_MAX_BLOCK
) -> dict | None:
    """Прочитать одну единицу. None — поток кончился на границе единицы.

    ⚠ Длина тела проверяется по голове ДО того, как под тело выделяется
    память: битый поток объявит эксабайт.
    """
    магия = await source.exactly(len(serial.START))
    if not магия:
        return None
    голова = bytearray(магия)
    голова += await source.exactly(serial.FIXED_HEAD - len(магия))
    # Длина тела — varint: дочитываем по байту, пока не кончится.
    for _ in range(serial.MAX_VARINT_BYTES):
        байт = await source.exactly(1)
        if not байт:
            break
        голова += байт
        if not байт[0] & 0x80:
            break
    try:
        длина_головы, длина = serial.parse_head(голова, max_block)
    except serial.BlockVersionError as беда:
        raise ChannelVersionError(str(беда)) from None
    except serial.SerialError as беда:
        raise ChannelCorruptError(str(беда)) from None
    del длина_головы  # голова прочитана ровно до конца varint
    # Тело и хвост читаются ОТДЕЛЬНО и разбираются как есть: склейка головы с
    # телом ради одного вызова стоила бы ещё одной копии всего тела.
    тело = await source.exactly(длина)
    хвост = await source.exactly(serial.TAIL)
    if len(тело) != длина or len(хвост) != serial.TAIL:
        raise ChannelCorruptError("поток оборвался посреди единицы канала")
    try:
        values = serial.load_parts(
            serial.head_flags(голова), тело, хвост, max_block_bytes=max_block
        )
    except serial.SerialError as беда:
        raise ChannelCorruptError(str(беда)) from None
    return _запись(values)


# --- виды сообщений -------------------------------------------------------


class Kind:
    RUN = "run"
    RESULT = "result"
    CALL = "call"
    REPLY = "reply"
    TEARDOWN = "teardown"
    CANCEL = "cancel"
    CANCEL_EXCHANGE = "cancel_exchange"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class Exchange:
    """Один обмен. У каждого свой признак - иначе не разобрать, какой ответ к
    какому запросу, и нечего отменять (§3.10, §3.12)."""

    id: int
    run: int
    link: int
    command: str
    method: str
    data: Any
