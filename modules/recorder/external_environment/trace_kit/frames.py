# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Кадры папки записи по порядку номеров и их разбор в сырые записи 078 — без системы: копия читалки 078 лежит рядом
(`serialization078/`, кладётся в архив при упаковке).

Имя кадра — `<ГГГГММДД_ЧЧММСС_ммм>_<номер>_<I|P>.frame`; пустой P-кадр на диск не пишется (пропуск номера); файл,
равный `EMPTY_MAGIC`, — пустой кадр. Первая запись кадра — заголовок `FRAME_HEADER`."""
import collections
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from serialization078 import kernel_deserialize_non_atomic  # noqa: E402
from serialization078.format import EMPTY_MAGIC  # noqa: E402
from serialization078.record import Record  # noqa: E402

import labels  # noqa: E402

NAME = re.compile(r'^(\d{8}_\d{6}_\d{3})_(\d+)_([IP])\.frame$')
Frame = collections.namedtuple('Frame', 'number kind time path')


def frames(folder):
    """Кадры записи по номерам: `Frame(number, kind 'I'|'P', time 'ГГГГММДД_ЧЧММСС_ммм', path)`."""
    out = []
    for name in os.listdir(folder):
        found = NAME.match(name)
        if found:
            out.append(Frame(int(found.group(2)), found.group(3), found.group(1), os.path.join(folder, name)))
    return sorted(out)


def records(frame):
    """Кадр → `(заголовок Record | None, [записи после заголовка])`; пустой кадр — `(None, [])`."""
    with open(frame.path, 'rb') as stream:
        data = stream.read()
    if data == EMPTY_MAGIC:
        return None, []
    values, _rest = kernel_deserialize_non_atomic(data)
    values = list(values)
    head = values[0]
    if not (isinstance(head, Record) and head.label == labels.FRAME_HEADER):
        raise ValueError(f'{frame.path}: первая запись — не заголовок кадра')
    return head, values[1:]


def label(record):
    """Имя метки записи (или тип значения)."""
    if isinstance(record, Record):
        return labels.NAMES.get(record.label, f'0x{record.label:04X}')
    return type(record).__name__
