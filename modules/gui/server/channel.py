# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записи канала «браузер ↔ бекенд» (`docs_ru/dev/TZ/TZ_gui/protocol.md` §2): блоки 078 в обе стороны, метки — блок
модуля `0x10000–0x10FFF` (арх 078 §3 «Метки записей», v26.72). Первое поле каждой записи — версия раскладки.

Кадры снимков едут как есть: байты блока кадра — полем записи, без перекладки. Пульс — запись `PULSE` с номером
вырожденного кадра: «связь жива, мир не изменился, а номер кадра контекста — вот этот». Номер нужен окну: ядро на
каждом вырожденном P сдвигает номер кадра контекста, и база следующего настоящего P — номер последнего пустого. Голый
пульс без номера (вырожденный блок, 4 байта) окно ещё понимает — как «номер +1»."""
from kernel.serialization import SerializationError, kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record

VERSION = 1

COMMAND = 0x10000
REPLY = 0x10001
FRAME = 0x10010
NOTICE = 0x10011
RESYNC = 0x10012
SNAPSHOT = 0x10013
PULSE_FRAME = 0x10014
#: Просмотрщики (блок `0x10100–0x101FF`, `protocol.md` §2): труба фронт-части к своей бекенд-части и структурный ответ.
VIEWER_CALL = 0x10100
VIEWER_RESULT = 0x10101

#: Голый пульс — вырожденный блок (пустая последовательность значений): «связь жива» без номера кадра.
PULSE = kernel_serialize_non_atomic(())


def _block(label, *fields):
    return kernel_serialize_non_atomic((Record(label, (VERSION,) + fields),))


def frame(position, data):
    return _block(FRAME, position, data)


def pulse(number):
    """Вырожденный кадр контекста с номером `number`: «ничего не изменилось» (в кольцо не ложится)."""
    return _block(PULSE_FRAME, number)


def snapshot(position, data):
    return _block(SNAPSHOT, position, data)


def notice(position, kind, value):
    """Уведомление: `position` — у общих (едут через кольцо), `None` — у личных уведомлений сессии."""
    return _block(NOTICE, position, kind, value)


def resync(position):
    return _block(RESYNC, position)


def reply(request_id, status, reason=None, text=None, value=None):
    return _block(REPLY, request_id, status, reason, text, value)


class BadRecord(ValueError):
    """Тело запроса — не одна запись канала ожидаемого вида (ответ `error/bad_command`)."""


def read_command(data):
    """Тело `POST /api/command` → `(request_id, intent, args)`; не по форме — `BadRecord`."""
    try:
        values, end = kernel_deserialize_non_atomic(data)
    except SerializationError as error:
        raise BadRecord(f'тело — не блок 078: {error}') from None
    if end != len(data) or len(values) != 1 or not isinstance(values[0], Record) or values[0].label != COMMAND:
        raise BadRecord('тело — ровно одна запись COMMAND')
    fields = values[0].fields
    if len(fields) != 4 or fields[0] != VERSION:
        raise BadRecord(f'COMMAND: версия {VERSION} и три поля, получено {len(fields)} полей')
    _, request_id, intent, args = fields
    if type(request_id) is not int or not isinstance(intent, str) or not isinstance(args, dict):
        raise BadRecord('COMMAND: request_id — целое, intent — строка, args — словарь')
    return request_id, intent, args
