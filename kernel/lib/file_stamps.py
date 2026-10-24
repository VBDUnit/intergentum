# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сравнение двух наборов отпечатков файлов — утилита ядра (арх 040 §6.3; ТЗ `TZ_kernel_fs_watcher` §1.5).

Одна правда о том, что «изменилось» между двумя взглядами на место: запасной опрос приватного наблюдателя `watch.*`
(отпечатки отдельных путей) и запасной режим публичного наблюдателя ФС ядра (отпечатки всего дерева). Отпечаток —
любое сравнимое значение (обычно размер и mtime в нс); `None` и отсутствие ключа — одно и то же: пути нет.
"""

CREATED = 'created'
MODIFIED = 'modified'
DELETED = 'deleted'


def diff_stamps(previous, current):
    """Словари «путь → отпечаток» до и после → кортеж `(путь, вид)` в порядке путей: был — нет — `deleted`, не было —
    есть — `created`, оба есть и различны — `modified`."""
    changes = []
    for path in sorted(set(previous) | set(current)):
        before = previous.get(path)
        after = current.get(path)
        if before == after:
            continue
        if before is None:
            changes.append((path, CREATED))
        elif after is None:
            changes.append((path, DELETED))
        else:
            changes.append((path, MODIFIED))
    return tuple(changes)
