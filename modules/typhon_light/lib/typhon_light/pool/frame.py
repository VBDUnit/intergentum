# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Кадр для передачи между процессами (слой 8): фиксированный 32-битный заголовок плюс тело.

По каналу (трубе) между процессом-хозяином и процессом-исполнителем ездит кадр:

    [остаток серотонина: 32 бита][размер тела: 32 бита][тело: ровно «размер» байт]

Заголовок — два беззнаковых числа фиксированной ширины 32 бита (старший байт первым). Фиксированная
ширина обязательна: питоновские целые длинные, и без неё враждебная сторона могла бы прислать само
«число размера» длиной в гугол цифр и убить нас ещё на чтении длины. Тело — упакованные байты
(см. DANGER_serialize).

Серотонин и заголовок (важный порядок на приёме):
  • заголовок читается БЕСПЛАТНО (он крошечный и фиксированный);
  • сразу после чтения — РАННИЙ СТРАЖ: присланный остаток серотонина не может быть больше того, что
    было послано (исполнитель не мог ничего не потратить). Больше → это невозможно, значит порча или
    атака: ничего не декодируем и не доверяем даже полю размера (см. guard_not_grown);
  • затем за поле размера списываем bit_length(размер) — ЕДИНСТВЕННОЕ место, где списание идёт ПОСЛЕ
    чтения, и единственная жёсткая граница; затем за приём тела списываем «размер» байтов ДО приёма
    (см. charge_receive). Только после этого читаем тело.

Чтение из трубы может вернуть меньше байт, чем просили (короткое чтение) — поэтому читаем циклом до
полного набора. Чистый конец потока (труба закрыта) на границе кадра — это уход собеседника
(ChannelClosed); обвязка переведёт его в WORKER_CRASHED (на хозяине) или в немедленное завершение
(на исполнителе). Обрыв ПОСРЕДИ кадра — это уже порча (protocol_violation).
"""

import struct

from ..errors import protocol_violation
from ..config import check_serotonin_transportable, SEROTONIN_TRANSPORT_MAX

_HEADER = struct.Struct(">II")          # два беззнаковых 32-битных, старший байт первым
_U32_MAX = SEROTONIN_TRANSPORT_MAX      # 4 294 967 295 — общий предел и для серотонина, и для размера


class ChannelClosed(Exception):
    """Канал закрыт собеседником на границе кадра (чистый конец потока). Это не порча, а уход."""


READY_MAGIC = 0x54595244        # b"TYRD" — исполнитель сообщает: «готов принимать задачи»


def write_ready(stream):
    """Исполнитель сообщает хозяину о готовности — один раз при запуске, ДО цикла задач."""
    stream.write(struct.pack(">I", READY_MAGIC))
    stream.flush()


def read_ready(stream):
    """Хозяин ждёт сигнал готовности. Конец потока → исполнитель умер при запуске; чужие байты → порча."""
    raw = _read_exactly(stream, 4)
    if len(raw) == 0:
        raise ChannelClosed()
    if len(raw) < 4 or struct.unpack(">I", raw)[0] != READY_MAGIC:
        raise protocol_violation("исполнитель прислал не сигнал готовности")


def _read_exactly(stream, n):
    """Прочитать ровно n байт, добирая короткие чтения. Вернуть столько, сколько удалось (≤ n)."""
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:                   # конец потока
            break
        buf += chunk
    return bytes(buf)


def write_frame(stream, serotonin_amount, body):
    """Записать кадр: заголовок [серотонин][размер] и тело. Серотонин здесь НЕ тратится — это
    механическая отправка; плату за упаковку и за передачу берёт вызывающий заранее."""
    check_serotonin_transportable(serotonin_amount)      # помещается в 32 бита
    size = len(body)
    if size > _U32_MAX:
        raise protocol_violation("тело кадра больше 4 ГБ — не помещается в 32-битный размер")
    stream.write(_HEADER.pack(serotonin_amount, size))
    stream.write(body)
    stream.flush()


def read_header(stream):
    """Прочитать фиксированный 8-байтовый заголовок (бесплатно). Вернуть (остаток_серотонина, размер).

    Чистый конец потока ДО заголовка → ChannelClosed (собеседник ушёл). Обрыв посреди заголовка → порча.
    """
    header = _read_exactly(stream, _HEADER.size)
    if len(header) == 0:
        raise ChannelClosed()
    if len(header) < _HEADER.size:
        raise protocol_violation("обрыв посреди заголовка кадра")
    return _HEADER.unpack(header)


def read_body(stream, size):
    """Прочитать ровно `size` байт тела. Обрыв → порча."""
    body = _read_exactly(stream, size)
    if len(body) != size:
        raise protocol_violation("обрыв посреди тела кадра")
    return body


def guard_not_grown(received_serotonin, sent_serotonin):
    """РАННИЙ СТРАЖ: присланный остаток не может быть больше посланного. Больше → порча или атака.

    Вызывать сразу после чтения заголовка — ДО любой дорогой работы и ДО доверия полю размера.
    """
    if received_serotonin > sent_serotonin:
        raise protocol_violation("остаток серотонина больше посланного")


def charge_receive(serotonin, size):
    """Списать серотонин за приём тела.

    Сначала bit_length(размер) за поле размера (это и есть списание ПОСЛЕ чтения — единственное
    исключение), затем «размер» за приём байтов (ДО приёма). Не хватило — stress поднимет выгорание.
    """
    bits = size.bit_length()
    serotonin.stress(bits if bits > 0 else 1)
    if size > 0:
        serotonin.stress(size)
