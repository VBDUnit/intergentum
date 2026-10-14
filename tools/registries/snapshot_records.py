# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр записей кадра снимка `docs_ru/dev/registries/SNAPSHOT_RECORDS.md` (ТЗ 1.15 §2.8): собирается из таблицы
`RECORDS` модуля `kernel/snapshots/records.py` — имя, метка, где встречается, поля после версии. Руками не правится."""
import os
import sys

HEADER = ('# Реестр записей кадра снимка (генерируется `tools/registries/snapshot_records.py` из '
          '`kernel/snapshots/records.py`; руками не править)')


def render(records, version, format_version):
    lines = [HEADER, '',
             f'Версия раскладки записей — {version}, версия формата кадра — {format_version}. Первое поле каждой записи — '
             f'версия раскладки. Записи структурного слоя (мета 0x0030, чанки 0x0040–0x0043, тело 0x0044, сообщение '
             f'0x0100) — `kernel/serialization/structural/kinds.py`; раскладка кадра до байта — '
             f'`docs_ru/design/design_snapshot_frame_format.md`.', '',
             '| Запись | Метка | Где | Поля после версии |', '|---|---|---|---|']
    for name, label, where, fields in records:
        lines.append(f'| `{name}` | 0x{label:04X} | {where} | {fields} |')
    return '\n'.join(lines) + '\n'


def path_of(root: str) -> str:
    return os.path.join(root, 'docs_ru', 'dev', 'registries', 'SNAPSHOT_RECORDS.md')


def render_current(root: str) -> str:
    """Текст реестра по фактическому коду `root` — без записи на диск."""
    if root not in sys.path:
        sys.path.insert(0, root)
    from kernel.snapshots import records
    return render(records.RECORDS, records.VERSION, records.FORMAT_VERSION)


def is_current(path: str, text: str) -> bool:
    """Файл `path` есть и совпадает с `text` байт в байт."""
    if not os.path.isfile(path):
        return False
    with open(path, 'r', encoding='utf-8', newline='') as f:
        return f.read() == text


def check(root: str) -> bool:
    """Режим сравнения: реестр на диске совпадает с тем, что сгенерировал бы код сейчас; файл не пишется."""
    return is_current(path_of(root), render_current(root))


def update(root: str) -> str:
    path = path_of(root)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(render_current(root))
    return path
