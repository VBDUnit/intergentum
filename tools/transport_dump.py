#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дамп нативного потока транспорта человеку (оснастка разработки; ТЗ 1.11б §3 п.6).

Читает файл с байтами нативного канала (поток блоков 078) и печатает по единице на строку: смещение, размер,
род (сообщение / объект), число записей тел и их размеры, метка или тип нагрузки. Сущности не восстанавливает
(ядра нет) — показывает записи как данные. Компенсирует утраченную с отменой гибридного протокола читаемость
сырого канала в хексдампе. Запуск: `python tools/transport_dump.py <файл> [--verbose]`.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.serialization import kernel_deserialize_stream_non_atomic  # noqa: E402
from kernel.serialization.record import Record  # noqa: E402
from kernel.serialization.structural import LABEL_BODY  # noqa: E402
from kernel.transport import UNIT_MESSAGE, UNIT_OBJECT  # noqa: E402

KINDS = {UNIT_MESSAGE: 'сообщение', UNIT_OBJECT: 'объект'}


def _describe(value):
    if isinstance(value, Record):
        return f'запись 0x{value.label:04x} ({len(value.fields)} полей)'
    return type(value).__name__


def _body_size(record):
    payload = record.fields[-1] if record.fields else None
    return len(payload) if isinstance(payload, (bytes, bytearray, memoryview)) else '?'


def dump(data, verbose=False, out=sys.stdout):
    blocks, report = kernel_deserialize_stream_non_atomic(data)
    for index, values in enumerate(blocks, 1):
        if not values or values[0] not in KINDS:
            print(f'#{index}: блок не является единицей транспорта: {len(values)} значений', file=out)
            continue
        bodies = [v for v in values[1:-1] if isinstance(v, Record) and v.label == LABEL_BODY]
        sizes = ', '.join(str(_body_size(b)) for b in bodies) or '—'
        print(f'#{index}: {KINDS[values[0]]}; тел: {len(bodies)} ({sizes}); нагрузка: {_describe(values[-1])}', file=out)
        if verbose:
            text = repr(values[-1])
            print('    ' + (text if len(text) <= 400 else text[:400] + ' …'), file=out)
    for skipped in report.skipped:
        print(f'пропущено байт {skipped.offset}–{skipped.end}: {skipped.reason}', file=out)
    print(f'единиц: {len(blocks)}; пропусков: {len(report.skipped)}', file=out)
    return 0 if not report.skipped else 1


def main(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print('использование: python tools/transport_dump.py <файл> [--verbose]')
        return 2
    with open(argv[0], 'rb') as f:
        data = f.read()
    return dump(data, verbose='--verbose' in argv)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
