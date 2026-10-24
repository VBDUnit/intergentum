# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдение и обход на виртуальных дисках — сторона обёртки маршрутизатора (ТЗ `TZ_kernel_fs_watcher` часть 2;
решения владельца 24.10).

Наблюдатель ФС ядра зовёт публичные `fs.watch.*` и `fs.tree.*`; модуль затеняет их, как весь домен `fs.*`. Для пути на
томе ответ даёт модуль: опроса нет — о каждой записи на свой том модуль узнаёт здесь же, в обёртке (она знает и
автора — кадр вызывающего), и кладёт записку в очередь каждого наблюдения, чей путь её покрывает. `fs.watch.next`
отдаёт записки телу (`acts/vdisk.py`): там, по памяти дерева тома, — вид изменения, происхождение `internal` и автор.
Общий диск пишут и другие процессы: раз в `[vdisks].watch_generation_ms` обёртка просит тело сверить поколение тома.

Талоны тела (карантин модуля) обёртка метит своими префиксами: шаги `next` / `finish` по меченому талону идут сюда, по
чужому — оригиналу ядра. Нулевой байт в талоне ядра невозможен (талон — шестнадцатеричный текст), поэтому метка
однозначна. Пути в событиях — как их видит вызывающий: корень тома в каноническом виде и путь внутри.
"""
import dataclasses

from kernel.action_context import FRAME_ACT
from modules.files import state, vdisks
from sync.collections_concurrent import ConcurrentQueue

TREE_MARK = '\0vdtree\0'
WATCH_MARK = '\0vdwatch\0'
#: Миллисекунд в секунде — перевод настройки периода сверки поколения.
MS_PER_SECOND = 1000
#: Операции обёртки, после которых на томе что-то изменилось, → вид записки для тела.
NOTED = {'write': 'write', 'append': 'write', 'binary_patch': 'write', 'delete': 'delete', 'rename': 'rename',
         'dir_create': 'dir_create', 'dir_delete': 'dir_delete'}


@dataclasses.dataclass
class Watch:
    """Наблюдение за путём на томе: том (параметры), путь внутри, рекурсия, талон тела, очередь записок, время
    последней сверки поколения (грубые часы ядра)."""
    volume: object
    root: str
    recursive: bool
    talon: str
    notes: ConcurrentQueue
    checked: float = 0.0


def marked(mark, talon):
    return mark + talon


def unmark(value):
    """Меченый талон → `(метка, талон тела)`; чужой — `None`."""
    if isinstance(value, str):
        for mark in (TREE_MARK, WATCH_MARK):
            if value.startswith(mark):
                return mark, value[len(mark):]
    return None


def author():
    """Автор записи — модуль вызывающего акт (кадр акта) и ближайшая активность из контекста действия; так же
    владельца ресурса находит модуль net (`modules/net/acts/owners.py`)."""
    module = None
    activity = None
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if module is None and frame.kind == FRAME_ACT:
            module = frame.module
        if activity is None and frame.activity is not None:
            activity = frame.activity.value
    return module, activity


def _covers(watch, inner):
    if inner is None:
        return False
    root = watch.root
    if inner == root:
        return True
    if watch.recursive:
        return inner.startswith(root.rstrip('/') + '/')
    return (inner.rsplit('/', 1)[0] or '/') == root


def note(operation, targets):
    """Успешная операция обёртки на томе → записки во все наблюдения, которые её видят."""
    kind = NOTED.get(operation)
    if kind is None or state.VDISK_WATCHES is None or state.VDISK_WATCHES.size() == 0:
        return
    volume = targets[0].volume
    inner = targets[-1].inner if kind == 'rename' else targets[0].inner
    old = targets[0].inner if kind == 'rename' else None
    module, activity = author()
    for watch in state.VDISK_WATCHES.values_snapshot():
        if watch.volume.library != volume.library:
            continue
        if _covers(watch, inner) or _covers(watch, old):
            watch.notes.enqueue((inner, kind, old, module, activity))


def register(talon, volume, root, recursive):
    token = marked(WATCH_MARK, talon)
    state.VDISK_WATCHES.set(token, Watch(volume, root, recursive, talon, ConcurrentQueue(f'files.vdisk_watch.{talon}')))
    return token


def forget(token):
    state.VDISK_WATCHES.try_remove(token)


def lookup(token):
    found, watch = state.VDISK_WATCHES.try_get(token)
    return watch if found else None


def check_due(watch):
    """Пора ли сверить поколение общего тома (запись из другого процесса иначе не видна): только у глобальных."""
    if watch.volume.sort != vdisks.GLOBAL:
        return False
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    if now - watch.checked < state.SETTINGS.vdisks.watch_generation_ms / MS_PER_SECOND:
        return False
    watch.checked = now
    return True


def visible(volume, inner):
    """Путь внутри тома → как его видит вызывающий (канонический корень тома и путь)."""
    if inner is None:
        return None
    root = vdisks.root_text(volume)
    if inner == '/':
        return root if volume.mount.startswith('/') else root + '/'
    return root + inner


def shown(watch, events):
    """События тела (пути внутри тома) → события с путями вызывающего."""
    return tuple(event._replace(path=visible(watch.volume, event.path),
                                old_path=visible(watch.volume, event.old_path)) for event in events)
